# Binance Historical Futures Data Downloader

Local, research-only downloader for public **Binance USD-M Futures** market data. It uses unauthenticated GET endpoints only: no API keys, private account history, balances, orders, or trading configuration.

## Default collection

From the repository root:

```bash
python scripts/binance_historical_data.py
```

Defaults: BTCUSDT, ETHUSDT, BNBUSDT; intervals 5m, 15m, 1h, 4h; earliest available endpoint history through now; output directory `data/binance_futures/`.

For each symbol/interval, it writes `SYMBOL_INTERVAL.csv` with exact integer millisecond `timestamp` (candle-open), OHLCV and Binance quote-volume/trade/taker-buy fields. It writes `SYMBOL_funding.csv` and `download_manifest.json` with row counts, first/last timestamps and detected candle gaps. The still-forming candle is excluded.

The repository ignores `data/`; market history stays on the device and is not committed to GitHub.

## Termux

```bash
cd ~/AI-QUANT-X
python scripts/binance_historical_data.py
```

Only the Python standard library is required.

## Choose a time range

```bash
python scripts/binance_historical_data.py \
  --symbols BTCUSDT ETHUSDT BNBUSDT \
  --intervals 5m 15m 1h 4h \
  --start 2023-01-01T00:00:00Z \
  --end 2026-12-08T00:00:00Z \
  --output-dir data/binance_futures
```

Times accept UTC ISO-8601 or Unix milliseconds. The default start of zero asks Binance for its earliest retained records. Listing dates and endpoint retention differ by symbol and interval.

## Resume an interrupted download

```bash
python scripts/binance_historical_data.py --resume
```

Resume continues after the last saved candle/funding timestamp. Without `--resume`, matching output files are replaced. Use a new output directory when changing the requested range to avoid mixing coverage.

## Validate and use with ML2

Check `download_manifest.json`. Duplicate or out-of-order timestamps stop the run; aligned missing candle intervals are counted, while off-grid timestamp spacing is reported separately as irregular. Gaps are never filled with synthetic candles. The generated OHLCV matches `scripts/ml2_research.py` input columns. That runner still requires genuine primary strategy signals: provide a `side` column or a matching `--signals-csv`; do not invent signals. Funding schema is `symbol,fundingTime,fundingRate`.

```bash
python scripts/ml2_research.py \
  --input BTCUSDT=data/binance_futures/BTCUSDT_5m.csv \
  --input ETHUSDT=data/binance_futures/ETHUSDT_5m.csv \
  --signals-csv data/primary_signals.csv \
  --funding-csv data/funding_all.csv \
  --period 5m --timestamp-kind open --source futures \
  --output-dir reports/ml2_research
```

## API behaviour and limitations

- Klines paginate in batches up to 1,500; funding in batches up to 1,000.
- HTTP 418/429 and transient network/server errors use bounded backoff.
- Requests are sequential with a short pause between full pages.
- Binance retention, rate limits and historical coverage can vary; a successful request does not prove complete history.
