"""Liquidation events from Binance's public `!forceOrder@arr` WebSocket stream.

IMPORTANT LIMITS (Binance behaviour): for each symbol the stream pushes at most ONE liquidation per
1000 ms (the latest). During a cascade the real volume is therefore UNDER-counted - treat totals as
a lower bound/sample, never as the exact liquidated amount. There is no public REST history, so a
history only exists from the day the collector started running.
"""
import asyncio
import json
import logging
import math

from .store import make_row

log = logging.getLogger(__name__)
DEFAULT_URL = "wss://fstream.binance.com/market/ws/!forceOrder@arr"


def _finite_number(value, field):
    """Parse a supplied numeric field without accepting bool, NaN, or infinity."""
    if isinstance(value, bool) or value is None:
        raise ValueError("invalid %s" % field)
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("non-finite %s" % field)
    return number


def parse_force_order(message):
    """Return a normalised event dict, or None for anything that is not a valid liquidation event.
    side SELL = a LONG position was liquidated (forced sell); BUY = a SHORT was liquidated."""
    try:
        if isinstance(message, (str, bytes)):
            message = json.loads(message)
        if isinstance(message, dict) and "data" in message:
            message = message["data"]
        if not isinstance(message, dict) or message.get("e") != "forceOrder":
            return None
        o = message["o"]
        if not isinstance(o, dict):
            return None
        side = o["S"]
        if side not in ("BUY", "SELL"):
            return None

        # Validate every supplied numeric representation, including fallback fields.
        # Otherwise malformed p/q values could be hidden by valid ap/z values.
        last_price = _finite_number(o["p"], "p")
        average_price = _finite_number(o["ap"], "ap")
        original_qty = _finite_number(o["q"], "q")
        filled_qty = _finite_number(o["z"], "z")
        price = average_price if average_price > 0 else last_price
        qty = filled_qty if filled_qty > 0 else original_qty

        raw_ts = o["T"]
        if isinstance(raw_ts, bool) or not str(raw_ts).isdigit():
            return None
        ts = int(raw_ts)
        if not (price > 0 and qty > 0 and ts > 0):
            return None
        symbol = o["s"]
        if not isinstance(symbol, str) or not symbol or not symbol.isascii() or not symbol.isalnum():
            return None
        notional = price * qty
        if not math.isfinite(notional):
            return None
        return {"symbol": symbol.upper(), "ts": ts, "side": side,
                "liquidated": "LONG" if side == "SELL" else "SHORT",
                "price": price, "qty": qty, "notional": notional}
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def summarize(events, start_ms, end_ms):
    """Notional liquidated per side inside [start_ms, end_ms] (a lower bound, see module docstring)."""
    out = {"long_notional": 0.0, "short_notional": 0.0, "events": 0}
    for e in events:
        if start_ms <= e["ts"] <= end_ms:
            out["long_notional" if e["liquidated"] == "LONG" else "short_notional"] += e["notional"]
            out["events"] += 1
    return out


async def run_stream(on_event, url=DEFAULT_URL, connect=None, stop=None, max_backoff=60.0, sleep=asyncio.sleep):
    """Reconnecting consumer. `on_event(event)` may be sync or async. Stops when `stop` (asyncio.Event) is set.
    `connect` defaults to websockets.connect (imported lazily so the package works without it)."""
    if connect is None:
        import websockets
        connect = websockets.connect
    stop = stop or asyncio.Event()
    delay = 1.0
    while not stop.is_set():
        try:
            async with connect(url) as ws:
                delay = 1.0
                async for raw in ws:
                    event = parse_force_order(raw)
                    if event is not None:
                        result = on_event(event)
                        if asyncio.iscoroutine(result):
                            await result
                    if stop.is_set():
                        return
        except Exception as exc:
            log.warning("liquidation stream dropped: %s", exc)
        if stop.is_set():
            return
        await sleep(delay)
        delay = min(delay * 2, max_backoff)


def to_row(event, received_ms):
    """Store row for a liquidation event (live: available only once we received it)."""
    uid = "%s:%s:%s" % (event["side"], event["qty"], event["price"])
    return make_row("liq", event["symbol"], event["ts"],
                    {k: event[k] for k in ("side", "liquidated", "price", "qty", "notional")},
                    uid=uid, fetched_at=received_ms)
