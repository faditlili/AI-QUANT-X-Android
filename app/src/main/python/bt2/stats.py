"""Statistical validation. Formulas follow Bailey & Lopez de Prado (PSR / Deflated Sharpe / PBO via CSCV).
Sharpe ratios here are PER-PERIOD (not annualised) - they must be consistent with the number of observations used."""
import itertools
import math
import numbers

import numpy as np
from scipy.stats import norm

EULER_GAMMA = 0.5772156649015329


def _finite_vector(values, name, minimum=0):
    try:
        array = np.asarray(values, dtype=float)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("%s must be a finite one-dimensional numeric array" % name) from exc
    if array.ndim != 1 or len(array) < minimum or not np.isfinite(array).all():
        raise ValueError("%s must be a finite one-dimensional array with at least %d values" % (name, minimum))
    return array


def sharpe(x):
    x = _finite_vector(x, "returns", minimum=3)
    if len(x) < 3:
        raise ValueError("need at least 3 observations")
    sd = x.std(ddof=1)
    return 0.0 if sd == 0 else float(x.mean() / sd)


def skew_kurt(x):
    """Population skewness and RAW (non-excess) kurtosis."""
    x = _finite_vector(x, "returns", minimum=1)
    sd = x.std(ddof=0)
    if sd == 0:
        return 0.0, 3.0
    z = (x - x.mean()) / sd
    return float(np.mean(z ** 3)), float(np.mean(z ** 4))


def psr(sr, sr_benchmark, n, skew, kurt):
    """Probabilistic Sharpe Ratio: P(true SR > benchmark) given sample length and non-normality."""
    values = (sr, sr_benchmark, skew, kurt)
    if any(isinstance(v, bool) or not isinstance(v, numbers.Real) or not math.isfinite(float(v)) for v in values):
        raise ValueError("Sharpe inputs must be finite numbers")
    if isinstance(n, bool) or not isinstance(n, (int, np.integer)) or n < 2:
        raise ValueError("n must be an integer >= 2")
    denom2 = 1 - skew * sr + (kurt - 1) / 4.0 * sr ** 2
    if denom2 <= 0:
        return float("nan")
    return float(norm.cdf((sr - sr_benchmark) * math.sqrt(n - 1) / math.sqrt(denom2)))


def expected_max_sr(n_trials, sr_variance):
    """Expected maximum Sharpe among n_trials unskilled strategies (the selection-bias benchmark SR0)."""
    if isinstance(n_trials, bool) or not isinstance(n_trials, (int, np.integer)) or n_trials < 1:
        raise ValueError("n_trials must be a positive integer")
    if isinstance(sr_variance, bool) or not isinstance(sr_variance, numbers.Real) or not math.isfinite(float(sr_variance)) or sr_variance < 0:
        raise ValueError("sr_variance must be finite and non-negative")
    if n_trials < 2:
        return 0.0
    return math.sqrt(sr_variance) * ((1 - EULER_GAMMA) * norm.ppf(1 - 1 / n_trials)
                                              + EULER_GAMMA * norm.ppf(1 - 1 / (n_trials * math.e)))


def deflated_sharpe(returns, trial_sharpes):
    """DSR: probability that the chosen strategy's SR beats what the best of N tried strategies would show by luck.
    `trial_sharpes`: per-period Sharpe of EVERY variant tried (including the chosen one). Needs N >= 2."""
    trial_sharpes = _finite_vector(trial_sharpes, "trial_sharpes", minimum=2)
    if len(trial_sharpes) < 2:
        raise ValueError("deflated Sharpe needs the Sharpe of every variant tried (N >= 2); use psr() for a single test")
    r = _finite_vector(returns, "returns", minimum=3)
    sr = sharpe(r)
    sk, ku = skew_kurt(r)
    sr0 = expected_max_sr(len(trial_sharpes), float(np.var(trial_sharpes, ddof=1)))
    return {"dsr": psr(sr, sr0, len(r), sk, ku), "sharpe": sr, "benchmark_sr0": sr0, "n_trials": int(len(trial_sharpes)),
            "n_obs": int(len(r)), "skew": sk, "kurtosis": ku}


def pbo_from_logits(logits):
    """PBO = P(lambda <= 0): share of splits where the in-sample winner ranks at or below the out-of-sample median."""
    values = _finite_vector(logits, "logits", minimum=1)
    return float(np.mean(values <= 0))


def pbo_cscv(matrix, n_blocks=10):
    """Probability of Backtest Overfitting via combinatorially symmetric cross-validation.
    matrix: T x N array of per-period returns for N variants. For every split of the blocks into halves, pick the best
    in-sample variant and see where it ranks out-of-sample. PBO = share of splits where it ranks at/below the median."""
    try:
        M = np.asarray(matrix, dtype=float)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("matrix must be a finite T x N numeric array") from exc
    if M.ndim != 2 or M.shape[1] < 2 or not np.isfinite(M).all():
        raise ValueError("matrix must be T x N with N >= 2 variants")
    if isinstance(n_blocks, bool) or not isinstance(n_blocks, (int, np.integer)) or n_blocks % 2 or n_blocks < 4:
        raise ValueError("n_blocks must be an even integer >= 4")
    if M.shape[0] % n_blocks:
        raise ValueError("observations must be divisible by n_blocks for equal-sized CSCV blocks")
    T = M.shape[0]
    if T < n_blocks * 5:
        raise ValueError("not enough observations for %d blocks" % n_blocks)
    size, N = T // n_blocks, M.shape[1]
    blocks = M.reshape(n_blocks, size, N)
    s1, s2 = blocks.sum(axis=1), (blocks ** 2).sum(axis=1)             # per-block sum / sum of squares, (B, N)

    def sr_of(idx):
        cnt = len(idx) * size
        mean = s1[idx].sum(axis=0) / cnt
        var = np.maximum(s2[idx].sum(axis=0) / cnt - mean ** 2, 0.0) * cnt / (cnt - 1)
        sd = np.sqrt(var)
        return np.where(sd > 0, mean / np.where(sd > 0, sd, 1), 0.0)

    logits = []
    for ins in itertools.combinations(range(n_blocks), n_blocks // 2):
        ins = list(ins)
        oos = [b for b in range(n_blocks) if b not in ins]
        best = int(np.argmax(sr_of(ins)))
        sr_oos = sr_of(oos)
        rank = 1 + int(np.sum(sr_oos < sr_oos[best])) + 0.5 * int(np.sum(sr_oos == sr_oos[best]) - 1)
        w = rank / (N + 1)
        logits.append(math.log(w / (1 - w)))
    logits = np.array(logits)
    return {"pbo": pbo_from_logits(logits), "n_splits": int(len(logits)), "n_variants": int(N), "median_logit": float(np.median(logits))}


def max_drawdown(curve):
    c = _finite_vector(curve, "equity curve", minimum=0)
    if len(c) == 0:
        return 0.0
    if np.any(c <= 0):
        raise ValueError("equity curve must remain positive for percentage drawdown")
    peak = np.maximum.accumulate(c)
    return float(np.max((peak - c) / np.where(peak > 0, peak, np.nan)))


def trade_returns(result):
    """Per-trade fractional return = net_pnl / portfolio equity immediately before entry.

    BT2 records entry_equity at the entry bar open. The close-of-bar equity curve
    is not a valid denominator because it may already include this trade's PnL.
    """
    if not isinstance(result, dict) or not isinstance(result.get("trades"), list):
        raise ValueError("result must contain a trades list")
    ordered = []
    for trade in result["trades"]:
        if not isinstance(trade, dict):
            raise ValueError("each trade must be a mapping")
        entry_bar, exit_bar = trade.get("entry_bar"), trade.get("exit_bar")
        if (isinstance(entry_bar, bool) or not isinstance(entry_bar, numbers.Integral)
                or entry_bar < 0):
            raise ValueError("each trade must contain a non-negative integer entry_bar")
        if (isinstance(exit_bar, bool) or not isinstance(exit_bar, numbers.Integral)
                or exit_bar < entry_bar):
            raise ValueError("each trade must contain an integer exit_bar >= entry_bar")
        equity = trade.get("entry_equity")
        pnl = trade.get("net_pnl")
        if (isinstance(equity, bool) or not isinstance(equity, numbers.Real)
                or not math.isfinite(float(equity)) or equity <= 0):
            raise ValueError("each trade must contain finite positive entry_equity")
        if (isinstance(pnl, bool) or not isinstance(pnl, numbers.Real)
                or not math.isfinite(float(pnl))):
            raise ValueError("each trade must contain finite net_pnl")
        ordered.append((int(exit_bar), int(entry_bar), float(pnl) / float(equity)))
    return [item[2] for item in sorted(ordered, key=lambda item: (item[0], item[1]))]


def monte_carlo(returns, mode="shuffle", n=2000, seed=7, ruin_drawdown=0.5):
    """Trade-sequence simulation on fractional per-trade returns (compounded).
    shuffle  : same trades, random ORDER  -> final equity is fixed, only path / drawdown risk varies;
    bootstrap: resample WITH replacement  -> also varies the final outcome."""
    r = _finite_vector(returns, "trade returns", minimum=10)
    if np.any(r <= -1.0):
        raise ValueError("fractional trade returns must be greater than -1")
    if isinstance(n, bool) or not isinstance(n, (int, np.integer)) or n < 1:
        raise ValueError("n must be a positive integer")
    if isinstance(ruin_drawdown, bool) or not isinstance(ruin_drawdown, numbers.Real) or not math.isfinite(float(ruin_drawdown)) or not 0 < ruin_drawdown <= 1:
        raise ValueError("ruin_drawdown must be in (0, 1]")
    if len(r) < 10:
        raise ValueError("need at least 10 trades")
    if mode not in ("shuffle", "bootstrap"):
        raise ValueError("mode must be shuffle or bootstrap")
    rng = np.random.default_rng(seed)
    finals, dds = np.empty(n), np.empty(n)
    for k in range(n):
        seq = rng.permutation(r) if mode == "shuffle" else rng.choice(r, size=len(r), replace=True)
        eq = np.concatenate([[1.0], np.cumprod(1 + seq)])
        finals[k], dds[k] = eq[-1] - 1, max_drawdown(eq)
    q = lambda a, p: float(np.percentile(a, p))
    return {"mode": mode, "n_sims": n, "final_p5": q(finals, 5), "final_p50": q(finals, 50), "final_p95": q(finals, 95),
            "max_dd_p50": q(dds, 50), "max_dd_p95": q(dds, 95), "max_dd_p99": q(dds, 99),
            "prob_loss": float(np.mean(finals < 0)), "prob_ruin": float(np.mean(dds >= ruin_drawdown)), "ruin_drawdown": ruin_drawdown}


def trade_metrics(trades, seed=0, n_boot=1000):
    if isinstance(n_boot, bool) or not isinstance(n_boot, (int, np.integer)) or n_boot < 1:
        raise ValueError("n_boot must be a positive integer")
    R = _finite_vector([t["R"] for t in trades], "trade R")
    pnl = _finite_vector([t["net_pnl"] for t in trades], "trade net_pnl")
    if len(R) != len(pnl):
        raise ValueError("trade R and net_pnl arrays must be aligned")
    n = len(R)
    out = {"n": n, "win_rate": None, "expectancy_R": None, "expectancy_ci_low": None, "avg_win_R": None, "avg_loss_R": None,
           "profit_factor": None, "total_pnl": float(pnl.sum()) if n else 0.0, "t_stat": None, "sharpe_per_trade": None}
    if n == 0:
        return out
    wins, losses = R > 0, R < 0
    out.update(win_rate=float(wins.mean()), expectancy_R=float(R.mean()),
               avg_win_R=float(R[wins].mean()) if wins.any() else None, avg_loss_R=float(R[losses].mean()) if losses.any() else None,
               profit_factor=(float(pnl[pnl > 0].sum() / -pnl[pnl < 0].sum()) if (pnl < 0).any() else None))
    if n >= 3:
        sd = R.std(ddof=1)
        out["sharpe_per_trade"] = float(R.mean() / sd) if sd > 0 else 0.0
        out["t_stat"] = float(R.mean() / (sd / math.sqrt(n))) if sd > 0 else None
        rng = np.random.default_rng(seed)
        boots = R[rng.integers(0, n, size=(n_boot, n))].mean(axis=1)
        out["expectancy_ci_low"] = float(np.percentile(boots, 5))
    return out


def breakdown(trades, key, min_trades=30):
    """Metrics per group. key: field name or callable. Groups with fewer than min_trades are marked unreliable
    (do not draw conclusions from them; with many groups some will look good by chance alone)."""
    kf = key if callable(key) else (lambda t: t.get(key, "unknown"))
    groups = {}
    for t in trades:
        groups.setdefault(kf(t), []).append(t)
    out = {}
    for g, ts in sorted(groups.items(), key=lambda kv: str(kv[0])):
        m = trade_metrics(ts)
        m["reliable"] = m["n"] >= min_trades
        out[g] = m
    return out


def liquidity_bucket(trade, low=0.01, high=0.05):
    """Tag by the share of the entry bar's volume the order took (thresholds are explicit parameters, not tuned)."""
    p = trade.get("entry_participation")
    if p is None or p != p:
        return "unknown"
    return "thin" if p >= high else ("normal" if p >= low else "deep")
