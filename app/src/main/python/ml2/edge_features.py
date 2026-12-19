"""Point-in-time alignment of public derivatives/order-flow data for ML2 research.

Every snapshot is evaluated at the supplied BAR-CLOSE timestamp. EdgeStore.available_at
is enforced by edge_snapshot; unavailable or stale values remain NaN and are never guessed.
"""
import numpy as np
import pandas as pd

from edge.client import PERIOD_MS
from edge.context import edge_snapshot
from timestamp_utils import integer_vector

EDGE_FEATURES = [
    "edge_oi_change_pct",
    "edge_taker_imbalance",
    "edge_taker_log_ratio",
    "edge_long_short_log_ratio",
    "edge_funding_rate",
    "edge_premium_pct",
    "edge_cvd_imbalance",
    "edge_oi_quadrant",
]

_QUADRANT = {
    "NEUTRAL": 0.0,
    "LONG_BUILDUP": 1.0,
    "SHORT_COVERING": 2.0,
    "SHORT_BUILDUP": -1.0,
    "LONG_LIQUIDATION": -2.0,
}


def _integer_timestamps(values):
    out = integer_vector(values, "bar_close_ts_ms", positive=True)
    if len(out) > 1 and np.any(np.diff(out) <= 0):
        raise ValueError("bar_close_ts_ms must be strictly increasing")
    return out


def _number(value):
    if value is None:
        return np.nan
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return np.nan
    return value if np.isfinite(value) else np.nan


def _log_ratio(value):
    value = _number(value)
    return float(np.log(value)) if np.isfinite(value) and value > 0 else np.nan


def align_edge_features(store, symbol, bar_close_ts_ms, close, period="5m",
                        oi_bars_back=12, cvd_bars_n=12, max_age_ms=None, index=None):
    """Build one causal Edge feature row per market bar.

    bar_close_ts_ms must be the time the signal candle became closed/knowable,
    not its open timestamp. close is the aligned market close series, used only
    for the price/OI quadrant. Pass index=df.index to preserve DataFrame alignment.
    """
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("symbol must be a non-empty string")
    if period not in PERIOD_MS:
        raise ValueError("unsupported edge period")
    if isinstance(oi_bars_back, bool) or int(oi_bars_back) != oi_bars_back or oi_bars_back < 1:
        raise ValueError("oi_bars_back must be a positive integer")
    if isinstance(cvd_bars_n, bool) or int(cvd_bars_n) != cvd_bars_n or cvd_bars_n < 1:
        raise ValueError("cvd_bars_n must be a positive integer")
    ts = _integer_timestamps(bar_close_ts_ms)
    prices = np.asarray(close, dtype=float)
    if prices.ndim != 1 or len(prices) != len(ts) or not np.isfinite(prices).all() or np.any(prices <= 0):
        raise ValueError("close must be finite, positive and aligned with bar_close_ts_ms")
    if index is not None and len(index) != len(ts):
        raise ValueError("index must align with bar_close_ts_ms")
    if max_age_ms is not None:
        if isinstance(max_age_ms, bool) or int(max_age_ms) != max_age_ms or max_age_ms < 0:
            raise ValueError("max_age_ms must be a non-negative integer")

    price_change = np.full(len(ts), np.nan, dtype=float)
    if len(prices) > 1:
        price_change[1:] = (prices[1:] / prices[:-1] - 1.0) * 100.0

    rows, missing_counts, stale_counts = [], {}, {}
    for i, as_of_ms in enumerate(ts):
        snap = edge_snapshot(
            store, symbol.strip().upper(), int(as_of_ms), period=period,
            oi_bars_back=int(oi_bars_back), cvd_bars_n=int(cvd_bars_n),
            price_change_pct=None if not np.isfinite(price_change[i]) else float(price_change[i]),
            max_age_ms=max_age_ms,
        )
        missing, stale = set(snap.get("missing", [])), set(snap.get("stale", []))
        for name in missing:
            missing_counts[name] = missing_counts.get(name, 0) + 1
        for name in stale:
            stale_counts[name] = stale_counts.get(name, 0) + 1

        def value(key, component):
            return np.nan if component in stale else _number(snap.get(key))

        quadrant = None if "oi" in stale else snap.get("oi_price_quadrant")
        rows.append({
            "edge_oi_change_pct": value("oi_change_pct", "oi"),
            "edge_taker_imbalance": value("taker_imbalance", "taker"),
            "edge_taker_log_ratio": _log_ratio(value("taker_ratio_latest", "taker")),
            "edge_long_short_log_ratio": _log_ratio(value("long_short_ratio", "long_short")),
            "edge_funding_rate": value("funding", "premium"),
            "edge_premium_pct": value("premium_pct", "premium"),
            "edge_cvd_imbalance": value("cvd_imbalance", "cvd"),
            "edge_oi_quadrant": _QUADRANT.get(quadrant, np.nan),
        })

    result = pd.DataFrame(rows, columns=EDGE_FEATURES, index=index)
    complete = np.isfinite(result.to_numpy(dtype=float)).all(axis=1) if len(result) else np.array([], dtype=bool)
    result.attrs["coverage"] = {
        "symbol": symbol.strip().upper(),
        "rows": int(len(result)),
        "complete_rows": int(complete.sum()),
        "incomplete_rows": int((~complete).sum()),
        "missing_components": missing_counts,
        "stale_components": stale_counts,
        "point_in_time": True,
    }
    return result
