"""Order-book imbalance from the SAME market (spot/futures) as the trade being analysed."""
import logging
import math

from market_data import ApiCooldown

log = logging.getLogger(__name__)

DEPTH_LIMIT = 50
WALL_RANGE_PCT = 0.01
STRONG_THRESHOLD = 0.60
WEAK_THRESHOLD = 0.40


def _strength_label(ratio):
    if ratio >= STRONG_THRESHOLD:
        return "STRONG"
    if ratio <= WEAK_THRESHOLD:
        return "WEAK"
    return "NEUTRAL"


def _valid_levels(levels):
    """Parse [price, quantity] levels, rejecting malformed or non-finite data."""
    if not isinstance(levels, (list, tuple)):
        return None
    parsed = []
    for level in levels:
        if not isinstance(level, (list, tuple)) or len(level) != 2:
            return None
        price, quantity = level
        # bool is an int subclass, but is never a meaningful market-data number.
        if isinstance(price, bool) or isinstance(quantity, bool):
            return None
        try:
            price, quantity = float(price), float(quantity)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(price) or not math.isfinite(quantity):
            return None
        if price <= 0 or quantity < 0:
            return None
        parsed.append((price, quantity))
    return parsed


def calculate_liquidity_walls(order_book):
    """Bid/ask volume within 1% of mid price and imbalance ratio.

    Returns None for malformed, crossed, or numerically unsafe books. A bad
    level invalidates the whole snapshot rather than silently biasing depth.
    """
    if not isinstance(order_book, dict):
        return None
    bids = _valid_levels(order_book.get("bids"))
    asks = _valid_levels(order_book.get("asks"))
    if not bids or not asks:
        return None

    best_bid = max(p for p, _ in bids)
    best_ask = min(p for p, _ in asks)
    if best_bid >= best_ask:  # crossed or locked book
        return None

    # This form avoids overflowing when two large finite prices are added.
    mid = best_bid + (best_ask - best_bid) / 2.0
    if not math.isfinite(mid) or mid <= 0:
        return None

    try:
        bid_volume = math.fsum(q for p, q in bids if p >= mid * (1.0 - WALL_RANGE_PCT))
        ask_volume = math.fsum(q for p, q in asks if p <= mid * (1.0 + WALL_RANGE_PCT))
        total = math.fsum((bid_volume, ask_volume))
    except (OverflowError, ValueError):
        return None

    if not all(math.isfinite(v) for v in (bid_volume, ask_volume, total)) or total <= 0:
        return None
    ratio = bid_volume / total
    if not math.isfinite(ratio) or not 0.0 <= ratio <= 1.0:
        return None

    return {"bid_volume": bid_volume, "ask_volume": ask_volume, "imbalance_ratio": ratio}


async def get_order_book_imbalance(symbol, market, source="futures"):
    """Return imbalance and strength labels, or None when unavailable.

    None means "no opinion": it is NOT converted into a neutral 0.5 reading.
    """
    try:
        book = await market.get_depth(symbol, source, DEPTH_LIMIT)
        walls = calculate_liquidity_walls(book)
    except ApiCooldown:
        # A rate-limit cooldown is control flow, not an ordinary missing book.
        raise
    except Exception as exc:
        log.debug("Order book unavailable %s/%s: %s", source, symbol, exc)
        return None
    if walls is None:
        return None
    ratio = walls["imbalance_ratio"]
    return {"imbalance_ratio": round(ratio, 4), "support_strength": _strength_label(ratio),
            "resistance_strength": _strength_label(1.0 - ratio)}
