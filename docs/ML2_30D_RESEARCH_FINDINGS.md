# ML2 30-Day Research Findings (2026-11-08 to 2026-12-08)

> **Research-only record. Not a production signal, strategy approval, or evidence of a durable trading edge.**
>
> This report records one local research run supplied by the project operator. The market-data CSVs and generated event files remain local and are intentionally not committed to the repository.

## Scope and provenance

- Market: Binance USD-M perpetual futures public OHLCV and funding data.
- Symbols: BTCUSDT, ETHUSDT, BNBUSDT.
- Candle intervals downloaded: 5m, 15m, 1h, 4h.
- Research interval used by ML2: 5m.
- OHLCV coverage: 30 days, 8,640 bars per symbol; 37,260 bars across all 12 symbol/interval files.
- Data audit reported zero errors: expected row counts, unique and increasing timestamps, expected interval spacing, valid OHLCV ranges, and no detected gaps.
- Funding audit: 91 rows per symbol, 273 total; funding timestamps aligned to the expected 8-hour schedule.
- Strategy signal export: 1,453 events, saved locally as `strategy_signals_5m.csv`.
- Signal export records strategy candidates accepted by the backtest selection path after position/cooldown checks. They are **not necessarily executed trades**.
- The ML2 run used the existing offline research runner, existing BT2 execution/cost assumptions, multi-symbol UTC purged walk-forward validation, and the existing evidence gate.

## Data alignment audit

The correct join key is:

- `events.signal_ts_ms` = signal candle **close** timestamp.
- `signals.signal_close_timestamp` = signal candle **close** timestamp.

Joining on `signals.timestamp` would be incorrect because that field is the candle-open timestamp.

The corrected one-to-one join produced:

| Join result | Rows |
|---|---:|
| Matched | 1,453 |
| Event rows without a signal | 0 |
| Signal rows without an event | 0 |
| Missing strategy labels after join | 0 |

This establishes complete strategy attribution for this exported sample.

## ML2 evidence-gate result

**Outcome: ABSTAIN / NOT PROVEN.**

Reasons reported by the gate:
- Selected trades were not demonstrably profitable after costs.
- Improvement over the accept-all primary-signal baseline was not statistically significant.

Validation configuration:
- Model: HistGradientBoosting (`hgb`)
- Walk-forward splits: 5 configured; 4 usable
- Out-of-sample events: 942
- Selected events: 605
- Minimum selected events: 100
- Minimum fold win rate: 0.60
- Bootstrap samples: 2,000
- Seed: 0
- Baseline: accept every primary signal

Aggregate OOS metrics:

| Metric | Value |
|---|---:|
| Mean R, all primary signals | -0.625746 |
| Mean R, selected signals | -0.580758 |
| Improvement CI lower bound | -0.027684 |
| Fold win rate | 0.75 |
| Usable folds | 4 |
| Model Brier score | 0.234253 |
| Baseline Brier score | 0.237152 |

The positive difference between the two mean-R figures is not sufficient evidence of an edge: the improvement confidence bound crosses zero, and the gate correctly abstained.

Fold details:

| Fold | Fit | Calibration | Test | Threshold | Selected | Mean R all | Mean R selected |
|---|---:|---:|---:|---:|---:|---:|---:|
| 0 | — | — | — | — | — | — | skipped: insufficient fit/calibration data |
| 1 | 385 | 122 | 235 | 0.45 | 53 | -0.6629 | -0.3028 |
| 2 | 568 | 178 | 234 | 0.30 | 139 | -0.5780 | -0.5643 |
| 3 | 739 | 231 | 250 | 0.35 | 225 | -0.7060 | -0.7404 |
| 4 | 925 | 305 | 223 | 0.35 | 188 | -0.5467 | -0.4802 |

## Outcome distribution for all 1,453 labeled events

| Metric | R |
|---|---:|
| Mean | -0.745783 |
| Standard deviation | 1.183334 |
| 5th percentile | -1.978836 |
| 25th percentile | -1.629810 |
| Median | -1.401075 |
| 75th percentile | 0.524672 |
| 95th percentile | 1.210802 |
| Minimum | -2.603693 |
| Maximum | 1.859323 |

### By strategy

| Strategy | Events | Mean R | Median R | Win rate |
|---|---:|---:|---:|---:|
| breakout | 333 | -0.7718 | -1.4602 | 0.3453 |
| dip_buyer | 45 | -0.7186 | -1.2508 | 0.2667 |
| mean_reversion | 34 | -0.6576 | -1.2929 | 0.3235 |
| trend | 1,041 | -0.7415 | -1.4090 | 0.3353 |

### By market regime

| Regime | Events | Mean R | Median R | Win rate |
|---|---:|---:|---:|---:|
| HIGH_VOL | 149 | -0.4392 | -1.2316 | 0.3691 |
| RANGE | 34 | -0.6576 | -1.2929 | 0.3235 |
| SQUEEZE | 197 | -0.8137 | -1.4602 | 0.3350 |
| TRANSITION | 118 | -0.8675 | -1.4893 | 0.3220 |
| TREND | 955 | -0.7677 | -1.4276 | 0.3319 |

### Exit reasons

The labeling implementation defines reason codes as:
- `0`: stop loss (SL)
- `1`: take profit (TP)
- `2`: horizon exit

| Strategy | SL share | TP share | Horizon share |
|---|---:|---:|---:|
| breakout | 0.640 | 0.357 | 0.003 |
| dip_buyer | 0.667 | 0.289 | 0.044 |
| mean_reversion | 0.588 | 0.324 | 0.088 |
| trend | 0.625 | 0.349 | 0.026 |

## Interpretation and limitations

1. No strategy in this sample demonstrated positive average R. This is a diagnostic result for this sample, not proof that the strategies can never work.
2. The sample covers only three symbols and approximately 30 days. It is too short and narrow to establish robustness across market regimes or future periods.
3. The ML2 evidence gate's ABSTAIN result is the correct outcome and must not be bypassed by lowering thresholds, weakening validation, or changing the baseline.
4. The reported signal candidates must not be represented as 1,453 executed live trades.
5. The run used a fixed base-quantity assumption of 1.0. This does not equalize monetary risk across BTC, ETH, and BNB.
6. Fees are reported in quote-currency amounts, while R is normalized by a per-event risk unit. Raw fee totals must not be compared directly with R.
7. A rigorous decomposition of gross price movement, fees, funding, and slippage in risk-unit terms requires exporting the exact per-event risk unit and raw pre-fill prices. Those fields were not included in the supplied `events.csv`; do not infer them from adjusted fills.
8. No strategy, symbol, model, or regime should be promoted to production based on these results.

## Follow-up research work

- Add an analysis-only export of exact risk-unit, raw entry/exit prices, fill prices, fee amount, funding amount, and their normalized R contributions.
- Add tests proving that any added diagnostics do not change event count, fills, `R`, `y`, or the evidence-gate decision.
- Repeat validation on substantially longer history, more symbols, and distinct market regimes before drawing strategy conclusions.
- Keep ML2 advisory/research-only and retain the existing evidence gate.
- Do not enable live trading as part of this research work.

## Reproducibility artifacts (local, not committed)

The operator reported the following local outputs:
- `data/binance_30d/` — audited OHLCV and funding CSVs.
- `data/binance_30d/strategy_signals_5m.csv` — 1,453 exported strategy candidates.
- `reports/ml2_30d_first/events.csv` — labeled event outcomes.
- `reports/ml2_30d_first/evidence_report.json` — ML2 gate report.

These artifacts are not present in the Git repository. Reproduce the run using the documented `scripts/ml2_research.py` command and the matching local input files.
