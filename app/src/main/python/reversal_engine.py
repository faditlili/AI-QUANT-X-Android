"""Advisory trend-reversal detector (closed candles, causal, independent of the trading engine).

Stages: NONE, EARLY_WARNING, REVERSAL_CANDIDATE, CONFIRMED_REVERSAL (stateless `assess`), plus the stateful
`ReversalTracker` that adds FAILED_REVERSAL and INVALIDATED_HYPOTHESIS. A warning is never reported as confirmation.
`evaluate_history` measures hit/miss rates of past signals, each computed only from data available at that bar.
Outcome criterion (fixed before testing): price closes 1 ATR in the predicted direction before it closes 1 ATR against it,
within `horizon` bars.
"""
import numpy as np

import data_quality
from quant_common import atr, rsi, trend_tstat, wilson_interval

MIN_ROWS = 120
PRIOR_TREND_T = 2.0


def _empty(status, evidence):
    return {"stage": "INSUFFICIENT_EVIDENCE", "direction": None, "evidence": evidence, "data_quality": status,
            "level": None, "extreme": None}


def assess(df, interval_ms=None, now_ms=None):
    quality = data_quality.assess(df, interval_ms, now_ms, min_rows=MIN_ROWS)
    if not quality["usable"]:
        return _empty(quality["status"], quality["reasons"] or ["data not usable"])
    d = df.iloc[-300:].reset_index(drop=True)
    close, high, low, vol = d["close"], d["high"], d["low"], d["volume"]
    prior_t = trend_tstat(close.iloc[:-5], 30)
    out = {"stage": "NONE", "direction": None, "evidence": [], "data_quality": quality["status"],
           "level": None, "extreme": None}
    if prior_t is None or abs(prior_t) < PRIOR_TREND_T:
        out["evidence"] = ["no established prior trend to reverse"]
        return out
    up = prior_t > 0                                   # prior trend direction
    r = rsi(close)
    ema20 = close.ewm(span=20, adjust=False).mean()
    evidence, score = [f"prior trend t-stat {prior_t:.2f}"], 0
    recent, before = slice(-10, None), slice(-30, -10)
    if up:
        hi_recent, hi_before = high.iloc[recent].max(), high.iloc[before].max()
        r_recent, r_before = r.iloc[recent].max(), r.iloc[before].max()
        diverge = hi_recent >= hi_before and r_recent < r_before - 3
    else:
        lo_recent, lo_before = low.iloc[recent].min(), low.iloc[before].min()
        r_recent, r_before = r.iloc[recent].min(), r.iloc[before].min()
        diverge = lo_recent <= lo_before and r_recent > r_before + 3
    if diverge:
        score += 1
        evidence.append(f"RSI divergence ({r_before:.0f} -> {r_recent:.0f}) against the price extreme")
    t10 = trend_tstat(close, 10)
    if t10 is not None and ((up and t10 < 0.5) or ((not up) and t10 > -0.5)):
        score += 1
        evidence.append(f"short-term slope has faded (t10={t10:.2f})")
    last = float(close.iloc[-1])
    beyond_ema = last < float(ema20.iloc[-1]) if up else last > float(ema20.iloc[-1])
    if beyond_ema:
        score += 1
        evidence.append("closed through EMA20 against the prior trend")
    swing = float(low.iloc[-16:-1].min()) if up else float(high.iloc[-16:-1].max())
    broke = last < swing if up else last > swing
    med_vol = float(vol.iloc[-21:-1].median())
    relvol = float(vol.iloc[-1] / med_vol) if med_vol > 0 else 0.0
    out["extreme"] = float(high.iloc[-30:].max()) if up else float(low.iloc[-30:].min())
    out["level"] = swing
    out["direction"] = "BEARISH" if up else "BULLISH"
    if broke and beyond_ema and relvol >= 1.2:
        out["stage"] = "CONFIRMED_REVERSAL"
        evidence.append(f"closed beyond the 15-bar swing level with {relvol:.2f}x volume")
    elif score >= 2 and beyond_ema:
        out["stage"] = "REVERSAL_CANDIDATE"
    elif score >= 1:
        out["stage"] = "EARLY_WARNING"
    else:
        out["direction"] = None
        out["level"] = out["extreme"] = None
        evidence.append("no reversal evidence")
    out["evidence"] = evidence
    return out


class ReversalTracker:
    """Keeps one active hypothesis and retires it as FAILED_REVERSAL or INVALIDATED_HYPOTHESIS."""

    def __init__(self):
        self.active = None
        self.log = []

    def update(self, df, **kw):
        now = assess(df, **kw)
        last_close = float(df["close"].iloc[-1]) if len(df) else None
        high, low = (float(df["high"].iloc[-1]), float(df["low"].iloc[-1])) if len(df) else (None, None)
        if self.active:
            a = self.active
            bearish = a["direction"] == "BEARISH"
            if (bearish and high > a["extreme"]) or ((not bearish) and low < a["extreme"]):
                self._retire("INVALIDATED_HYPOTHESIS")
                return {**now, "stage": "INVALIDATED_HYPOTHESIS"}
            if a["stage"] == "CONFIRMED_REVERSAL" and ((bearish and last_close > a["level"]) or
                                                      ((not bearish) and last_close < a["level"])):
                self._retire("FAILED_REVERSAL")
                return {**now, "stage": "FAILED_REVERSAL"}
        if now["stage"] in ("REVERSAL_CANDIDATE", "CONFIRMED_REVERSAL"):
            if not self.active or (self.active["stage"] != "CONFIRMED_REVERSAL"
                                   and now["stage"] == "CONFIRMED_REVERSAL"):
                self.active = {"direction": now["direction"], "stage": now["stage"], "extreme": now["extreme"],
                               "level": now["level"]}
        return now

    def _retire(self, outcome):
        self.log.append({"outcome": outcome, **self.active})
        self.active = None


def evaluate_history(df, horizon=12, start=130, min_stage="CONFIRMED_REVERSAL"):
    """Causal historical scoring. Returns counts, hit rate with Wilson CI, and the unconditional base rate."""
    order = {"EARLY_WARNING": 1, "REVERSAL_CANDIDATE": 2, "CONFIRMED_REVERSAL": 3}
    a14 = atr(df)
    close = df["close"].to_numpy(dtype=float)
    atrv = a14.to_numpy(dtype=float)
    hits = misses = neutral = 0
    base_up = base_down = 0
    last_signal_bar = {"BULLISH": -10 ** 9, "BEARISH": -10 ** 9}
    signals = []
    for i in range(start, len(df) - horizon - 1):
        if not np.isfinite(atrv[i]) or atrv[i] <= 0:
            continue
        up_first = down_first = None
        for j in range(i + 1, i + horizon + 1):
            if up_first is None and close[j] >= close[i] + atrv[i]:
                up_first = j
            if down_first is None and close[j] <= close[i] - atrv[i]:
                down_first = j
            if up_first is not None or down_first is not None:
                break
        if up_first is not None and (down_first is None or up_first <= down_first):
            base_up += 1
        elif down_first is not None:
            base_down += 1
        res = assess(df.iloc[:i + 1])
        if order.get(res["stage"], 0) < order[min_stage] or res["direction"] is None:
            continue
        if i - last_signal_bar[res["direction"]] < horizon:
            continue                                        # one signal per direction per horizon window
        last_signal_bar[res["direction"]] = i
        want_up = res["direction"] == "BULLISH"
        fav, adv = (up_first, down_first) if want_up else (down_first, up_first)
        if fav is not None and (adv is None or fav <= adv):
            hits += 1
        elif adv is not None:
            misses += 1
        else:
            neutral += 1
        signals.append(i)
    decided = hits + misses
    total_base = base_up + base_down
    return {"signals": len(signals), "hits": hits, "misses": misses, "neutral": neutral,
            "hit_rate": round(hits / decided, 3) if decided else None,
            "hit_rate_ci95": wilson_interval(hits, decided),
            "false_positive_rate": round(misses / decided, 3) if decided else None,
            "base_rate_up_first": round(base_up / total_base, 3) if total_base else None,
            "horizon": horizon, "sufficient_sample": decided >= 30}
