"""Hardened RSS parsing shared by the news and sentiment filters.

The standard-library XML parser expands internal entities, so a hostile or compromised feed could ship a
"billion laughs" document that exhausts memory. Legitimate RSS never needs a DTD or entity declaration, so a
document that contains one is rejected before it reaches the parser, and oversized bodies are rejected too.
"""
import re
import xml.etree.ElementTree as ET

MAX_FEED_CHARS = 2_000_000
_DTD = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)", re.IGNORECASE)


def parse_rss(data):
    """Parse an RSS/Atom document (str or bytes); raise ValueError for anything unsafe or malformed."""
    if isinstance(data, (bytes, bytearray)):
        data = bytes(data)
        if len(data) > MAX_FEED_CHARS:
            raise ValueError("RSS feed too large")
        if b"\x00" in data:
            # UTF-16/32 would hide an ASCII "<!DOCTYPE" from the check below; real feeds are UTF-8.
            raise ValueError("unsupported RSS encoding")
        probe = data.decode("utf-8", "ignore")
    elif isinstance(data, str):
        if len(data) > MAX_FEED_CHARS:
            raise ValueError("RSS feed too large")
        probe = data
    else:
        raise ValueError("RSS feed must be text or bytes")
    if _DTD.search(probe):
        raise ValueError("RSS feed contains a DTD/entity declaration")
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise ValueError(f"malformed RSS: {exc}") from None
