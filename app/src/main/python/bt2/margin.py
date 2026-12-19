"""Isolated-margin maintenance tiers and liquidation, derived from first principles (no exchange constants assumed).

Maintenance margin for notional N: MM(N) = N * mmr(tier) - cum(tier).
Isolated margin balance at mark m: MB = WB + side * qty * (m - entry).
Liquidation occurs when MB <= MM(qty * m).

REAL tier tables must be supplied by the operator. The default is one flat tier using
the Legacy MAINTENANCE_MARGIN_RATE; it is a simulation assumption, not a verified
Binance symbol-specific maintenance schedule.
"""
import math
from dataclasses import dataclass

import accounting
import config


@dataclass(frozen=True)
class Tier:
    cap: float
    mmr: float
    cum: float = 0.0


def _finite_real(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)))


class MarginTable:
    def __init__(self, tiers):
        supplied = list(tiers)
        if not supplied:
            raise ValueError("at least one tier required")
        if any(not isinstance(t, Tier) for t in supplied):
            raise ValueError("all margin tiers must be Tier instances")
        for t in supplied:
            cap_ok = (isinstance(t.cap, (int, float)) and not isinstance(t.cap, bool)
                      and (math.isfinite(float(t.cap)) or t.cap == math.inf))
            if (not cap_ok or t.cap <= 0 or not _finite_real(t.mmr)
                    or not 0 <= t.mmr < 0.5 or not _finite_real(t.cum) or t.cum < 0):
                raise ValueError("invalid tier %r" % (t,))
        ts = sorted(supplied, key=lambda t: t.cap)
        if ts[-1].cap != math.inf:
            raise ValueError("the last tier must have cap=inf")
        if any(not math.isfinite(float(t.cap)) for t in ts[:-1]):
            raise ValueError("only the final tier may have cap=inf")
        if any(a.cap == b.cap for a, b in zip(ts, ts[1:])):
            raise ValueError("tier caps must be unique")
        for a, b in zip(ts, ts[1:]):
            lo, hi = a.cap * a.mmr - a.cum, a.cap * b.mmr - b.cum
            if abs(lo - hi) > 1e-6 * max(1.0, abs(lo), abs(hi)):
                raise ValueError(
                    "tiers %r -> %r are not continuous at notional %s (%.6f vs %.6f)"
                    % (a, b, a.cap, lo, hi)
                )
        self.tiers = ts

    @classmethod
    def flat(cls, mmr=None):
        value = config.MAINTENANCE_MARGIN_RATE if mmr is None else mmr
        return cls([Tier(math.inf, value, 0.0)])

    def tier(self, notional):
        if not _finite_real(notional) or notional < 0:
            raise ValueError("notional must be finite and non-negative")
        for t in self.tiers:
            if notional <= t.cap:
                return t
        return self.tiers[-1]

    def maintenance(self, notional):
        t = self.tier(notional)
        return max(0.0, notional * t.mmr - t.cum)


def _validate_position(qty, entry, wallet_balance, mark=None):
    if not _finite_real(qty) or qty <= 0:
        raise ValueError("qty must be finite and positive")
    if not _finite_real(entry) or entry <= 0:
        raise ValueError("entry must be finite and positive")
    if not _finite_real(wallet_balance) or wallet_balance < 0:
        raise ValueError("wallet_balance must be finite and non-negative")
    if mark is not None and (not _finite_real(mark) or mark <= 0):
        raise ValueError("mark must be finite and positive")


def is_liquidated(side, qty, entry, wallet_balance, mark, table):
    s = accounting.side_sign(side)
    _validate_position(qty, entry, wallet_balance, mark)
    if not isinstance(table, MarginTable):
        raise ValueError("table must be a MarginTable")
    margin_balance = wallet_balance + s * qty * (mark - entry)
    return margin_balance <= table.maintenance(qty * mark)


def liquidation_price(side, qty, entry, wallet_balance, table, iterations=6):
    """Mark price at liquidation, re-selecting the maintenance tier at the resulting notional."""
    s = accounting.side_sign(side)
    _validate_position(qty, entry, wallet_balance)
    if not isinstance(table, MarginTable):
        raise ValueError("table must be a MarginTable")
    if isinstance(iterations, bool) or not isinstance(iterations, int) or iterations < 1:
        raise ValueError("iterations must be a positive integer")
    m = entry
    for _ in range(iterations):
        t = table.tier(qty * m)
        if s == 1:
            nm = (qty * entry - wallet_balance - t.cum) / (qty * (1 - t.mmr))
        else:
            nm = (wallet_balance + qty * entry + t.cum) / (qty * (1 + t.mmr))
        if not math.isfinite(nm):
            raise ValueError("liquidation price is not finite")
        if abs(nm - m) < 1e-12 * max(1.0, abs(m)):
            m = nm
            break
        m = nm
    return max(0.0, m)
