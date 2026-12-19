"""Advisory market-regime classifier (closed candles only, causal, independent of the trading engine).

regime:           BULLISH_TREND | BEARISH_TREND | SIDEWAYS | TRANSITIONAL | DISORDERLY | INSUFFICIENT_EVIDENCE
volatility_state: HIGH | LOW | EXPANSION | COMPRESSION | NORMAL
Every answer carries its evidence and an uncertainty figure; short or invalid data yields INSUFFICIENT_EVIDENCE.
"""
import numpy as np

import data_quality
from quant_common import pctile_of_last, trend_tstat

MIN_ROWS = 150


def classify(df, interval_ms=None, now_ms=None):
    quality = data_quality.assess(df, interval_ms, now_ms, min_rows=MIN_ROWS)
    base = {"regime": "INSUFFICIENT_EVIDENCE", "volatility_state": None, "strength": 0.0, "uncertainty": 1.0,
            "evidence": [], "data_quality": quality["status"], "as_of": None}
    if not quality["usable"]:
        base["evidence"] = quality["reasons"] or ["data not usable"]
        return base
    close = df["close"].astype(float)
    ret = np.log(close).diff()
    vol20 = ret.rolling(20).std()
    vol100 = ret.rolling(100).std()
    pct = pctile_of_last(vol20, 100)
    t = trend_tstat(close, 30)
    ema20 = close.ewm(span=20, adjust=False).mean().iloc[-1]
    ema50 = close.ewm(span=50, adjust=False).mean().iloc[-1]
    if pct is None or t is None or not np.isfinite(vol100.iloc[-1]) or vol100.iloc[-1] == 0:
        base["evidence"] = ["indicators not computable"]
        return base
    ratio = float(vol20.iloc[-1] / vol100.iloc[-1])
    z_last = float(abs(ret.iloc[-20:]).max() / vol100.iloc[-1])
    evidence = [f"trend t-stat(30)={t:.2f}", f"vol20/vol100={ratio:.2f}", f"vol percentile(100)={pct:.2f}",
                f"EMA20 {'>' if ema20 > ema50 else '<'} EMA50"]
    if ratio >= 1.5:
        vstate = "EXPANSION"
    elif ratio <= 0.6:
        vstate = "COMPRESSION"
    elif pct >= 0.9:
        vstate = "HIGH"
    elif pct <= 0.1:
        vstate = "LOW"
    else:
        vstate = "NORMAL"
    if pct >= 0.97 and z_last >= 6:
        regime, strength = "DISORDERLY", min(1.0, z_last / 10)
        evidence.append(f"max |return| in last 20 bars = {z_last:.1f} sigma")
    elif t >= 2.0 and ema20 > ema50:
        regime, strength = "BULLISH_TREND", min(1.0, t / 6)
    elif t <= -2.0 and ema20 < ema50:
        regime, strength = "BEARISH_TREND", min(1.0, -t / 6)
    elif abs(t) < 1.5:
        regime, strength = "SIDEWAYS", min(1.0, (1.5 - abs(t)) / 1.5)
    else:
        regime, strength = "TRANSITIONAL", 0.3
    uncertainty = round(float(1.0 - min(1.0, strength) * (1.0 if regime != "TRANSITIONAL" else 0.5)), 3)
    base.update({"regime": regime, "volatility_state": vstate, "strength": round(float(strength), 3),
                 "uncertainty": uncertainty, "evidence": evidence,
                 "as_of": int(df["timestamp"].iloc[-1]) if "timestamp" in df.columns else len(df)})
    return base


class RegimeHistory:
    """Records regime transitions so changes can be audited and tested historically."""

    def __init__(self):
        self.transitions = []
        self.current = None

    def update(self, df, **kw):
        result = classify(df, **kw)
        if result["regime"] != self.current:
            self.transitions.append({"from": self.current, "to": result["regime"], "as_of": result["as_of"]})
            self.current = result["regime"]
        return result
