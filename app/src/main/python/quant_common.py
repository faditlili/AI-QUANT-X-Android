"""Small causal helpers shared by the intelligence engines. Every value at row i uses rows <= i only."""
import numpy as np
import pandas as pd


def atr(df, n=14):
    pc = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()


def rsi(close, n=14):
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()
    rs = up / dn.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    return out.where(dn != 0, 100.0).where(~(up.isna() | dn.isna()))


def pctile_of_last(series, window):
    w = series.dropna().iloc[-window:]
    if len(w) < 10:
        return None
    return float((w <= w.iloc[-1]).mean())


def trend_tstat(close, window=30):
    """t-statistic of the slope of log(close) over the last `window` bars (positive = rising)."""
    y = np.log(close.iloc[-window:].to_numpy(dtype=float))
    if len(y) < window or not np.isfinite(y).all():
        return None
    x = np.arange(len(y), dtype=float)
    xm, ym = x.mean(), y.mean()
    sxx = ((x - xm) ** 2).sum()
    slope = ((x - xm) * (y - ym)).sum() / sxx
    resid = y - (ym + slope * (x - xm))
    se = np.sqrt((resid ** 2).sum() / (len(y) - 2) / sxx)
    return float(slope / se) if se > 0 else None


def wilson_interval(hits, n, z=1.96):
    if n <= 0:
        return None
    p = hits / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [round(float(max(0.0, centre - half)), 3), round(float(min(1.0, centre + half)), 3)]
