"""Triple-barrier labels with a backward-compatible legacy cost path and optional BT2 execution costs."""
from dataclasses import dataclass
import numpy as np
from timestamp_utils import integer_vector

@dataclass(frozen=True)
class LabelCfg:
    tp_atr: float = 2.0
    sl_atr: float = 1.0
    horizon: int = 24
    cost_pct: float = 0.0012  # legacy round-trip fraction; retained for existing research runs
    source: str = None         # set to spot/futures to use BT2 fills and market-specific fees
    fee: float = None
    slippage_bps: float = None
    impact_coeff: float = 0.0

def label_events(open_, high, low, close, atr, sides, cfg=LabelCfg(),
                 timestamps=None, funding_events=None, volume=None, vol_pct=None, order_qty=None):
    """Return aligned event arrays. Execution mode is enabled by cfg.source.

    Execution mode shares BT2 fill, fee, funding and causal volatility arithmetic.
    With impact enabled, volume and order_qty are required; vol_pct is derived
    using BT2's shared causal proxy unless explicitly supplied. Funding is charged
    only when timestamped events are supplied.
    """
    o, h, l, c = (np.asarray(x, dtype=float) for x in (open_, high, low, close))
    atr, sides = np.asarray(atr, dtype=float), np.asarray(sides)
    n = len(c)
    if not (len(h) == len(l) == len(o) == len(atr) == len(sides) == n):
        raise ValueError("all inputs must have the same length")
    if not all(np.isfinite(x).all() for x in (o, h, l, c, sides)):
        raise ValueError("OHLC and sides must contain only finite values")
    if np.any(o <= 0) or np.any(h <= 0) or np.any(l <= 0) or np.any(c <= 0):
        raise ValueError("OHLC prices must be positive")
    if np.any(h < l) or np.any(h < np.maximum(o, c)) or np.any(l > np.minimum(o, c)):
        raise ValueError("inconsistent OHLC candle")
    if np.any(~np.isin(sides, (-1, 0, 1))):
        raise ValueError("sides must contain only -1, 0, or 1")
    if cfg.tp_atr <= 0 or cfg.sl_atr <= 0 or cfg.horizon < 1:
        raise ValueError("tp_atr, sl_atr and horizon must be positive")
    execution = cfg.source is not None
    if execution and cfg.source not in ("spot", "futures"):
        raise ValueError("source must be spot or futures")
    if execution and cfg.source == "spot" and np.any(sides < 0):
        raise ValueError("spot labels are long-only")
    if execution:
        import accounting
        from bt2.execution import ExecCfg, bar_vol_pct, fill_price
        from bt2.funding import clean_events, funding_cost
        exec_cfg = ExecCfg(slippage_bps=cfg.slippage_bps, fee=cfg.fee, impact_coeff=cfg.impact_coeff)
        fee_rate = accounting.fee_rate(cfg.source, cfg.fee)
        events = clean_events(funding_events)
        if events and (cfg.source != "futures" or timestamps is None):
            raise ValueError("funding events require futures labels and timestamps")
        ts = None
        if timestamps is not None:
            try:
                ts = integer_vector(timestamps, "timestamps")
            except ValueError as exc:
                raise ValueError("timestamps must be finite non-negative int64 milliseconds") from exc
            if len(ts) != n:
                raise ValueError("timestamps must be aligned integer milliseconds")
            if n > 1 and np.any(np.diff(ts) <= 0):
                raise ValueError("timestamps must be strictly increasing")
        vols = None if volume is None else np.asarray(volume, dtype=float)
        vps = None if vol_pct is None else np.asarray(vol_pct, dtype=float)
        if vols is not None and (len(vols) != n or not np.isfinite(vols).all() or np.any(vols < 0)):
            raise ValueError("volume must be finite, non-negative and aligned")
        if vps is not None and (len(vps) != n or not np.isfinite(vps).all()):
            raise ValueError("vol_pct must be finite and aligned")
        qtys = None if order_qty is None else np.asarray(order_qty, dtype=float)
        if qtys is not None and (len(qtys) != n or not np.isfinite(qtys).all() or np.any(qtys <= 0)):
            raise ValueError("order_qty must be finite, positive and aligned")
        if cfg.impact_coeff > 0 and (vols is None or qtys is None):
            raise ValueError("impact requires aligned volume and order_qty; unit-size impact is not assumed")
        if cfg.impact_coeff > 0 and vps is None:
            vps = bar_vol_pct(h, l, c)
    elif cfg.cost_pct is None or not np.isfinite(cfg.cost_pct) or cfg.cost_pct < 0:
        raise ValueError("legacy cost_pct must be finite and non-negative")

    t0s, exits, sd, rs, why = [], [], [], [], []
    entries, exit_fills, fee_costs, funding_costs = [], [], [], []
    diagnostics = {name: [] for name in ("risk_unit", "raw_entry", "raw_exit", "gross_pnl_raw", "gross_pnl_filled", "slippage_cost", "gross_pnl_raw_R", "gross_pnl_filled_R", "slippage_R", "fees_R", "funding_R")}
    for t in np.flatnonzero(sides != 0):
        a = atr[t]
        if t + cfg.horizon > n - 1 or not np.isfinite(a) or a <= 0:
            continue
        s = int(np.sign(sides[t]))
        entry = o[t + 1]
        if not np.isfinite(entry) or entry <= 0:
            continue
        sl_d, tp_d = cfg.sl_atr * a, cfg.tp_atr * a
        sl, tp = entry - s * sl_d, entry + s * tp_d
        if sl <= 0:
            continue
        exit_px, exit_idx, reason = c[t + cfg.horizon], t + cfg.horizon, 2
        for j in range(t + 1, t + cfg.horizon + 1):
            if j > t + 1:
                if (s == 1 and o[j] <= sl) or (s == -1 and o[j] >= sl):
                    exit_px, exit_idx, reason = o[j], j, 0
                    break
                if (s == 1 and o[j] >= tp) or (s == -1 and o[j] <= tp):
                    exit_px, exit_idx, reason = o[j], j, 1
                    break
            if (s == 1 and l[j] <= sl) or (s == -1 and h[j] >= sl):
                exit_px, exit_idx, reason = sl, j, 0
                break
            if (s == 1 and h[j] >= tp) or (s == -1 and l[j] <= tp):
                exit_px, exit_idx, reason = tp, j, 1
                break
        if execution:
            side = "LONG" if s == 1 else "SHORT"
            q = float(qtys[t]) if qtys is not None else 1.0
            # Entry is at the next bar open; exit may occur intrabar.
            # In both cases, the current candle's final volume is not yet known.
            ev, xv = (vols[t], vols[max(0, exit_idx - 1)]) if vols is not None else (0.0, 0.0)
            epct, xpct = (vps[t + 1], vps[exit_idx]) if vps is not None else (0.0, 0.0)
            entry_fill, _ = fill_price(entry, side, q, ev, epct, exec_cfg, entry=True)
            exit_fill, _ = fill_price(exit_px, side, q, xv, xpct, exec_cfg, entry=False)
            risk_unit = q * abs(entry_fill - sl)
            if risk_unit <= 0 or s * (entry_fill - sl) <= 0:
                continue
            paid_fees = q * fee_rate * (entry_fill + exit_fill)
            paid_funding = 0.0
            if events:
                if ts is None:
                    raise ValueError("timestamps required for funding events")
                bar_ms = int(np.median(np.diff(ts))) if n > 1 else 0
                end_ts = int(ts[exit_idx]) + bar_ms
                def price_at(funding_ts):
                    k = max(0, min(n - 1, int(np.searchsorted(ts, funding_ts, side="right")) - 1))
                    return o[k]
                paid_funding = funding_cost(side, q, events, int(ts[t + 1]), end_ts, price_at)
            net = q * s * (exit_fill - entry_fill) - paid_fees - paid_funding
            r = net / risk_unit
            gross_raw = q * s * (exit_px - entry)
            gross_filled = q * s * (exit_fill - entry_fill)
            slippage_cost = gross_raw - gross_filled
            diagnostics["risk_unit"].append(risk_unit)
            diagnostics["raw_entry"].append(entry)
            diagnostics["raw_exit"].append(exit_px)
            diagnostics["gross_pnl_raw"].append(gross_raw)
            diagnostics["gross_pnl_filled"].append(gross_filled)
            diagnostics["slippage_cost"].append(slippage_cost)
            diagnostics["gross_pnl_raw_R"].append(gross_raw / risk_unit)
            diagnostics["gross_pnl_filled_R"].append(gross_filled / risk_unit)
            diagnostics["slippage_R"].append(slippage_cost / risk_unit)
            diagnostics["fees_R"].append(paid_fees / risk_unit)
            diagnostics["funding_R"].append(paid_funding / risk_unit)
        else:
            entry_fill, exit_fill = entry, exit_px
            paid_fees, paid_funding = cfg.cost_pct * entry, 0.0
            r = s * (exit_px - entry) / sl_d - cfg.cost_pct * entry / sl_d
        t0s.append(t); exits.append(exit_idx); sd.append(s); rs.append(r); why.append(reason)
        entries.append(entry_fill); exit_fills.append(exit_fill); fee_costs.append(paid_fees); funding_costs.append(paid_funding)
    result = {"t0": np.array(t0s, dtype=int), "exit_idx": np.array(exits, dtype=int),
              "side": np.array(sd, dtype=int), "R": np.array(rs, dtype=float),
              "reason": np.array(why, dtype=int), "entry_fill": np.array(entries, dtype=float),
              "exit_fill": np.array(exit_fills, dtype=float), "fees": np.array(fee_costs, dtype=float),
              "funding": np.array(funding_costs, dtype=float)}
    if execution:
        result.update({name: np.asarray(values, dtype=float) for name, values in diagnostics.items()})
    return result
