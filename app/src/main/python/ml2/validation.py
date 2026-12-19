"""Purged walk-forward splits for overlapping labels.

Events are ordered by t0. A training event whose [t0, exit_idx] reaches
into the next evaluation period is purged. Splits are forward-only.
"""
import numbers

import numpy as np


def _integer_array(values, name):
    raw = np.asarray(values, dtype=object)
    if raw.ndim != 1:
        raise ValueError("%s must be one-dimensional" % name)

    converted = []
    int64_limit = 1 << 63
    for value in raw:
        if isinstance(value, (bool, np.bool_)):
            raise ValueError("%s must contain finite integer indices, not booleans" % name)
        if isinstance(value, numbers.Integral):
            integer = int(value)
            if integer < 0 or integer >= int64_limit:
                raise ValueError("%s must contain finite non-negative int64 indices" % name)
        else:
            try:
                numeric = float(value)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError("%s must contain finite integer indices" % name) from exc
            # Use the exclusive 2**63 bound: float(np.iinfo(int64).max)
            # rounds up to 2**63, so comparing against int64.max as a float
            # would otherwise admit an overflowing value and wrap on cast.
            if (not np.isfinite(numeric) or not numeric.is_integer()
                    or numeric < 0 or numeric >= int64_limit):
                raise ValueError("%s must contain finite non-negative int64 indices" % name)
            integer = int(numeric)
        converted.append(integer)
    return np.asarray(converted, dtype=np.int64)


def _validated_events(t0, exit_idx):
    t0 = _integer_array(t0, "t0")
    exit_idx = _integer_array(exit_idx, "exit_idx")
    if len(t0) != len(exit_idx):
        raise ValueError("t0 and exit_idx must be aligned")
    if np.any(exit_idx <= t0):
        raise ValueError("every exit_idx must be after its t0")
    if np.any(np.diff(t0) < 0):
        raise ValueError("t0 must be sorted")
    return t0, exit_idx


def purge(train_pos, exit_idx, boundary_bar):
    """Keep training events whose labels fully resolve before boundary_bar."""
    exits = _integer_array(exit_idx, "exit_idx")
    positions = _integer_array(train_pos, "train_pos")
    boundary = _integer_array([boundary_bar], "boundary_bar")[0]
    if np.any(positions >= len(exits)):
        raise ValueError("train_pos contains an out-of-range event position")
    return positions[exits[positions] < boundary]


def purged_walk_forward(t0, exit_idx, n_splits=5):
    """Expanding-window folds: list of {train, test} event positions."""
    t0, exit_idx = _validated_events(t0, exit_idx)
    if isinstance(n_splits, (bool, np.bool_)):
        raise ValueError("n_splits must be a positive integer")
    try:
        splits = int(n_splits)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("n_splits must be a positive integer") from exc
    if splits != n_splits or splits < 1:
        raise ValueError("n_splits must be a positive integer")
    if len(t0) < (splits + 1) * 2:
        raise ValueError("not enough events for %d splits" % splits)

    parts = np.array_split(np.arange(len(t0)), splits + 1)
    folds = []
    for i in range(splits):
        train = np.concatenate(parts[:i + 1])
        test = parts[i + 1]
        folds.append({"train": purge(train, exit_idx, t0[test[0]]), "test": test})
    return folds
