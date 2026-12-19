"""Dynamic watch-list from the shared Binance Futures market-data client."""
import logging
import math
import re

import config

log = logging.getLogger(__name__)

MIN_QUOTE_VOLUME = 50000000.0
MIN_ABS_CHANGE_PERCENT = 3.0
TOP_COUNT = 50
_SYMBOL_RE = re.compile(r"[A-Z0-9]{1,25}USDT\Z")


def _candidate(symbol, ticker=None):
    """Return (quote volume, symbol) for a valid ticker.

    Accept the legacy one-argument Binance record shape for internal callers/tests,
    while the scanner itself consumes normalized records from MarketData.
    """
    if ticker is None:
        ticker = symbol
        if not isinstance(ticker, dict):
            return None
        symbol = ticker.get("symbol")
        raw_volume = ticker.get("quoteVolume")
        raw_change = ticker.get("priceChangePercent")
    else:
        raw_volume = ticker.get("quote_volume") if isinstance(ticker, dict) else None
        raw_change = ticker.get("change_percent") if isinstance(ticker, dict) else None
    if not isinstance(symbol, str) or not _SYMBOL_RE.fullmatch(symbol):
        return None
    if any(keyword in symbol for keyword in config.EXCLUDED_KEYWORDS):
        return None
    if not isinstance(ticker, dict):
        return None
    if isinstance(raw_volume, bool) or isinstance(raw_change, bool):
        return None
    try:
        volume, change = float(raw_volume), float(raw_change)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(volume) or not math.isfinite(change):
        return None
    if volume <= MIN_QUOTE_VOLUME or abs(change) <= MIN_ABS_CHANGE_PERCENT:
        return None
    return volume, symbol


async def get_top_symbols(market=None):
    """Return the most liquid, volatile USDT perpetuals from the shared market client.

    The MarketData client owns the HTTP session, request semaphore/budget, retry policy,
    cooldown and short-lived ticker cache. Returning None keeps the caller's current list
    when the snapshot is unavailable or no symbols pass the filters. ApiCooldown is allowed
    to propagate so the engine stops issuing further market requests for that scan pass.
    """
    if market is None or not callable(getattr(market, "get_tickers_24h", None)):
        log.warning("Symbol scanner: shared market client unavailable; keeping the current list")
        return None
    tickers = await market.get_tickers_24h("futures")
    if not isinstance(tickers, dict):
        log.warning("Symbol scanner: invalid ticker snapshot; keeping the current list")
        return None
    candidates = []
    for symbol, ticker in tickers.items():
        candidate = _candidate(symbol, ticker)
        if candidate is not None:
            candidates.append(candidate)
    if not candidates:
        log.info("Symbol scanner: nothing passed the filters; keeping the current list")
        return None
    candidates.sort(reverse=True)
    return [symbol for _, symbol in candidates[:TOP_COUNT]]
