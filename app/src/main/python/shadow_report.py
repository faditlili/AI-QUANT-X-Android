"""Scores the shadow-mode log (`intel_log`) against what price did afterwards. Read-only, offline, no network.

For every logged signal the first later log row of the same symbol at least `horizon` candles ahead (and no more than
2x that) gives the forward return. A signal "hits" when the move goes the way it predicted. The result is compared with
the BASE RATE (how often price moved that way after ANY logged candle) because a hit rate means nothing without it.
Caveats stated in every report: neighbouring signals overlap in time (so the effective sample is smaller than n), the
forward return is raw (no fees/slippage), and nothing here is out-of-sample proof of an edge.
"""
from collections import defaultdict

from quant_common import wilson_interval

STEP_MS = {"15m": 900000, "1h": 3600000, "4h": 14400000}
MIN_SAMPLE = 30


def _predictions(r):
    """List of (group, predicted_direction +1/-1) for one logged row."""
    out = []
    if r["reversal_stage"] in ("REVERSAL_CANDIDATE", "CONFIRMED_REVERSAL") and r["reversal_direction"]:
        out.append(("reversal:" + r["reversal_stage"], 1 if r["reversal_direction"] == "BULLISH" else -1))
    if r["vol_event"] == "CONFIRMED_BREAKOUT" and r["vol_direction"]:
        out.append(("volatility:CONFIRMED_BREAKOUT", 1 if r["vol_direction"] == "UP" else -1))
    if r["vol_event"] == "FAILED_BREAKOUT" and r["vol_direction"]:
        out.append(("volatility:FAILED_BREAKOUT(fade)", -1 if r["vol_direction"] == "UP" else 1))
    if r["regime"] == "BULLISH_TREND":
        out.append(("regime:BULLISH_TREND(continuation)", 1))
    if r["regime"] == "BEARISH_TREND":
        out.append(("regime:BEARISH_TREND(continuation)", -1))
    return out


def _forward_pairs(rows, horizon):
    """Yield (row, forward_return) for every VALID row that has a matching later row."""
    series = defaultdict(list)
    for r in rows:
        if r["data_quality"] == "VALID" and r["close"] and r["candle_ts"] is not None:
            series[(r["symbol"], r["source"], r["interval"])].append(r)
    unmatched = 0
    pairs = []
    for (_, _, interval), lst in series.items():
        step = STEP_MS.get(interval)
        if not step:
            continue
        lst.sort(key=lambda x: x["candle_ts"])
        j = 0
        for r in lst:
            lo, hi = r["candle_ts"] + horizon * step, r["candle_ts"] + 2 * horizon * step
            while j < len(lst) and lst[j]["candle_ts"] < lo:
                j += 1
            k = j
            if k < len(lst) and lst[k]["candle_ts"] <= hi:
                pairs.append((r, lst[k]["close"] / r["close"] - 1.0))
            else:
                unmatched += 1
    return pairs, unmatched


def summarize(rows, horizon=6):
    pairs, unmatched = _forward_pairs(rows, horizon)
    groups = defaultdict(lambda: {"signed": [], "n_up": 0, "n_down": 0})
    up_all = sum(1 for _, f in pairs if f > 0)
    down_all = sum(1 for _, f in pairs if f < 0)
    total = up_all + down_all
    for r, fwd in pairs:
        for name, sign in _predictions(r):
            groups[name]["signed"].append(sign * fwd)
            groups[name]["n_up" if sign > 0 else "n_down"] += 1
    out = {}
    for name, g in sorted(groups.items()):
        signed = g["signed"]
        n = len(signed)
        hits = sum(1 for x in signed if x > 0)
        decided = sum(1 for x in signed if x != 0)
        # base rate = how often price moved the SAME way(s) this group predicted after ANY logged candle
        base = ((g["n_up"] * up_all + g["n_down"] * down_all) / (n * total)) if total and n else None
        ci = wilson_interval(hits, decided)
        if decided < MIN_SAMPLE:
            verdict = "INSUFFICIENT EVIDENCE"
        elif ci and base is not None and ci[0] <= base:
            verdict = "NO EDGE SHOWN"
        else:
            verdict = "POSITIVE IN SAMPLE (not proof; needs out-of-sample confirmation)"
        out[name] = {"n_matched": n, "hits": hits, "hit_rate": round(hits / decided, 3) if decided else None,
                     "hit_rate_ci95": ci, "base_rate": None if base is None else round(base, 3),
                     "mean_signed_return_pct": round(100 * sum(signed) / n, 4) if n else None, "verdict": verdict}
    return {"horizon_candles": horizon, "rows_scored": len(pairs), "rows_without_forward_match": unmatched,
            "groups": out,
            "caveats": ["neighbouring signals overlap, so the effective sample is smaller than n",
                        "forward returns are raw (no fees or slippage)", "in-sample only: not proof of an edge"]}
