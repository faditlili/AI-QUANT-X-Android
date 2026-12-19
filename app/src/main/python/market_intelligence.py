"""Read-only cross-sectional market intelligence derived from public 24h ticker snapshots.

This module deliberately reports breadth and liquidity-weighted leaders only. It does not
infer sectors or a full market regime from symbol tickers, and it never feeds decisions.
"""
import math
import time

SUPPORTED_SOURCES = ("spot", "futures")
DEFAULT_HEATMAP_LIMIT = 60
DEFAULT_MOVER_LIMIT = 8
MIN_BREADTH_SAMPLE = 5


def summarize_tickers(source, tickers, generated_at=None, heatmap_limit=DEFAULT_HEATMAP_LIMIT):
    """Build a bounded, honest snapshot from one market's 24h ticker mapping."""
    if source not in SUPPORTED_SOURCES:
        raise ValueError("source must be spot or futures")
    if not isinstance(tickers, dict):
        tickers = {}
    if not isinstance(heatmap_limit, int) or isinstance(heatmap_limit, bool) or not 1 <= heatmap_limit <= 200:
        raise ValueError("heatmap_limit must be between 1 and 200")

    valid = []
    invalid = 0
    excluded_non_usdt = 0
    for symbol, item in tickers.items():
        if not isinstance(symbol, str) or not symbol:
            invalid += 1
            continue
        if not symbol.endswith("USDT"):
            excluded_non_usdt += 1
            continue
        if not isinstance(item, dict):
            invalid += 1
            continue
        try:
            raw_change = item["change_percent"]
            raw_volume = item["quote_volume"]
            raw_price = item["last_price"]
            if any(isinstance(value, bool) for value in (raw_change, raw_volume, raw_price)):
                invalid += 1
                continue
            change = float(raw_change)
            volume = float(raw_volume)
            price = float(raw_price)
        except (KeyError, TypeError, ValueError, OverflowError):
            invalid += 1
            continue
        if not all(math.isfinite(v) for v in (change, volume, price)) or volume < 0 or price <= 0:
            invalid += 1
            continue
        valid.append({"symbol": symbol, "change_percent": change, "quote_volume": volume, "last_price": price})

    valid.sort(key=lambda row: (row["quote_volume"], row["symbol"]), reverse=True)
    advances = sum(row["change_percent"] > 0 for row in valid)
    declines = sum(row["change_percent"] < 0 for row in valid)
    unchanged = len(valid) - advances - declines
    count = len(valid)
    breadth = round(100.0 * advances / count, 1) if count >= MIN_BREADTH_SAMPLE else None
    state = ("UNKNOWN" if count < MIN_BREADTH_SAMPLE else
             "BULLISH_BREADTH" if breadth >= 60 else
             "BEARISH_BREADTH" if breadth <= 40 else "MIXED_BREADTH")

    return {
        "source": source,
        "generated_at": int(generated_at if generated_at is not None else time.time()),
        "status": "UNKNOWN" if count == 0 else ("PARTIAL" if invalid else "AVAILABLE"),
        "scope": "valid_usdt_tickers_returned_by_exchange",
        "sample_size": count,
        "invalid_records": invalid,
        "excluded_non_usdt": excluded_non_usdt,
        "advances": advances,
        "declines": declines,
        "unchanged": unchanged,
        "breadth_pct": breadth,
        "breadth_state": state,
        "quote_volume_total": round(sum(row["quote_volume"] for row in valid), 8),
        "heatmap": valid[:heatmap_limit],
        "gainers": sorted(valid, key=lambda row: (row["change_percent"], row["quote_volume"]), reverse=True)[:DEFAULT_MOVER_LIMIT],
        "losers": sorted(valid, key=lambda row: (row["change_percent"], -row["quote_volume"]))[:DEFAULT_MOVER_LIMIT],
    }
