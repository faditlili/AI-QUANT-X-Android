# ML2 + Edge Offline Research Runner

This runner is a research-only bridge across the existing OHLCV, Edge point-in-time store,
ML2 triple-barrier labels, BT2 execution-cost arithmetic, multi-symbol UTC purging, and
the ML2 out-of-sample evidence gate. It does not import or call the live trading engine,
submit orders, change risk settings, or enable any feature flag.

## Inputs

Each `--input` is a CSV with:

```csv
timestamp,open,high,low,close,volume,side
```

- `timestamp` is an integer Unix-millisecond UTC timestamp. Binance kline exports normally
  use candle-open timestamps; the default `--timestamp-kind open` converts them to candle
  close timestamps for Edge alignment. Use `--timestamp-kind close` only when the CSV
  already contains candle-close timestamps.
- OHLCV rows must be strictly increasing, finite, and internally consistent.
- `side` is the primary strategy signal known at that candle close: `1` long, `-1`
  short, `0` no signal. The runner intentionally does not invent a signal strategy.
- Alternatively, omit `side` and pass `--signals-csv` with
  `symbol,timestamp,side`. Its timestamps must exactly match the source timestamp
  convention in the OHLCV file. Missing signal rows mean no signal. Multi-symbol
  signal files must include `symbol`.

Optional funding CSV:

```csv
symbol,fundingTime,fundingRate
BTCUSDT,1735689600000,0.0001
```

Funding timestamps are parsed as exact integer milliseconds; do not export them through
spreadsheet floating-point formatting.

Optional `--edge-db PATH` points to the separate Edge SQLite database populated by the
Edge collector/backfill. Edge features are aligned at each candle close and constrained
by `available_at <= as_of`. Missing or stale values remain missing; events with incomplete
feature rows are excluded rather than filled with neutral guesses. Without `--edge-db`,
the runner evaluates the causal price/volume feature set only.

## Exporting the project's real strategy signals

The runner does not fabricate EMA/RSI signals. To produce the optional signals CSV from
the same strategy-selection code used by the existing historical backtest, use the
additive `signal_log` argument:

```python
import pandas as pd
from backtest import run_backtest

signals = []
result = run_backtest(
    ohlcv_df,                 # same UTC-ms OHLCV frame used for the backtest
    strategies=None,          # project-configured strategy set
    source="futures",
    symbol="BTCUSDT",
    funding=funding_events,   # optional settled funding events
    signal_log=signals,       # opt-in; does not change the backtest result
)
pd.DataFrame(signals).to_csv("signals.csv", index=False)
```

The exported `timestamp` is the source candle-open timestamp in UTC milliseconds,
which matches the default `--timestamp-kind open` input convention. The
`signal_close_timestamp` records when the strategy decision was made. The export
contains only strategy-approved candidate signals produced by the existing backtest loop
after its current position and cooldown checks. These candidates are not a guarantee that
the portfolio sizing and risk checks later opened a position. A zero-row export means no
candidate signals were generated; do not replace it with synthetic labels.

## Example

```bash
python scripts/ml2_research.py \
  --input BTCUSDT=data/BTCUSDT_5m.csv \
  --input ETHUSDT=data/ETHUSDT_5m.csv \
  --signals-csv data/primary_signals.csv \
  --funding-csv data/funding.csv \
  --edge-db edge_data.db \
  --period 5m --timestamp-kind open --source futures \
  --horizon 24 --n-splits 5 --min-selected 100 \
  --output-dir reports/ml2_research
```

The OHLCV and signal files must use the same UTC timestamp convention. The primary
signal source is external by design: this runner does not silently substitute EMA/RSI
signals for the project's actual strategy.

## Execution and validation assumptions

- Labels enter at the next candle open after the signal candle closes.
- The default order quantity is one base unit (`--quantity 1`). R is normalized by
  initial stop risk; quantity is still material when the optional square-root impact
  model is enabled. Supply a realistic fixed quantity for the market being researched.
- Fees and slippage default to the existing BT2/Legacy configuration when omitted.
  Explicit `--fee`, `--slippage-bps`, and `--impact-coeff` override those assumptions.
  Impact is an assumption, not a calibrated market-impact model.
- Funding is applied only when a funding CSV is supplied. No missing funding data is
  synthesized.
- Multi-symbol folds split on shared UTC signal times and purge training labels whose
  exit reaches the next test boundary. The model is fitted/calibrated only on past data.
- The evidence gate compares selected out-of-sample net R with the accept-every-primary-
  signal baseline and abstains when evidence is insufficient. A PASS is not a promise
  of future profitability; validate with genuinely unseen periods, realistic costs,
  sufficient symbols/regimes, and independent data-quality checks.

## Outputs

- `events.csv`: event-level features, labels, fills, fees, funding, R, and UTC timestamps.
- `evidence_report.json`: input provenance, execution assumptions, Edge coverage,
  walk-forward settings, fold-level evidence, and the final gate verdict.

A successful run can legitimately return `ABSTAIN / NOT PROVEN`. This is not a pipeline
failure; it means the available data did not establish a robust edge.
