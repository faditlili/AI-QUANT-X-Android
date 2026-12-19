# Reproducible BT2 Historical Experiment

This workflow creates a local, fixed-window experiment ledger from Binance USD-M
Futures public historical data. It is **offline paper simulation only**: it
uses no account credentials, places no orders, and does not connect to an
exchange account.

## 1. Download the source data

Run from the repository root. The example uses 1-hour candles for BTC, ETH,
and BNB, with a month of pre-evaluation warm-up history. The downloader also
collects funding history for the same symbols.

```bash
python scripts/binance_historical_data.py \
  --symbols BTCUSDT ETHUSDT BNBUSDT \
  --intervals 1h \
  --start 2024-12-01T00:00:00Z \
  --end 2026-12-09T00:00:00Z \
  --output-dir data/binance_futures
```

The end time is one hour after the final scored candle's open, so that candle
has closed and is included. The generated `download_manifest.json` records
coverage and row counts. Keep the CSVs and manifest together. They are local
research inputs and are intentionally not committed to GitHub.

If a download is interrupted, resume it with the downloader's `--resume`
option. Do not mix files from different symbols, intervals, or date ranges.
The experiment runner rejects missing candles, off-grid timestamps, unequal
symbol timestamp arrays, manifest mismatches, and absent funding files.

## 2. Run the frozen candidate set

The initial candidate universe is versioned in
`research/bt2_candidate_grid.json`: four strategy families crossed with two
RSI periods and two fast-EMA periods (16 parameter configurations). Risk,
maximum holding period, data universe, execution assumptions, and evaluation
window are shared across candidates.

```bash
python scripts/run_bt2_experiment.py \
  --input-dir data/binance_futures \
  --output-dir reports/bt2_experiment \
  --symbols BTCUSDT ETHUSDT BNBUSDT \
  --interval 1h \
  --start 2025-01-01T00:00:00Z \
  --end 2026-12-08T23:00:00Z
```

The start and end values are inclusive candle-open UTC timestamps. The runner
uses 120 preceding candles for indicator warm-up by default. Each signal is
generated from a completed candle and BT2 executes it at the next candle open.
The scored return stream covers only the requested evaluation window.

The script writes:

- `experiment_ledger.json`: every candidate's parameters, config hash,
  status, timestamped simple net portfolio returns, and shared metadata.
- `experiment_report.json`: ledger validation, candidate summaries,
  dataset/source-code/configuration hashes, cost assumptions, and diagnostics.

The initial execution assumptions are explicit: futures simulation, 1x
leverage, 1% candidate risk, project futures fee schedule, configured flat
slippage, no extra market-impact model, and historical funding events supplied
to BT2. The frozen candidate grid contains 16 candidates. Do not edit the grid
after looking at results; create a new versioned grid and a new experiment
when testing a different hypothesis.

## 3. Evidence and limitations

The runner hashes the exact source CSVs, download manifest, candidate grid,
strategy configuration, and research source files. It verifies that every
candidate produces a complete return stream on the same UTC bar grid. It does
not impute missing data. Failed candidates remain in the ledger and make the
ledger incomplete if they do not have a complete stream.

DSR and PBO are attempted only after the full ledger passes validation. The
DSR selected-trial input is the highest full-window sample Sharpe, explicitly
for a post-selection diagnostic; it is not a model recommendation. PBO uses
contiguous CSCV blocks. If any trial or partition is degenerate, the report
keeps the diagnostic as `not_computed` with the reason rather than inventing
a value.

Important limitations:

- A valid manifest and file hash identify the input files; they do not prove
  Binance historical coverage is complete. Funding event schedules can vary,
  so row counts alone cannot prove no funding event is missing.
- News, sentiment, order-book, breadth, and ML probability are not
  reconstructed by this adapter. They are explicitly marked unavailable in
  the report. The BTC/ETH compass is computed only when both symbols are in
  the selected universe.
- The strategy configuration and code hashes make the run traceable. They do
  not establish that the strategy has predictive value.
- DSR/PBO are offline research diagnostics, not forecasts, financial advice,
  deployment approval, or permission to activate real trading.

The script does not upload the data or reports. Keep the generated files on
the device or in a private research location.
