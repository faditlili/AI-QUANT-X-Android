"""Fill model. With the defaults (impact off, no participation cap) it reproduces the Legacy flat-slippage fills
EXACTLY (it calls the same accounting.entry_fill / exit_fill)."""
import math
from dataclasses import dataclass

import accounting
import config


@dataclass(frozen=True)
class ExecCfg:
    slippage_bps: float = None          # None -> Legacy config.SLIPPAGE_BPS
    fee: float = None                   # None -> Legacy fee schedule for the market
    impact_coeff: float = 0.0           # square-root-law coefficient; 0 = off. ASSUMPTION when > 0, not calibrated.
    max_participation: float = None     # max fraction of a bar's volume one order may take; None = unlimited


def base_slippage_bps(cfg):
    return config.SLIPPAGE_BPS if cfg.slippage_bps is None else cfg.slippage_bps


def impact_bps(qty, bar_volume, vol_pct, coeff):
    """Square-root impact: coeff * bar volatility (bps) * sqrt(participation). Participation capped at 100%."""
    if coeff <= 0 or qty <= 0:
        return 0.0
    part = 1.0 if not (bar_volume and bar_volume > 0) else min(qty / bar_volume, 1.0)
    return coeff * max(vol_pct, 0.0) * 10_000.0 * math.sqrt(part)


def total_slippage_bps(qty, bar_volume, vol_pct, cfg):
    return base_slippage_bps(cfg) + impact_bps(qty, bar_volume, vol_pct, cfg.impact_coeff)


def fill_price(raw, side, qty, bar_volume, vol_pct, cfg, entry=True):
    """Worse-than-raw fill for the trader (entry or exit). Returns (price, slippage_bps_used)."""
    bps = total_slippage_bps(qty, bar_volume, vol_pct, cfg)
    if not math.isfinite(bps) or bps < 0 or bps >= 10_000:
        raise ValueError("total slippage must be finite and in [0, 10000) bps")
    price = (accounting.entry_fill if entry else accounting.exit_fill)(raw, side, bps)
    if not math.isfinite(float(price)) or price <= 0:
        raise ValueError("execution fill price must be finite and positive")
    return price, bps


def fillable_qty(qty, bar_volume, cfg):
    """Partial-fill rule: an order cannot take more than max_participation of the bar's volume (remainder is cancelled)."""
    if cfg.max_participation is None:
        return qty
    if not (bar_volume and bar_volume > 0):
        return 0.0
    return min(qty, cfg.max_participation * bar_volume)


def bar_vol_pct(high, low, close, window=14):
    """Causal volatility proxy known before each bar opens; matches BT2's historical convention."""
    import numpy as np

    h, l, c = (np.asarray(x, dtype=float) for x in (high, low, close))
    if not (h.ndim == l.ndim == c.ndim == 1 and len(h) == len(l) == len(c)):
        raise ValueError("high, low and close must be aligned one-dimensional arrays")
    if window < 1 or not np.isfinite(h).all() or not np.isfinite(l).all() or not np.isfinite(c).all():
        raise ValueError("invalid OHLC volatility inputs")
    if np.any(c <= 0) or np.any(h < l):
        raise ValueError("invalid OHLC volatility prices")
    rng = (h - l) / c
    out = np.zeros(len(c), dtype=float)
    for i in range(1, len(c)):
        seg = rng[max(0, i - window):i]
        seg = seg[np.isfinite(seg)]
        out[i] = seg.mean() if len(seg) else 0.0
    return out
