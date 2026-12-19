"""Advisory volatility-explosion / breakout detector (closed candles, causal, independent of the trading engine).

Events: VOLATILITY_EXPANSION, POTENTIAL_BREAKOUT, CONFIRMED_BREAKOUT, FAILED_BREAKOUT, ABNORMAL_VOLUME,
        POSSIBLE_LIQUIDITY_TRAP, NONE, INSUFFICIENT_EVIDENCE.
High volume alone never implies a direction: ABNORMAL_VOLUME carries direction=None.
"""
import numpy as np

import data_quality
from quant_common import atr, pctile_of_last

LOOKBACK = 20
MIN_ROWS = 80


def detect(df, interval_ms=None, now_ms=None):
    quality = data_quality.assess(df, interval_ms, now_ms, min_rows=MIN_ROWS)
    out = {"event": "INSUFFICIENT_EVIDENCE", "direction": None, "evidence": [], "metrics": {},
           "data_quality": quality["status"]}
    if not quality["usable"]:
        out["evidence"] = quality["reasons"] or ["data not usable"]
        return out
    d = df.iloc[-300:].reset_index(drop=True)
    high, low, close, vol = d["high"], d["low"], d["close"], d["volume"]
    rng = high - low
    a = atr(d)
    n = len(d)
    ref = slice(n - 1 - LOOKBACK, n - 1)                       # the 20 bars BEFORE the last one
    med_vol = float(vol.iloc[ref].median())
    mean_rng = float(rng.iloc[ref].mean())
    a_ref = a.iloc[n - 51:n - 1].mean()
    if med_vol <= 0 or mean_rng <= 0 or not np.isfinite(a_ref) or a_ref <= 0 or not np.isfinite(a.iloc[-1]):
        out["evidence"] = ["reference statistics not computable"]
        return out
    ma = close.rolling(20).mean()
    width = 4 * close.rolling(20).std() / ma
    relvol = float(vol.iloc[-1] / med_vol)
    range_exp = float(rng.iloc[-1] / mean_rng)
    atr_exp = float(a.iloc[-1] / a_ref)
    bb_pct = pctile_of_last(width, 100)
    level_hi, level_lo = float(high.iloc[ref].max()), float(low.iloc[ref].min())
    prev_hi = float(high.iloc[n - 2 - LOOKBACK:n - 2].max())
    prev_lo = float(low.iloc[n - 2 - LOOKBACK:n - 2].min())
    c, h, l, o = (float(close.iloc[-1]), float(high.iloc[-1]), float(low.iloc[-1]), float(d["open"].iloc[-1]))
    pc = float(close.iloc[-2])
    out["metrics"] = {"relative_volume": round(relvol, 2), "range_expansion": round(range_exp, 2),
                      "atr_expansion": round(atr_exp, 2), "bb_width_percentile": None if bb_pct is None else round(bb_pct, 2),
                      "level_high": level_hi, "level_low": level_lo}
    strong = relvol >= 1.5 and range_exp >= 1.5
    span = max(h - l, 1e-12)
    upper_wick, lower_wick = (h - max(o, c)) / span, (min(o, c) - l) / span
    ev = [f"relative volume {relvol:.2f}x", f"range expansion {range_exp:.2f}x", f"ATR expansion {atr_exp:.2f}x"]
    if pc > prev_hi and c <= prev_hi:
        event, direction = "FAILED_BREAKOUT", "UP"
        ev.append("previous bar closed above the range high; this bar closed back inside")
    elif pc < prev_lo and c >= prev_lo:
        event, direction = "FAILED_BREAKOUT", "DOWN"
        ev.append("previous bar closed below the range low; this bar closed back inside")
    elif c > level_hi and strong:
        event, direction = "CONFIRMED_BREAKOUT", "UP"
        ev.append("closed above the 20-bar high on expanded range and volume")
    elif c < level_lo and strong:
        event, direction = "CONFIRMED_BREAKOUT", "DOWN"
        ev.append("closed below the 20-bar low on expanded range and volume")
    elif h > level_hi and c <= level_hi and upper_wick >= 0.6 and relvol >= 1.5:
        event, direction = "POSSIBLE_LIQUIDITY_TRAP", "UP"
        ev.append("pierced the 20-bar high but rejected (long upper wick)")
    elif l < level_lo and c >= level_lo and lower_wick >= 0.6 and relvol >= 1.5:
        event, direction = "POSSIBLE_LIQUIDITY_TRAP", "DOWN"
        ev.append("pierced the 20-bar low but rejected (long lower wick)")
    elif c > level_hi:
        event, direction = "POTENTIAL_BREAKOUT", "UP"
        ev.append("closed above the 20-bar high without volume/range confirmation")
    elif c < level_lo:
        event, direction = "POTENTIAL_BREAKOUT", "DOWN"
        ev.append("closed below the 20-bar low without volume/range confirmation")
    elif relvol >= 3.0:
        event, direction = "ABNORMAL_VOLUME", None
        ev.append("volume is at least 3x the median with no breakout; direction is NOT implied")
    elif atr_exp >= 1.5 or (bb_pct is not None and bb_pct >= 0.95 and range_exp >= 1.5):
        event, direction = "VOLATILITY_EXPANSION", None
        ev.append("volatility expanding without a range break")
    else:
        event, direction = "NONE", None
    out.update({"event": event, "direction": direction, "evidence": ev})
    return out
