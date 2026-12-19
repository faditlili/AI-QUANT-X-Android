"""Paper-portfolio stress tests and survival statistics (pure, read-only)."""
import numpy as np

import accounting
import config


def _loss(p, move):
    """Loss (positive number) of one position when price moves `move` (fraction) in the adverse direction."""
    return float(p["quantity"]) * float(p["entry_price"]) * abs(move)


def stress_test(positions, equity, scenarios=None, *, cost_multiplier=1.0):
    """Each scenario returns total stress loss, % of equity, per-position risk contribution and limit checks."""
    eq = max(float(equity), 1e-12)
    scenarios = scenarios or {
        "synchronous_drop_10pct": {"type": "market", "move": -0.10},
        "volatility_spike_8pct_adverse": {"type": "adverse", "move": 0.08},
        "gap_through_stop_5pct": {"type": "gap", "gap": 0.05},
        "slippage_x5_on_exit": {"type": "slippage", "mult": 5.0},
    }
    out = {}
    for name, sc in scenarios.items():
        contrib = {}
        for p in positions:
            sign = accounting.side_sign(p["side"])
            qty, entry = float(p["quantity"]), float(p["entry_price"])
            if sc["type"] == "market":
                pnl = sign * qty * entry * sc["move"]
                loss = max(0.0, -pnl)
            elif sc["type"] == "adverse":
                loss = _loss(p, sc["move"])
            elif sc["type"] == "gap":
                stop = float(p["stop_price"])
                exit_px = stop * (1 - sign * sc["gap"])            # fills beyond the stop
                loss = max(0.0, sign * (entry - exit_px) * qty)
            elif sc["type"] == "slippage":
                notional = qty * float(p["stop_price"])
                loss = accounting.position_open_risk(p) + notional * accounting.slip_rate() * (sc["mult"] - 1)
            else:
                raise ValueError("unknown scenario type")
            contrib[p["symbol"]] = loss * cost_multiplier
        total = sum(contrib.values())
        out[name] = {"stress_loss": round(total, 6), "loss_pct_equity": round(100 * total / eq, 3),
                     "risk_contribution_pct": {s: round(100 * v / total, 1) if total else 0.0 for s, v in contrib.items()},
                     "breaches_daily_limit": 100 * total / eq >= config.DAILY_LOSS_LIMIT_PCT,
                     "breaches_max_drawdown": 100 * total / eq >= config.MAX_DRAWDOWN_PCT}
    return out


def max_drawdown(equity_curve):
    e = np.asarray(equity_curve, dtype=float)
    if len(e) < 2:
        return {"max_drawdown_pct": 0.0, "recovery_bars": None}
    peak = np.maximum.accumulate(e)
    dd = (peak - e) / peak
    trough = int(np.argmax(dd))
    pk = int(np.argmax(e[:trough + 1]))
    rec = np.where(e[trough:] >= peak[trough])[0]
    return {"max_drawdown_pct": round(float(dd.max() * 100), 3),
            "recovery_bars": int(rec[0]) if len(rec) else None, "peak_index": pk, "trough_index": trough}


def expected_shortfall(pnl_samples, alpha=0.95, min_samples=100):
    x = np.sort(np.asarray(pnl_samples, dtype=float))
    if len(x) < min_samples:
        return {"status": "INSUFFICIENT_EVIDENCE", "n": len(x)}
    k = max(1, int(np.floor((1 - alpha) * len(x))))
    return {"status": "OK", "var": round(float(-x[k - 1]), 6), "expected_shortfall": round(float(-x[:k].mean()), 6),
            "n": len(x), "alpha": alpha}
