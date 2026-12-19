"""OHLCV data-quality gate (pure functions, no network).

Separates Missing / Invalid / Partial / Stale / Valid data so no analysis runs on bad candles.
Candle timestamps are the OPEN time in UTC milliseconds (Binance convention).
"""
import numpy as np

from timestamp_utils import integer_vector

COLUMNS = ("open", "high", "low", "close", "volume")
VALID, PARTIAL, STALE, INVALID, MISSING = "VALID", "PARTIAL", "STALE", "INVALID", "MISSING"


def _result(status, reasons, rows=0, missing=0):
    return {"status": status, "usable": status == VALID, "reasons": list(reasons), "rows": rows,
            "missing_candles": missing}


def closed_only(df, interval_ms, now_ms):
    """Drop the last candle when it has not closed yet (open + interval > now)."""
    if df is None or len(df) == 0 or "timestamp" not in df.columns:
        return df
    try:
        last_ts = int(integer_vector([df["timestamp"].iloc[-1]], "timestamp")[0])
    except ValueError:
        return df
    if last_ts + int(interval_ms) > int(now_ms):
        return df.iloc[:-1]
    return df


def assess(df, interval_ms=None, now_ms=None, min_rows=60, max_age_candles=2):
    if df is None or len(df) == 0:
        return _result(MISSING, ["no candles"])
    missing_cols = [c for c in COLUMNS if c not in df.columns]
    if missing_cols:
        return _result(INVALID, ["missing columns: " + ",".join(missing_cols)], len(df))
    reasons = []
    try:
        v = df[list(COLUMNS)].to_numpy(dtype=float)
    except (TypeError, ValueError):
        return _result(INVALID, ["non-numeric OHLCV values"], len(df))
    o, h, l, c, vol = v.T
    if not np.isfinite(v[:, :4]).all():
        return _result(INVALID, ["NaN or infinite OHLC values"], len(df))
    if not np.isfinite(vol).all():
        return _result(INVALID, ["NaN or infinite volume"], len(df))
    if (v[:, :4] <= 0).any():
        return _result(INVALID, ["non-positive OHLC price"], len(df))
    if (vol < 0).any():
        return _result(INVALID, ["negative volume"], len(df))
    tol = 1e-9 * np.maximum(h, 1.0)
    if (h + tol < np.maximum(o, c)).any() or (l - tol > np.minimum(o, c)).any() or (h + tol < l).any():
        return _result(INVALID, ["high/low inconsistent with open/close"], len(df))
    missing = 0
    if "timestamp" in df.columns:
        try:
            ts = integer_vector(df["timestamp"].to_numpy(dtype=object), "timestamp")
        except ValueError:
            return _result(INVALID, ["timestamps must be finite non-negative int64 milliseconds"], len(df))
        d = np.diff(ts)
        if (d == 0).any():
            return _result(INVALID, ["duplicate timestamps"], len(df))
        if (d < 0).any():
            return _result(INVALID, ["timestamps not increasing"], len(df))
        step = int(interval_ms) if interval_ms else (int(np.median(d)) if len(d) else 0)
        if step > 0 and interval_ms is not None and (ts % step != 0).any():
            reasons.append("timestamps off timeframe grid")
        if step > 0 and len(d):
            if interval_ms is not None and (d % step != 0).any():
                reasons.append("irregular candle interval")
            missing = int(np.maximum(np.round(d / step) - 1, 0).sum())
            if missing:
                reasons.append(f"{missing} missing candle(s)")
        if now_ms is not None and step > 0 and ts[-1] + step * (1 + max_age_candles) < int(now_ms):
            return _result(STALE, reasons + ["last candle is older than %d intervals" % max_age_candles],
                           len(df), missing)
    if len(df) < min_rows:
        reasons.append(f"short history: {len(df)} < {min_rows} candles")
    if reasons:
        return _result(PARTIAL, reasons, len(df), missing)
    return _result(VALID, [], len(df), 0)

def require_usable(df, interval_ms=None, min_rows=60, context="OHLCV"):
    """Raise when a frame fails the shared OHLCV data-quality contract.

    If no interval is supplied, infer it only from a strictly regular timestamp
    sequence. Callers with a known market timeframe should pass its exact duration.
    """
    if interval_ms is None and df is not None and "timestamp" in getattr(df, "columns", ()):
        try:
            ts = integer_vector(df["timestamp"].to_numpy(dtype=object), "timestamp")
        except ValueError as exc:
            raise ValueError(f"{context}: invalid timestamps: {exc}") from exc
        if len(ts) < 2:
            raise ValueError(f"{context}: at least two timestamps are required to infer interval")
        delta = np.diff(ts)
        if (delta == 0).any():
            raise ValueError(f"{context}: Duplicate timestamps in the data")
        if (delta < 0).any():
            raise ValueError(f"{context}: timestamps must be strictly increasing")
        inferred = int(np.median(delta))
        if inferred <= 0 or (delta != inferred).any():
            raise ValueError(f"{context}: missing candle(s) or irregular timestamp intervals")
        # Without an explicit timeframe, validate regular spacing but do not assume
        # the series is anchored to a particular UTC epoch grid.
    quality = assess(df, interval_ms=interval_ms, min_rows=min_rows)
    if not quality["usable"]:
        detail = "; ".join(quality["reasons"]) or quality["status"]
        raise ValueError(f"{context}: data quality failed: {detail}")
    return quality
