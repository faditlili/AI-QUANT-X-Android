"""Public Binance market data only (no keys, no orders).

Rules followed by every method here:
* spot and futures are strictly separated: every call takes `source` and uses that market's URLs;
* a failed or incomplete request raises MarketDataError or returns None. It NEVER returns a made-up
  number (no fake 0.0 funding, no fake 50 fear&greed, no fake 50% breadth);
* only CLOSED candles are returned;
* results are cached briefly so one scan does not hammer the API.
"""
import asyncio
import collections
import contextlib
import contextvars
from contextlib import AsyncExitStack
import logging
import math
import re
import statistics
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import aiohttp
import pandas as pd

import config
from data_integrity import DataIntegritySentinel
from data_quality import assess
from timestamp_utils import integer_vector

log = logging.getLogger(__name__)


def _finite_float(value, name):
    """Parse an exchange numeric field without accepting JSON booleans or non-finite values."""
    if isinstance(value, bool):
        raise ValueError("%s must be numeric, not boolean" % name)
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("%s must be numeric" % name) from exc
    if not math.isfinite(number):
        raise ValueError("%s must be finite" % name)
    return number


_SYMBOL_RE = re.compile(r"^[A-Z0-9]{3,20}$")
_INTERVALS = ("1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d")
_INTERVAL_MS = {"1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000,
                "30m": 1_800_000, "1h": 3_600_000, "2h": 7_200_000,
                "4h": 14_400_000, "6h": 21_600_000, "8h": 28_800_000,
                "12h": 43_200_000, "1d": 86_400_000}


class MarketDataError(RuntimeError):
    pass


class ApiCooldown(MarketDataError):
    """The exchange rate-limited us (or a cooldown is active): callers must stop sending requests for now."""


class InsufficientCandlesError(MarketDataError):
    """A newly listed market has not accumulated the required closed-candle history yet."""

    def __init__(self, source, symbol, interval, raw_count, closed_count, required, retry_at, reason):
        self.source, self.symbol, self.interval = source, symbol, interval
        self.raw_count = int(raw_count)
        self.closed_count = None if closed_count is None else int(closed_count)
        self.required, self.retry_at = int(required), float(retry_at)
        super().__init__(reason)


def _consume_task_exception(task):
    """Retrieve failures from shielded fetches whose original waiters were cancelled.

    Calling exception() marks the failure as observed without changing the result
    delivered to any caller that is still awaiting the task.
    """
    if not task.cancelled():
        task.exception()


def _check_symbol(symbol):
    if not isinstance(symbol, str):
        raise ValueError(f"Invalid symbol {symbol!r}")
    s = symbol.upper()
    if not _SYMBOL_RE.fullmatch(s):
        raise ValueError(f"Invalid symbol {symbol!r}")
    return s


def _positive_int(value, name):
    """Require an exact positive int64 value without bool/float truncation."""
    try:
        return int(integer_vector([value], name, positive=True)[0])
    except ValueError as exc:
        raise ValueError("%s must be a positive exact int64 integer" % name) from exc


def _nonnegative_int(value, name):
    """Require an exact non-negative int64 value without bool/float truncation."""
    try:
        return int(integer_vector([value], name)[0])
    except ValueError as exc:
        raise ValueError("%s must be a non-negative exact int64 integer" % name) from exc


# Dashboard (UI) reads run in their own small request lane so they never queue behind the
# scanner's klines in the shared MAX_CONCURRENT_REQUESTS semaphore. The lane still obeys the
# global per-minute request budget (_budget) and the same retry/cooldown handling.
_UI_LANE = contextvars.ContextVar("market_ui_lane", default=False)
UI_LANE_CONCURRENCY = 2
UI_PRICE_CACHE_SECONDS = 3.0


@contextlib.contextmanager
def ui_lane():
    """Mark market reads made inside the block as dashboard reads (see _UI_LANE)."""
    token = _UI_LANE.set(True)
    try:
        yield
    finally:
        _UI_LANE.reset(token)


# The exchange decides when a candle is closed; the local clock only decides WHEN WE LOOK. A phone clock that runs
# ahead would make a still-forming candle look closed (signals on partial data), one that runs behind delays signals.
CLOCK_SKEW_TOLERANCE_MS = 2_500    # below this the HTTP Date resolution/latency noise dominates: leave time alone
CLOCK_SAMPLES = 15
CLOCK_WARN_INTERVAL_SECONDS = 600


class MarketData:
    def __init__(self):
        self.session = None
        self._closing = False
        self._close_lock = asyncio.Lock()
        self.sem = asyncio.Semaphore(config.MAX_CONCURRENT_REQUESTS)
        # Dashboard reads are throttled separately, then still obey the global upstream cap.
        self.dashboard_sem = asyncio.Semaphore(1)
        self.ui_sem = asyncio.Semaphore(UI_LANE_CONCURRENCY)   # dashboard lane, see ui_lane()
        self._price_cache = {}         # source -> (monotonic, prices); dashboard reads only
        self._req_times = collections.deque()      # monotonic send times of the last 60 s (request budget)
        self.budget_waits = 0
        self._metadata = {}            # source -> (monotonic, exchangeInfo)
        self._fng = {"value": None, "timestamp": 0.0}
        self._ticker_cache = {}
        self._kline_cache = {}
        # Share one upstream request among concurrent callers for the same market candle key.
        self._kline_inflight = {}
        # Same idea for last-price and 24h-ticker reads (see _single_flight): key -> shared fetch task.
        self._flights = {}
        self._active_requests = set()
        self._cooldown_until = 0.0
        self.last_success = 0.0        # monotonic time of the last successful API response
        self.integrity = DataIntegritySentinel()
        self._clock_samples = collections.deque(maxlen=CLOCK_SAMPLES)   # exchange - local, milliseconds
        self._clock_offset_ms = 0.0
        self._clock_warned_at = 0.0

    def _note_server_time(self, date_header, age_header=None):
        """Learn the exchange-vs-local clock offset from an HTTP response (no extra request needed).

        `Date` has one-second resolution, so the true instant is taken as the middle of that second; an `Age` header
        (response served from a CDN cache) is added because Date then describes when the copy was generated.
        The median of the last few samples absorbs latency spikes.
        """
        if not isinstance(date_header, str):
            return
        try:
            date_ms = parsedate_to_datetime(date_header).timestamp() * 1000.0
            age_ms = float(age_header) * 1000.0 if isinstance(age_header, str) and age_header.strip() else 0.0
        except (TypeError, ValueError, OverflowError):
            return
        if not math.isfinite(date_ms) or not math.isfinite(age_ms) or age_ms < 0:
            return
        self._clock_samples.append(date_ms + age_ms + 500.0 - time.time() * 1000.0)
        if len(self._clock_samples) >= 3:
            self._clock_offset_ms = float(statistics.median(self._clock_samples))
            if abs(self._clock_offset_ms) >= CLOCK_SKEW_TOLERANCE_MS:
                now = time.monotonic()
                if now - self._clock_warned_at >= CLOCK_WARN_INTERVAL_SECONDS:
                    self._clock_warned_at = now
                    log.warning("System clock differs from the exchange by %+.1f s; candle close times are judged "
                                "on exchange time. Enable automatic date & time on the device.",
                                self._clock_offset_ms / 1000.0)

    def clock_offset_seconds(self):
        """Estimated exchange minus local time in seconds (0.0 until enough responses were seen)."""
        return self._clock_offset_ms / 1000.0

    def exchange_now_ms(self):
        """Current time in ms, corrected to exchange time only when the skew is larger than the noise floor."""
        now = int(time.time() * 1000)
        if abs(self._clock_offset_ms) >= CLOCK_SKEW_TOLERANCE_MS:
            return now + int(self._clock_offset_ms)
        return now

    async def start(self):
        if self._closing:
            raise MarketDataError("Market data client is shutting down")
        if self.session is None or self.session.closed:
            timeout = aiohttp.ClientTimeout(total=config.HTTP_TIMEOUT_SECONDS)
            connector = aiohttp.TCPConnector(limit=8, ttl_dns_cache=300)
            self.session = aiohttp.ClientSession(timeout=timeout, connector=connector,
                                                 headers={"User-Agent": config.USER_AGENT})

    async def close(self):
        """Drain shared candle fetches before closing their shared HTTP session."""
        async with self._close_lock:
            self._closing = True
            try:
                pending = tuple(
                    {task for task in self._kline_inflight.values() if task is not None}
                    | {task for task in self._flights.values() if task is not None}
                    | {task for task in self._active_requests if task is not asyncio.current_task()}
                )
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
                if self.session and not self.session.closed:
                    await self.session.close()
                self.session = None
            finally:
                self._closing = False

    # ------------------------------------------------------------------ plumbing
    def _base(self, source):
        if source == "spot":
            return config.BINANCE_SPOT_BASE_URL
        if source == "futures":
            return config.BINANCE_FUTURES_BASE_URL
        raise ValueError("source must be spot or futures")

    def _path(self, source, kind):
        paths = {
            "spot": {"klines": config.SPOT_KLINES_PATH, "ticker": config.SPOT_TICKER_24H_PATH,
                     "info": config.SPOT_EXCHANGE_INFO_PATH, "price": config.SPOT_PRICE_PATH,
                     "depth": "/api/v3/depth"},
            "futures": {"klines": config.FUTURES_KLINES_PATH, "ticker": config.FUTURES_TICKER_24H_PATH,
                        "info": config.FUTURES_EXCHANGE_INFO_PATH, "price": config.FUTURES_PRICE_PATH,
                        "depth": "/fapi/v1/depth"},
        }
        return paths[source][kind]

    async def _budget(self):
        """Wait until fewer than MAX_REQUESTS_PER_MINUTE requests were sent in the last 60 s, then count this one."""
        while True:
            now = time.monotonic()
            while self._req_times and now - self._req_times[0] >= 60.0:
                self._req_times.popleft()
            if len(self._req_times) < config.MAX_REQUESTS_PER_MINUTE:
                self._req_times.append(now)
                return
            self.budget_waits += 1
            await asyncio.sleep(min(1.0, max(0.05, 60.0 - (now - self._req_times[0]))))

    def requests_last_minute(self):
        now = time.monotonic()
        return sum(1 for t in self._req_times if now - t < 60.0)

    async def _single_flight(self, key, fetch):
        """Share ONE upstream request among all concurrent callers of the same `key`.

        The fetch runs in its own task (it inherits the first caller's context, so the request lane/semaphore policy
        is the first caller's; put the lane in `key` to keep lanes apart). Callers await it through `asyncio.shield`,
        so cancelling one caller never cancels the fetch the others are waiting for. The entry is removed as soon as
        the fetch ends, whether it succeeded, failed or was cancelled, so the next caller always starts a new request.
        """
        if self._closing:
            raise MarketDataError("Market data client is shutting down")
        task = self._flights.get(key)
        if task is None or task.done():
            async def run():
                try:
                    return await fetch()
                finally:
                    if self._flights.get(key) is asyncio.current_task():
                        self._flights.pop(key, None)

            task = asyncio.create_task(run())
            # A fetch can outlive every waiter; observe its failure so asyncio never reports it as unretrieved.
            task.add_done_callback(_consume_task_exception)
            # Also covers a task cancelled before it ever started (its own finally block would not run).
            task.add_done_callback(lambda done, k=key: self._flights.pop(k, None) if self._flights.get(k) is done else None)
            self._flights[key] = task
        return await asyncio.shield(task)

    async def _get(self, source, path, params=None, request_semaphore=None):
        """Track every HTTP request so close() cannot close its session mid-flight."""
        await self.start()
        if self._closing:
            raise MarketDataError("Market data client is shutting down")
        task = asyncio.current_task()
        self._active_requests.add(task)
        try:
            return await self._get_started(source, path, params, request_semaphore)
        finally:
            self._active_requests.discard(task)

    async def _get_started(self, source, path, params=None, request_semaphore=None):
        await self.start()
        if self._closing:
            raise MarketDataError("Market data client is shutting down")
        wait = self._cooldown_until - time.monotonic()
        if wait > 0:
            raise ApiCooldown(f"API cooldown, retry in {wait:.0f}s")
        url = self._base(source) + path
        async with AsyncExitStack() as stack:
            if request_semaphore is not None:
                await stack.enter_async_context(request_semaphore)
            ui_read = _UI_LANE.get() or (
                request_semaphore is not None and request_semaphore is self.dashboard_sem)
            await stack.enter_async_context(self.ui_sem if ui_read else self.sem)
            for attempt in range(config.HTTP_RETRY_ATTEMPTS + 1):
                try:
                    await self._budget()
                    async with self.session.get(url, params=params) as response:
                        if response.status in (418, 429):
                            try:
                                retry = float(response.headers.get("Retry-After", 30))
                            except (TypeError, ValueError):
                                retry = 30.0
                            self._cooldown_until = time.monotonic() + min(max(retry, 10.0), 600.0)
                            raise ApiCooldown(f"Rate limited ({response.status})")
                        if response.status >= 500 and attempt < config.HTTP_RETRY_ATTEMPTS:
                            await asyncio.sleep(1.5 * (attempt + 1))
                            continue
                        if response.status != 200:
                            body = (await response.text())[:200]
                            raise MarketDataError(f"HTTP {response.status}: {body}")
                        try:
                            self._note_server_time(response.headers.get("Date"), response.headers.get("Age"))
                        except Exception:       # clock tracking must never break a data request
                            pass
                        data = await response.json()
                        self.last_success = time.monotonic()
                        return data
                except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
                    if attempt >= config.HTTP_RETRY_ATTEMPTS:
                        raise MarketDataError(f"{type(exc).__name__}: {exc}") from exc
                    await asyncio.sleep(0.5 * (attempt + 1))
        raise MarketDataError("Request failed")

    # ------------------------------------------------------------------ context data (None = unavailable)
    async def get_fear_and_greed(self):
        """Fear & Greed index 0..100, or None when it cannot be obtained (a value older than 24h is dropped)."""
        now = time.time()
        if self._fng["value"] is not None and now - self._fng["timestamp"] < 3600:
            return self._fng["value"]
        try:
            await self.start()
            if self._closing:
                raise MarketDataError("Market data client is shutting down")
            task = asyncio.current_task()
            self._active_requests.add(task)
            try:
                async with self.session.get("https://api.alternative.me/fng/?limit=1") as r:
                    if r.status == 200:
                        raw_value = (await r.json())["data"][0]["value"]
                        try:
                            val = int(integer_vector([raw_value], "Fear & Greed value")[0])
                        except ValueError as exc:
                            raise ValueError("Fear & Greed value must be an exact integer") from exc
                        if 0 <= val <= 100:
                            self._fng = {"value": val, "timestamp": now}
                            return val
            finally:
                self._active_requests.discard(task)
        except Exception as e:
            log.warning("Fear&Greed unavailable: %s", e)
        if self._fng["value"] is not None and now - self._fng["timestamp"] < 86400:
            return self._fng["value"]
        return None

    async def get_market_breadth(self, source="futures"):
        """% of the 20 most liquid symbols that are up over 24h, or None when tickers are unavailable."""
        try:
            tickers = await self.get_tickers_24h(source)
            top = sorted(tickers.values(), key=lambda t: t["quote_volume"], reverse=True)[:20]
            if len(top) < 5:
                return None
            return sum(1 for t in top if t["change_percent"] > 0) / len(top) * 100
        except ApiCooldown:
            raise
        except Exception as e:
            log.warning("Breadth unavailable (%s): %s", source, e)
            return None

    # ------------------------------------------------------------------ exchange info / rules
    async def exchange_info(self, source):
        cached = self._metadata.get(source)
        if cached and time.monotonic() - cached[0] < config.SYMBOL_INFO_TTL_SECONDS:
            return cached[1]
        data = await self._get(source, self._path(source, "info"))
        if not isinstance(data, dict) or not data.get("symbols"):
            raise MarketDataError("exchangeInfo returned no symbols")
        self._metadata[source] = (time.monotonic(), data)
        return data

    async def eligible_symbols(self, source="futures"):
        info = await self.exchange_info(source)
        output = []
        for item in info.get("symbols", []):
            try:
                symbol = _check_symbol(item.get("symbol", ""))
            except ValueError:
                continue
            if not symbol.endswith("USDT") or item.get("status") != "TRADING":
                continue
            if symbol in config.EXCLUDED_SYMBOLS or any(k in symbol for k in config.EXCLUDED_KEYWORDS):
                continue
            if source == "futures" and item.get("contractType") not in (None, "PERPETUAL"):
                continue
            if source == "spot" and item.get("isSpotTradingAllowed") is False:
                continue
            output.append(symbol)
        return output

    @staticmethod
    def parse_symbol_rules(item):
        """Extract {step, min_qty, min_notional, tick} from one exchangeInfo symbol entry (None if incomplete)."""
        rules = {"step": None, "min_qty": None, "min_notional": None, "tick": None}
        for f in item.get("filters", []):
            t = f.get("filterType")
            try:
                if t == "LOT_SIZE":
                    rules["step"], rules["min_qty"] = _finite_float(f["stepSize"], "stepSize"), _finite_float(f["minQty"], "minQty")
                elif t == "PRICE_FILTER":
                    rules["tick"] = _finite_float(f["tickSize"], "tickSize")
                elif t in ("NOTIONAL", "MIN_NOTIONAL"):
                    rules["min_notional"] = _finite_float(f.get("minNotional", f.get("notional", 0)), "minNotional")
            except (KeyError, TypeError, ValueError):
                return None
        step, min_qty, min_notional, tick = (
            rules["step"], rules["min_qty"], rules["min_notional"], rules["tick"]
        )
        if (step is None or not math.isfinite(step) or step <= 0
                or tick is None or not math.isfinite(tick) or tick <= 0
                or min_qty is None or not math.isfinite(min_qty) or min_qty < 0
                or min_notional is None or not math.isfinite(min_notional) or min_notional < 0):
            return None
        return rules

    async def get_symbol_rules(self, symbol, source):
        symbol = _check_symbol(symbol)
        info = await self.exchange_info(source)
        for item in info.get("symbols", []):
            if item.get("symbol") == symbol:
                return self.parse_symbol_rules(item)
        return None

    # ------------------------------------------------------------------ candles
    @staticmethod
    def parse_klines(raw, now_ms=None):
        """Raw Binance klines -> DataFrame of CLOSED candles. Raises on malformed rows."""
        now_ms = _positive_int(int(datetime.now(timezone.utc).timestamp() * 1000) if now_ms is None else now_ms,
                                "now_ms")
        rows = []
        for c in raw:
            try:
                # Do not truncate fractional timestamps: they can shift a candle onto
                # a valid grid position and conceal malformed exchange data.
                open_time = _positive_int(c[0], "kline open timestamp")
                close_time = _positive_int(c[6], "kline close timestamp")
                if close_time >= now_ms:       # still forming
                    continue
                rows.append({"timestamp": open_time, "open": _finite_float(c[1], "open"),
                             "high": _finite_float(c[2], "high"), "low": _finite_float(c[3], "low"),
                             "close": _finite_float(c[4], "close"), "volume": _finite_float(c[5], "volume"),
                             "quote_volume": _finite_float(c[7], "quote_volume"),
                             "taker_buy_volume": _finite_float(c[9], "taker_buy_volume"), "close_time": close_time})
            except (IndexError, TypeError, ValueError) as exc:
                raise MarketDataError(f"Malformed kline row: {exc}") from exc
        return pd.DataFrame(rows)

    async def _fetch_klines(self, key, inflight_key, symbol, interval, limit, source, request_semaphore=None):
        """Fetch and validate one candle series; concurrent callers share this task."""
        try:
            raw = await self._get(
                source, self._path(source, "klines"),
                {"symbol": symbol, "interval": interval, "limit": limit},
                request_semaphore=request_semaphore,
            )
            if not isinstance(raw, list):
                raise MarketDataError(
                    f"Insufficient candles for {source}/{symbol}/{interval}: "
                    f"response_type={type(raw).__name__}, raw_count=0, closed_count=0, "
                    f"required={config.MIN_CANDLES_REQUIRED}"
                )
            raw_count = len(raw)
            if raw_count < config.MIN_CANDLES_REQUIRED:
                if not raw_count:
                    raise MarketDataError(
                        f"Insufficient candles for {source}/{symbol}/{interval}: "
                        f"raw_count=0, closed_count=0, required={config.MIN_CANDLES_REQUIRED}"
                    )
                # Parse even a short response before classifying it as warm-up so
                # malformed exchange rows remain data errors, never deferred symbols.
                short_frame = self.parse_klines(raw, now_ms=self.exchange_now_ms())
                closed_count = len(short_frame)
                first_open_ms = int(short_frame["timestamp"].iloc[0]) if closed_count else _positive_int(
                    raw[0][0], "kline open timestamp")
                interval_ms = _INTERVAL_MS[interval]
                retry_at = max(time.time() + 60.0,
                               (first_open_ms + config.MIN_CANDLES_REQUIRED * interval_ms) / 1000.0)
                reason = (f"Insufficient candles for {source}/{symbol}/{interval}: "
                          f"raw_count={raw_count}, closed_count={closed_count}, "
                          f"required={config.MIN_CANDLES_REQUIRED}")
                raise InsufficientCandlesError(source, symbol, interval, raw_count, closed_count,
                                                config.MIN_CANDLES_REQUIRED, retry_at, reason)
            frame = self.parse_klines(raw, now_ms=self.exchange_now_ms())
            closed_count = len(frame)
            if closed_count < config.MIN_CANDLES_REQUIRED:
                first_open_ms = int(raw[0][0])
                interval_ms = _INTERVAL_MS[interval]
                retry_at = max(time.time() + 60.0,
                               (first_open_ms + config.MIN_CANDLES_REQUIRED * interval_ms) / 1000.0)
                reason = (f"Insufficient completed candles for {source}/{symbol}/{interval}: "
                          f"raw_count={raw_count}, closed_count={closed_count}, "
                          f"required={config.MIN_CANDLES_REQUIRED}")
                raise InsufficientCandlesError(source, symbol, interval, raw_count, closed_count,
                                                config.MIN_CANDLES_REQUIRED, retry_at, reason)
            interval_ms = _INTERVAL_MS[interval]
            quality = assess(frame, interval_ms=interval_ms, min_rows=config.MIN_CANDLES_REQUIRED)
            # Recover only internal gaps, with one bounded request no larger than
            # the original candle window. Never interpolate or relax the quality gate.
            missing = quality.get("missing_candles", 0)
            gap_only = (
                not quality["usable"] and 0 < missing <= limit
                and bool(quality["reasons"])
                and all(reason.endswith("missing candle(s)") for reason in quality["reasons"])
            )
            if gap_only:
                observed = {int(value) for value in frame["timestamp"].tolist()}
                first = int(frame["timestamp"].iloc[0])
                last = int(frame["timestamp"].iloc[-1])
                expected_count = (last - first) // interval_ms + 1
                if expected_count <= limit:
                    missing_times = [ts for ts in range(first, last + 1, interval_ms) if ts not in observed]
                    if missing_times and len(missing_times) <= limit:
                        start_ms, end_ms = missing_times[0], missing_times[-1] + interval_ms - 1
                        retry_limit = (missing_times[-1] - missing_times[0]) // interval_ms + 1
                        try:
                            retry_raw = await self._get(
                                source, self._path(source, "klines"),
                                {"symbol": symbol, "interval": interval, "startTime": start_ms,
                                 "endTime": end_ms, "limit": retry_limit},
                                request_semaphore=request_semaphore,
                            )
                        except ApiCooldown:
                            raise
                        except MarketDataError as retry_error:
                            log.warning("Kline gap recovery failed for %s/%s/%s: %s",
                                        source, symbol, interval, retry_error)
                        else:
                            if isinstance(retry_raw, list):
                                try:
                                    retry_frame = self.parse_klines(retry_raw, now_ms=self.exchange_now_ms())
                                except MarketDataError as retry_error:
                                    log.warning("Kline gap recovery response invalid for %s/%s/%s: %s",
                                                source, symbol, interval, retry_error)
                                else:
                                    if not retry_frame.empty:
                                        frame = pd.concat([frame, retry_frame], ignore_index=True)
                                        frame = (frame.drop_duplicates("timestamp", keep="last")
                                                      .sort_values("timestamp").reset_index(drop=True))
                                        quality = assess(frame, interval_ms=interval_ms,
                                                         min_rows=config.MIN_CANDLES_REQUIRED)
            observed_quality = assess(
                frame, interval_ms=interval_ms, now_ms=self.exchange_now_ms(),
                min_rows=config.MIN_CANDLES_REQUIRED,
            )
            self.integrity.record_success(
                source, symbol, interval, observed_quality, _INTERVAL_MS[interval],
            )
            if not quality["usable"]:
                detail = "; ".join(quality["reasons"]) or quality["status"]
                raise MarketDataError(f"Kline data quality failed for {symbol} {interval}: {detail}")
            if len(self._kline_cache) > 600:
                self._kline_cache.clear()
            self._kline_cache[key] = (time.monotonic(), frame)
            return frame
        except Exception as exc:
            self.integrity.record_failure(source, symbol, interval, exc)
            raise
        finally:
            task = asyncio.current_task()
            if self._kline_inflight.get(inflight_key) is task:
                self._kline_inflight.pop(inflight_key, None)

    async def get_klines(
        self, symbol, interval="1h", limit=None, source="futures",
        request_semaphore=None, stale_if_error_seconds=0,
    ):
        """Return validated candles; optionally serve a bounded stale copy to dashboard readers.

        Stale fallback is opt-in so engine and analysis callers never consume old
        market data by accident.
        """
        symbol = _check_symbol(symbol)
        if interval not in _INTERVALS:
            raise ValueError("Unsupported interval")
        requested_limit = config.KLINE_LIMIT if limit is None else limit
        limit = min(_positive_int(requested_limit, "limit"), 1000)
        stale_if_error_seconds = float(stale_if_error_seconds)
        if not math.isfinite(stale_if_error_seconds) or stale_if_error_seconds < 0:
            raise ValueError("stale_if_error_seconds must be finite and non-negative")
        key = (source, symbol, interval, limit)
        cached = self._kline_cache.get(key)
        cached_age = time.monotonic() - cached[0] if cached else None
        if cached and cached_age < config.KLINE_CACHE_SECONDS:
            return cached[1].copy()

        if self._closing:
            raise MarketDataError("Market data client is shutting down")

        # Keep engine and dashboard request lanes distinct: the first caller must
        # not accidentally choose the other caller's concurrency policy.
        inflight_key = key + (request_semaphore is self.dashboard_sem,)
        task = self._kline_inflight.get(inflight_key)
        if task is None:
            task = asyncio.create_task(
                self._fetch_klines(key, inflight_key, symbol, interval, limit, source, request_semaphore)
            )
            # A shielded fetch can outlive every waiter. Observe its eventual
            # exception so asyncio does not report an unhandled background task.
            # Awaiters still receive the original exception from the same task.
            task.add_done_callback(_consume_task_exception)
            self._kline_inflight[inflight_key] = task
        # Shield the shared request: cancelling one HTTP client must not cancel
        # the fetch needed by other clients or by the engine.
        try:
            return (await asyncio.shield(task)).copy()
        except Exception as exc:
            # Dashboard-only stale fallback. Never mask cancellation and never
            # weaken validation of newly received candles.
            if (
                stale_if_error_seconds > 0
                and cached is not None
                and cached_age is not None
                and cached_age <= stale_if_error_seconds
            ):
                age = max(0.0, cached_age)
                log.warning(
                    "Serving stale dashboard klines symbol=%s interval=%s source=%s age_s=%.1f after %s: %s",
                    symbol, interval, source, age, type(exc).__name__, exc,
                )
                frame = cached[1].copy()
                frame.attrs["market_data_stale"] = True
                frame.attrs["market_data_stale_age_seconds"] = age
                return frame
            raise

    async def fetch_history(self, symbol, interval="1h", source="futures", candles=None):
        symbol = _check_symbol(symbol)
        if interval not in _INTERVALS:
            raise ValueError("Unsupported interval")
        requested_candles = config.BACKTEST_CANDLES if candles is None else candles
        candles = _positive_int(requested_candles, "candles")
        rows, end = [], None
        while len(rows) < candles:
            limit = min(1000, candles - len(rows))
            params = {"symbol": symbol, "interval": interval, "limit": limit}
            if end:
                params["endTime"] = end
            raw = await self._get(source, self._path(source, "klines"), params)
            if not raw:
                break
            rows = raw + rows
            end = int(raw[0][0]) - 1
            if len(raw) < limit:
                break
        frame = self.parse_klines(rows, now_ms=self.exchange_now_ms())
        if frame.empty:
            return frame
        return frame.drop_duplicates("timestamp").sort_values("timestamp").reset_index(drop=True)

    async def get_funding_history(self, symbol, start_ms=None, limit=100):
        """Settled futures funding events [{fundingTime, fundingRate}], oldest first."""
        symbol = _check_symbol(symbol)
        limit = min(_positive_int(limit, "limit"), 1000)
        params = {"symbol": symbol, "limit": limit}
        if start_ms is not None:
            params["startTime"] = _nonnegative_int(start_ms, "start_ms")
        raw = await self._get("futures", "/fapi/v1/fundingRate", params)
        if not isinstance(raw, list):
            raise MarketDataError("Unexpected fundingRate response")
        out = []
        seen_times = set()
        for index, x in enumerate(raw):
            try:
                if not isinstance(x, dict) or isinstance(x.get("fundingRate"), bool):
                    raise ValueError("invalid event shape")
                funding_time = _positive_int(x["fundingTime"], "fundingTime")
                funding_rate = float(x["fundingRate"])
                if not math.isfinite(funding_rate):
                    raise ValueError("non-finite funding rate")
                if funding_time in seen_times:
                    raise ValueError("duplicate funding timestamp")
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                raise MarketDataError("Malformed funding event at index %d: %s" % (index, exc)) from exc
            seen_times.add(funding_time)
            out.append({"fundingTime": funding_time, "fundingRate": funding_rate})
        return sorted(out, key=lambda e: e["fundingTime"])

    async def fetch_funding_range(self, symbol, start_ms, end_ms):
        """All settled funding events in [start_ms, end_ms] (paged, 100 per request)."""
        symbol = _check_symbol(symbol)
        start_ms = _nonnegative_int(start_ms, "start_ms")
        end_ms = _nonnegative_int(end_ms, "end_ms")
        if end_ms < start_ms:
            raise ValueError("end_ms must be greater than or equal to start_ms")
        out, cursor = [], start_ms
        while True:
            page = await self.get_funding_history(symbol, cursor, 100)
            page = [e for e in page if e["fundingTime"] <= end_ms]
            if not page:
                break
            out.extend(page)
            nxt = page[-1]["fundingTime"] + 1
            if nxt <= cursor or len(page) < 100:
                break
            cursor = nxt
        return out

    # ------------------------------------------------------------------ prices / tickers
    async def get_last_prices(self, source="futures"):
        # Engine callers (stop/target monitoring) never read a cached result: each call joins or starts a request
        # that is in flight right now (at most one per source). Only dashboard reads may reuse a result up to
        # UI_PRICE_CACHE_SECONDS old. Lanes use separate flights so one lane never runs under the other's semaphore.
        ui_read = bool(_UI_LANE.get())
        if ui_read:
            cached = self._price_cache.get(source)
            if cached and time.monotonic() - cached[0] < UI_PRICE_CACHE_SECONDS:
                return cached[1]
        out = await self._single_flight(("prices", source, ui_read), lambda: self._fetch_last_prices(source, ui_read))
        if ui_read:
            return out          # shared with the dashboard cache, exactly as before
        return {symbol: dict(value) for symbol, value in out.items()}    # engine callers keep private copies

    async def _fetch_last_prices(self, source, ui_read):
        raw = await self._get(source, self._path(source, "price"))
        if isinstance(raw, dict):
            raw = [raw]
        out = {}
        for x in raw:
            try:
                price = _finite_float(x["price"], "price")
            except (KeyError, TypeError, ValueError):
                continue
            if x.get("symbol") and math.isfinite(price) and price > 0:
                out[x["symbol"]] = {"last_price": price}
        if not out:
            raise MarketDataError("No valid prices returned")
        if ui_read:
            self._price_cache[source] = (time.monotonic(), out)
        return out

    async def get_tickers_24h(self, source="futures"):
        cached = self._ticker_cache.get(source)
        if cached and time.monotonic() - cached[0] < 15:
            return cached[1]
        return await self._single_flight(("tickers", source, bool(_UI_LANE.get())),
                                         lambda: self._fetch_tickers_24h(source))

    async def _fetch_tickers_24h(self, source):
        raw = await self._get(source, self._path(source, "ticker"))
        if isinstance(raw, dict):
            raw = [raw]
        data = {}
        for x in raw:
            try:
                symbol = x["symbol"]
                last = _finite_float(x["lastPrice"], "lastPrice")
                quote_volume = _finite_float(x["quoteVolume"], "quoteVolume")
                change_percent = _finite_float(x["priceChangePercent"], "priceChangePercent")
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            if (not isinstance(symbol, str) or not symbol
                    or not math.isfinite(last) or last <= 0
                    or not math.isfinite(quote_volume) or quote_volume < 0
                    or not math.isfinite(change_percent)):
                continue
            data[symbol] = {"last_price": last, "quote_volume": quote_volume,
                            "change_percent": change_percent}
        if not data:
            raise MarketDataError("No valid tickers returned")
        self._ticker_cache[source] = (time.monotonic(), data)
        return data

    async def get_ticker_24h(self, symbol, source="futures"):
        return (await self.get_tickers_24h(source)).get(_check_symbol(symbol))

    async def get_funding_rates(self):
        """Fetch one validated snapshot of all USD-M perpetual funding rates."""
        raw = await self._get("futures", "/fapi/v1/premiumIndex")
        if not isinstance(raw, list):
            raise MarketDataError("Unexpected premiumIndex response")
        rates = {}
        for item in raw:
            if not isinstance(item, dict):
                continue
            try:
                symbol = _check_symbol(item.get("symbol"))
                rate = _finite_float(item.get("lastFundingRate"), "lastFundingRate")
            except (TypeError, ValueError, OverflowError):
                continue
            rates[symbol] = rate
        if not rates:
            raise MarketDataError("No valid funding rates returned")
        return rates

    async def get_funding_rate(self, symbol, source="futures"):
        """Last funding rate, or None when unavailable. Spot has no funding: None (never 0.0)."""
        if source != "futures":
            return None
        symbol = _check_symbol(symbol)
        try:
            return (await self.get_funding_rates()).get(symbol)
        except ApiCooldown:
            raise
        except Exception as e:
            log.debug("Funding rate unavailable for %s: %s", symbol, e)
            return None

    async def get_depth(self, symbol, source="futures", limit=50):
        limit = _positive_int(limit, "limit")
        return await self._get(source, self._path(source, "depth"), {"symbol": _check_symbol(symbol), "limit": limit})

    async def universe_breakdown(self, source="futures"):
        """Every symbol of one market with a reason when it is left out. Returns (liquid_symbols, excluded_counts).

        liquid_symbols is sorted by 24h quote volume (highest first) and has NO fixed size cap: the whole eligible
        market is returned. Spot and futures are always evaluated from their own exchangeInfo and tickers.
        """
        info = await self.exchange_info(source)
        tickers = await self.get_tickers_24h(source)
        excluded = {}

        def skip(reason):
            excluded[reason] = excluded.get(reason, 0) + 1

        liquid = []
        for item in info.get("symbols", []):
            try:
                symbol = _check_symbol(item.get("symbol", ""))
            except ValueError:
                skip("invalid_symbol")
                continue
            if not symbol.endswith("USDT"):
                skip("not_usdt_quote")
            elif item.get("status") != "TRADING":
                skip("not_trading")
            elif symbol in config.EXCLUDED_SYMBOLS or any(k in symbol for k in config.EXCLUDED_KEYWORDS):
                skip("excluded_symbol")
            elif source == "futures" and item.get("contractType") not in (None, "PERPETUAL"):
                skip("not_perpetual")
            elif source == "spot" and item.get("isSpotTradingAllowed") is False:
                skip("spot_trading_not_allowed")
            elif symbol not in tickers:
                skip("no_ticker_data")
            elif tickers[symbol].get("quote_volume", 0) < config.MIN_24H_VOLUME_USDT:
                skip("below_min_volume")
            else:
                liquid.append((tickers[symbol].get("quote_volume", 0), symbol))
        liquid.sort(reverse=True)
        return [s for _, s in liquid], excluded

    async def liquid_symbols(self, source="futures"):
        if config.FULL_UNIVERSE_SCAN:
            symbols, excluded = await self.universe_breakdown(source)
            self.last_excluded = getattr(self, "last_excluded", {})
            self.last_excluded[source] = excluded
            return symbols
        tickers = await self.get_tickers_24h(source)
        eligible = set(await self.eligible_symbols(source))
        configured = [s for s in config.SYMBOLS if s in eligible]
        liquid = [s for s in configured if tickers.get(s, {}).get("quote_volume", 0) >= config.MIN_24H_VOLUME_USDT]
        return liquid[:config.MAX_SYMBOLS_TO_SCAN]

    def integrity_snapshot(self):
        """Return cached per-series diagnostics; performs no network requests."""
        return self.integrity.snapshot()

    def get_status(self):
        age = (time.monotonic() - self.last_success) if self.last_success else None
        return {"connected": bool(self.session and not self.session.closed), "sources": ["spot", "futures"],
                "mode": "public-data-only", "last_success_age_s": age,
                "requests_last_minute": self.requests_last_minute(), "request_budget_per_minute": config.MAX_REQUESTS_PER_MINUTE,
                "budget_waits": self.budget_waits, "data_integrity": self.integrity_snapshot()}
