"""Out-of-sample evidence gate. A model may only be used if it beats the accept-every-signal baseline.

Procedure (per purged walk-forward fold, no test data ever used for fitting / calibration / threshold choice):
  train -> [fit slice | later calibration slice | latest threshold-selection slice], with every boundary purged;
  fit the engine on fit, Platt-calibrate only on calibration, choose the probability threshold only on the
  later threshold-selection slice, then apply the frozen pipeline to the untouched test block.
Pooled out-of-sample results are compared with the BASELINE (take every primary signal) in net R after costs.
PASS needs all evidence checks in judge(); malformed/non-finite evidence fails closed.
"""
import json
import os
import time

import numpy as np

from . import meta
from .features import EVENT_FEATURES
from .validation import purge, purged_walk_forward
from .multisymbol import _integer_vector, purged_time_walk_forward

THRESHOLDS = (0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.60)


def _finite_number(value):
    """True only for a scalar value that can safely participate in numeric comparisons."""
    if value is None or isinstance(value, (bool, np.bool_)):
        return False
    try:
        return bool(np.isfinite(float(value)))
    except (TypeError, ValueError, OverflowError):
        return False


def block_bootstrap_improvement(R, sel, n_boot=2000, block=10, seed=0, groups=None):
    """Circular block bootstrap of selected-minus-all mean net R.

    When groups (e.g. UTC timestamps) are supplied, every event sharing a group
    is resampled together. This preserves cross-symbol dependence at each time.
    """
    R = np.asarray(R, dtype=float)
    sel_raw = np.asarray(sel)
    if sel_raw.ndim != 1:
        raise ValueError("sel must be a one-dimensional binary mask")
    if not all(
        isinstance(v, (bool, np.bool_))
        or (isinstance(v, (int, float, np.integer, np.floating))
            and not isinstance(v, (bool, np.bool_))
            and np.isfinite(v) and v in (0, 1))
        for v in sel_raw
    ):
        raise ValueError("sel must contain only boolean or binary values")
    sel = sel_raw.astype(bool)
    if R.ndim != 1 or sel.ndim != 1 or len(R) != len(sel):
        raise ValueError("R and sel must be one-dimensional arrays of equal length")
    if len(R) == 0:
        return np.array([], dtype=float)
    if not np.isfinite(R).all():
        raise ValueError("R must contain only finite values")
    if isinstance(n_boot, bool) or int(n_boot) != n_boot or n_boot < 1:
        raise ValueError("n_boot must be a positive integer")
    if isinstance(block, bool) or int(block) != block or block < 1:
        raise ValueError("block must be a positive integer")

    group_rows = None
    if groups is not None:
        group_values = np.asarray(groups, dtype=object)
        if group_values.ndim != 1 or len(group_values) != len(R):
            raise ValueError("groups must be a one-dimensional array aligned with R")
        if any(isinstance(v, (bool, np.bool_)) for v in group_values):
            raise ValueError("groups must contain ordered numeric timestamps, not booleans")
        try:
            group_numeric = _integer_vector(group_values, "groups")
        except ValueError as exc:
            raise ValueError("groups must contain finite ordered integer timestamps") from exc
        if np.any(np.diff(group_numeric) < 0):
            raise ValueError("groups must contain finite non-decreasing integer timestamps")
        _, inverse = np.unique(group_numeric, return_inverse=True)
        group_rows = [np.flatnonzero(inverse == i) for i in range(int(inverse.max()) + 1)]

    rng = np.random.default_rng(seed)
    n_groups = len(R) if group_rows is None else len(group_rows)
    nb = int(np.ceil(n_groups / block))
    out = []
    for _ in range(int(n_boot)):
        starts = rng.integers(0, n_groups, size=nb)
        sampled_groups = ((starts[:, None] + np.arange(block)[None, :]) % n_groups).ravel()[:n_groups]
        idx = sampled_groups if group_rows is None else np.concatenate([group_rows[g] for g in sampled_groups])
        sampled_sel = sel[idx]
        if sampled_sel.sum() >= 5:
            sample = R[idx]
            out.append(sample[sampled_sel].mean() - sample.mean())
    return np.asarray(out, dtype=float)


def _split_calibration_selection(indices, timestamps, fraction=0.6):
    """Split an ordered calibration window into disjoint calibration and threshold-selection times.

    Events sharing a timestamp always stay together. The later selection block is
    never used to fit the Platt calibrator.
    """
    positions = np.asarray(indices, dtype=int)
    times = np.asarray(timestamps)
    if positions.ndim != 1 or times.ndim != 1:
        raise ValueError("indices and timestamps must be one-dimensional")
    if not len(positions) or np.any(positions < 0) or np.any(positions >= len(times)):
        raise ValueError("indices must be non-empty valid positions")
    if not _finite_number(fraction) or not 0 < float(fraction) < 1:
        raise ValueError("fraction must be between zero and one")
    selected_times = times[positions]
    if not np.isfinite(selected_times.astype(float)).all():
        raise ValueError("timestamps must be finite")
    if np.any(np.diff(selected_times.astype(float)) < 0):
        raise ValueError("timestamps must be sorted")
    unique_times = np.unique(selected_times)
    if len(unique_times) < 2:
        return np.array([], dtype=int), np.array([], dtype=int)
    cut = min(max(int(len(unique_times) * float(fraction)), 1), len(unique_times) - 1)
    boundary = unique_times[cut]
    return positions[selected_times < boundary], positions[selected_times >= boundary]


def _choose_threshold(p_cal, R_cal, min_n=20):
    best, best_val = None, -np.inf
    for thr in THRESHOLDS:
        m = p_cal >= thr
        if m.sum() >= min_n:
            val = R_cal[m].mean()
            if np.isfinite(val) and val >= best_val:
                best, best_val = thr, val
    return best


def _fold_win_stats(folds, min_selected=10):
    """Count every evaluated fold in the denominator; sparse/no-selection folds are not wins."""
    evaluated = [fold for fold in folds if fold.get("skipped") is None]
    if not evaluated:
        return None, 0
    wins = 0
    for fold in evaluated:
        count = fold.get("n_selected", 0)
        selected = fold.get("mean_R_selected")
        baseline = fold.get("mean_R_all")
        if (_finite_number(count) and float(count) >= min_selected
                and _finite_number(selected) and _finite_number(baseline)
                and float(selected) > float(baseline)):
            wins += 1
    return wins / len(evaluated), len(evaluated)


def judge(stats, min_selected=100, min_fold_win=0.6):
    """Return failed evidence conditions. Missing, malformed or non-finite metrics always fail closed."""
    reasons = []
    if not isinstance(stats, dict):
        return ["missing or invalid evidence statistics"]

    n_selected = stats.get("n_selected")
    if (not _finite_number(n_selected) or float(n_selected) % 1 != 0
            or not _finite_number(min_selected) or float(n_selected) < float(min_selected)):
        reasons.append("insufficient or invalid selected-trade count")

    mean_selected = stats.get("mean_R_selected")
    if not _finite_number(mean_selected) or mean_selected <= 0:
        reasons.append("selected trades are not demonstrably profitable after costs")

    improvement = stats.get("improvement_ci_low")
    if not _finite_number(improvement) or improvement <= 0:
        reasons.append("improvement over accept-all baseline is not statistically significant")

    fold_win = stats.get("fold_win_rate")
    usable_folds = stats.get("n_fold_usable")
    if (not _finite_number(fold_win) or not 0 <= float(fold_win) <= 1
            or not _finite_number(min_fold_win) or not 0 <= float(min_fold_win) <= 1
            or not _finite_number(usable_folds) or float(usable_folds) < 3
            or float(fold_win) < float(min_fold_win)):
        reasons.append("insufficient or inconsistent out-of-sample fold wins")

    brier_model = stats.get("brier_model")
    brier_baseline = stats.get("brier_baseline")
    if (not _finite_number(brier_model) or not _finite_number(brier_baseline)
            or float(brier_model) < 0 or float(brier_baseline) < 0
            or float(brier_model) >= float(brier_baseline)):
        reasons.append("probabilities are not demonstrably better than the constant base rate")

    return reasons


def evaluate_meta(events, engine="hgb", n_splits=5, min_selected=100, min_fold_win=0.6, alpha=0.05,
                  n_boot=2000, seed=0, features=None, engine_factory=None):
    """Evaluate single-symbol events by local bars or multi-symbol events by shared UTC timestamps.

    Single-symbol input uses t0/exit_idx. Multi-symbol input must also contain
    symbol, signal_ts_ms and exit_ts_ms; all splits and bootstrap blocks then
    preserve global time ordering and cross-symbol simultaneity.
    Returns a JSON-serialisable evidence verdict.
    """
    created_at = int(time.time())
    verdict = {"engine": engine, "n_splits": n_splits, "folds": [], "created_at": created_at, "passed": False}

    if events is None or getattr(events, "columns", None) is None:
        verdict["reasons"] = ["events must be a pandas DataFrame"]
        return verdict
    if len(events) == 0:
        verdict["reasons"] = ["no events"]
        return verdict
    multi_columns = {"symbol", "signal_ts_ms", "exit_ts_ms"}
    has_multi_columns = multi_columns.issubset(events.columns)
    if "symbol" in events.columns:
        if (events["symbol"].isna().any()
                or not events["symbol"].map(lambda value: isinstance(value, str) and bool(value.strip())).all()):
            verdict["reasons"] = ["symbol names must be non-empty strings"]
            return verdict
        if not has_multi_columns and len(set(events["symbol"].tolist())) > 1:
            verdict["reasons"] = ["multi-symbol events require UTC signal_ts_ms and exit_ts_ms"]
            return verdict
    multi_symbol = has_multi_columns
    verdict["multi_symbol"] = multi_symbol
    if multi_symbol and "t0" in events.columns and events.duplicated(["symbol", "t0"]).any():
        verdict["reasons"] = ["duplicate event for the same symbol and local t0"]
        return verdict
    if features is None:
        # Optional point-in-time Edge features are included only when the event builder supplied them.
        edge_columns = sorted(c for c in events.columns if isinstance(c, str) and c.startswith("edge_"))
        features = list(EVENT_FEATURES) + edge_columns
    else:
        features = list(features)
    if len(features) != len(set(features)):
        verdict["reasons"] = ["duplicate model feature names"]
        return verdict
    required = set(features) | {"t0", "exit_idx", "R", "y"}
    missing = sorted(required - set(events.columns))
    if missing:
        verdict["reasons"] = ["missing event columns: " + ", ".join(missing)]
        return verdict

    try:
        if multi_symbol:
            ev = events.sort_values(["signal_ts_ms", "symbol"], kind="mergesort").reset_index(drop=True)
        else:
            ev = events.sort_values("t0", kind="mergesort").reset_index(drop=True)
    except (TypeError, ValueError):
        verdict["reasons"] = ["event ordering columns contain incompatible values"]
        return verdict
    # Boolean values are not valid numeric labels or bar indices, even though
    # Python would otherwise coerce them to 0/1 during float conversion.
    raw_integer_columns = [ev[col].to_numpy(dtype=object) for col in ("y", "t0", "exit_idx")]
    if any(isinstance(value, (bool, np.bool_))
           for column in raw_integer_columns for value in column):
        verdict["reasons"] = ["event labels and bar indices must be finite integers, not booleans"]
        return verdict

    try:
        X = ev[list(features)].to_numpy(dtype=float)
        y_raw = ev["y"].to_numpy(dtype=float)
        R = ev["R"].to_numpy(dtype=float)
        t0_raw = ev["t0"].to_numpy(dtype=float)
        ex_raw = ev["exit_idx"].to_numpy(dtype=float)
    except (TypeError, ValueError, OverflowError) as exc:
        verdict["reasons"] = ["invalid event data: %s" % exc]
        return verdict

    # Do not silently truncate fractional labels or event-bar indices during
    # integer conversion: that can change outcomes and temporal boundaries.
    integer_fields = (y_raw, t0_raw, ex_raw)
    if (not all(np.isfinite(v).all() for v in integer_fields)
            or any(not np.equal(v, np.floor(v)).all() for v in integer_fields)):
        verdict["reasons"] = ["event labels and bar indices must be finite integers"]
        return verdict
    y, t0, ex = (v.astype(int) for v in integer_fields)

    if (not np.isfinite(X).all() or not np.isfinite(R).all()
            or not np.isin(y, (0, 1)).all() or np.any(ex <= t0)
            or (not multi_symbol and np.any(np.diff(t0) < 0))):
        verdict["reasons"] = ["event data contains invalid values or label intervals"]
        return verdict
    # Keep the classifier target aligned with the realized net outcome used
    # by the economic gate. In build_events, y is defined as (R > 0).
    if not np.array_equal(y, (R > 0).astype(int)):
        verdict["reasons"] = ["event labels are inconsistent with realized net R outcomes"]
        return verdict
    if not 0 < alpha < 1:
        verdict["reasons"] = ["alpha must be between 0 and 1"]
        return verdict

    factory = engine_factory or (lambda: meta.make_engine(engine, seed))
    pool_R, pool_sel, pool_p, pool_y, pool_const, pool_groups = [], [], [], [], [], []

    signal_ts = exit_ts = None
    if multi_symbol:
        raw_signal = ev["signal_ts_ms"].to_numpy(dtype=object)
        raw_exit = ev["exit_ts_ms"].to_numpy(dtype=object)
        try:
            signal_ts = _integer_vector(raw_signal, "signal_ts_ms", positive=True)
            exit_ts = _integer_vector(raw_exit, "exit_ts_ms", positive=True)
        except ValueError:
            verdict["reasons"] = ["UTC event timestamps must be positive ordered int64 milliseconds"]
            return verdict
        if np.any(exit_ts <= signal_ts):
            verdict["reasons"] = ["UTC event timestamps must be positive ordered integer milliseconds"]
            return verdict
        if np.any(np.diff(signal_ts) < 0):
            verdict["reasons"] = ["multi-symbol events are not UTC sorted"]
            return verdict

    try:
        folds = (purged_time_walk_forward(ev, n_splits) if multi_symbol
                 else purged_walk_forward(t0, ex, n_splits))
    except (TypeError, ValueError) as exc:
        verdict["reasons"] = ["invalid walk-forward configuration: %s" % exc]
        return verdict

    for k, fold in enumerate(folds):
        tr, te = fold["train"], fold["test"]
        if not len(tr) or not len(te):
            verdict["folds"].append({"fold": k, "n_fit": 0, "n_cal": 0,
                                     "n_test": int(len(te)), "skipped": "empty train/test slice"})
            continue
        if multi_symbol:
            # Keep all symbols at a UTC timestamp together in every sub-window.
            train_times = np.unique(signal_ts[tr])
            ncal_times = max(int(0.25 * len(train_times)), 1)
            cal_boundary = int(train_times[-ncal_times])
            cal_candidates = tr[signal_ts[tr] >= cal_boundary]
            fit_candidates = tr[signal_ts[tr] < cal_boundary]
            cal, threshold_idx = _split_calibration_selection(cal_candidates, signal_ts)
            if len(cal) and len(threshold_idx):
                fit = fit_candidates[exit_ts[fit_candidates] < signal_ts[cal].min()]
                cal = cal[exit_ts[cal] < signal_ts[threshold_idx].min()]
                threshold_idx = threshold_idx[exit_ts[threshold_idx] < signal_ts[te].min()]
            else:
                fit = np.array([], dtype=int)
            fit_max_exit = int(exit_ts[fit].max()) if len(fit) else None
            cal_min_signal = int(signal_ts[cal].min()) if len(cal) else None
            cal_max_exit = int(exit_ts[cal].max()) if len(cal) else None
            threshold_min_signal = int(signal_ts[threshold_idx].min()) if len(threshold_idx) else None
            threshold_max_exit = int(exit_ts[threshold_idx].max()) if len(threshold_idx) else None
            test_min_signal = int(signal_ts[te].min())
            boundary_violation = (
                (len(fit) and exit_ts[fit].max() >= signal_ts[cal].min())
                or (len(cal) and exit_ts[cal].max() >= signal_ts[threshold_idx].min())
                or (len(threshold_idx) and exit_ts[threshold_idx].max() >= signal_ts[te].min())
            ) if len(cal) and len(threshold_idx) else True
        else:
            ncal = max(int(0.25 * len(tr)), 1)
            cal_candidates = tr[-ncal:]
            fit_candidates = tr[:-ncal]
            cal, threshold_idx = _split_calibration_selection(cal_candidates, t0)
            if len(cal) and len(threshold_idx):
                fit = purge(fit_candidates, ex, t0[cal[0]])
                cal = purge(cal, ex, t0[threshold_idx[0]])
                threshold_idx = purge(threshold_idx, ex, t0[te[0]])
            else:
                fit = np.array([], dtype=int)
            fit_max_exit = int(ex[fit].max()) if len(fit) else None
            cal_min_signal = int(t0[cal].min()) if len(cal) else None
            cal_max_exit = int(ex[cal].max()) if len(cal) else None
            threshold_min_signal = int(t0[threshold_idx].min()) if len(threshold_idx) else None
            threshold_max_exit = int(ex[threshold_idx].max()) if len(threshold_idx) else None
            test_min_signal = int(t0[te].min())
            boundary_violation = (
                (len(fit) and ex[fit].max() >= t0[cal].min())
                or (len(cal) and ex[cal].max() >= t0[threshold_idx].min())
                or (len(threshold_idx) and ex[threshold_idx].max() >= t0[te].min())
            ) if len(cal) and len(threshold_idx) else True

        info = {
            "fold": k, "n_fit": int(len(fit)), "n_cal": int(len(cal)),
            "n_threshold_selection": int(len(threshold_idx)),
            "n_test": int(len(te)), "skipped": None,
            "fit_max_exit": fit_max_exit,
            "cal_min_t0": cal_min_signal, "cal_max_exit": cal_max_exit,
            "threshold_min_t0": threshold_min_signal,
            "threshold_max_exit": threshold_max_exit,
            "test_min_t0": test_min_signal,
        }
        if multi_symbol:
            info.update(
                fit_max_exit_ts_ms=fit_max_exit,
                cal_min_signal_ts_ms=cal_min_signal,
                cal_max_signal_ts_ms=int(signal_ts[cal].max()) if len(cal) else None,
                cal_max_exit_ts_ms=cal_max_exit,
                threshold_min_signal_ts_ms=threshold_min_signal,
                threshold_max_exit_ts_ms=threshold_max_exit,
                test_min_signal_ts_ms=test_min_signal,
                n_fit_unique_times=int(len(np.unique(signal_ts[fit]))),
                n_cal_unique_times=int(len(np.unique(signal_ts[cal]))),
                n_threshold_unique_times=int(len(np.unique(signal_ts[threshold_idx]))),
                n_test_unique_times=int(len(np.unique(signal_ts[te]))),
            )
        # Each learned component has its own chronological, purged data slice.
        if boundary_violation:
            info["skipped"] = "purge boundary violation"
            verdict["folds"].append(info)
            continue
        if (len(fit) < 200 or len(cal) < 60 or len(threshold_idx) < 20
                or len(set(y[fit])) < 2 or len(set(y[cal])) < 2):
            info["skipped"] = "not enough data in fit/calibration/threshold-selection slice"
            verdict["folds"].append(info)
            continue

        try:
            model = factory().fit(X[fit], y[fit])
            p_cal_raw = model.predict_proba(X[cal])[:, 1]
            p_threshold_raw = model.predict_proba(X[threshold_idx])[:, 1]
            if (not np.isfinite(p_cal_raw).all() or np.any((p_cal_raw < 0) | (p_cal_raw > 1))
                    or not np.isfinite(p_threshold_raw).all()
                    or np.any((p_threshold_raw < 0) | (p_threshold_raw > 1))):
                info["skipped"] = "invalid calibration or threshold-selection probabilities"
                verdict["folds"].append(info)
                continue
            platt = meta.Platt().fit(p_cal_raw, y[cal])
            p_threshold = platt.transform(p_threshold_raw)
            thr = _choose_threshold(p_threshold, R[threshold_idx])
            p_te = platt.transform(model.predict_proba(X[te])[:, 1])
            if not np.isfinite(p_te).all() or np.any((p_te < 0) | (p_te > 1)):
                info["skipped"] = "invalid test probabilities"
                verdict["folds"].append(info)
                continue
        except meta.EngineUnavailable as exc:
            info["skipped"] = "model engine unavailable"
            verdict["folds"].append(info)
            verdict["reasons"] = ["model engine unavailable: %s" % exc]
            return verdict
        except Exception as exc:
            info["skipped"] = "model/calibration failure: %s" % type(exc).__name__
            verdict["folds"].append(info)
            continue
        sel = (p_te >= thr) if thr is not None else np.zeros(len(te), dtype=bool)
        info.update(threshold=thr, n_selected=int(sel.sum()), mean_R_all=float(R[te].mean()),
                    mean_R_selected=float(R[te][sel].mean()) if sel.any() else None)
        verdict["folds"].append(info)
        pool_R.append(R[te])
        pool_sel.append(sel)
        pool_p.append(p_te)
        pool_y.append(y[te])
        pool_const.append(np.full(len(te), y[fit].mean()))
        if multi_symbol:
            pool_groups.append(signal_ts[te])

    if not pool_R:
        verdict["reasons"] = ["no usable folds"]
        return verdict

    R_all, sel_all = np.concatenate(pool_R), np.concatenate(pool_sel)
    p_all, y_all, c_all = np.concatenate(pool_p), np.concatenate(pool_y), np.concatenate(pool_const)
    boot = block_bootstrap_improvement(
        R_all, sel_all, n_boot=n_boot, seed=seed,
        groups=np.concatenate(pool_groups) if multi_symbol else None,
    )
    fold_win_rate, n_fold_usable = _fold_win_stats(verdict["folds"])
    stats = {
        "n_oos": int(len(R_all)), "n_selected": int(sel_all.sum()), "mean_R_all": float(R_all.mean()),
        "mean_R_selected": float(R_all[sel_all].mean()) if sel_all.any() else None,
        "improvement_ci_low": float(np.quantile(boot, alpha)) if len(boot) else None,
        "fold_win_rate": fold_win_rate, "n_fold_usable": n_fold_usable,
        "brier_model": meta.brier(p_all, y_all), "brier_baseline": meta.brier(c_all, y_all),
    }
    reasons = judge(stats, min_selected, min_fold_win)
    verdict.update(stats=stats, reasons=reasons, passed=not reasons)
    return verdict


def save_verdict(path, verdict):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(verdict, fh, indent=1, sort_keys=True)
    os.replace(tmp, path)


def load_verdict(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def decide_active(verdict, flag_on, max_age_days=30, drifted=(), now=None):
    """(active, reason). Fail-closed: any doubt -> not active."""
    now = now if now is not None else time.time()
    if not flag_on:
        return False, "feature flag off"
    if not isinstance(verdict, dict) or verdict.get("passed") is not True:
        return False, "no valid passed verdict"
    created_at = verdict.get("created_at")
    if not _finite_number(now) or not _finite_number(created_at) or float(created_at) > float(now):
        return False, "invalid or future verdict timestamp"
    if not _finite_number(max_age_days) or float(max_age_days) < 0:
        return False, "invalid verdict age limit"
    if float(now) - float(created_at) > float(max_age_days) * 86400:
        return False, "verdict older than %d days" % int(float(max_age_days))
    if drifted:
        return False, "feature drift: %s" % ", ".join(map(str, drifted))
    stats = verdict.get("stats")
    if judge(stats):
        return False, "verdict evidence missing or invalid"
    return True, "gate passed"
