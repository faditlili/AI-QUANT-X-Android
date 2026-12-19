# Isolated Training Data Archive

## Scope and safety

The archive is separate from the paper-simulation SQLite database. It stores public market and derivatives observations only:

- symbol, market source, timeframe and UTC candle timestamps;
- OHLCV, quote volume and taker-buy volume when supplied by the exchange;
- capture timestamp for provenance;
- public Edge observations with their original `available_at` timestamps, so ML2 can enforce point-in-time visibility. This includes public, market-wide long/short ratios aggregated across global or top-trader accounts/positions; these are not the user's personal account or position records.

It does **not** export personal positions, balances, equity, decisions, ledger rows, user identifiers, API credentials or Telegram secrets. It does not place orders or change paper-simulation accounting.

## Enable capture

Capture is opt-in and disabled by default. Set these Railway variables only after reviewing the change:

- `TRAINING_DATA_CAPTURE_ENABLED=true`
- `TRAINING_DB_PATH=/data/training_data.db`

The archive is created on the existing persistent volume at `/data`, in a database distinct from `DB_PATH`. The engine records closed candles for configured timeframes only after multi-timeframe data validation succeeds. Duplicate candles are ignored. If an exchange later supplies different values for an already archived closed candle, the original row remains immutable and the incoming revision is recorded in the `candle_conflicts` quarantine table with a SHA-256 identity and both payloads. That one conflict is skipped without rolling back unrelated valid candles in the same batch. Invalid OHLC, unaligned timestamps and unfinished candles remain rejected. Capture errors are logged and do not alter simulation decisions.

The archive starts accumulating when capture is enabled. It does not magically contain historical candles from before that point. The existing `scripts/binance_historical_data.py` downloader writes CSV files, but this PR does **not** add a validated importer from those CSVs into `TrainingDataStore`. Do not assume the ML2 builder consumes those downloaded CSVs: it reads the SQLite archive directly. Until a separate importer is implemented and validated, capture is forward-only unless an operator performs a separately reviewed import.

Edge collection is managed by the Engine when `FF_ADVANCED_DATA=true`. It uses the shared market-data client and writes to a separate `EDGE_DB_PATH` database (default `/data/edge_data.db`). The collector is optional and must never share the paper ledger. The standard Edge collector does not fetch historical funding settlements, and this archive does not add a funding-CSV-to-EdgeStore importer. Futures ML2 evidence therefore remains `ABSTAIN / NOT PROVEN` until adequate historical funding rows are independently loaded into EdgeStore and coverage is validated.

## Export

Run:

```bash
python scripts/export_training_data.py --db /data/training_data.db --output training_data
```

The exporter reads the isolated market archive and, when present, the separate EdgeStore database in read-only mode. Automatic GitHub publication first creates independent, consistent SQLite snapshots with SQLite's online backup API; it never copies a live database file or its WAL/SHM sidecars. It writes deterministic gzip-compressed monthly CSV partitions under `training_data/market_data/<source>/<symbol>/<interval>/<YYYY-MM>.csv.gz` and, when the separate Edge database exists, `training_data/edge_data/<kind>/<symbol>/<period-or-none>/<YYYY-MM>.csv.gz`. Manifests are written to `training_data/manifests/market_data_manifest.json` and `training_data/manifests/edge_data_manifest.json`. Each partition contains one UTC calendar month to keep individual GitHub blobs bounded. Each manifest records row counts, time coverage, byte sizes and SHA-256 checksums. It never copies either SQLite database, WAL files or the simulation database.

The manifest is authoritative: consumers should load only the files listed in it and verify each checksum before research.

## ML2 boundary

Market candles are raw observations, not supervised labels. The ML2 research runner requires an explicit side signal source (a `side` column or a timestamp-keyed `--signals-csv`). This archive does not fabricate buy/sell signals. Signal generation, Triple-Barrier labels, funding alignment, Edge point-in-time availability and temporal validation remain separate, auditable research steps.

## Automatic GitHub publication

The publisher is implemented but disabled by default. To enable it after review, configure these Railway variables:

- `TRAINING_DATA_CAPTURE_ENABLED=true`
- `TRAINING_DATA_SYNC_ENABLED=true`
- `TRAINING_DATA_GITHUB_REPO=faditlili/AI-QUANT-X`
- `TRAINING_DATA_GITHUB_BRANCH=training-data`
- `TRAINING_DATA_SYNC_INTERVAL_SECONDS=86400`

Configure `TRAINING_DATA_GITHUB_TOKEN` as a Railway secret only. Use a fine-grained GitHub token restricted to this private repository with Contents read/write permission. Never put the token in `.env.example`, source files, logs, manifests or exported data.

The publisher creates consistent market and Edge snapshots while their collectors continue running, verifies every partition against its manifest, rejects unsafe paths, and enforces 25 MiB per file / 512 MiB per snapshot. Transient SQLite busy/locked errors are retried during snapshot creation; failed GitHub publications are retried with bounded backoff instead of waiting for the next daily cycle. An Edge-only dataset is publishable even when the market-candle archive is still empty. It writes only verified `training_data/` market and allowlisted public Edge files to the dedicated `training-data` branch. Edge `available_at` values are preserved unchanged. That branch contains only training-data paths and is not the Railway deployment branch. Published partitions are append-only: a smaller or incomplete later export cannot delete historical partitions. Snapshot commits retain the prior data-branch commit as their parent and update the branch without force, so concurrent or stale publishers are rejected rather than silently overwriting a newer snapshot. The code branch `main` is never updated by the publisher.

The GitHub token remains a Railway secret and is never written to source control. The paper-simulation ledger is intentionally excluded from this public-market data branch; it is covered by the separate local SQLite backup facility. Local backups under `/data/backups/` share the same Railway volume and therefore are not an off-volume disaster-recovery copy. A GitHub token must be added by the repository owner before automatic publication can work.

## Build and evaluate the ML2 research dataset

The raw archive contains market observations, not supervised targets. Generate primary signals with the same historical strategy path used by the project, then delegate features, Triple-Barrier labels, execution costs, optional point-in-time Edge alignment and the purged UTC walk-forward evidence gate to the existing ML2 runner:

```bash
python scripts/build_ml2_dataset.py \
  --db /data/training_data.db \
  --source futures \
  --interval 1h \
  --symbols BTCUSDT,ETHUSDT,BNBUSDT,SOLUSDT,XRPUSDT \
  --output-dir reports/ml2_archive_research
```

The default signal generator calls `backtest.run_portfolio_backtest(..., signal_log=...)`; it does not invent a separate strategy. Only signals from completed candles are emitted, keyed by the candle-open UTC timestamp. The ML2 runner then aligns Edge features at candle close and creates labels using the following bars. Historical funding observations are read from the separate EdgeStore when that file exists.

Add `--edge-features --edge-db /data/edge_data.db` only when the Edge archive has adequate point-in-time coverage. Incomplete or stale Edge rows are excluded rather than filled with fabricated values; this can reduce the usable event count substantially. Without `--edge-features`, the run can still use available historical funding events for futures labels.

The command requires at least `warmup + 50` contiguous candles per selected symbol (default warmup 120). It refuses missing/irregular candles, duplicate symbols/signals, malformed OHLCV and short signals for spot. It reads the archive read-only and writes only research artifacts under the selected output directory. For futures, the same historical funding events are passed to both the signal backtest and ML2 labels; if funding coverage is missing or incomplete for any selected symbol, the evidence gate is forcibly set to `ABSTAIN / NOT PROVEN`. The evidence gate may also abstain when there are too few events or the out-of-sample evidence is weak. A passing research gate is not an instruction to deploy a model; no live or paper-simulation model is replaced by this command.

## Consistency and recovery boundaries

- `/data/ai_quant_x.db` is the private paper-simulation ledger. The local `backup.py` facility uses SQLite's online backup API, validates integrity and SHA-256 manifests, and keeps a bounded local history. Never publish this database to the market-data branch.
- `/data/training_data.db` and `/data/edge_data.db` are exported as verified, deterministic CSV.GZ partitions to the private `training-data` branch. This is a data export, not a byte-for-byte SQLite backup; the manifests and checksums make the exported observations independently verifiable.
- Never copy a live `.db`, `-wal`, or `-shm` file manually. Use SQLite's online backup API.
- A same-volume local backup does not protect against loss of the Railway volume. A Railway-managed volume backup or a separately secured off-volume backup is required for full disaster recovery of the private ledger.
