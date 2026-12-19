"""Virtual fills only. Scale-out, trailing stops, liquidation and funding for the paper portfolio."""
import json
import logging
import time

import accounting
import config
from timestamp_utils import integer_vector
from trade_management import next_stop, breakeven_stop

log = logging.getLogger(__name__)


def _meta(pos):
    raw = pos.get("metadata")
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}


def _valid_price(value):
    """Float price, or None when absent or not a finite positive number (booleans are rejected too)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if accounting.is_valid_price(number) else None


def _iso_ms(iso):
    from datetime import datetime, timezone
    try:
        d = datetime.fromisoformat(iso)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return int(d.timestamp() * 1000)
    except (TypeError, ValueError):
        return None


class PaperTrader:
    def __init__(self, database, risk_manager=None):
        from risk_manager import RiskManager
        self.db = database
        self.risk = risk_manager or RiskManager(database)
        self.events = []   # partial closes / liquidations, drained by the engine for notifications

    def drain_events(self):
        out, self.events = self.events, []
        return out

    # ------------------------------------------------------------------ open
    def open_position(self, symbol, price, atr, side="LONG", source="futures", metadata=None,
                      stop_mult=None, rr=None, strategy=None, rules=None, symbol_volume=None):
        if not accounting.is_valid_symbol(symbol):
            return {"success": False, "reason": "Invalid symbol"}
        if isinstance(price, bool) or isinstance(atr, bool):
            return {"success": False, "reason": "Invalid price or ATR"}
        try:
            price, atr = float(price), float(atr)
        except (TypeError, ValueError, OverflowError):
            return {"success": False, "reason": "Invalid price or ATR"}
        # The lock makes size -> validate -> reserve one unit; the DB re-validates inside its own
        # BEGIN IMMEDIATE transaction, so even a second connection/process cannot overshoot the limits.
        with self.db.lock:
            sized, reason = self.risk.calculate_position_size(symbol, source, side, price, atr, stop_mult, rr,
                                                              strategy or "trend", rules, symbol_volume=symbol_volume)
            if not sized:
                return {"success": False, "reason": reason}
            meta = {**(metadata or {}), "strategy": strategy}
            if rules:
                meta["rules"] = {k: rules.get(k) for k in ("step", "min_qty", "min_notional", "tick")}
            data = {"symbol": symbol, "source": source, "side": side, "quantity": sized["quantity"],
                    "entry_price": sized["entry_price"], "stop_price": sized["stop_price"],
                    "target_price": sized["target_price"], "margin_used": sized["margin_used"],
                    "risk_amount": sized["risk_amount"], "initial_risk": sized["initial_risk"],
                    "opening_fee": sized["opening_fee"], "initial_stop": sized["stop_price"],
                    "strategy": strategy, "metadata": meta, "leverage": sized["leverage"],
                    "liquidation_price": sized["liquidation_price"]}
            try:
                return {"success": True, "position": self.db.create_position(data)}
            except ValueError as exc:
                return {"success": False, "reason": str(exc)}

    # ------------------------------------------------------------------ close
    def close_position(self, pid, price, reason="MANUAL", raw_exit=False, symbol_volume=None):
        """Close at `price` (+ adverse slippage unless raw_exit, used for liquidation fills). `symbol_volume`
        scales that slippage to the symbol's own liquidity, same as open_position()."""
        pos = self.db.get_position(pid)
        if not pos or pos["status"] != "OPEN":
            return None
        if isinstance(price, bool):
            log.warning("Refusing to close %s at boolean price %r", pid, price)
            return None
        try:
            price = float(price)
        except (TypeError, ValueError, OverflowError):
            log.warning("Refusing to close %s at invalid price %r", pid, price)
            return None
        if not accounting.is_valid_price(price):
            log.warning("Refusing to close %s at invalid price %r", pid, price)
            return None
        slippage_bps = accounting.liquidity_slippage_bps(symbol_volume)
        exit_price = price if raw_exit else accounting.exit_fill(price, pos["side"], slippage_bps)
        # Let SQLite calculate the fee from the quantity currently stored inside its
        # write transaction; the position may have been partially closed by another
        # Database connection since this method read its snapshot.
        row = self.db.close_position(pid, exit_price, reason,
                                     fee_rate=config.fee_rate(pos["source"]))
        lock_min = getattr(config, "PAIR_LOCK_AFTER_STOPLOSS_MIN", 0)
        if row and reason == "STOP_LOSS" and lock_min > 0:
            self.db.set_state(f"lock:{pos['symbol']}", time.time() + lock_min * 60)
        return row

    # ------------------------------------------------------------------ monitoring
    def _scale_out(self, pos, price, symbol_volume=None):
        sign = accounting.side_sign(pos["side"])
        unit_r = abs(pos["entry_price"] - (pos["initial_stop"] or pos["stop_price"]))
        if unit_r <= 0 or (price - pos["entry_price"]) * sign / unit_r < config.SCALE_OUT_R:
            return pos
        qty = pos["quantity"] * config.SCALE_OUT_PCT
        rules = _meta(pos).get("rules") or {}
        qty = accounting.floor_to_step(qty, rules.get("step"))
        if qty <= 0 or qty >= pos["quantity"] or qty < (rules.get("min_qty") or 0):
            return pos
        if qty * price < max(config.MIN_NOTIONAL_USDT, rules.get("min_notional") or 0):
            return pos
        exit_price = accounting.exit_fill(price, pos["side"], accounting.liquidity_slippage_bps(symbol_volume))
        updated = self.db.partial_close(
            pos["id"], exit_price, qty, f"SCALE_OUT_{config.SCALE_OUT_R}R",
            fee_rate=config.fee_rate(pos["source"]))
        if not updated:
            return pos
        be = breakeven_stop(updated["side"], updated["entry_price"], config.fee_rate(updated["source"]))
        self.db.update_stop(updated["id"], be)
        updated = self.db.get_position(updated["id"])
        self.events.append({"type": "SCALE_OUT", "position": updated, "price": exit_price, "quantity": qty})
        return updated

    def update_market_prices(self, prices, source=None):
        """`prices[symbol]` may optionally carry "quote_volume" (24h USDT volume) to scale exit slippage to that
        symbol's own liquidity; omitted or invalid falls back to the flat configured default. It may also carry
        "low"/"high": the price extremes seen since the previous poll, so a wick between two polls still triggers
        stops, targets and liquidations."""
        closed = []
        for pos in self.db.get_open_positions():
            if source and pos["source"] != source:
                continue
            item = prices.get(pos["symbol"])
            if not item:
                continue
            raw_price = item.get("last_price", 0)
            if isinstance(raw_price, bool):
                continue
            try:
                price = float(raw_price)
            except (TypeError, ValueError, OverflowError):
                continue
            if not accounting.is_valid_price(price):
                continue
            symbol_volume = item.get("quote_volume")
            self.db.mark_position(pos["id"], price)
            long_ = pos["side"] == "LONG"
            liq = pos.get("liquidation_price")
            initial = pos.get("initial_stop") or pos["stop_price"]
            moved = abs(pos["stop_price"] - initial) > 1e-12

            # The range seen since the previous poll always contains the polled price itself. Without extremes
            # (REST-only prices, spot) low == high == price and the behaviour is exactly the single-price one.
            low, high = _valid_price(item.get("low")), _valid_price(item.get("high"))
            lo = price if low is None else min(price, low)
            hi = price if high is None else max(price, high)
            adverse = lo if long_ else hi
            favorable = hi if long_ else lo

            # 1) exits are evaluated against the stop that was in force BEFORE this tick
            # Liquidation stays on the polled price: the stop always sits on the safe side of the liquidation level
            # (sizing rejects anything else), so a wick that reaches liquidation would have hit the stop first.
            if pos["source"] == "futures" and liq and ((long_ and price <= liq) or (not long_ and price >= liq)):
                row = self.close_position(pos["id"], liq, "LIQUIDATION", raw_exit=True)   # raw_exit: no slippage applied anyway
                if row:
                    closed.append(row)
                continue
            stop = pos["stop_price"]
            hit, exit_ref = None, price
            if (long_ and adverse <= stop) or (not long_ and adverse >= stop):
                # Stop first when stop and target were both touched in one window (same pessimistic order as bt2).
                # A stop is a market order: if the price is still beyond it, fill at the observed (worse) price; if the
                # wick already came back, the stop was triggered at its own level.
                hit = "TRAILING_STOP" if moved else "STOP_LOSS"
                exit_ref = min(price, stop) if long_ else max(price, stop)
            elif (long_ and favorable >= pos["target_price"]) or (not long_ and favorable <= pos["target_price"]):
                # A take-profit is a resting order: it fills at its own price, not at whatever the last poll saw
                # beyond it (bt2 does the same).
                hit, exit_ref = "TAKE_PROFIT", pos["target_price"]
            if hit:
                row = self.close_position(pos["id"], exit_ref, hit, symbol_volume=symbol_volume)
                if row:
                    closed.append(row)
                continue

            # 2) partial profit, then ratchet the stop
            if config.SCALE_OUT_ENABLED and not pos.get("scale_out_done"):
                pos = self._scale_out(pos, price, symbol_volume=symbol_volume)
            new_stop = next_stop(pos["side"], pos["entry_price"], pos.get("initial_stop"), pos["stop_price"], price,
                                 fee=config.fee_rate(pos["source"]))
            if abs(new_stop - pos["stop_price"]) > 1e-12:
                self.db.update_stop(pos["id"], new_stop)
        return closed

    # ------------------------------------------------------------------ futures funding
    def apply_funding(self, pid, rate, funding_time_ms, mark_price=None):
        """Settle one funding event. Idempotent per (position, funding_time_ms)."""
        pos = self.db.get_position(pid)
        if not pos or pos["status"] != "OPEN" or pos["source"] != "futures" or not config.FUNDING_ENABLED:
            return None
        if not accounting.is_valid_number(rate):
            return None
        try:
            # Preserve the exchange event's exact millisecond key; truncation can
            # collide with a different settlement and defeat idempotency.
            funding_time_ms = int(integer_vector([funding_time_ms], "funding_time_ms", positive=True)[0])
        except (TypeError, ValueError, OverflowError):
            return None
        opened_ms = (_iso_ms(pos["opened_at"]) or 0)
        if funding_time_ms <= opened_ms:
            return None
        if mark_price is not None and not accounting.is_valid_price(mark_price):
            return None
        # Compute notional inside Database.apply_funding's BEGIN IMMEDIATE transaction.
        # The position may be partially closed after this lightweight eligibility read.
        return self.db.apply_funding(
            pid, note=f"rate={rate} t={funding_time_ms}", event_time_ms=funding_time_ms,
            funding_rate=float(rate), mark_price=mark_price)

    def get_open_positions(self):
        return self.db.get_open_positions()
