"""Paper-only exposure analysis and hedge/reduction scenario comparison.

PURE: it reads position dicts and returns numbers. It never opens, closes or modifies a position, never touches the
database and cannot raise any risk limit. A hedge is only *evaluated* when a correlation estimate supports it.
Flow: reversal warning -> exposure analysis -> scenario comparison -> risk validation -> advisory result.
"""
import numpy as np

import accounting
import config


def exposure(positions, equity, prices=None):
    prices = prices or {}
    long_n = short_n = 0.0
    for p in positions:
        px = float(prices.get(p["symbol"], p["entry_price"]))
        notional = float(p["quantity"]) * px
        if p["side"] == "LONG":
            long_n += notional
        else:
            short_n += notional
    heat = accounting.total_open_risk(positions)
    eq = max(float(equity), 1e-12)
    return {"gross": long_n + short_n, "net": long_n - short_n, "long": long_n, "short": short_n,
            "gross_pct_equity": round(100 * (long_n + short_n) / eq, 2), "net_pct_equity": round(100 * (long_n - short_n) / eq, 2),
            "portfolio_heat": heat, "portfolio_heat_pct": round(100 * heat / eq, 2)}


def _pnl(positions, returns):
    """P&L of the open book if each symbol moves by returns[symbol] (fraction). Missing symbol -> 0 (stated, not guessed)."""
    total = 0.0
    for p in positions:
        r = returns.get(p["symbol"], 0.0)
        total += accounting.side_sign(p["side"]) * float(p["quantity"]) * float(p["entry_price"]) * r
    return total


def _trade_cost(notional, source):
    return abs(notional) * (accounting.fee_rate(source) + accounting.slip_rate())


def hedge_effectiveness(portfolio_returns, hedge_returns, ratio):
    """1 - Var(hedged)/Var(unhedged) over matching historical samples; <= 0 means the hedge did not help."""
    p = np.asarray(portfolio_returns, dtype=float)
    h = np.asarray(hedge_returns, dtype=float)
    if len(p) != len(h) or len(p) < 30:
        return None
    var_u = float(np.var(p))
    if var_u <= 0:
        return None
    return float(1.0 - np.var(p - ratio * h) / var_u)


def compare_scenarios(positions, equity, returns, *, reduce_pct=0.5, hedge_symbol=None, hedge_return=None,
                      hedge_corr=None, hedge_ratio=1.0, min_corr=0.7, funding_rate=0.0, funding_periods=0,
                      hedge_samples=None, reversal_stage="NONE", data_ok=True):
    """Compare what would have happened over one adverse/expected move under each paper action.

    `returns` maps symbol -> assumed price change (fraction) over the horizon (a historical or stress assumption, not a forecast).
    """
    base_pnl = _pnl(positions, returns)
    eq = max(float(equity), 1e-12)
    out = {"assumptions": {"returns": dict(returns), "horizon_funding_periods": funding_periods},
           "scenarios": {}, "advisory_only": True}

    def entry(pnl, cost, extra=None):
        net = pnl - cost
        d = {"pnl": round(pnl, 6), "costs": round(cost, 6), "net": round(net, 6),
             "equity_impact_pct": round(100 * net / eq, 3)}
        d.update(extra or {})
        return d

    out["scenarios"]["NO_CHANGE"] = entry(base_pnl, 0.0)
    keep = 1.0 - reduce_pct
    cost = sum(_trade_cost(float(p["quantity"]) * float(p["entry_price"]) * reduce_pct, p["source"]) for p in positions)
    out["scenarios"]["REDUCE_EXPOSURE"] = entry(base_pnl * keep, cost, {"reduce_pct": reduce_pct})
    if positions:
        worst = max(positions, key=accounting.position_open_risk)
        wp = _pnl([worst], returns)
        wcost = _trade_cost(float(worst["quantity"]) * float(worst["entry_price"]) * reduce_pct, worst["source"])
        out["scenarios"]["PARTIAL_CLOSE_LARGEST_RISK"] = entry(base_pnl - wp * reduce_pct, wcost,
                                                                {"symbol": worst["symbol"], "close_pct": reduce_pct})
    if hedge_symbol and hedge_return is not None:
        if hedge_corr is None or hedge_corr < min_corr:
            out["scenarios"]["HEDGE_CORRELATED_ASSET"] = {
                "status": "UNSUPPORTED", "reason": f"correlation {hedge_corr} below required {min_corr}"}
        else:
            net_exposure = exposure(positions, equity)["net"]
            notional = net_exposure * hedge_ratio                   # positive net long -> short the hedge asset
            hedge_pnl = -notional * hedge_return
            hcost = 2 * _trade_cost(notional, "futures") + abs(notional) * funding_rate * funding_periods
            extra = {"hedge_symbol": hedge_symbol, "hedge_notional": round(notional, 4), "correlation": hedge_corr,
                     "basis_risk_note": "residual risk remains because the hedge asset is not the held asset"}
            if hedge_samples is not None:
                extra["effectiveness"] = hedge_effectiveness(*hedge_samples, hedge_ratio)
            out["scenarios"]["HEDGE_CORRELATED_ASSET"] = entry(base_pnl + hedge_pnl, hcost, extra)
    # advisory choice: act only with usable data and at least a reversal candidate; otherwise do nothing
    if not data_ok:
        out["advisory"] = {"choice": "NO_ACTION", "reason": "data not valid"}
    elif reversal_stage not in ("REVERSAL_CANDIDATE", "CONFIRMED_REVERSAL"):
        out["advisory"] = {"choice": "NO_ACTION", "reason": "evidence too weak (no reversal candidate)"}
    else:
        usable = {k: v for k, v in out["scenarios"].items() if "net" in v}
        best = max(usable, key=lambda k: usable[k]["net"])
        out["advisory"] = {"choice": best if usable[best]["net"] > usable["NO_CHANGE"]["net"] else "NO_ACTION",
                           "reason": "best net result over the assumed move, costs included"}
    return out
