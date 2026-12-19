"""Higher-timeframe candle completeness checks using closed base-timeframe bars."""
TIMEFRAME_MS = {
    "15m": 900_000, "30m": 1_800_000, "1h": 3_600_000, "2h": 7_200_000,
    "4h": 14_400_000, "6h": 21_600_000, "8h": 28_800_000,
    "12h": 43_200_000, "1d": 86_400_000,
}


def validate_htf_constituents(frames, base_timeframe="15m"):
    """Require every fully-covered HTF candle to have all its closed base bars.

    The newest HTF candle must be fully covered by the base-frame window;
    older HTF candles outside that window are not inferred or fabricated.
    """
    base_ms = TIMEFRAME_MS.get(base_timeframe)
    base = frames.get(base_timeframe)
    if base_ms is None or base is None or base.empty or "timestamp" not in base.columns:
        return {"usable": False, "reason": "base timeframe data unavailable", "checked": 0}
    try:
        base_ts = [int(x) for x in base["timestamp"].tolist()]
    except (TypeError, ValueError, OverflowError):
        return {"usable": False, "reason": "invalid base timestamps", "checked": 0}
    if any(b <= a for a, b in zip(base_ts, base_ts[1:])):
        return {"usable": False, "reason": "base timestamps not strictly increasing", "checked": 0}
    if any(ts % base_ms for ts in base_ts):
        return {"usable": False, "reason": "base timestamps off timeframe grid", "checked": 0}

    base_set = set(base_ts)
    base_start, base_end = base_ts[0], base_ts[-1] + base_ms
    checked = 0
    for timeframe, frame in frames.items():
        htf_ms = TIMEFRAME_MS.get(timeframe)
        if timeframe == base_timeframe or htf_ms is None or htf_ms <= base_ms:
            continue
        if frame is None or frame.empty or "timestamp" not in frame.columns:
            return {"usable": False, "reason": f"{timeframe} data unavailable", "checked": checked}
        try:
            htf_ts = [int(x) for x in frame["timestamp"].tolist()]
        except (TypeError, ValueError, OverflowError):
            return {"usable": False, "reason": f"{timeframe} timestamps invalid", "checked": checked}
        if any(b <= a for a, b in zip(htf_ts, htf_ts[1:])):
            return {"usable": False, "reason": f"{timeframe} timestamps not strictly increasing", "checked": checked}
        if any(ts % htf_ms for ts in htf_ts):
            return {"usable": False, "reason": f"{timeframe} timestamps off timeframe grid", "checked": checked}
        if htf_ms % base_ms:
            return {"usable": False, "reason": f"unsupported {timeframe}/{base_timeframe} ratio", "checked": checked}
        newest = htf_ts[-1]
        if newest < base_start or newest + htf_ms > base_end:
            return {"usable": False, "reason": f"latest {timeframe} candle is not fully covered by {base_timeframe}", "checked": checked}
        for open_ts in htf_ts:
            end_ts = open_ts + htf_ms
            if open_ts < base_start or end_ts > base_end:
                continue
            missing = [ts for ts in range(open_ts, end_ts, base_ms) if ts not in base_set]
            checked += 1
            if missing:
                return {"usable": False,
                        "reason": f"{timeframe} candle {open_ts} missing {len(missing)} {base_timeframe} constituent(s)",
                        "checked": checked}
    return {"usable": True, "reason": "", "checked": checked}
