"""Selection-bias diagnostics for offline ML2 research.

These diagnostics require a matrix of candidate-strategy net returns (rows are
strategies, columns are aligned observations). They deliberately do not infer
the number of trials from a single selected strategy or from a report count.
"""
from itertools import combinations
from math import erf, exp, log, sqrt
from statistics import NormalDist

import numpy as np


_EULER_GAMMA = 0.5772156649015329


def _integer_parameter(value, name):
    """Accept integer-valued scalars while normalizing malformed inputs to ValueError."""
    if isinstance(value, (bool, np.bool_)):
        raise ValueError("%s must be an integer" % name)
    try:
        converted = int(value)
        equal = converted == value
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("%s must be an integer" % name) from exc
    if not isinstance(equal, (bool, np.bool_)) or not equal:
        raise ValueError("%s must be an integer" % name)
    return converted


def _trial_matrix(values):
    matrix = np.asarray(values, dtype=float)
    if matrix.ndim != 2 or matrix.shape[0] < 2 or matrix.shape[1] < 3:
        raise ValueError("trial_returns must be a 2D matrix with at least 2 trials and 3 observations")
    if not np.isfinite(matrix).all():
        raise ValueError("trial_returns must contain only finite net returns")
    if np.any(np.std(matrix, axis=1, ddof=1) <= 0):
        raise ValueError("every trial must have non-zero return variance")
    return matrix


def effective_trial_count(trial_returns):
    """Estimate correlation-adjusted independent trials using eigenvalue participation ratio."""
    matrix = _trial_matrix(trial_returns)
    corr = np.corrcoef(matrix)
    if not np.isfinite(corr).all():
        raise ValueError("trial return correlations are not finite")
    eigenvalues = np.linalg.eigvalsh(corr)
    eigenvalues = np.clip(eigenvalues, 0.0, None)
    total = float(eigenvalues.sum())
    squared = float(np.square(eigenvalues).sum())
    if total <= 0 or squared <= 0:
        raise ValueError("trial correlation matrix has no positive spectrum")
    return float(np.clip(total * total / squared, 1.0, matrix.shape[0]))


def deflated_sharpe_ratio(trial_returns, selected_index):
    """Return DSR probability for the selected trial against the expected maximum Sharpe.

    Sharpe ratios use the observation frequency as supplied (no annualization).
    The full candidate matrix is required to estimate both the effective number
    of trials and the dispersion of candidate Sharpe ratios.
    """
    matrix = _trial_matrix(trial_returns)
    selected_index = _integer_parameter(selected_index, "selected_index")
    if not 0 <= selected_index < matrix.shape[0]:
        raise ValueError("selected_index is outside the trial matrix")

    sharpes = matrix.mean(axis=1) / matrix.std(axis=1, ddof=1)
    observed = float(sharpes[selected_index])
    n_eff = effective_trial_count(matrix)
    dispersion = float(sharpes.std(ddof=1))
    if n_eff <= 1.0 or dispersion == 0.0:
        expected_max = 0.0
    else:
        normal = NormalDist()
        p1 = 1.0 - 1.0 / n_eff
        p2 = 1.0 - 1.0 / (n_eff * exp(1.0))
        z1 = normal.inv_cdf(min(max(p1, 1e-12), 1.0 - 1e-12))
        z2 = normal.inv_cdf(min(max(p2, 1e-12), 1.0 - 1e-12))
        expected_max = dispersion * ((1.0 - _EULER_GAMMA) * z1 + _EULER_GAMMA * z2)

    selected = matrix[selected_index]
    centered = selected - selected.mean()
    m2 = float(np.mean(centered ** 2))
    skew = float(np.mean(centered ** 3) / (m2 ** 1.5))
    kurtosis = float(np.mean(centered ** 4) / (m2 ** 2))
    variance_term = 1.0 - skew * observed + ((kurtosis - 1.0) / 4.0) * observed ** 2
    if not np.isfinite(variance_term) or variance_term <= 0:
        raise ValueError("selected trial has invalid Sharpe sampling variance")
    z = (observed - expected_max) * sqrt(matrix.shape[1] - 1) / sqrt(variance_term)
    probability = 0.5 * (1.0 + erf(z / sqrt(2.0)))
    return {
        "dsr": float(np.clip(probability, 0.0, 1.0)),
        "observed_sharpe": observed,
        "expected_max_sharpe": float(expected_max),
        "effective_trials": n_eff,
        "raw_trials": int(matrix.shape[0]),
        "observations": int(matrix.shape[1]),
    }


def probability_backtest_overfitting(trial_returns, n_splits=16):
    """Estimate CSCV PBO from aligned net-return streams using contiguous time blocks.

    For each half/half partition, the highest in-sample Sharpe candidate is
    ranked by its out-of-sample Sharpe among all candidates. PBO counts partitions
    where that winner ranks at or below the OOS median. Higher values indicate
    greater selection instability, not a probability that a particular future trade will lose.
    """
    matrix = _trial_matrix(trial_returns)
    n_splits = _integer_parameter(n_splits, "n_splits")
    if n_splits < 4 or n_splits % 2 or n_splits > matrix.shape[1]:
        raise ValueError("n_splits must be even, at least 4, and no greater than observations")
    if matrix.shape[1] % n_splits:
        raise ValueError("observations must be divisible by n_splits for equal-sized CSCV blocks")

    block_size = matrix.shape[1] // n_splits
    blocks = np.arange(matrix.shape[1]).reshape(n_splits, block_size)
    lambdas = []
    for in_parts in combinations(range(n_splits), n_splits // 2):
        in_mask = np.concatenate([blocks[i] for i in in_parts])
        out_parts = [blocks[i] for i in range(n_splits) if i not in in_parts]
        out_mask = np.concatenate(out_parts)
        in_sample = matrix[:, in_mask]
        out_sample = matrix[:, out_mask]
        in_std = in_sample.std(axis=1, ddof=1)
        out_std = out_sample.std(axis=1, ddof=1)
        if np.any(in_std <= 0) or np.any(out_std <= 0):
            raise ValueError("every CSCV partition must have non-zero trial Sharpe variance")
        in_sharpe = in_sample.mean(axis=1) / in_std
        out_sharpe = out_sample.mean(axis=1) / out_std
        winner = int(np.argmax(in_sharpe))
        selected_oos = out_sharpe[winner]
        less = int(np.sum(out_sharpe < selected_oos))
        equal = int(np.sum(out_sharpe == selected_oos))
        rank = 1.0 + less + (equal - 1.0) / 2.0
        relative_rank = rank / (matrix.shape[0] + 1.0)
        relative_rank = float(np.clip(relative_rank, 1e-12, 1.0 - 1e-12))
        lambdas.append(log(relative_rank / (1.0 - relative_rank)))

    values = np.asarray(lambdas, dtype=float)
    return {
        "pbo": float(np.mean(values <= 0.0)),
        "partitions": int(len(values)),
        "median_logit_rank": float(np.median(values)),
        "below_median_partitions": int(np.sum(values <= 0.0)),
        "raw_trials": int(matrix.shape[0]),
        "observations": int(matrix.shape[1]),
        "n_splits": n_splits,
    }
