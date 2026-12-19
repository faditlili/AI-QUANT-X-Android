"""Generic research harnesses for BT2. Evaluation callbacks must return finite, auditable metrics."""
import itertools
import math


def grid(param_grid):
    names = list(param_grid)
    return [dict(zip(names, vals)) for vals in itertools.product(*(param_grid[n] for n in names))]


def _integer(value, name, *, minimum):
    if isinstance(value, bool):
        raise ValueError("%s must be an integer" % name)
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("%s must be an integer" % name) from exc
    if not math.isfinite(numeric) or not numeric.is_integer() or numeric < minimum:
        raise ValueError("%s must be an integer >= %d" % (name, minimum))
    return int(numeric)


def _evaluation_result(result, phase):
    """Validate callback output before it can influence parameter selection or OOS evidence."""
    if not isinstance(result, dict):
        raise ValueError("%s evaluator must return a dict" % phase)
    score = result.get("score")
    trades = result.get("n_trades")
    if isinstance(score, bool):
        raise ValueError("%s score must be finite" % phase)
    try:
        score = float(score)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("%s score must be finite" % phase) from exc
    if not math.isfinite(score):
        raise ValueError("%s score must be finite" % phase)
    trades = _integer(trades, "%s n_trades" % phase, minimum=0)
    return score, trades


def walk_forward(evaluate, param_grid, n_bars, n_splits=4, gap=0, min_trades=10):
    """Anchored walk-forward; each test block is evaluated only with parameters selected on its past.

    Fold k trains on [0, (k+1)L) and tests on [(k+1)L + gap, (k+2)L),
    where L = n_bars // (n_splits+1). A fold with no training candidate meeting
    min_trades is explicitly skipped; it never falls back to an under-sampled
    candidate. The caller must set gap >= the maximum holding period.
    """
    n_bars = _integer(n_bars, "n_bars", minimum=1)
    n_splits = _integer(n_splits, "n_splits", minimum=1)
    gap = _integer(gap, "gap", minimum=0)
    min_trades = _integer(min_trades, "min_trades", minimum=1)
    L = n_bars // (n_splits + 1)
    if L < 10 or gap >= L:
        raise ValueError("windows too small for %d splits (gap=%d)" % (n_splits, gap))
    if not isinstance(param_grid, dict) or not param_grid or any(
        not isinstance(values, (list, tuple)) or not values for values in param_grid.values()
    ):
        raise ValueError("param_grid must be a non-empty mapping of parameter names to non-empty lists")
    combos = grid(param_grid)
    if not combos:
        raise ValueError("param_grid produced no parameter combinations")

    folds = []
    for k in range(n_splits):
        tr_end, te_start, te_end = (k + 1) * L, (k + 1) * L + gap, (k + 2) * L
        scored = []
        for params in combos:
            score, trades = _evaluation_result(evaluate(0, tr_end, params), "training")
            if trades >= min_trades:
                scored.append((score, params, trades))

        if not scored:
            folds.append({
                "fold": k, "params": None, "is_score": None, "oos_score": None,
                "oos_trades": 0, "skipped": "no training candidate met min_trades",
            })
            continue

        # Stable tie-breaking: preserve parameter-grid order when scores are equal.
        best_score, best_params, best_trades = max(scored, key=lambda item: item[0])
        oos_score, oos_trades = _evaluation_result(
            evaluate(te_start, te_end, best_params), "out-of-sample"
        )
        folds.append({
            "fold": k, "params": best_params, "is_score": best_score,
            "is_trades": best_trades, "oos_score": oos_score,
            "oos_trades": oos_trades, "skipped": None,
        })

    usable = [fold for fold in folds if fold["skipped"] is None]
    is_mean = sum(f["is_score"] for f in usable) / len(usable) if usable else None
    oos_mean = sum(f["oos_score"] for f in usable) / len(usable) if usable else None
    return {
        "folds": folds, "is_mean": is_mean, "oos_mean": oos_mean,
        "efficiency": (oos_mean / is_mean) if is_mean is not None and is_mean > 0 else None,
        "oos_positive_folds": sum(1 for f in usable if f["oos_score"] > 0),
        "n_folds": len(folds), "n_usable_folds": len(usable),
    }


def _score_result(result, phase):
    if not isinstance(result, dict):
        raise ValueError("%s evaluator must return a dict" % phase)
    score = result.get("score")
    if isinstance(score, bool):
        raise ValueError("%s score must be finite" % phase)
    try:
        score = float(score)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("%s score must be finite" % phase) from exc
    if not math.isfinite(score):
        raise ValueError("%s score must be finite" % phase)
    return score


def parameter_sensitivity(evaluate, base_params, sweeps, start, end, tolerance=0.5):
    """One-at-a-time sweeps around base_params. A parameter is FRAGILE if a neighbouring value (adjacent in its list)
    loses more than `tolerance` of the base score, or flips its sign. Robust results sit on a plateau, not a spike."""
    if not isinstance(base_params, dict) or not isinstance(sweeps, dict) or not sweeps:
        raise ValueError("base_params and non-empty sweeps must be mappings")
    if isinstance(tolerance, bool):
        raise ValueError("tolerance must be finite and non-negative")
    try:
        tolerance = float(tolerance)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("tolerance must be finite and non-negative") from exc
    if not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError("tolerance must be finite and non-negative")
    base = _score_result(evaluate(start, end, base_params), "base")
    report, fragile = {}, []
    for name, values in sweeps.items():
        if name not in base_params or not isinstance(values, (list, tuple)) or not values:
            raise ValueError("each sweep must name a base parameter and contain values")
        scores = [
            _score_result(evaluate(start, end, {**base_params, name: v}), "sensitivity")
            for v in values
        ]
        report[name] = dict(zip(map(str, values), scores))
        if base_params[name] in values:
            i = values.index(base_params[name])
            for j in (i - 1, i + 1):
                if 0 <= j < len(values):
                    score = scores[j]
                    if base > 0 and (score < 0 or (base - score) / base > tolerance):
                        fragile.append(name)
                        break
    return {"base_score": base, "sweeps": report, "fragile": sorted(set(fragile)), "robust": not fragile}
