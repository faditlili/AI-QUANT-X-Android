# AI-QUANT-X Research Complete V2

## Purpose

This branch is an isolated test candidate. The original `main` branch remains unchanged.
No promotion, merge, or project replacement is permitted until the acceptance gates below pass.

## Operating boundary

- Research, data analysis, and paper simulation only.
- No real order execution or exchange credentials.
- New intelligence modules remain observational until independently validated.
- No model artifact is trusted or deserialized solely because it exists in the repository.

## Upgrade workstreams

### A. Data integrity
- [x] Strict indicator input rejects invalid, duplicate, and out-of-order timestamps.
- [x] Strict gap validation checks the complete available timestamp sequence, not only the latest 100 intervals.
- [x] Enforce exact expected candle intervals and UTC epoch-grid alignment in the market-data ingestion gate for every supported Binance timeframe; reject gaps and shifted candle opens.
- [x] Add HTF completeness checks: require every fully covered 1h/4h candle to contain all expected closed 15m constituent opens; fail closed when the latest HTF candle is not covered. Engine entry analysis is gated before indicators/signals.
- [x] Apply shared OHLCV validation at Core market-data ingestion (`data_quality.assess` with the exact exchange timeframe), and use `data_quality.require_usable` before Backtest portfolio alignment and ML2 event construction. BT2 uses the same contract, inferring regular spacing and enforcing UTC-grid alignment when `SimCfg.bar_interval_ms` is explicitly supplied. Edge remains event-native (not OHLCV): its store/collector validate integer millisecond timestamps and enforce `available_at` point-in-time visibility.

### B. Backtest and accounting
- [x] Derive Sharpe annualization periods from the actual bar duration; regression tests cover 5m, 15m, 30m, 1h, and 4h.
- [x] Reject duplicate, out-of-order, invalid, and internally gapped timestamped symbol data before portfolio timestamp intersection (regression tests added).
- [x] Reject malformed, duplicate-timestamp, and non-finite funding events before futures simulation; funding price remains a bar-close proxy and is documented as an approximation.
- [x] Expose trade-net and cash/equity reconciliation deltas in backtest reports, with a regression assertion.
- [x] Add configurable full bid/ask spread to backtest fills (half-spread on entry and exit), include it in stop-risk sizing, and report the assumption.
- [x] Include the configured spread in peak open-risk measurements as well as candidate sizing.
- [x] Add named multi-scenario cost-sensitivity runs over identical historical inputs; report returns, drawdown, fees, funding, assumptions, and quality checks without claiming scenarios are observed fills.
- [ ] Validate spread assumptions against historical quotes; add calibrated market-impact modelling and execution-model stress tests.
- [x] Explicitly distinguish the existing lagged 24h-volume slippage proxy from calibrated market impact; report that order-size/depth impact is not modelled.
- [x] Explicitly distinguish deterministic strategy scale-outs from exchange partial fills; report partial fills and queue priority as unmodelled limitations.
- [ ] Model realistic partial fills/queue priority only when timestamped order-book/trade fixtures and a validated execution policy are available.
- [x] Mark open-position equity at estimated net liquidation value, including exit slippage, half-spread, and exit fees.
- [x] Add per-symbol gross/fees/funding/net attribution and reconcile summed symbol net against portfolio net PnL.
- [x] Include spread in all open-risk observations and reject funding records for unknown symbols.
- [x] Assign funding events to explicit candle intervals; settle before intrabar exit processing using close-price notional proxy, and disclose possible conservative overcharge when exit order is unknown.
- [ ] Validate funding settlement prices/timestamps against exchange historical funding records and add a hand-calculated multi-symbol funding fixture.
### C. Market microstructure
- [x] Replace candle-colour "whale" labels with neutral high-volume candle observations; remove unsupported whale-based entry blockers and emergency exits.
- [ ] Validate AggTrades, taker flow, CVD, Open Interest, funding, and liquidation parsers against real public-data fixtures.
- [ ] Record units, source, event time, ingestion time, and coverage for every feature.
- [ ] Keep unvalidated signals advisory/observational.

### D. Research validation
- [x] Harden legacy ML holdout: require strictly increasing UTC-millisecond timestamps and use one global chronological boundary across symbols; purge training rows whose forward-label end reaches the test boundary (regression tests added).
- [x] Validate complete Auto-Tune source history on the exact 1h UTC grid before splitting; reject missing timestamps, off-grid candles, and gaps even when they occur at the train/test boundary.
- [ ] Standardize purged, embargoed, UTC-aligned walk-forward validation across symbols and add fold-boundary metadata; legacy fixed-rule walk-forward still needs explicit audit.
- [ ] Add multiple-testing controls and selection-bias reporting.
- [ ] Report calibration, Brier score, confidence intervals, and baseline comparisons.
- [ ] Prevent overlapping labels and duplicate experiments from being counted as independent evidence.
- [ ] Require reproducible evidence artifacts for every research claim.

### E. Model governance
- [ ] Record model source data, feature schema, training window, code commit, dependency versions, and SHA-256.
- [ ] Validate model compatibility without unsafe deserialization.
- [ ] Add drift and calibration monitoring.
- [ ] Fail closed when model state or feature schema is unknown.

### F. Operations and security
- [ ] Reconcile application version, documentation, and build metadata.
- [ ] Verify Android/Termux support with an actual CI job or documented device test.
- [ ] Audit request-weight rate limiting and market-specific exchange filters.
- [ ] Keep secrets out of logs and repository history.

## Acceptance gates before replacing the original project

1. Full CI passes on the exact candidate commit.
2. New regression tests cover every fixed defect.
3. Data provenance and time alignment are reproducible.
4. Backtest assumptions are explicit and cost models are tested.
5. Research reports can be regenerated from versioned inputs.
6. Security and dependency checks pass.
7. A human review confirms no real-order execution path was introduced.

A failed gate means the branch stays a test candidate. It must not be merged or used to replace `main`.
