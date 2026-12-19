"""Advisory cross-market analytics (pure functions on closed-candle series, causal, no network).

Correlation is never assumed stable: every figure is a rolling estimate and `correlation_breakdown` flags when the
recent relationship departs from the longer one.
"""
import numpy as np
import pandas as pd


def log_returns(close):
    return np.log(close.astype(float)).diff().dropna()


def align(a, b):
    """Inner-join two series on their index (timestamps) so unequal histories never get misaligned."""
    j = pd.concat([a, b], axis=1, join="inner").dropna()
    return j.iloc[:, 0], j.iloc[:, 1]


def rolling_correlation(ret_a, ret_b, window=48):
    a, b = align(ret_a, ret_b)
    return a.rolling(window).corr(b)


def relative_strength(close_sym, close_ref, window=48):
    """Change of log(sym/ref) over `window` bars; > 0 means the symbol outperformed the reference."""
    a, b = align(close_sym.astype(float), close_ref.astype(float))
    if len(a) <= window:
        return None
    ratio = np.log(a / b)
    return float(ratio.iloc[-1] - ratio.iloc[-1 - window])


def correlation_breakdown(ret_a, ret_b, short=24, long=120, min_long=0.6, drop=0.4):
    a, b = align(ret_a, ret_b)
    if len(a) < long:
        return {"status": "INSUFFICIENT_EVIDENCE", "reason": f"need {long} aligned returns, have {len(a)}"}
    c_long = float(np.corrcoef(a.iloc[-long:], b.iloc[-long:])[0, 1])
    c_short = float(np.corrcoef(a.iloc[-short:], b.iloc[-short:])[0, 1])
    broken = c_long >= min_long and (c_long - c_short) >= drop
    return {"status": "BREAKDOWN" if broken else "STABLE", "corr_long": round(c_long, 3),
            "corr_short": round(c_short, 3), "drop": round(c_long - c_short, 3)}


def clusters(returns, threshold=0.8, min_obs=60):
    """Connected groups of symbols whose pairwise correlation >= threshold. `returns`: DataFrame (columns=symbols)."""
    df = returns.dropna()
    if len(df) < min_obs:
        return []
    corr = df.corr().to_numpy()
    cols = list(df.columns)
    parent = list(range(len(cols)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for i in range(len(cols)):
        for j in range(i + 1, len(cols)):
            if np.isfinite(corr[i, j]) and corr[i, j] >= threshold:
                parent[find(i)] = find(j)
    groups = {}
    for i, c in enumerate(cols):
        groups.setdefault(find(i), []).append(c)
    return sorted((sorted(g) for g in groups.values() if len(g) > 1), key=len, reverse=True)


def spot_futures_dislocation(spot_close, fut_close, window=96, z_limit=3.0):
    """z-score of the log basis versus its own rolling history. Describes the data only; implies no intent."""
    s, f = align(spot_close.astype(float), fut_close.astype(float))
    if len(s) < window + 5:
        return {"status": "INSUFFICIENT_EVIDENCE"}
    basis = np.log(f / s)
    hist = basis.iloc[-window - 1:-1]
    sd = float(hist.std())
    if sd <= 0:
        return {"status": "INSUFFICIENT_EVIDENCE"}
    z = float((basis.iloc[-1] - hist.mean()) / sd)
    return {"status": "DISLOCATION" if abs(z) >= z_limit else "NORMAL", "z": round(z, 2),
            "basis_pct": round(float(basis.iloc[-1]) * 100, 4)}
