"""Asynchronous paper-simulation engine (public market data in, virtual fills out).

Safety rules implemented here:
* a trade is only opened from COMPLETE data: closed candles on all timeframes, a live price,
  a funding rate (futures) and the exchange trading rules; anything missing -> HOLD, never a guess;
* when market data stops arriving, new entries are blocked (RiskManager data-outage guard);
* open positions are persisted and re-evaluated against the live price after a restart.
"""
import asyncio
import datetime
import logging
import time

import config
from correlation import is_highly_correlated
from indicators import calculate_indicators, compute_frame, direction
from market_data import MarketData, ApiCooldown, InsufficientCandlesError
from ml_filter import (ML_AVAILABLE, ML_TRAIN_TIMEFRAME, get_ml_probability, model_age_seconds,
                       model_is_loadable, model_is_valid, train_model)
from news_engine import NewsEngine
from order_book import get_order_book_imbalance
from paper_trading import PaperTrader
from risk_manager import RiskManager
from sentiment_engine import get_market_sentiment
from strategies import select_signal
from symbol_scanner import get_top_symbols
from coverage_tracker import CoverageTracker
from htf_quality import validate_htf_constituents
import shadow_intel
import shadow_report
import resource_monitor
import strategy_decay
from volume_anomaly import detect_volume_anomaly
from websocket_streamer import (drain_price_range, get_live_price, restart_price_range,
                                  start_price_stream, stream_state, sync_price_ranges)

log = logging.getLogger(__name__)

AUX_CHECK_TIMEOUT_SECONDS = 20   # upper bound for the whale-exit / funding checks inside one monitor cycle


class Engine:
    def __init__(self, database, market=None, news=None, qwen=None):
        self.db = database
        self.market = market or MarketData()
        self.risk = RiskManager(database)
        self.trader = PaperTrader(database, self.risk)
        self.news = news or NewsEngine()
        self.running = False
        # Serialize start/stop transitions; the Android bridge may receive lifecycle
        # requests from multiple UI callbacks on the engine event-loop thread.
        self._lifecycle_lock = asyncio.Lock()
        self.qwen = qwen if qwen is not None else (self._build_qwen() if getattr(config, "QWEN_ENABLED", False) else None)
        self.task = self.monitor_task = self.ws_task = self.ml_task = self.qwen_task = self.diagnostics_task = None
        self._diagnostics_last_error = None
        self._diagnostics_last_success = None
        self.training_task = self.edge_task = self.ml2_task = None
        self.training_store = None
        self.training_status = {"enabled": False, "available": False, "rows": 0, "last_error": None}
        self.edge_status = {"enabled": False, "available": False, "last_error": None}
        self.ml2_status = {
            "enabled": bool(getattr(config, "ML2_RESEARCH_ENABLED", False)),
            "available": False, "running": False, "research_only": True,
            "gate_passed": False, "active": False,
            "reason": "scheduled after startup", "last_error": None,
        }
        self._diagnostics_refreshing = False
        self._system_integrity_cache = None
        self.last_scan = None
        self.last_error = None
        self.paused = self.db.get_state("paused", "0") == "1"
        self.notifier = None
        self.compass = {}
        self.last_symbol_update = 0
        self.last_funding_check = 0
        self._scan_offset = {}
        self.coverage = {}   # {source: CoverageTracker}, state persisted in the database
        self._started_at = time.monotonic()
        self._price_fail_since = None
        self._alerted_outage = False
        self._price_missing_since = {}
        self._price_missing_alerted = set()
        self._volume_cache = {}   # {source: {symbol: 24h_quote_volume}}, refreshed each scan cycle; used only
                                   # to pick a liquidity-aware slippage estimate, never on the hot price path

    # ------------------------------------------------------------------ Qwen (optional, advisory-only)
    def _build_qwen(self):
        try:
            from qwen_analyst import QwenAnalyst, collect_headlines
            from qwen_android_client import AndroidQwenClient
            return QwenAnalyst(
                client=AndroidQwenClient(),
                headline_source=lambda: collect_headlines(self.news),
                context_source=lambda: {"btc_eth_compass": dict(self.compass)},
            )
        except Exception as exc:
            log.warning("Android Qwen advisor unavailable; trading core continues without it: %s", exc)
            return None

    def _qwen_view(self):
        try:
            return self.qwen.fresh_view() if self.qwen is not None else None
        except Exception:
            return None

    # ------------------------------------------------------------------ lifecycle
    async def start(self):
        """Serialize lifecycle transitions and make repeated starts idempotent."""
        async with self._lifecycle_lock:
            if self.running:
                return
            try:
                await self._start_locked()
            except BaseException:
                await self._rollback_startup()
                raise

    async def _start_locked(self):
        await self.market.start()
        await self.news.start()
        log.info("Starting WebSocket price stream...")
        self.ws_task = asyncio.create_task(start_price_stream(), name="aiqx-websocket")
        saved_rsi, saved_ema = self.db.get_state("auto_rsi"), self.db.get_state("auto_ema")
        saved_strategy = self.db.get_state("auto_strategy")
        if saved_rsi:
            config.RSI_PERIOD = int(saved_rsi)
        if saved_ema:
            config.EMA_FAST = int(saved_ema)
        if saved_strategy:
            config.STRATEGIES = (saved_strategy,)
            log.info("Auto-Tune active: strategy '%s' RSI %s EMA %s", saved_strategy, saved_rsi, saved_ema)
        self.running = True
        if getattr(config, "USE_ML_FILTER", False) and ML_AVAILABLE:
            self.ml_task = asyncio.create_task(self._ml_maintenance(), name="aiqx-ml-maintenance")
        elif getattr(config, "USE_ML_FILTER", False):
            log.warning("ML opt-in ignored: scikit-learn/joblib are unavailable in this runtime")
        if self.qwen is not None:
            self.qwen_task = asyncio.create_task(
                self.qwen.run_forever(lambda: self.running), name="aiqx-qwen-advisory"
            )
        self.task = asyncio.create_task(self._run(), name="aiqx-engine-loop")
        self.monitor_task = asyncio.create_task(self._monitor_loop(), name="aiqx-monitor-loop")
        self.diagnostics_task = asyncio.create_task(self._diagnostics_loop(), name="aiqx-diagnostics-loop")
        if getattr(config, "TRAINING_DATA_ENABLED", False):
            self.training_task = asyncio.create_task(self._training_data_loop(), name="aiqx-training-data")
        if getattr(config, "EDGE_ENABLED", False):
            self.edge_task = asyncio.create_task(self._edge_data_loop(), name="aiqx-edge-data")
        if getattr(config, "ML2_RESEARCH_ENABLED", False):
            self.ml2_task = asyncio.create_task(self._ml2_research_loop(), name="aiqx-ml2-research")

    async def _cancel_tasks(self):
        tasks = [task for task in (self.task, self.monitor_task, self.ws_task, self.ml_task,
                                   self.qwen_task, self.diagnostics_task, self.training_task,
                                   self.edge_task, self.ml2_task)
                 if task is not None]
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for task, result in zip(tasks, results):
                if isinstance(result, BaseException) and not isinstance(result, asyncio.CancelledError):
                    log.error("Background task %s failed during shutdown: %s", task.get_name(), result)
        self.task = self.monitor_task = self.ws_task = self.ml_task = self.qwen_task = self.diagnostics_task = None
        self.training_task = self.edge_task = self.ml2_task = None
        self.ml2_status["running"] = False

    async def _rollback_startup(self):
        """Cancel partially-created tasks and close every acquired resource."""
        self.running = False
        try:
            await self._cancel_tasks()
        except Exception:
            log.exception("Task cleanup after startup failure failed")
        for resource in (self.news, self.market):
            try:
                await resource.close()
            except Exception:
                log.exception("Failed to roll back %s", type(resource).__name__)

    async def stop(self):
        """Wait for any startup transition, then drain all tasks before closing clients."""
        async with self._lifecycle_lock:
            self.running = False
            await self._cancel_tasks()
            try:
                self.db.snapshot()
            except Exception:
                log.exception("Final snapshot failed")
            # A failure closing one client must not prevent the other close attempt.
            for resource in (self.market, self.news):
                try:
                    await resource.close()
                except Exception:
                    log.exception("Failed to close %s during engine shutdown", type(resource).__name__)

    # ------------------------------------------------------------------ diagnostics
    def _refresh_system_integrity_sync(self):
        try:
            value = {"storage": self.db.storage_info(), "integrity": self.db.integrity_report()}
            self._system_integrity_cache = (time.monotonic(), value)
        except Exception as exc:
            self._diagnostics_last_error = str(exc)
            log.warning("System-integrity diagnostics refresh failed: %s", exc)
        return self.get_system_integrity()

    def get_system_integrity(self):
        cached = self._system_integrity_cache
        if not cached:
            return {"storage": None, "integrity": None, "age_seconds": None}
        return {**cached[1], "age_seconds": max(0.0, time.monotonic() - cached[0])}

    def _refresh_diagnostics_sync(self):
        self._diagnostics_refreshing = True
        self._diagnostics_last_error = None
        try:
            self.shadow_summary()
            self.strategy_health()
            self._refresh_system_integrity_sync()
            if not self._diagnostics_last_error:
                self._diagnostics_last_success = time.time()
        except Exception as exc:
            self._diagnostics_last_error = str(exc)
            log.exception("Diagnostics refresh failed")
        finally:
            self._diagnostics_refreshing = False

    async def _diagnostics_loop(self):
        """Refresh expensive DB-backed diagnostics off-loop and drain workers on cancellation."""
        interval = 600
        while self.running:
            started = time.monotonic()
            worker = asyncio.create_task(asyncio.to_thread(self._refresh_diagnostics_sync))
            try:
                await asyncio.shield(worker)
            except asyncio.CancelledError:
                try:
                    await worker
                finally:
                    raise
            except Exception as exc:
                self._diagnostics_last_error = str(exc)
                log.exception("Diagnostics worker failed")
            await asyncio.sleep(max(1.0, interval - (time.monotonic() - started)))

    def get_operational_status(self):
        try:
            integrity = self.market.integrity_snapshot()
        except Exception:
            integrity = {"status": "UNKNOWN", "observed_series": 0, "counts": {}}
        return {
            "status": self.get_status(),
            "coverage": self.coverage_report(),
            "data_integrity": integrity,
            "system_integrity": self.get_system_integrity(),
            "qwen": self.qwen.status() if self.qwen is not None else {"enabled": False, "reason": "not configured"},
            "diagnostics": {"last_error": self._diagnostics_last_error,
                            "last_success": self._diagnostics_last_success,
                            "refreshing": self._diagnostics_refreshing},
        }

    # ------------------------------------------------------------------ ML
    async def _train_ml(self):
        frames = []
        for sym in config.ML_TRAIN_SYMBOLS:
            try:
                df = await self.market.fetch_history(sym, "1h", "futures", 2000)
                if df is not None and not df.empty:
                    frames.append(compute_frame(df))
            except Exception as exc:
                log.warning("ML training data unavailable for %s: %s", sym, exc)
        if not frames:
            return False
        result = await asyncio.to_thread(train_model, frames)
        return bool(result and result.get("valid"))

    async def _ml_maintenance(self):
        while self.running:
            delay = 6 * 3600
            try:
                age = model_age_seconds()
                if age is None or age > config.ML_RETRAIN_DAYS * 86400 or (ML_AVAILABLE and not model_is_valid()):
                    log.info("ML model missing, incompatible, or old: training on %d symbols...", len(config.ML_TRAIN_SYMBOLS))
                    if not await self._train_ml():
                        delay = 1800
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("ML maintenance error: %s", exc)
                delay = 1800
            await asyncio.sleep(delay)

    async def _training_data_loop(self):
        """Archive closed public candles in an isolated SQLite file for local research."""
        from training_data import TrainingDataStore
        import os

        path = os.getenv("TRAINING_DB_PATH") or os.path.join(
            os.path.dirname(config.DB_PATH) or ".", "training_data.db"
        )
        store = TrainingDataStore(path)
        self.training_store = store
        self.training_status.update({"enabled": True, "available": True, "path": path, "last_error": None})
        symbols = tuple(dict.fromkeys(getattr(config, "ML_TRAIN_SYMBOLS", config.BASE_SYMBOLS)))[:10]
        interval = config.PRIMARY_TIMEFRAME
        delay = max(60, int(getattr(config, "TRAINING_DATA_INTERVAL_SECONDS", 300)))
        try:
            while self.running:
                inserted = 0
                errors = []
                now_ms = self.market.exchange_now_ms()
                for symbol in symbols:
                    if not self.running:
                        break
                    try:
                        frame = await self.market.get_klines(symbol, interval, min(config.KLINE_LIMIT, 500), "futures")
                        if frame is None or frame.empty:
                            continue
                        rows = []
                        for item in frame.to_dict("records"):
                            rows.append({
                                "symbol": symbol, "source": "futures", "interval": interval,
                                "open_time_ms": int(item["timestamp"]), "close_time_ms": int(item["close_time"]),
                                "open": item["open"], "high": item["high"], "low": item["low"],
                                "close": item["close"], "volume": item["volume"],
                                "quote_volume": item.get("quote_volume"),
                                "taker_buy_volume": item.get("taker_buy_volume"),
                                "captured_at_ms": now_ms,
                            })
                        inserted += store.insert_closed_candles(rows, now_ms=now_ms)
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        errors.append("%s: %s" % (symbol, exc))
                self.training_status.update({"available": True, "rows": store.count(),
                                             "last_capture_ms": now_ms,
                                             "last_inserted": inserted,
                                             "last_error": "; ".join(errors[:3]) if errors else None})
                try:
                    await asyncio.sleep(delay)
                except asyncio.CancelledError:
                    raise
        finally:
            store.close()
            self.training_store = None
            self.training_status["available"] = False

    async def _edge_data_loop(self):
        """Run Edge collection separately from the paper-trading ledger."""
        from scripts.android_collectors import run_edge_collector

        self.edge_status.update({"enabled": True, "available": True, "last_error": None})
        while self.running:
            try:
                await run_edge_collector(self.market)
                if self.running:
                    raise RuntimeError("Edge collector stopped unexpectedly")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.edge_status.update({"available": False, "last_error": str(exc)})
                log.exception("Edge collector unavailable; retrying without stopping the trading engine")
                await asyncio.sleep(60)
            else:
                break
        self.edge_status["available"] = False

    async def _run(self):
        while self.running:
            started = time.monotonic()
            try:
                await self.scan_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.last_error = str(exc)
                log.exception("Scan failed")
            await asyncio.sleep(max(5, config.SCAN_INTERVAL_SECONDS - (time.monotonic() - started)))


    async def _ml2_research_loop(self):
        """Run the auditable ML2 archive pipeline off-thread; never changes live orders."""
        import os
        import time
        from scripts.android_collectors import default_edge_db_path
        from ml2.gate import decide_active
        from scripts import build_ml2_dataset

        training_db = os.getenv("TRAINING_DB_PATH") or os.path.join(
            os.path.dirname(config.DB_PATH) or ".", "training_data.db"
        )
        edge_db = os.getenv("EDGE_DB_PATH") or default_edge_db_path()
        output_dir = os.getenv("ML2_REPORT_DIR") or os.path.join(
            os.path.dirname(config.DB_PATH) or ".", "ml2_reports"
        )
        symbols = tuple(dict.fromkeys(getattr(config, "ML_TRAIN_SYMBOLS", ())))[:10]
        delay = max(60, int(getattr(config, "ML2_RESEARCH_START_DELAY_SECONDS", 900)))
        self.ml2_status.update({"enabled": True, "available": True, "running": False})

        while self.running:
            await asyncio.sleep(delay)
            if not self.running:
                break
            try:
                if not symbols:
                    raise ValueError("ML2 research has no configured training symbols")
                strategies = tuple(dict.fromkeys(getattr(config, "STRATEGIES", ())))
                if not strategies:
                    raise ValueError("ML2 research has no configured primary strategies")
                argv = [
                    "--db", training_db,
                    "--source", "futures",
                    "--interval", config.PRIMARY_TIMEFRAME,
                    "--symbols", ",".join(symbols),
                    "--strategies", ",".join(strategies),
                    "--warmup", str(getattr(config, "ML2_RESEARCH_WARMUP", 120)),
                    "--edge-db", edge_db,
                    "--output-dir", output_dir,
                    "--engine", "hgb",
                    "--n-splits", "5",
                    "--min-selected", str(getattr(config, "ML2_RESEARCH_MIN_SELECTED", 100)),
                    "--min-fold-win", "0.6",
                    "--n-boot", str(getattr(config, "ML2_RESEARCH_N_BOOT", 2000)),
                    "--seed", "0",
                ]
                if (getattr(config, "ML2_RESEARCH_EDGE_FEATURES", True)
                        and os.path.isfile(edge_db)):
                    argv.append("--edge-features")
                args = build_ml2_dataset.make_parser().parse_args(argv)
                self.ml2_status.update({
                    "running": True, "available": True, "last_error": None,
                    "reason": "building read-only ML2 research evidence",
                })
                report, events_path, report_path = await asyncio.to_thread(
                    build_ml2_dataset.run_research, args
                )
                gate = report.get("gate", {}) if isinstance(report, dict) else {}
                active, activation_reason = decide_active(
                    gate,
                    flag_on=bool(getattr(config, "ML2_ENABLED", False)),
                    max_age_days=30,
                )
                reasons = gate.get("reasons", []) if isinstance(gate, dict) else []
                self.ml2_status.update({
                    "running": False, "available": True,
                    "last_run_ms": int(time.time() * 1000),
                    "events": int(report.get("n_events", 0)),
                    "symbols": int(report.get("n_symbols", 0)),
                    "gate_passed": bool(gate.get("passed") is True),
                    "active": bool(active),
                    "reason": activation_reason if active else (
                        "; ".join(str(item) for item in reasons[:4])
                        if reasons else activation_reason
                    ),
                    "activation_reason": activation_reason,
                    "gate_reasons": [str(item) for item in reasons[:12]],
                    "report_path": str(report_path),
                    "events_path": str(events_path),
                    "research_only": bool(report.get("research_only", True)),
                    "live_trading_touched": bool(report.get("live_trading_touched", False)),
                    "last_error": None,
                })
                delay = max(3600, int(getattr(config, "ML2_RESEARCH_INTERVAL_SECONDS", 21600)))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.ml2_status.update({
                    "running": False, "available": True, "active": False,
                    "reason": "ML2 research failed; retry scheduled",
                    "last_error": str(exc) or type(exc).__name__,
                })
                log.warning("ML2 archive research unavailable; trading remains unaffected: %s", exc)
                delay = max(300, int(getattr(config, "ML2_RESEARCH_RETRY_SECONDS", 1800)))

    # ------------------------------------------------------------------ data health
    def data_age(self):
        """Seconds since the last successful market-data response (None = never since start)."""
        status = self.market.get_status() if hasattr(self.market, "get_status") else {}
        return status.get("last_success_age_s")

    def update_data_health(self):
        age = self.data_age()
        ok = age is not None and age <= config.DATA_STALE_SECONDS
        startup_grace = age is None and (time.monotonic() - self._started_at) < 60
        reason = "" if ok else ("waiting for first market data" if startup_grace or age is None
                                else f"no market data for {age:.0f}s")
        self.risk.set_data_status(ok, reason)
        return ok

    async def _live_price(self, symbol, source, cache=None):
        """Latest price: fresh WebSocket tick (futures) else REST of the SAME market. None if unavailable."""
        if source == "futures":
            price = get_live_price(symbol)
            if price:
                return float(price)
        cache = cache if cache is not None else {}
        try:
            if source not in cache:
                cache[source] = await self.market.get_last_prices(source)
            item = cache[source].get(symbol)
            if item and item.get("last_price"):
                return float(item["last_price"])
        except Exception as exc:
            log.debug("Live price unavailable %s/%s: %s", source, symbol, exc)
        return None

    # ------------------------------------------------------------------ analysis
    async def _indicators(self, symbol, source, tf):
        return calculate_indicators(await self.market.get_klines(symbol, tf, config.KLINE_LIMIT, source))

    async def _compute_compass(self, source):
        if not getattr(config, "USE_BTC_COMPASS", False):
            return None
        dirs = []
        for sym in config.DIRECTION_SYMBOLS:
            try:
                dirs.append(direction(await self._indicators(sym, source, config.PRIMARY_TIMEFRAME)))
            except Exception as exc:
                log.warning("Compass unavailable (%s/%s): %s", source, sym, exc)
                return None
        if dirs and all(d == "BULLISH" for d in dirs):
            return "BULLISH"
        if dirs and all(d == "BEARISH" for d in dirs):
            return "BEARISH"
        return "NEUTRAL"

    def _hold(self, symbol, source, score, reason):
        self.db.add_decision(symbol, source, "HOLD", score, reason)

    async def _analyze(self, symbol, source, macro_ctx):
        # Fetch independent timeframes concurrently, but always cancel and drain siblings
        # if one request fails. The market client shares identical in-flight requests safely.
        tasks = [
            asyncio.create_task(self.market.get_klines(symbol, tf, config.KLINE_LIMIT, source))
            for tf in config.TIMEFRAMES
        ]
        try:
            frames = await asyncio.gather(*tasks)
        except BaseException:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        raws = dict(zip(config.TIMEFRAMES, frames))
        htf_quality = validate_htf_constituents(raws, base_timeframe="15m")
        if not htf_quality["usable"]:
            return self._hold(
                symbol, source, 0,
                "Incomplete higher-timeframe data: %s" % htf_quality["reason"],
            )
        if config.SHADOW_INTEL:                # log-only; swallows its own errors and never affects the decision
            shadow_intel.record(self.db, symbol, source, config.PRIMARY_TIMEFRAME, raws[config.PRIMARY_TIMEFRAME])
        frames = {tf: calculate_indicators(raws[tf]) for tf in config.TIMEFRAMES}
        dirs = [direction(frames[x]) for x in config.TIMEFRAMES]
        primary = frames[config.PRIMARY_TIMEFRAME]
        news = await self.news.get_news_risk(symbol)
        ob = await get_order_book_imbalance(symbol, self.market, source)
        ml_prob = None
        if getattr(config, "USE_ML_FILTER", False) and ML_AVAILABLE:
            if config.PRIMARY_TIMEFRAME == ML_TRAIN_TIMEFRAME:
                ml_prob = get_ml_probability(primary)
            elif not getattr(self, "_ml_timeframe_warned", False):
                self._ml_timeframe_warned = True
                log.warning("ML filter skipped: model is trained on %s candles but PRIMARY_TIMEFRAME is %s",
                            ML_TRAIN_TIMEFRAME, config.PRIMARY_TIMEFRAME)
        sentiment = await get_market_sentiment()

        ctx = {"source": source, "symbol": symbol, "compass": macro_ctx.get("compass"), "primary": primary,
               "htf": frames[config.TIMEFRAMES[-1]], "dirs": dirs, "news_risk": news.get("risk", 0),
               "fear_greed": macro_ctx.get("fng"), "breadth": macro_ctx.get("breadth"),
               "hour_utc": datetime.datetime.now(datetime.timezone.utc).hour, "order_book": ob,
               "ml_prob": ml_prob, "sentiment": sentiment, "qwen": self._qwen_view(),
               "vol_anomaly": detect_volume_anomaly(raws[config.PRIMARY_TIMEFRAME])}
        if source == "futures":
            ctx["funding_rate"] = await self.market.get_funding_rate(symbol, source)   # None => entry blocked

        result = select_signal(ctx)
        if self.paused or result["action"] == "HOLD":
            self.db.add_decision(symbol, source, result["action"], result["score"], result["reason"])
            return
        if time.time() - float(self.db.get_state(f"cooldown:{source}:{symbol}", "0")) < config.SIGNAL_COOLDOWN_SECONDS:
            return
        if time.time() < float(self.db.get_state(f"lock:{symbol}", "0")):
            return
        if getattr(config, "USE_BTC_COMPASS", False) and ctx["compass"] is None and symbol not in config.DIRECTION_SYMBOLS:
            return self._hold(symbol, source, result["score"], "BTC/ETH compass unavailable")
        if not self.update_data_health():
            return self._hold(symbol, source, result["score"], f"Market data outage: {self.risk.data_reason}")

        open_positions = self.db.get_open_positions()
        if any(p["symbol"] == symbol for p in open_positions):
            return
        open_symbols = [p["symbol"] for p in open_positions if p["source"] == source]
        if open_symbols:
            blocked, why = await is_highly_correlated(symbol, open_symbols, self.market,
                                                      threshold=config.CORRELATION_MAX, source=source)
            if blocked:
                return self._hold(symbol, source, result["score"], f"Blocked by Correlation: {why}")

        # Enter at the live price, never at the (possibly 59 minutes old) close of the last candle.
        candle_price = primary["price"]
        entry_price = await self._live_price(symbol, source)
        if entry_price is None:
            return self._hold(symbol, source, result["score"], "No live price available")
        drift_atr = abs(entry_price - candle_price) / primary["atr"] if primary["atr"] > 0 else 0.0
        if drift_atr > config.ENTRY_MAX_DRIFT_ATR:
            return self._hold(symbol, source, result["score"], f"Stale setup: price moved {drift_atr:.1f} ATR since the candle closed")

        try:
            rules = await self.market.get_symbol_rules(symbol, source)
        except Exception as exc:
            log.warning("Symbol rules unavailable %s/%s: %s", source, symbol, exc)
            rules = None

        symbol_volume = macro_ctx.get("tickers", {}).get(symbol, {}).get("quote_volume")
        opened = self.trader.open_position(
            symbol, entry_price, primary["atr"], result["side"], source,
            {"score": result["score"], "timeframes": dirs, "regime": result["regime"], "atr": primary["atr"], "ml_prob": ml_prob},
            stop_mult=result["stop_mult"], rr=result["rr"], strategy=result["strategy"], rules=rules, symbol_volume=symbol_volume)
        if not opened.get("success"):
            if opened.get("reason") != "Duplicate open position":
                self._hold(symbol, source, result["score"], f"Not opened: {opened.get('reason')}")
            return
        if source == "futures":
            restart_price_range(symbol)  # pre-entry ticks must never trigger a new position's stop
        self.db.add_decision(symbol, source, result["action"], result["score"], result["reason"])
        self.db.set_state(f"cooldown:{source}:{symbol}", time.time())
        await self._notify("notify_trade_opened", opened["position"])

    async def _notify(self, method, *args):
        """Notifications must never be able to break trading."""
        if not self.notifier:
            return
        try:
            await getattr(self.notifier, method)(*args)
        except Exception as exc:
            log.warning("Notification %s failed: %s", method, exc)

    async def _flush_events(self, closed):
        for row in closed or []:
            if row:
                await self._notify("notify_trade_closed", row)
        for ev in self.trader.drain_events():
            await self._notify("notify_event", ev)

    # ------------------------------------------------------------------ position monitoring
    async def settle_funding(self):
        """Apply settled Binance funding events to open futures positions (every ~5 minutes)."""
        if not config.FUNDING_ENABLED or time.time() - self.last_funding_check < 300:
            return
        self.last_funding_check = time.time()
        for p in self.db.get_open_positions():
            if p["source"] != "futures":
                continue
            try:
                last = float(self.db.get_state(f"funding_last:{p['id']}", "0"))
                opened_ms = int(datetime.datetime.fromisoformat(p["opened_at"]).timestamp() * 1000)
                events = await self.market.get_funding_history(p["symbol"], start_ms=max(last, opened_ms) + 1)
                for ev in events:
                    self.trader.apply_funding(p["id"], ev["fundingRate"], ev["fundingTime"])
            except Exception as exc:
                log.warning("Funding settlement failed for %s: %s", p["symbol"], exc)

    async def monitor_positions(self):
        # Stop/target checks run first and are never delayed by auxiliary funding requests.
        await self._check_stops()
        try:
            await asyncio.wait_for(self.settle_funding(), AUX_CHECK_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            log.warning("Funding settlement timed out after %ss; stop monitoring is unaffected", AUX_CHECK_TIMEOUT_SECONDS)

    async def _check_stops(self):
        open_positions = self.db.get_open_positions()
        if not open_positions:
            self._price_fail_since, self._alerted_outage = None, False
            self._price_missing_since.clear()
            self._price_missing_alerted.clear()
            sync_price_ranges(())
            return

        cache, by_source, missing_keys, ranges = {}, {}, set(), {}
        active_keys = {(p["source"], p["symbol"]) for p in open_positions}
        # Capture futures tick extremes between polling cycles so a wick cannot cross a
        # stop and return unnoticed. Track only symbols with open futures positions.
        sync_price_ranges({p["symbol"] for p in open_positions if p["source"] == "futures"})
        for key in set(self._price_missing_since) - active_keys:
            self._price_missing_since.pop(key, None)
            self._price_missing_alerted.discard(key)

        for position in open_positions:
            key = (position["source"], position["symbol"])
            price = await self._live_price(position["symbol"], position["source"], cache)
            if not price:
                missing_keys.add(key)
                continue

            self._price_missing_since.pop(key, None)
            self._price_missing_alerted.discard(key)
            volume = self._volume_cache.get(position["source"], {}).get(position["symbol"])
            item = {"last_price": price, "quote_volume": volume}
            if position["source"] == "futures":
                symbol = position["symbol"]
                if symbol not in ranges:
                    ranges[symbol] = drain_price_range(symbol)
                low, high = ranges[symbol]
                if low is not None and high is not None:
                    item["low"], item["high"] = low, high
            by_source.setdefault(position["source"], {})[position["symbol"]] = item

        now = time.monotonic()
        for source, symbol in sorted(missing_keys):
            key = (source, symbol)
            since = self._price_missing_since.setdefault(key, now)
            if now - since >= config.DATA_STALE_SECONDS and key not in self._price_missing_alerted:
                self._price_missing_alerted.add(key)
                log.error("No market price for open position %s/%s: its stop is NOT being monitored", source, symbol)
                await self._notify("send", f"⚠️ No market price for {source}/{symbol}: its stop-loss is not being monitored.")

        if not missing_keys:
            self._price_fail_since, self._alerted_outage = None, False
        else:
            self._price_fail_since = min(self._price_missing_since[k] for k in missing_keys)
            self._alerted_outage = all(k in self._price_missing_alerted for k in missing_keys)

        for source, prices in by_source.items():
            await self._flush_events(self.trader.update_market_prices(prices, source))

    async def _monitor_loop(self):
        while self.running:
            try:
                await self.monitor_positions()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("Position monitor error: %s", exc)
            await asyncio.sleep(config.POSITION_CHECK_SECONDS)

    # ------------------------------------------------------------------ scanning
    async def _refresh_symbols(self):
        if not config.USE_SYMBOL_SCANNER or time.time() - self.last_symbol_update < config.SYMBOL_SCAN_REFRESH_SECONDS:
            return
        try:
            new_symbols = await get_top_symbols(self.market)
            # A failed refresh must be retried; only a completed market snapshot
            # advances the refresh clock. Preserve the old universe on an empty result.
            self.last_symbol_update = time.time()
            if new_symbols:
                config.SYMBOLS = tuple(dict.fromkeys(new_symbols))
                log.info("Dynamic Scanner: watch-list updated to %d symbols.", len(config.SYMBOLS))
        except ApiCooldown:
            raise
        except Exception as e:
            log.error("Failed to update symbols: %s", e)

    def _rotate(self, source, symbols):
        if not symbols:
            return symbols
        offset = self._scan_offset.get(source, 0) % len(symbols)
        return symbols[offset:] + symbols[:offset]

    def _tracker(self, source):
        if source not in self.coverage:
            self.coverage[source] = CoverageTracker(source, self.db, stale_seconds=config.STALE_SYMBOL_SECONDS)
        return self.coverage[source]

    def shadow_summary(self):
        """Scored shadow-mode results for /api/status; recomputed at most every 10 minutes (it reads the log table)."""
        cached = getattr(self, "_shadow_cache", None)
        if cached and time.monotonic() - cached[0] < 600:
            return cached[1]
        try:
            value = shadow_report.summarize(self.db.get_intel(limit=50000))
        except Exception as exc:          # noqa: BLE001 - reporting must never break the status endpoint
            value = {"error": str(exc)}
        self._shadow_cache = (time.monotonic(), value)
        return value

    def strategy_health(self):
        """Advisory decay check on real paper trades, cached for 10 minutes. Flags only; nothing is disabled."""
        cached = getattr(self, "_decay_cache", None)
        if cached and time.monotonic() - cached[0] < 600:
            return cached[1]
        try:
            report = strategy_decay.analyze(self.db.get_closed_trades(5000))
            strategy_decay.apply_flags(self.db, report)
            value = {"report": report, "flagged": strategy_decay.flagged(self.db, [n for n in report if n != "ALL"])}
        except Exception as exc:          # noqa: BLE001 - reporting must never break the status endpoint
            value = {"error": str(exc)}
        self._decay_cache = (time.monotonic(), value)
        return value

    def coverage_report(self):
        out = {}
        for source, tracker in self.coverage.items():
            out[source] = tracker.report(tracker.universe_prev)
        return out

    async def scan_once(self):
        scan_start = time.monotonic()
        self.last_scan = time.time()
        await self._refresh_symbols()
        fng = await self.market.get_fear_and_greed()
        sources = config.MARKET_SOURCES
        for idx, source in enumerate(sources):
            deadline = scan_start + config.MAX_SCAN_DURATION_SECONDS * (idx + 1) / len(sources)
            try:
                breadth = await self.market.get_market_breadth(source)
                compass = await self._compute_compass(source)
                if compass != self.compass.get(source):
                    log.info("BTC/ETH compass (%s): %s", source, compass)
                    self.compass[source] = compass
                macro_ctx = {"fng": fng, "breadth": breadth, "compass": compass}
                tickers = await self.market.get_tickers_24h(source)
                self._volume_cache[source] = {sym: t.get("quote_volume") for sym, t in tickers.items()}
                macro_ctx["tickers"] = tickers
                await self._flush_events(self.trader.update_market_prices(tickers, source))
                if self.paused:
                    continue
                universe = list(await self.market.liquid_symbols(source))
                tracker = self._tracker(source)
                tracker.excluded = dict(getattr(self.market, "last_excluded", {}).get(source, {}))
                tracker.update_universe(universe)
                if config.FULL_UNIVERSE_SCAN:
                    priority = list(config.SYMBOLS)[:config.PRIORITY_SYMBOLS_MAX] if config.USE_SYMBOL_SCANNER else []
                    ordered = tracker.plan(universe, priority)
                    priority_set = set(priority)
                else:
                    ordered = self._rotate(source, universe)
                    priority_set = set()
                done = 0
                for symbol in ordered:
                    if time.monotonic() > deadline:
                        log.info("Scan time budget reached (%s): %d/%d symbols analyzed", source, done, len(ordered))
                        break
                    try:
                        await self._analyze(symbol, source, macro_ctx)
                        tracker.record(symbol, True, rotating=symbol not in priority_set)
                    except asyncio.CancelledError:
                        raise
                    except InsufficientCandlesError as exc:
                        tracker.record_deferred(symbol, exc, exc.retry_at,
                                                rotating=symbol not in priority_set)
                        log.info("Market warming up %s/%s: %s candles=%d/%d; retry_after=%.1fh",
                                 source, symbol, exc.interval, exc.raw_count, exc.required,
                                 max(0.0, exc.retry_at - time.time()) / 3600.0)
                    except ApiCooldown as exc:
                        # Rate limited: stop this pass now. Nothing is recorded for this symbol, so a ban can never
                        # make the rest of the universe look "attempted"; the next pass resumes from the same cursor.
                        log.warning("Scan pass stopped on API cooldown (%s): %s", source, exc)
                        self.last_error = f"{source}: {exc}"
                        break
                    except Exception as exc:
                        log.warning("Analysis skipped %s/%s: %s", source, symbol, exc)
                        tracker.record(symbol, False, exc, rotating=symbol not in priority_set)
                    done += 1
                if not config.FULL_UNIVERSE_SCAN and ordered:
                    self._scan_offset[source] = (self._scan_offset.get(source, 0) + done) % len(ordered)
                tracker.end_pass(universe)
                rep = tracker.report(universe)
                log.info("Coverage %s: %d/%d (%.1f%%) this cycle, %d cycles done, %d failed, %d stale",
                         source, rep["analyzed_this_cycle"], rep["universe_size"], rep["coverage_pct"],
                         rep["cycles_completed"], rep["failed"], rep["stale"])
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.last_error = f"{source}: {exc}"
                log.warning("Source scan failed (%s): %s", source, exc)
        self.update_data_health()
        self.db.snapshot()
        self.db.prune()

    def set_paused(self, value):
        self.paused = bool(value)
        self.db.set_state("paused", "1" if value else "0")

    def get_status(self):
        ml_loadable = bool(model_is_loadable()) if ML_AVAILABLE else False
        ml_valid = bool(model_is_valid()) if ML_AVAILABLE else False
        ml_requested = bool(getattr(config, "USE_ML_FILTER", False))
        ml_enabled = ml_requested and ML_AVAILABLE and ml_valid
        ml_reason = ("disabled by configuration" if not ml_requested
                     else "runtime dependencies unavailable" if not ML_AVAILABLE
                     else "no compatible model artifact" if not ml_loadable
                     else "model failed out-of-sample edge gate" if not ml_valid
                     else "validated model active")
        return {"running": self.running, "paused": self.paused, "last_scan": self.last_scan,
                "last_error": self.last_error, "mode": "PAPER SIMULATION", "compass": self.compass,
                "data_ok": self.risk.data_ok, "data_reason": self.risk.data_reason,
                "ws_connected": stream_state.get("connected", False), "coverage": self.coverage_report(),
                "shadow_intel": self.shadow_summary() if config.SHADOW_INTEL else None,
                "market_data_integrity": (self.market.integrity_snapshot()
                                           if hasattr(self.market, "integrity_snapshot") else None),
                "resources": resource_monitor.snapshot(config.DB_PATH),
                "strategy_health": self.strategy_health(),
                "qwen": self.qwen.status() if self.qwen is not None else {"enabled": False},
                "ml": {"requested": ml_requested, "available": bool(ML_AVAILABLE),
                       "enabled": ml_enabled, "model_loadable": ml_loadable, "model_valid": ml_valid,
                       "model_age_seconds": model_age_seconds(), "reason": ml_reason},
                "training_data": dict(self.training_status),
                "edge": dict(self.edge_status),
                "ml2_research": dict(self.ml2_status)}
