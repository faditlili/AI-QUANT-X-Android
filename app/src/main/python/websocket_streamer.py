"""Binance Futures all-market ticker stream (public). Prices carry a timestamp so a dead stream
can never feed stale prices into stop-loss or entry decisions."""
import asyncio
import inspect
import json
import logging
import math
import time

import config

try:
    import websockets
except ImportError:           # the engine then runs on REST prices only
    websockets = None

log = logging.getLogger(__name__)

PING_INTERVAL_SECONDS = 20
PING_TIMEOUT_SECONDS = 20
RECONNECT_MIN_DELAY = 1.0
RECONNECT_MAX_DELAY = 60.0

live_prices = {}    # {"BTCUSDT": (price, monotonic_timestamp)}
stream_state = {"connected": False, "last_message": 0.0}

MAX_TICK_JUMP = 2.0          # a tick beyond 2x / below 0.5x of the previous one is treated as a glitch...
JUMP_FRESH_SECONDS = 300     # ...unless the previous price is old (e.g. after a reconnect)
_suspect = {}                # symbol -> first out-of-band price waiting for a confirming tick


def _plausible(symbol, price, now):
    """Reject a single absurd print (e.g. 1e300 or a 10x spike): it would instantly trigger stops/targets for every
    position on that symbol. A jump is believed only when a second, similar tick confirms it."""
    prev = live_prices.get(symbol)
    if prev is None or now - prev[1] > JUMP_FRESH_SECONDS:
        _suspect.pop(symbol, None)
        return True
    if 1.0 / MAX_TICK_JUMP <= price / prev[0] <= MAX_TICK_JUMP:
        _suspect.pop(symbol, None)
        return True
    pending = _suspect.get(symbol)
    if pending and 0.9 <= price / pending <= 1.1:
        _suspect.pop(symbol, None)
        return True
    _suspect[symbol] = price
    log.warning("Ignoring implausible tick %s %.8g (previous %.8g); waiting for confirmation", symbol, price, prev[0])
    return False


# Low/high of the plausible ticks seen since the last drain, for symbols that currently have an open position.
# The stop monitor polls every few seconds; without this a wick that crosses a stop and comes back between two
# polls would never be seen (bt2 evaluates every bar's high/low, so paper trading would be kinder than the backtest).
_ranges = {}                 # symbol -> [low, high] (None until the first tick after tracking starts)


def track_price_range(symbol):
    """Start recording a fresh range for `symbol` (no effect on one that is already being recorded)."""
    _ranges.setdefault(str(symbol).upper(), [None, None])


def restart_price_range(symbol):
    """Discard ticks seen so far: used when a position opens, because earlier ticks predate it."""
    _ranges[str(symbol).upper()] = [None, None]


def sync_price_ranges(symbols):
    """Record exactly `symbols` (those with open positions); forget every other symbol."""
    wanted = {str(s).upper() for s in symbols}
    for symbol in list(_ranges):
        if symbol not in wanted:
            _ranges.pop(symbol, None)
    for symbol in wanted:
        _ranges.setdefault(symbol, [None, None])


def drain_price_range(symbol):
    """Return (low, high) seen since the previous drain and start a new window; (None, None) if nothing yet."""
    entry = _ranges.get(str(symbol).upper())
    if entry is None:
        return None, None
    low, high = entry
    entry[0] = entry[1] = None
    return low, high


def get_live_price(symbol, max_age=None):
    """Latest streamed price, or None if unknown OR older than PRICE_MAX_AGE_SECONDS."""
    if not symbol:
        return None
    item = live_prices.get(str(symbol).upper())
    if not item:
        return None
    price, ts = item
    max_age = config.PRICE_MAX_AGE_SECONDS if max_age is None else max_age
    if time.monotonic() - ts > max_age:
        return None
    return price


async def _call_callback(callback, symbol, price):
    try:
        result = callback(symbol, price)
        if inspect.isawaitable(result):
            await result
    except Exception as error:
        log.warning("WS callback error: %s", error)


async def _handle_message(raw_message, callback):
    try:
        data = json.loads(raw_message)
    except (ValueError, TypeError):
        return
    if isinstance(data, dict) and isinstance(data.get("data"), (dict, list)):
        # Binance combined streams wrap the raw event as {"stream": ..., "data": ...}.
        data = data["data"]
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        return
    now = time.monotonic()
    stream_state["last_message"] = now
    for ticker in data:
        try:
            symbol, raw_price = ticker["s"], ticker["c"]
            # JSON booleans coerce to 0/1 in Python; neither is a valid exchange price.
            # Validate the symbol before using it as a dict key (_plausible accesses live_prices).
            if not isinstance(symbol, str) or not symbol or isinstance(raw_price, bool):
                continue
            price = float(raw_price)
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if not math.isfinite(price) or price <= 0:
            continue
        if not _plausible(symbol, price, now):
            continue
        live_prices[symbol] = (price, now)
        window = _ranges.get(symbol)
        if window is not None:
            window[0] = price if window[0] is None else min(window[0], price)
            window[1] = price if window[1] is None else max(window[1], price)
        if callback is not None:
            await _call_callback(callback, symbol, price)


async def start_price_stream(callback=None):
    """Keep live_prices updated; reconnect with exponential backoff. Runs until cancelled."""
    if websockets is None:
        log.warning("websockets package missing: using REST prices only")
        return
    delay = RECONNECT_MIN_DELAY
    while True:
        try:
            async with websockets.connect(config.WS_URL, ping_interval=PING_INTERVAL_SECONDS,
                                          ping_timeout=PING_TIMEOUT_SECONDS, close_timeout=5) as connection:
                stream_state["connected"] = True
                log.info("WS connected")
                async for raw_message in connection:
                    delay = RECONNECT_MIN_DELAY
                    await _handle_message(raw_message, callback)
            log.warning("WS closed by server")
        except asyncio.CancelledError:
            stream_state["connected"] = False
            raise
        except Exception as error:
            log.warning("WS error: %s", error)
        stream_state["connected"] = False
        await asyncio.sleep(delay)
        delay = min(delay * 2.0, RECONNECT_MAX_DELAY)
