# Changes since the uploaded zip

## Full integrity audit (security hardening and fail-safe fixes)
- `config.py`: `TRUSTED_PROXY` now defaults to true only on Railway (detected via `RAILWAY_*`) and false elsewhere. With no proxy in front, trusting `X-Forwarded-For` let a client forge its address and bypass the login lockout. An explicit `TRUSTED_PROXY=true/false` still wins.
- `config.py`: when `CSRF_SECRET` is unset it is derived (SHA-256) from `DASHBOARD_KEY` instead of being random per process, so login forms and CSRF cookies survive restarts/redeploys.
- `news_engine.py`: a total feed outage no longer reports "available, zero risk". Last good headlines are kept, retries back off (60 s), and headlines older than 6 refresh periods are reported unavailable.
- `rss_safe.py` (new), used by `news_engine.py` and `sentiment_engine.py`: rejects DTD/entity declarations (entity-expansion bombs), UTF-16 smuggling and oversized feeds.
- `accounting.py`: `size_position` rejects non-finite equity/cash and non-finite results; `check_portfolio_limits` returns `(False, reason)` for an incomplete candidate instead of raising `KeyError`.
- Cleanup: unused imports/variables removed, a stale funding-gap constant whose comment contradicted the code, `stacklevel` on a re-emitted warning.
- Tests: `tests/test_full_integrity_audit.py` (new); `tests/test_backup.py` child process no longer depends on the working directory; `tests/test_dashboard_csrf.py` models a Railway proxy explicitly.

## Phase 1 - full-universe coverage
- `coverage_tracker.py` (new): persistent cursor, cycle accounting, failed/stale symbols, universe change history.
- `market_data.py`: `universe_breakdown()` and `liquid_symbols()` return every eligible Spot / USDT-M Futures market (no fixed cap), with exclusion reasons.
- `engine.py`: scans in rotating passes, scanner movers first, coverage in `get_status()["coverage"]` (`/api/status`).
- `config.py` / `.env.example`: `FULL_UNIVERSE_SCAN` (false = old top-50 behaviour), `PRIORITY_SYMBOLS_MAX`, `STALE_SYMBOL_SECONDS`.
- `requirements-termux.txt`, `requirements-research.txt`, README.

## Phase 2 - advisory intelligence engines (standalone, NOT wired into trading decisions)
- `data_quality.py`: VALID / PARTIAL / STALE / INVALID / MISSING gate, closed-candle helper.
- `market_regime.py`: regime + volatility state, evidence, uncertainty, transition history.
- `volatility_engine.py`: expansion, potential/confirmed/failed breakout, abnormal volume (no direction), liquidity trap.
- `reversal_engine.py`: early warning -> candidate -> confirmed, failed/invalidated tracker, causal historical hit-rate with CI.
- `quant_common.py`: shared causal helpers.

Tests: `cd tests && python -m unittest discover -s . -p "test_*.py"` -> 405 tests, OK (7 skipped: need real fastapi/telegram).

## Phase 3 - cross-market and risk intelligence (standalone, read-only, advisory)
- `cross_market.py`: rolling correlation, relative strength, correlation breakdown, clusters, spot/futures dislocation.
- `hedge_engine.py`: exposure (gross/net/heat), scenario comparison (no change / reduce / partial close / correlated hedge) with fees, slippage, funding, basis-risk note, hedge effectiveness. Never changes positions.
- `portfolio_survival.py`: stress tests (synchronous drop, adverse volatility, gap through stop, slippage x5), risk contribution, max drawdown and recovery, expected shortfall.

## Phase 4 - shadow mode (log-only)
- `shadow_intel.py`: runs regime / volatility / reversal engines on every analyzed symbol and logs the result; errors are swallowed.
- `database.py`: new table `intel_log` (CREATE IF NOT EXISTS, no change to existing tables), `add_intel()` (one row per candle, bounded to 50,000 rows), `get_intel()`.
- `engine.py`: one guarded call in `_analyze` (flag `SHADOW_INTEL`, default on). Decisions are unaffected.
- Purpose: collect real forward data to measure the engines before any decision uses them.

## Phase 5 - scoring the shadow log
- `shadow_report.py`: matches every logged signal with the price N candles later, compares the hit rate with the base rate, gives a Wilson 95% CI and a verdict (INSUFFICIENT EVIDENCE / NO EDGE SHOWN / POSITIVE IN SAMPLE). Needs 30+ decided signals per group.
- `engine.py`: `/api/status` now includes `shadow_intel` (cached 10 minutes).

## Phase 6 - Telegram visibility
- `/coverage`: scan progress per market (analyzed / universe, cycles, failed, stale, rough time left).
- `/intel`: shadow-mode scoring per engine with the base rate and verdict.
- Both are read-only, admin-only (same guard as every other command) and covered by the existing authorization tests.

## Phase 7 - deployment readiness
- `preflight.py`: run `python preflight.py` before deploying. FAIL = paper-only guarantee, risk limits, schema/migration or integrity problem, or a required package missing. NOTE = optional package missing, with the fallback that keeps the system running.
- `resource_monitor.py`: memory, process RSS, load, disk, DB size (reads /proc, never raises) -> `/api/status` field `resources` (OK / LOW / CRITICAL).

## Phase 8 - strategy decay detection
- `strategy_decay.py`: compares each strategy's last 20 closed paper trades with its own earlier history (needs 50+ trades). REVIEW only when recent expectancy is 2+ standard errors lower. Flags are advisory, persistent and logged; they are cleared only by `clear_review(db, name, note)` with a written re-test note. Nothing is disabled automatically and history is never deleted.
- `engine.py`: `/api/status` field `strategy_health` (cached 10 minutes).


## Phase 12 - dashboard intelligence and operational health integration
- Surface persisted Spot/Futures scan coverage, failures, stale symbols, completed cycles and estimated completion time in the System Health view.
- Display shadow-mode sample hit rates alongside their base rates and preserve the explicit in-sample / no-edge / insufficient-evidence caveats.
- Expose resource pressure (available memory, free disk, process RSS and database size) and advisory strategy-decay assessments in the dashboard.
- Keep all new panels read-only; no intelligence metric changes entry decisions, position state, or risk limits.
- Add bilingual labels, static frontend assertions and realistic headless UI fixtures.

## Qwen local assistant (optional, advisory by default) - 2026-12-07
- Added `qwen_client.py` and `qwen_analyst.py`: local llama.cpp client, strict JSON market commentary, cache, timeout and circuit breaker.
- Added background-only Qwen integration to `engine.py`, cached headline reuse in `sentiment_engine.py`, and an optional soft caution in `strategies.py`.
- Added `QWEN_*` configuration, safe preflight URL/port diagnostics, Arabic operating notes and focused tests.
- Qwen remains OFF by default; advisory mode is the default. No order execution or risk-limit authority is added.


## Phase 9 - BT2 input integrity (2026-12-08)
- Validate that the market-frame mapping is non-empty and that every symbol supplies finite, positive, internally consistent OHLC prices plus finite non-negative volume.
- Require finite, integer, strictly increasing timestamps and exact timestamp equality across all simulated symbols.
- Validate Mark high/low data; when Mark timestamps are provided, require exact alignment with market bars while preserving legacy timestamp-free Mark frames.
- Reject malformed event indices, sides, and non-finite/non-positive stop/target distances instead of silently accepting or skipping invalid inputs.
- Add focused regression tests for malformed candles, volumes, timestamps, Mark alignment, and event payloads.


## Phase 10 - dashboard CSRF enforcement (2026-12-08)
- Render a purpose-bound CSRF token into the login form and reject missing/invalid login tokens.
- Issue a session-bound, SameSite=Strict CSRF cookie after login and on authenticated safe requests.
- Require a matching HMAC-validated CSRF token for every authenticated state-changing dashboard request.
- Send the token from the dashboard API wrapper and the native logout forms; clear it on logout.
- Add ASGI-level tests for login, rejected mutations, valid header submissions, and valid form submissions.


## Phase 11 - causal Edge-to-ML2 research bridge (2026-12-08)
- Add point-in-time alignment of open-interest, taker-flow, long/short, premium/funding and CVD features using EdgeStore.available_at at each bar close.
- Missing or stale Edge observations remain NaN; ML2 excludes incomplete events instead of fabricating neutral values. Coverage diagnostics are attached to the aligned feature frame.
- Allow ML2 event building to consume aligned Edge features and automatically include them in the evidence gate when supplied.
- Route ML2 event labels through shared BT2 execution fees, slippage, volume, funding and optional order-size/impact inputs; retain fill, fee and funding diagnostics on each event.
- Tighten ML2 execution timestamp validation to reject fractional and boolean timestamps.
- Research-only: no Legacy Core imports, live decision path, or order authority is added.
