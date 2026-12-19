"""Point-in-time feature snapshot for one symbol, built ONLY from rows with available_at <= as_of_ms.

Not wired into the Legacy trading path (Phase 2 = data only). Every component is None when unavailable and
is listed in `missing`; components older than `max_age_ms` are listed in `stale`. Nothing is defaulted.
"""
from . import liquidations, orderflow
from .client import PERIOD_MS
from timestamp_utils import integer_vector


def edge_snapshot(store, symbol, as_of_ms, period="5m", oi_bars_back=12, cvd_bars_n=12,
                  liq_window_ms=3_600_000, price_change_pct=None, max_age_ms=None):
    if not isinstance(period, str) or period not in PERIOD_MS:
        raise ValueError("period must be a supported edge interval")
    try:
        as_of_ms = int(integer_vector([as_of_ms], "as_of_ms")[0])
        oi_bars_back = int(integer_vector([oi_bars_back], "oi_bars_back", positive=True)[0])
        cvd_bars_n = int(integer_vector([cvd_bars_n], "cvd_bars_n", positive=True)[0])
        max_age = (int(integer_vector([max_age_ms], "max_age_ms")[0])
                   if max_age_ms is not None else 3 * PERIOD_MS[period])
        liq_window_ms = int(integer_vector([liq_window_ms], "liq_window_ms")[0])
    except ValueError as exc:
        raise ValueError("snapshot windows and counts must be exact non-negative int64 values; bar counts must be positive") from exc
    snap, missing, stale = {"symbol": symbol, "as_of": as_of_ms}, [], []

    def last(kind, per, n=1):
        rows = store.fetch(kind, symbol, per, as_of_ms=as_of_ms, limit=n)
        return rows

    def note(name, rows):
        if not rows:
            missing.append(name)
        elif as_of_ms - rows[-1]["available_at"] > max_age:
            stale.append(name)

    oi = last("oi_hist", period, oi_bars_back + 1)
    note("oi", oi)
    snap["oi_change_pct"] = orderflow.oi_change_pct(oi, oi_bars_back) if oi else None
    if snap["oi_change_pct"] is None:
        missing.append("oi_change")
    snap["oi_latest"] = oi[-1]["oi"] if oi else None

    taker = last("taker", period, cvd_bars_n)
    note("taker", taker)
    if taker and all("buy_vol" in r and "sell_vol" in r for r in taker):
        snap["taker_imbalance"] = orderflow.taker_imbalance(
            sum(r["buy_vol"] for r in taker), sum(r["sell_vol"] for r in taker)
        )
    else:
        snap["taker_imbalance"] = None
    if snap["taker_imbalance"] is None:
        missing.append("taker_imbalance")
    snap["taker_ratio_latest"] = taker[-1]["ratio"] if taker else None

    ls = last("ls_global_account", period)
    note("long_short", ls)
    snap["long_short_ratio"] = ls[-1]["ratio"] if ls else None

    prem = last("premium", "")
    note("premium", prem)
    snap["mark_price"] = prem[-1]["mark"] if prem else None
    snap["funding"] = prem[-1]["funding"] if prem else None
    snap["premium_pct"] = prem[-1]["premium_pct"] if prem else None

    cvd = last("cvd", period, cvd_bars_n)
    note("cvd", cvd)
    snap["cvd_sum"] = sum(b["delta"] for b in cvd) if cvd else None
    snap["cvd_last_delta"] = cvd[-1]["delta"] if cvd else None
    snap["cvd_imbalance"] = orderflow.taker_imbalance(
        sum(b["buy"] for b in cvd), sum(b["sell"] for b in cvd)
    ) if cvd else None

    liq_start_ms = max(0, as_of_ms - liq_window_ms)
    liq = store.fetch("liq", symbol, "", start_ms=liq_start_ms, end_ms=as_of_ms, as_of_ms=as_of_ms)
    # An empty event window is not proof that the collector was unavailable:
    # Binance emits events only when liquidations occur, and this store has no
    # coverage/heartbeat record for the WebSocket stream. Keep None without
    # falsely classifying a quiet window as missing data.
    snap["liquidations"] = liquidations.summarize(liq, liq_start_ms, as_of_ms) if liq else None
    snap["oi_price_quadrant"] = orderflow.oi_price_quadrant(price_change_pct, snap["oi_change_pct"])
    snap["missing"], snap["stale"] = missing, stale
    return snap
