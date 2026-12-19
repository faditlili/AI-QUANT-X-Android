"""UTC-aligned event assembly and purged walk-forward splits for multi-symbol ML2 research.

All timestamps are integer Unix milliseconds representing BAR CLOSE times in UTC.
Local t0/exit_idx remain per-symbol row positions and are never compared across symbols.
"""
import numpy as np
import pandas as pd

from timestamp_utils import integer_vector


def _integer_vector(values, name, *, positive=False):
    """Backward-compatible local alias for shared exact timestamp validation."""
    return integer_vector(values, name, positive=positive)


def attach_symbol_timestamps(events, symbol, bar_close_ts_ms):
    """Attach a stable symbol and UTC bar-close timestamps to one symbol's local events.

    bar_close_ts_ms must align one-to-one with the source OHLCV rows. Event t0 and
    exit_idx are local row positions; signal_ts_ms and exit_ts_ms are global UTC
    timestamps suitable for cross-symbol ordering and purging.
    """
    if not isinstance(events, pd.DataFrame):
        raise ValueError("events must be a pandas DataFrame")
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("symbol must be a non-empty string")
    missing = {"t0", "exit_idx"} - set(events.columns)
    if missing:
        raise ValueError("missing event columns: %s" % ", ".join(sorted(missing)))

    ts = _integer_vector(bar_close_ts_ms, "bar_close_ts_ms", positive=True)
    if len(ts) > 1 and np.any(np.diff(ts) <= 0):
        raise ValueError("bar_close_ts_ms must be strictly increasing")
    t0 = _integer_vector(events["t0"].to_numpy(dtype=object), "t0")
    exits = _integer_vector(events["exit_idx"].to_numpy(dtype=object), "exit_idx")
    if len(t0) != len(exits):
        raise ValueError("t0 and exit_idx must be aligned")
    if np.any(exits <= t0):
        raise ValueError("every exit_idx must be after t0")
    if len(t0) and (np.any(t0 >= len(ts)) or np.any(exits >= len(ts))):
        raise ValueError("event bar index is outside the timestamp array")

    out = events.copy()
    out["symbol"] = symbol.strip().upper()
    out["signal_ts_ms"] = ts[t0]
    out["exit_ts_ms"] = ts[exits]
    return out


def combine_symbol_events(event_frames):
    """Combine already timestamped per-symbol event frames into UTC chronological order."""
    frames = list(event_frames)
    if not frames:
        raise ValueError("at least one symbol event frame is required")
    if any(not isinstance(frame, pd.DataFrame) for frame in frames):
        raise ValueError("all symbol event frames must be pandas DataFrames")
    required = {"symbol", "t0", "exit_idx", "signal_ts_ms", "exit_ts_ms", "R", "y"}
    columns = set(frames[0].columns)
    if not required.issubset(columns):
        raise ValueError("missing multi-symbol event columns: %s" %
                         ", ".join(sorted(required - columns)))
    for frame in frames:
        if not isinstance(frame, pd.DataFrame) or set(frame.columns) != columns:
            raise ValueError("all symbol event frames must have the same columns")
    out = pd.concat(frames, ignore_index=True)
    if out["symbol"].isna().any() or not out["symbol"].map(
            lambda value: isinstance(value, str) and bool(value.strip())).all():
        raise ValueError("every event must have a non-empty symbol")
    for name in ("signal_ts_ms", "exit_ts_ms"):
        out[name] = _integer_vector(out[name].to_numpy(dtype=object), name, positive=True)
    if np.any(out["exit_ts_ms"].to_numpy() <= out["signal_ts_ms"].to_numpy()):
        raise ValueError("event exit timestamp must be after signal timestamp")
    if out.duplicated(["symbol", "t0"]).any():
        raise ValueError("duplicate event for the same symbol and local t0")
    return out.sort_values(["signal_ts_ms", "symbol", "t0"], kind="mergesort").reset_index(drop=True)


def purged_time_walk_forward(events, n_splits=5):
    """Expanding-window folds split on shared UTC signal times, purging unresolved labels.

    Returned positions index the supplied (UTC-sorted) DataFrame. A training event
    is retained only when its exit timestamp is strictly before the test boundary.
    All symbols share the same temporal test windows; local bar indices are unused.
    """
    required = {"signal_ts_ms", "exit_ts_ms", "symbol"}
    if not isinstance(events, pd.DataFrame) or not required.issubset(events.columns):
        raise ValueError("events must contain symbol, signal_ts_ms and exit_ts_ms")
    if isinstance(n_splits, (bool, np.bool_)):
        raise ValueError("n_splits must be a positive integer")
    try:
        splits = int(n_splits)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("n_splits must be a positive integer") from exc
    if splits != n_splits or splits < 1:
        raise ValueError("n_splits must be a positive integer")

    signal = _integer_vector(events["signal_ts_ms"].to_numpy(dtype=object), "signal_ts_ms", positive=True)
    exits = _integer_vector(events["exit_ts_ms"].to_numpy(dtype=object), "exit_ts_ms", positive=True)
    if len(signal) != len(exits) or np.any(exits <= signal):
        raise ValueError("event timestamps must be aligned and exit after signal")
    if np.any(np.diff(signal) < 0):
        raise ValueError("events must be sorted by signal_ts_ms")
    unique_times = np.unique(signal)
    if len(unique_times) < splits + 1:
        raise ValueError("not enough distinct UTC signal times for %d splits" % splits)

    parts = np.array_split(unique_times, splits + 1)
    folds = []
    for index in range(splits):
        test_times = parts[index + 1]
        boundary = int(test_times[0])
        test = np.flatnonzero((signal >= boundary) & np.isin(signal, test_times))
        prior = np.flatnonzero(signal < boundary)
        train = prior[exits[prior] < boundary]
        folds.append({"fold": index, "train": train, "test": test,
                      "test_start_ts_ms": boundary,
                      "test_end_ts_ms": int(test_times[-1])})
    return folds
