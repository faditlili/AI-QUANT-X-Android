"""Strategy decay detection on REAL paper trades (read-only analysis + an advisory REVIEW flag).

Compares each strategy's most recent trades with its own earlier history. A strategy is flagged REVIEW only when the
recent mean P&L is lower than the baseline by at least 2 standard errors AND both samples are large enough; otherwise
the answer is OK or INSUFFICIENT_EVIDENCE. Flags are advisory: nothing is disabled automatically, history is never
deleted, and a flag is cleared only by an explicit `clear_review` call (re-activation needs tests, not time).
Caveat: with many strategies some will look bad by chance (multiple comparisons).
"""
import json
import math
import time

RECENT_N = 20
MIN_BASELINE = 30
Z_REVIEW = -2.0


def strategy_of(trade):
    try:
        meta = trade.get("metadata")
        if isinstance(meta, str):
            meta = json.loads(meta or "{}")
        return (meta or {}).get("strategy") or "unknown"
    except (ValueError, TypeError, AttributeError):
        return "unknown"


def _stats(pnls):
    n = len(pnls)
    wins = [p for p in pnls if p > 0]
    gl = abs(sum(p for p in pnls if p < 0))
    mean = sum(pnls) / n if n else 0.0
    var = sum((p - mean) ** 2 for p in pnls) / (n - 1) if n > 1 else 0.0
    return {"n": n, "mean": mean, "var": var, "win_rate": len(wins) / n if n else 0.0,
            "profit_factor": (sum(wins) / gl) if gl > 0 else None}


def evaluate(pnls, recent_n=RECENT_N, min_baseline=MIN_BASELINE):
    """pnls oldest -> newest."""
    if len(pnls) < recent_n + min_baseline:
        return {"status": "INSUFFICIENT_EVIDENCE", "n_total": len(pnls),
                "reason": f"need {recent_n + min_baseline} closed trades, have {len(pnls)}"}
    recent, base = _stats(pnls[-recent_n:]), _stats(pnls[:-recent_n])
    se = math.sqrt(recent["var"] / recent["n"] + base["var"] / base["n"])
    z = (recent["mean"] - base["mean"]) / se if se > 0 else 0.0
    degraded = z <= Z_REVIEW and recent["mean"] < base["mean"]
    return {"status": "REVIEW" if degraded else "OK", "z": round(z, 2), "n_total": len(pnls),
            "recent": {k: (None if v is None else round(v, 4)) for k, v in recent.items() if k != "var"},
            "baseline": {k: (None if v is None else round(v, 4)) for k, v in base.items() if k != "var"},
            "reason": ("recent expectancy is significantly below the strategy's own history" if degraded else "")}


def analyze(trades, **kw):
    """`trades`: closed positions (any order). Returns {strategy: evaluation}, including an 'ALL' row."""
    ordered = sorted((t for t in trades if t.get("net_pnl") is not None), key=lambda t: (t.get("closed_at") or "", t.get("id") or 0))
    groups = {"ALL": [float(t["net_pnl"]) for t in ordered]}
    for t in ordered:
        groups.setdefault(strategy_of(t), []).append(float(t["net_pnl"]))
    return {name: evaluate(p, **kw) for name, p in groups.items()}


def _key(name):
    return "strategy_review:" + name


def apply_flags(db, report, now=time.time):
    """Persist REVIEW flags (never auto-cleared). Returns the names newly flagged."""
    new = []
    for name, ev in report.items():
        if name == "ALL" or ev["status"] != "REVIEW":
            continue
        if db.get_state(_key(name)):
            continue
        db.set_state(_key(name), json.dumps({"since": now(), "z": ev["z"], "reason": ev["reason"]}))
        log = json.loads(db.get_state("strategy_review_log", "[]") or "[]")
        log.append({"strategy": name, "event": "FLAGGED", "at": now(), "z": ev["z"]})
        db.set_state("strategy_review_log", json.dumps(log[-50:]))
        new.append(name)
    return new


def flagged(db, names):
    return {n: json.loads(db.get_state(_key(n))) for n in names if db.get_state(_key(n))}


def clear_review(db, name, note, now=time.time):
    """Explicit human action after re-testing. The note is mandatory and kept in the history."""
    if not note or not str(note).strip():
        raise ValueError("a note describing the re-test is required to clear a review flag")
    if not db.get_state(_key(name)):
        return False
    db.delete_state(_key(name))
    log = json.loads(db.get_state("strategy_review_log", "[]") or "[]")
    log.append({"strategy": name, "event": "CLEARED", "at": now(), "note": str(note)[:200]})
    db.set_state("strategy_review_log", json.dumps(log[-50:]))
    return True
