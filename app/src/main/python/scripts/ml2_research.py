#!/usr/bin/env python3
"""Offline ML2 + Edge research runner. Never imports or invokes the live trading engine.

Input CSVs:
  OHLCV: timestamp,open,high,low,close,volume[,side]
  Signals (optional): symbol,timestamp,side
  Funding (optional): symbol,fundingTime,fundingRate

Binance kline timestamps are normally candle-open times; --timestamp-kind open converts
them to close times for point-in-time Edge alignment while retaining open times for funding.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from edge.client import PERIOD_MS
from edge.store import EdgeStore
from ml2.edge_features import align_edge_features
from ml2.features import build_events
from ml2.labeling import LabelCfg
from ml2.multisymbol import attach_symbol_timestamps, combine_symbol_events
from ml2.gate import evaluate_meta
from timestamp_utils import integer_vector


OHLCV_COLUMNS = ("open", "high", "low", "close", "volume")


def parse_symbol_path(value: str) -> tuple[str, str]:
    if "=" not in value:
        raise argparse.ArgumentTypeError("--input must be SYMBOL=PATH")
    symbol, path = value.split("=", 1)
    symbol, path = symbol.strip().upper(), path.strip()
    if not symbol or not path:
        raise argparse.ArgumentTypeError("--input must be SYMBOL=PATH")
    return symbol, path


def _sha256_file(path):
    """Hash an input or source artifact without loading it all into memory."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _package_version(name):
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _read_csv(path, *, string_columns=()):
    dtype = {name: "string" for name in string_columns}
    try:
        return pd.read_csv(path, dtype=dtype)
    except Exception as exc:
        raise ValueError("cannot read CSV %s: %s" % (path, exc)) from exc


def _integer_column(frame, column, name, *, positive=True):
    if column not in frame:
        raise ValueError("%s is missing column %s" % (name, column))
    return integer_vector(frame[column].tolist(), name, positive=positive)


def _numeric_column(frame, column, name, *, allow_zero=True):
    if column not in frame:
        raise ValueError("%s is missing column %s" % (name, column))
    try:
        values = pd.to_numeric(frame[column], errors="raise").to_numpy(dtype=float)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("%s.%s must be numeric" % (name, column)) from exc
    if not np.isfinite(values).all():
        raise ValueError("%s.%s must be finite" % (name, column))
    if allow_zero and np.any(values < 0):
        raise ValueError("%s.%s must be non-negative" % (name, column))
    return values


def load_market_frame(path, *, timestamp_kind="open", period="5m"):
    """Load one symbol's OHLCV without rounding timestamps or silently sorting rows."""
    if timestamp_kind not in ("open", "close"):
        raise ValueError("timestamp_kind must be 'open' or 'close'")
    if period not in PERIOD_MS:
        raise ValueError("unsupported Edge period %r" % period)
    frame = _read_csv(path, string_columns=("timestamp",))
    raw_ts = _integer_column(frame, "timestamp", str(path), positive=True)
    if len(raw_ts) < 2 or np.any(np.diff(raw_ts) <= 0):
        raise ValueError("%s timestamps must contain at least two strictly increasing rows" % path)

    for column in OHLCV_COLUMNS:
        frame[column] = _numeric_column(frame, column, str(path), allow_zero=(column == "volume"))
    if np.any(frame["open"].to_numpy(dtype=float) <= 0) or np.any(
        frame["high"].to_numpy(dtype=float) <= 0
    ) or np.any(frame["low"].to_numpy(dtype=float) <= 0) or np.any(
        frame["close"].to_numpy(dtype=float) <= 0
    ):
        raise ValueError("%s OHLC prices must be positive" % path)
    o, h, l, c = (frame[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    if np.any(h < np.maximum(o, c)) or np.any(l > np.minimum(o, c)) or np.any(h < l):
        raise ValueError("%s contains inconsistent OHLC candles" % path)

    bar_ms = PERIOD_MS[period]
    if timestamp_kind == "open":
        open_ts = raw_ts
        close_ts = integer_vector([int(ts) + bar_ms for ts in raw_ts], "bar_close_ts_ms", positive=True)
    else:
        close_ts = raw_ts
        if np.any(raw_ts <= bar_ms):
            raise ValueError("close timestamps must be greater than the bar duration")
        open_ts = raw_ts - bar_ms

    frame = frame.reset_index(drop=True)
    frame["timestamp"] = open_ts
    # Keep attrs as plain Python tuples: pandas compares attrs during Series concat,
    # and NumPy-array equality is ambiguous there.
    frame.attrs["bar_close_ts_ms"] = tuple(int(x) for x in close_ts)
    frame.attrs["bar_open_ts_ms"] = tuple(int(x) for x in open_ts)
    frame.attrs["source_timestamp_ms"] = tuple(int(x) for x in raw_ts)
    return frame


def attach_primary_signals(frame, symbol, *, signals_path=None):
    """Use an explicit side column or exact timestamp-keyed signal CSV; never invent signals."""
    has_side = "side" in frame.columns
    if has_side and signals_path:
        raise ValueError("%s supplies side in OHLCV and --signals-csv; choose one source" % symbol)

    if signals_path:
        signals = _read_csv(signals_path, string_columns=("timestamp", "symbol"))
        required = {"timestamp", "side"}
        if not required.issubset(signals.columns):
            raise ValueError("signals CSV must contain timestamp and side columns")
        if "symbol" not in signals.columns:
            if len({symbol}) != 1:
                raise ValueError("multi-symbol signals CSV must contain a symbol column")
            signals["symbol"] = symbol
        signals["symbol"] = signals["symbol"].astype(str).str.strip().str.upper()
        signals = signals[signals["symbol"] == symbol].copy()
        sig_ts = _integer_column(signals, "timestamp", "signals CSV", positive=True)
        if len(np.unique(sig_ts)) != len(sig_ts):
            raise ValueError("signals CSV contains duplicate timestamps for %s" % symbol)
        if "side" not in signals:
            raise ValueError("signals CSV is missing side")
        try:
            side = pd.to_numeric(signals["side"], errors="raise").to_numpy(dtype=float)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("signal side must be -1, 0 or 1") from exc
        if not np.isfinite(side).all() or not np.isin(side, (-1, 0, 1)).all():
            raise ValueError("signal side must contain only -1, 0 or 1")
        raw_market_ts = frame.attrs.get("source_timestamp_ms")
        if raw_market_ts is None:
            raw_market_ts = frame.attrs["bar_open_ts_ms"]
        raw_market_ts = np.asarray(raw_market_ts, dtype=object)
        mapping = dict(zip(sig_ts.tolist(), side.tolist()))
        unknown = sorted(set(mapping) - {int(ts) for ts in raw_market_ts})
        if unknown:
            raise ValueError("signals contain timestamps absent from %s OHLCV" % symbol)
        # Missing signal rows mean no primary signal on that bar.
        frame["side"] = [mapping.get(int(ts), 0) for ts in raw_market_ts]
    elif has_side:
        side = _numeric_column(frame, "side", "%s OHLCV" % symbol, allow_zero=False)
        if not np.isin(side, (-1, 0, 1)).all():
            raise ValueError("%s side must contain only -1, 0 or 1" % symbol)
        frame["side"] = side.astype(int)
    else:
        raise ValueError(
            "%s has no primary signal source: add a side column or provide --signals-csv; "
            "the runner deliberately does not fabricate a strategy" % symbol
        )
    return frame


def load_funding_events(path):
    if not path:
        return {}
    frame = _read_csv(path, string_columns=("fundingTime", "symbol"))
    required = {"symbol", "fundingTime", "fundingRate"}
    if not required.issubset(frame.columns):
        raise ValueError("funding CSV must contain symbol,fundingTime,fundingRate")
    frame["symbol"] = frame["symbol"].astype(str).str.strip().str.upper()
    result = {}
    for symbol, group in frame.groupby("symbol", sort=True):
        timestamps = _integer_column(group, "fundingTime", "funding CSV", positive=True)
        rates = group["fundingRate"].tolist()
        result[symbol] = [
            {"fundingTime": int(ts), "fundingRate": rate}
            for ts, rate in zip(timestamps, rates)
        ]
    return result


def build_symbol_events(symbol, frame, *, edge_store, args, funding_events):
    sides = frame["side"].to_numpy(dtype=int)
    edge_features = None
    coverage = None
    if edge_store is not None:
        edge_features = align_edge_features(
            edge_store, symbol, frame.attrs["bar_close_ts_ms"],
            frame["close"].to_numpy(dtype=float), period=args.period,
            oi_bars_back=args.oi_bars_back, cvd_bars_n=args.cvd_bars_n,
            max_age_ms=args.max_age_ms, index=frame.index,
        )
        coverage = dict(edge_features.attrs.get("coverage", {}))

    cfg = LabelCfg(
        tp_atr=args.tp_atr, sl_atr=args.sl_atr, horizon=args.horizon,
        source=args.source, fee=args.fee, slippage_bps=args.slippage_bps,
        impact_coeff=args.impact_coeff,
    )
    qty = np.full(len(frame), args.quantity, dtype=float)
    events = build_events(
        frame, sides, cfg, timestamps=frame["timestamp"].to_numpy(dtype=np.int64),
        funding_events=funding_events.get(symbol, []),
        order_qty=qty, edge_features=edge_features, interval_ms=PERIOD_MS[args.period],
    )
    events = attach_symbol_timestamps(events, symbol, frame.attrs["bar_close_ts_ms"])
    return events, coverage


def _validate_args(args):
    finite_positive = ("tp_atr", "sl_atr", "quantity")
    for name in finite_positive:
        value = float(getattr(args, name))
        if not np.isfinite(value) or value <= 0:
            raise ValueError("%s must be finite and positive" % name)
    for name in ("fee", "slippage_bps", "impact_coeff"):
        value = getattr(args, name)
        if value is not None and (not np.isfinite(float(value)) or float(value) < 0):
            raise ValueError("%s must be finite and non-negative" % name)
    if args.horizon < 1 or args.n_splits < 1 or args.n_boot < 1 or args.min_selected < 1:
        raise ValueError("horizon, n_splits, n_boot and min_selected must be positive integers")
    if not np.isfinite(args.min_fold_win) or not 0 <= args.min_fold_win <= 1:
        raise ValueError("min_fold_win must be between zero and one")
    if args.oi_bars_back < 1 or args.cvd_bars_n < 1:
        raise ValueError("oi_bars_back and cvd_bars_n must be positive")
    if args.max_age_ms is not None and args.max_age_ms < 0:
        raise ValueError("max_age_ms must be non-negative")


def run(args):
    inputs = args.input
    symbols = [symbol for symbol, _ in inputs]
    if len(set(symbols)) != len(symbols):
        raise ValueError("--input contains duplicate symbols")
    if args.signals_csv and len(inputs) > 1:
        signal_header = _read_csv(args.signals_csv, string_columns=("timestamp", "symbol")).columns
        if "symbol" not in signal_header:
            raise ValueError("multi-symbol signals CSV must contain a symbol column")
    _validate_args(args)
    funding = load_funding_events(args.funding_csv)
    unknown_funding = sorted(set(funding) - set(symbols))
    if unknown_funding:
        raise ValueError("funding CSV contains symbols without OHLCV input: %s" % ", ".join(unknown_funding))

    store = EdgeStore(args.edge_db) if args.edge_db else None
    event_frames, coverage, input_summary = [], {}, {}
    try:
        for symbol, path in inputs:
            frame = load_market_frame(path, timestamp_kind=args.timestamp_kind, period=args.period)
            attach_primary_signals(frame, symbol, signals_path=args.signals_csv)
            events, edge_coverage = build_symbol_events(
                symbol, frame, edge_store=store, args=args, funding_events=funding
            )
            event_frames.append(events)
            if edge_coverage is not None:
                coverage[symbol] = edge_coverage
            input_summary[symbol] = {
                "file": str(path), "bars": int(len(frame)),
                "primary_signals": int((frame["side"] != 0).sum()),
                "signal_source": str(args.signals_csv) if args.signals_csv else "OHLCV side column",
                "funding_events": int(len(funding.get(symbol, []))),
                "events_after_label_and_feature_validation": int(len(events)),
                "bar_open_start_ms": int(frame.attrs["bar_open_ts_ms"][0]),
                "bar_close_end_ms": int(frame.attrs["bar_close_ts_ms"][-1]),
            }
    finally:
        if store is not None:
            store.close()

    events = combine_symbol_events(event_frames)
    if events.empty:
        raise ValueError("no labeled events survived; inspect signal density, history, warmup and Edge coverage")

    verdict = evaluate_meta(
        events, engine=args.engine, n_splits=args.n_splits,
        min_selected=args.min_selected, min_fold_win=args.min_fold_win,
        n_boot=args.n_boot, seed=args.seed,
    )
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    events_path = out_dir / "events.csv"
    report_path = out_dir / "evidence_report.json"
    events.to_csv(events_path, index=False)
    report = {
        "schema_version": 1,
        "research_only": True,
        "live_trading_touched": False,
        "timestamp_convention": {
            "input_kind": args.timestamp_kind,
            "input_timezone": "UTC",
            "edge_alignment": "bar close",
            "funding_execution_clock": "bar open",
            "period": args.period,
            "period_ms": PERIOD_MS[args.period],
        },
        "execution_assumptions": {
            "source": args.source, "fee": args.fee,
            "slippage_bps": args.slippage_bps,
            "impact_coeff": args.impact_coeff,
            "fixed_order_quantity_base_units": args.quantity,
            "tp_atr": args.tp_atr, "sl_atr": args.sl_atr,
            "horizon_bars": args.horizon,
        },
        "validation": {
            "engine": args.engine, "n_splits": args.n_splits,
            "min_selected": args.min_selected, "min_fold_win": args.min_fold_win,
            "bootstrap_samples": args.n_boot, "seed": args.seed,
            "primary_baseline": "accept every primary signal",
            "walk_forward": "purged expanding UTC-time folds",
        },
        "inputs": input_summary,
        "edge_database_path": args.edge_db,
        "funding_csv_path": args.funding_csv,
        "selection_bias": {
            "status": "not_computed",
            "reason": (
                "DSR/PBO require a complete, timestamp-aligned matrix of all candidate "
                "strategy net-return streams; this run evaluates one candidate pipeline only."
            ),
        },
        "reproducibility": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "packages": {
                name: _package_version(name)
                for name in ("numpy", "pandas", "scikit-learn", "scipy")
            },
            "seed": int(args.seed),
            "git_commit": os.getenv("AI_QUANT_GIT_SHA") or os.getenv("GITHUB_SHA"),
            "input_sha256": {
                str(path): _sha256_file(path)
                for path in (
                    [item[1] for item in inputs]
                    + [value for value in (args.signals_csv, args.funding_csv, args.edge_db) if value]
                )
            },
            "source_sha256": {
                relative: _sha256_file(Path(ROOT) / relative)
                for relative in (
                    # Hash the complete project-code path that can affect this report:
                    # data validation, point-in-time Edge features, ML2 fitting/splitting,
                    # BT2 execution costs/funding, and their shared accounting/config helpers.
                    "scripts/ml2_research.py",
                    "ml2/gate.py", "ml2/features.py", "ml2/labeling.py",
                    "ml2/meta.py", "ml2/multisymbol.py", "ml2/validation.py",
                    "ml2/selection_bias.py", "ml2/edge_features.py",
                    "edge/client.py", "edge/context.py", "edge/orderflow.py",
                    "edge/liquidations.py", "edge/store.py",
                    "bt2/execution.py", "bt2/funding.py",
                    "accounting.py", "config.py", "data_quality.py",
                    "timestamp_utils.py",
                )
                if (Path(ROOT) / relative).is_file()
            },
        },
        "edge_coverage": coverage,
        "n_events": int(len(events)),
        "n_symbols": int(events["symbol"].nunique()),
        "feature_columns": [
            col for col in events.columns
            if col.startswith("edge_") or col in (
                "ret_1", "ret_5", "ret_20", "atr_pct", "vol_ratio", "rsi14",
                "ema_dist", "vol_z", "range_pos", "side", "side_x_ret_20",
                "side_x_ema_dist", "side_x_rsi",
            )
        ],
        "gate": verdict,
    }
    with report_path.open("w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, allow_nan=False, default=str)
    return report, str(events_path), str(report_path)


def make_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", action="append", type=parse_symbol_path, required=True,
                        help="OHLCV CSV as SYMBOL=PATH; repeat for multiple symbols")
    parser.add_argument("--signals-csv", help="optional symbol,timestamp,side CSV; otherwise each OHLCV needs side")
    parser.add_argument("--funding-csv", help="optional symbol,fundingTime,fundingRate CSV")
    parser.add_argument("--edge-db", help="optional path to the separate Edge SQLite database")
    parser.add_argument("--output-dir", default="reports/ml2_research")
    parser.add_argument("--period", choices=sorted(PERIOD_MS), default="5m")
    parser.add_argument("--timestamp-kind", choices=("open", "close"), default="open",
                        help="Binance OHLCV defaults to open timestamps")
    parser.add_argument("--source", choices=("spot", "futures"), default="futures")
    parser.add_argument("--tp-atr", type=float, default=2.0)
    parser.add_argument("--sl-atr", type=float, default=1.0)
    parser.add_argument("--horizon", type=int, default=24)
    parser.add_argument("--fee", type=float, default=None)
    parser.add_argument("--slippage-bps", type=float, default=None)
    parser.add_argument("--impact-coeff", type=float, default=0.0)
    parser.add_argument("--quantity", type=float, default=1.0)
    parser.add_argument("--oi-bars-back", type=int, default=12)
    parser.add_argument("--cvd-bars-n", type=int, default=12)
    parser.add_argument("--max-age-ms", type=int, default=None)
    parser.add_argument("--engine", choices=("hgb", "lightgbm", "xgboost"), default="hgb")
    parser.add_argument("--n-splits", type=int, default=5)
    parser.add_argument("--min-selected", type=int, default=100)
    parser.add_argument("--min-fold-win", type=float, default=0.6)
    parser.add_argument("--n-boot", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=0)
    return parser


def main(argv=None):
    parser = make_parser()
    args = parser.parse_args(argv)
    try:
        report, events_path, report_path = run(args)
    except Exception as exc:
        parser.exit(2, "research runner error: %s: %s\n" % (type(exc).__name__, exc))
    gate = report["gate"]
    print("Events: %d across %d symbols" % (report["n_events"], report["n_symbols"]))
    print("Evidence gate: %s" % ("PASS" if gate.get("passed") else "ABSTAIN / NOT PROVEN"))
    for reason in gate.get("reasons", []):
        print("- " + str(reason))
    print("Events CSV: %s" % events_path)
    print("Evidence JSON: %s" % report_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
