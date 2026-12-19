"""Read-only, bounded health ledger for validated market-data series."""
from __future__ import annotations

import time
from collections import OrderedDict


class DataIntegritySentinel:
    """Track observed candle-series health without fetching or mutating market data."""

    def __init__(self, max_series=2000):
        if isinstance(max_series, bool) or int(max_series) < 1:
            raise ValueError("max_series must be a positive integer")
        self.max_series = int(max_series)
        self._series = OrderedDict()

    @staticmethod
    def _key(source, symbol, interval):
        if source not in ("spot", "futures"):
            raise ValueError("source must be spot or futures")
        if not all(isinstance(x, str) and x for x in (symbol, interval)):
            raise ValueError("symbol and interval are required")
        return source, symbol.upper(), interval

    def record_success(self, source, symbol, interval, quality, interval_ms, now_ms=None):
        key = self._key(source, symbol, interval)
        if not isinstance(quality, dict) or quality.get("status") not in ("VALID", "PARTIAL", "STALE", "INVALID", "MISSING"):
            raise ValueError("invalid data-quality result")
        now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
        item = self._series.pop(key, {})
        item.update({
            "source": key[0], "symbol": key[1], "interval": key[2],
            "last_checked_ms": now_ms, "last_observed_ms": now_ms,
            "last_success_ms": now_ms if quality["status"] == "VALID" else item.get("last_success_ms"),
            "interval_ms": int(interval_ms), "quality_status": quality["status"],
            "quality_reasons": list(quality.get("reasons") or []),
            "rows": int(quality.get("rows") or 0),
            "missing_candles": int(quality.get("missing_candles") or 0),
            "consecutive_failures": 0, "last_error_type": None,
        })
        self._series[key] = item
        self._trim()
        return self._health(item, now_ms)

    def record_failure(self, source, symbol, interval, error, now_ms=None):
        key = self._key(source, symbol, interval)
        now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
        item = self._series.pop(key, {
            "source": key[0], "symbol": key[1], "interval": key[2],
            "last_success_ms": None, "interval_ms": None, "quality_status": None,
            "quality_reasons": [], "rows": 0, "missing_candles": 0,
            "consecutive_failures": 0,
        })
        item["last_checked_ms"] = now_ms
        item["consecutive_failures"] = int(item.get("consecutive_failures", 0)) + 1
        item["last_error_type"] = type(error).__name__ if isinstance(error, BaseException) else str(error)
        self._series[key] = item
        self._trim()
        return self._health(item, now_ms)

    @staticmethod
    def _health(item, now_ms):
        last = item.get("last_success_ms")
        age = None if last is None else max(0, now_ms - last)
        status = item.get("quality_status")
        if status == "INVALID":
            health = "INVALID"
        elif status in ("PARTIAL", "STALE"):
            health = "DEGRADED"
        elif last is None or status in (None, "MISSING"):
            health = "UNKNOWN"
        elif item.get("consecutive_failures", 0):
            health = "DEGRADED" if age <= 2 * (item.get("interval_ms") or 0) else "UNKNOWN"
        elif age > 2 * (item.get("interval_ms") or 0):
            health = "DEGRADED"
        else:
            health = "HEALTHY"
        return {
            "health": health, "age_ms": age,
            "consecutive_failures": int(item.get("consecutive_failures", 0)),
            "last_error_type": item.get("last_error_type"),
            "quality_status": status,
            "reasons": list(item.get("quality_reasons") or []),
        }

    def snapshot(self, now_ms=None):
        now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
        items = []
        counts = {name: 0 for name in ("HEALTHY", "DEGRADED", "INVALID", "UNKNOWN")}
        for item in self._series.values():
            health = self._health(item, now_ms)
            counts[health["health"]] += 1
            items.append({
                "source": item["source"], "symbol": item["symbol"], "interval": item["interval"],
                **health, "rows": item.get("rows", 0),
                "missing_candles": item.get("missing_candles", 0),
                "last_success_ms": item.get("last_success_ms"),
                "last_observed_ms": item.get("last_observed_ms"),
            })
        if counts["INVALID"]:
            overall = "INVALID"
        elif counts["DEGRADED"]:
            overall = "DEGRADED"
        elif counts["UNKNOWN"]:
            overall = "UNKNOWN"
        elif items:
            overall = "HEALTHY"
        else:
            overall = "UNKNOWN"
        return {"status": overall, "scope": "observed_series_only", "observed_series": len(items), "counts": counts, "series": items}

    def _trim(self):
        while len(self._series) > self.max_series:
            self._series.popitem(last=False)
