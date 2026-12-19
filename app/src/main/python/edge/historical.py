"""Parsers for Binance public-data archive files (data.binance.vision, USD-M futures).

UNVERIFIED AGAINST REAL FILES: written from the documented layouts and covered by synthetic-sample tests
only (this build had no network). Parsers are header-driven and tolerant of column order; a column that is
missing yields None for that field - never a default. NOTE: no script calls these parsers yet (only the
tests do; the earlier text referred to a scripts/edge_backfill.py that does not exist). Check the first
real file by eye before trusting any backfill built on them.
"""
import csv
import io
import math
import re
import zipfile
from datetime import datetime, timezone

from .store import make_row

BASE = "https://data.binance.vision/data/futures/um"


def url_for(dataset, symbol, day=None, month=None):
    """e.g. url_for("metrics", "BTCUSDT", day="2024-05-01"); datasets: metrics, aggTrades, fundingRate."""
    if dataset not in ("metrics", "aggTrades", "fundingRate"):
        raise ValueError("unknown dataset %r" % (dataset,))
    if not isinstance(symbol, str) or not re.fullmatch(r"[A-Z0-9]{1,32}", symbol):
        raise ValueError("symbol must be 1-32 uppercase ASCII letters or digits")
    if (day is None) == (month is None):
        raise ValueError("give exactly one of day / month")
    if day is not None:
        if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            raise ValueError("day must use YYYY-MM-DD")
        try:
            datetime.strptime(day, "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError("day must be a valid calendar date") from exc
    if month is not None:
        if not isinstance(month, str) or not re.fullmatch(r"\d{4}-\d{2}", month):
            raise ValueError("month must use YYYY-MM")
        try:
            datetime.strptime(month, "%Y-%m")
        except ValueError as exc:
            raise ValueError("month must be a valid calendar month") from exc
    freq = "daily" if day is not None else "monthly"
    period = day if day is not None else month
    return "%s/%s/%s/%s/%s-%s-%s.zip" % (BASE, freq, dataset, symbol, symbol, dataset, period)


MAX_CSV_BYTES = 1024 ** 3   # 1 GiB of decompressed CSV per archive member (override with max_bytes=)


def read_zip_csv(path_or_bytes, max_bytes=MAX_CSV_BYTES):
    """Return the single CSV inside a zip as text, refusing members that decompress past max_bytes.

    The whole member is still held in memory (callers parse text), so the cap protects small
    devices from zip bombs and corrupt headers instead of letting them exhaust RAM.
    """
    src = io.BytesIO(path_or_bytes) if isinstance(path_or_bytes, (bytes, bytearray)) else path_or_bytes
    with zipfile.ZipFile(src) as z:
        names = [n for n in z.namelist() if n.lower().endswith(".csv")]
        if len(names) != 1:
            raise ValueError("expected exactly one csv in archive, found %d" % len(names))
        info = z.getinfo(names[0])
        if info.file_size > max_bytes:
            raise ValueError("csv member is %d bytes uncompressed, above the %d byte limit"
                             % (info.file_size, max_bytes))
        with z.open(info) as member:
            raw = member.read(max_bytes + 1)     # the header can lie: never trust file_size alone
        if len(raw) > max_bytes:
            raise ValueError("csv member exceeds the %d byte limit" % max_bytes)
        return raw.decode("utf-8")


def _time_ms(value):
    s = str(value).strip()
    if s.isdigit():
        n = int(s)
        return n * 1000 if n < 10 ** 11 else n
    return int(datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp() * 1000)


def _f(value):
    if value in (None, ""):
        return None
    x = float(value)
    return x if math.isfinite(x) else None


def _dict_rows(text):
    return list(csv.DictReader(io.StringIO(text)))


def parse_metrics(text, symbol, period_ms=300_000, period="5m"):
    """`metrics` daily file -> edge rows (oi_hist, ls_top_account, ls_top_position, ls_global_account, taker).
    Mapping of archive columns (assumed): count_toptrader_long_short_ratio = top ACCOUNT ratio,
    sum_toptrader_long_short_ratio = top POSITION ratio, count_long_short_ratio = global account ratio."""
    rows = []
    for r in _dict_rows(text):
        ts = _time_ms(r["create_time"])
        oi, oiv = _f(r.get("sum_open_interest")), _f(r.get("sum_open_interest_value"))
        if oi is not None:
            rows.append(make_row("oi_hist", symbol, ts, {"oi": oi, "oi_value": oiv}, period, period_ms))
        for kind, col in (("ls_top_account", "count_toptrader_long_short_ratio"),
                          ("ls_top_position", "sum_toptrader_long_short_ratio"),
                          ("ls_global_account", "count_long_short_ratio")):
            v = _f(r.get(col))
            if v is not None:
                rows.append(make_row(kind, symbol, ts, {"ratio": v}, period, period_ms))
        t = _f(r.get("sum_taker_long_short_vol_ratio"))
        if t is not None:
            rows.append(make_row("taker", symbol, ts, {"ratio": t}, period, period_ms))
    return rows


def parse_funding(text, symbol):
    rows = []
    for r in _dict_rows(text):
        rate = _f(r.get("last_funding_rate"))
        if rate is not None:
            ts = _time_ms(r["calc_time"])
            rows.append(make_row("funding_hist", symbol, ts, {"funding": rate}))
    return rows


def parse_agg_trades(text):
    """aggTrades file -> trade dicts compatible with orderflow.cvd_bars. Handles files with or without a header.

    Reject malformed IDs, timestamps, prices, quantities, and maker flags rather than silently converting
    bad rows into valid-looking trades (notably, an unknown maker flag must never become aggressive buying).
    """
    lines = text.strip().splitlines()
    if not lines:
        return []
    expected_header = ("agg_trade_id", "price", "quantity", "first_trade_id",
                       "last_trade_id", "transact_time", "is_buyer_maker")
    first_row = next(csv.reader([lines[0]]))
    header = tuple(cell.strip() for cell in first_row) == expected_header
    out = []
    for cols in csv.reader(lines[1:] if header else lines):
        if len(cols) != 7:
            raise ValueError("aggTrades row has %d columns, expected exactly 7" % len(cols))
        trade_id = cols[0].strip()
        if not re.fullmatch(r"[0-9]+", trade_id):
            raise ValueError("invalid aggTrades id: %r" % cols[0])
        price, qty = float(cols[1]), float(cols[2])
        if not math.isfinite(price) or not math.isfinite(qty) or price <= 0 or qty < 0:
            raise ValueError("invalid aggTrades price/quantity: %r" % (cols[1:3],))
        maker = cols[6].strip().lower()
        if maker not in ("true", "false"):
            raise ValueError("invalid aggTrades maker flag: %r" % cols[6])
        ts = _time_ms(cols[5])
        if ts <= 0:
            raise ValueError("invalid aggTrades timestamp: %r" % cols[5])
        out.append({"id": int(trade_id), "ts": ts, "price": price, "qty": qty,
                    "buyer_is_maker": maker == "true"})
    return out
