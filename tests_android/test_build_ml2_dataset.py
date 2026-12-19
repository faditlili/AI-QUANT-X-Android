import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from scripts import build_ml2_dataset as builder
from training_data.store import TrainingDataStore, INTERVAL_MS
from edge.store import EdgeStore, make_row


class BuildML2DatasetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db_path = self.root / "training_data.db"
        self.store = TrainingDataStore(self.db_path)
        self.start = 1_700_006_400_000
        self.now = self.start + 140 * INTERVAL_MS["1h"] + 1000
        rows = []
        for symbol in ("BTCUSDT", "ETHUSDT"):
            for i in range(140):
                timestamp = self.start + i * INTERVAL_MS["1h"]
                close = 100.0 + i * 0.05
                rows.append({
                    "symbol": symbol, "source": "futures", "interval": "1h",
                    "open_time_ms": timestamp,
                    "close_time_ms": timestamp + INTERVAL_MS["1h"] - 1,
                    "open": close, "high": close + 1, "low": close - 1,
                    "close": close + 0.2, "volume": 1000 + i,
                    "captured_at_ms": self.now,
                })
        self.store.insert_closed_candles(rows, now_ms=self.now)
        self.store.close()

    def tearDown(self):
        self.temp.cleanup()

    def test_futures_research_refuses_disabled_funding_accounting(self):
        args = builder.make_parser().parse_args([
            "--db", str(self.db_path), "--source", "futures", "--interval", "1h",
            "--symbols", "BTCUSDT", "--strategies", "trend",
        ])
        with patch.object(builder.config, "FUNDING_ENABLED", False):
            with self.assertRaisesRegex(ValueError, "requires FUNDING_ENABLED=true"):
                builder.run_research(args)

    def test_archive_load_is_read_only_and_preserves_per_symbol_frames(self):
        before = self.db_path.stat().st_size
        frames, meta = builder.load_archive_frames(
            str(self.db_path), source="futures", interval="1h",
            symbols=["BTCUSDT", "ETHUSDT"], min_rows=100,
        )
        self.assertEqual(list(frames), ["BTCUSDT", "ETHUSDT"])
        self.assertEqual(len(frames["BTCUSDT"]), 140)
        self.assertEqual(frames["BTCUSDT"]["timestamp"].iloc[0], self.start)
        self.assertEqual(meta["symbols"]["ETHUSDT"]["bars"], 140)
        self.assertEqual(len(meta["symbol_partition_sha256"]["BTCUSDT"]), 64)
        self.assertEqual(self.db_path.stat().st_size, before)

    def test_missing_or_irregular_archive_rows_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "at least 200"):
            builder.load_archive_frames(
                str(self.db_path), source="spot", interval="1h",
                symbols=["BTCUSDT"], min_rows=200,
            )

    def test_funding_history_is_shared_and_coverage_is_measured(self):
        edge_path = self.root / "edge_data.db"
        edge = EdgeStore(edge_path)
        events = []
        for offset in range(0, 140, 8):
            timestamp = self.start + offset * INTERVAL_MS["1h"]
            events.append(make_row(
                "funding_hist", "BTCUSDT", timestamp,
                {"funding": 0.0001, "funding_interval_ms": 8 * 60 * 60 * 1000},
            ))
        edge.insert_rows(events)
        edge.close()
        frame = __import__("pandas").DataFrame({
            "timestamp": self.start + np.arange(140, dtype=np.int64) * INTERVAL_MS["1h"]
        })
        target = self.root / "funding.csv"
        path, count, funding_map, coverage = builder._funding_csv(
            str(edge_path), ["BTCUSDT"], target, {"BTCUSDT": frame}, "1h"
        )
        self.assertEqual(count, len(events))
        self.assertEqual(len(funding_map["BTCUSDT"]), len(events))
        self.assertTrue(coverage["BTCUSDT"]["complete"])
        self.assertTrue(Path(path).is_file())

    def test_funding_coverage_rejects_sparse_endpoint_only_history(self):
        edge_path = self.root / "sparse_edge.db"
        edge = EdgeStore(edge_path)
        end = self.start + 140 * INTERVAL_MS["1h"]
        edge.insert_rows([
            make_row("funding_hist", "BTCUSDT", self.start, {"funding": 0.0001}),
            make_row("funding_hist", "BTCUSDT", end, {"funding": 0.0001}),
        ])
        edge.close()
        frame = __import__("pandas").DataFrame({
            "timestamp": self.start + np.arange(140, dtype=np.int64) * INTERVAL_MS["1h"]
        })
        path, count, funding_map, coverage = builder._funding_csv(
            str(edge_path), ["BTCUSDT"], self.root / "sparse_funding.csv",
            {"BTCUSDT": frame}, "1h",
        )
        self.assertEqual(count, 2)
        self.assertEqual(len(funding_map["BTCUSDT"]), 2)
        self.assertFalse(coverage["BTCUSDT"]["complete"])
        self.assertGreater(coverage["BTCUSDT"]["max_gap_ms"], 24 * 60 * 60 * 1000)


    def test_funding_coverage_is_not_proven_without_declared_cadence(self):
        edge_path = self.root / "unknown_cadence_edge.db"
        edge = EdgeStore(edge_path)
        events = [
            make_row("funding_hist", "BTCUSDT",
                     self.start + offset * INTERVAL_MS["1h"], {"funding": 0.0001})
            for offset in range(0, 140, 8)
        ]
        edge.insert_rows(events)
        edge.close()
        frame = __import__("pandas").DataFrame({
            "timestamp": self.start + np.arange(140, dtype=np.int64) * INTERVAL_MS["1h"]
        })
        _, _, _, coverage = builder._funding_csv(
            str(edge_path), ["BTCUSDT"], self.root / "unknown_cadence.csv",
            {"BTCUSDT": frame}, "1h",
        )
        self.assertIsNone(coverage["BTCUSDT"]["declared_cadence_ms"])
        self.assertFalse(coverage["BTCUSDT"]["complete"])

    def test_funding_coverage_rejects_missing_four_hour_settlement(self):
        edge_path = self.root / "missing_four_hour_settlement.db"
        edge = EdgeStore(edge_path)
        cadence = 4 * 60 * 60 * 1000
        events = [
            make_row("funding_hist", "BTCUSDT",
                     self.start + offset * INTERVAL_MS["1h"],
                     {"funding": 0.0001, "funding_interval_ms": cadence})
            for offset in range(0, 140, 4) if offset != 64
        ]
        edge.insert_rows(events)
        edge.close()
        frame = __import__("pandas").DataFrame({
            "timestamp": self.start + np.arange(140, dtype=np.int64) * INTERVAL_MS["1h"]
        })
        _, _, _, coverage = builder._funding_csv(
            str(edge_path), ["BTCUSDT"], self.root / "missing_four_hour.csv",
            {"BTCUSDT": frame}, "1h",
        )
        self.assertEqual(coverage["BTCUSDT"]["max_gap_ms"], 8 * 60 * 60 * 1000)
        self.assertFalse(coverage["BTCUSDT"]["complete"])

    def test_funding_coverage_rejects_a_missing_settlement_inside_history(self):
        edge_path = self.root / "missing_settlement_edge.db"
        edge = EdgeStore(edge_path)
        events = []
        for offset in range(0, 140, 8):
            if offset == 64:  # one missing 8h settlement creates a 16h gap
                continue
            timestamp = self.start + offset * INTERVAL_MS["1h"]
            events.append(make_row(
                "funding_hist", "BTCUSDT", timestamp, {"funding": 0.0001}
            ))
        edge.insert_rows(events)
        edge.close()
        frame = __import__("pandas").DataFrame({
            "timestamp": self.start + np.arange(140, dtype=np.int64) * INTERVAL_MS["1h"]
        })
        _, count, _, coverage = builder._funding_csv(
            str(edge_path), ["BTCUSDT"], self.root / "missing_settlement.csv",
            {"BTCUSDT": frame}, "1h",
        )
        self.assertEqual(count, len(events))
        self.assertEqual(coverage["BTCUSDT"]["max_gap_ms"], 16 * 60 * 60 * 1000)
        self.assertFalse(coverage["BTCUSDT"]["complete"])

    def test_symbol_parser_rejects_duplicates_and_unsafe_names(self):
        with self.assertRaisesRegex(ValueError, "duplicates"):
            builder.parse_symbols("BTCUSDT,BTCUSDT")
        with self.assertRaisesRegex(ValueError, "uppercase ASCII"):
            builder.parse_symbols("../private")

    def test_primary_signals_use_existing_backtest_signal_log(self):
        import pandas as pd
        frames = {"BTCUSDT": pd.DataFrame({"timestamp": [self.start]})}
        generated = [{
            "symbol": "BTCUSDT", "timestamp": self.start,
            "side": 1, "strategy": "trend", "regime": "TREND", "score": 80,
        }]

        def fake_backtest(received, **kwargs):
            self.assertIs(received, frames)
            self.assertEqual(kwargs["strategies"], ("trend", "breakout"))
            self.assertEqual(kwargs["source"], "futures")
            self.assertEqual(kwargs["interval_ms"], INTERVAL_MS["1h"])
            kwargs["signal_log"].extend(generated)

        with patch.object(builder, "run_portfolio_backtest", side_effect=fake_backtest):
            result = builder.generate_primary_signals(
                frames, source="futures", interval="1h",
                strategies=["trend", "breakout"], warmup=60,
            )
        self.assertEqual(result[0]["side"], 1)
        self.assertEqual(result[0]["timestamp"], self.start)

    def test_real_backtest_signal_path_runs_offline_on_synthetic_candles(self):
        import pandas as pd

        count = 220
        timestamp = self.start + np.arange(count, dtype=np.int64) * INTERVAL_MS["1h"]
        close = np.full(count, 100.0)
        frame = pd.DataFrame({
            "timestamp": timestamp,
            "open": close,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "volume": np.full(count, 1000.0),
        })
        signals = builder.generate_primary_signals(
            {"BTCUSDT": frame}, source="futures", interval="1h",
            strategies=["trend"], warmup=60,
        )
        self.assertEqual(signals, [])

    def test_duplicate_signal_keys_are_rejected(self):
        import pandas as pd
        frames = {"BTCUSDT": pd.DataFrame({"timestamp": [self.start]})}
        item = {"symbol": "BTCUSDT", "timestamp": self.start, "side": 1,
                "strategy": "trend", "regime": "TREND", "score": 80}
        with patch.object(builder, "run_portfolio_backtest",
                           side_effect=lambda *a, **kw: kw["signal_log"].extend([item, item])):
            with self.assertRaisesRegex(ValueError, "duplicate signals"):
                builder.generate_primary_signals(
                    frames, source="futures", interval="1h",
                    strategies=["trend"], warmup=60,
                )

    def test_full_pipeline_runs_real_ml2_labels_and_walk_forward_on_synthetic_archive(self):
        count = 600
        rng = np.random.default_rng(41)
        returns = rng.normal(0.0, 0.004, count)
        close = 100.0 * np.exp(np.cumsum(returns))
        opn = np.r_[close[0], close[:-1]]
        high = np.maximum(opn, close) * 1.004
        low = np.minimum(opn, close) * 0.996
        timestamp = self.start + np.arange(count, dtype=np.int64) * INTERVAL_MS["1h"]
        db_path = self.root / "integration_training.db"
        store = TrainingDataStore(db_path)
        now_ms = int(timestamp[-1]) + INTERVAL_MS["1h"] + 1000
        rows = []
        for i in range(count):
            rows.append({
                "symbol": "BTCUSDT", "source": "spot", "interval": "1h",
                "open_time_ms": int(timestamp[i]),
                "close_time_ms": int(timestamp[i]) + INTERVAL_MS["1h"] - 1,
                "open": float(opn[i]), "high": float(high[i]), "low": float(low[i]),
                "close": float(close[i]), "volume": 1000.0 + i,
                "captured_at_ms": now_ms,
            })
        store.insert_closed_candles(rows, now_ms=now_ms)
        store.close()

        output = self.root / "real_ml2_report"
        args = builder.make_parser().parse_args([
            "--db", str(db_path), "--source", "spot", "--interval", "1h",
            "--symbols", "BTCUSDT", "--strategies", "trend", "--warmup", "60",
            "--horizon", "5", "--tp-atr", "1", "--sl-atr", "1",
            "--n-splits", "3", "--min-selected", "1", "--min-fold-win", "0",
            "--n-boot", "50", "--output-dir", str(output),
        ])

        def emit_signals(frames, **kwargs):
            frame = frames["BTCUSDT"]
            for index in range(160, 560, 4):
                kwargs["signal_log"].append({
                    "symbol": "BTCUSDT", "timestamp": int(frame["timestamp"].iloc[index]),
                    "side": 1, "strategy": "trend", "regime": "TREND", "score": 75.0,
                })
            return {"assumptions": {"synthetic_test": True}, "trades": 0}

        with patch.object(builder, "run_portfolio_backtest", side_effect=emit_signals):
            report, events_path, report_path = builder.run_research(args)

        self.assertGreater(report["n_events"], 20)
        self.assertTrue(Path(events_path).is_file())
        self.assertTrue(Path(report_path).is_file())
        self.assertTrue(report["research_only"])
        self.assertFalse(report["live_trading_touched"])
        for dependency in ("accounting.py", "brain.py", "trade_management.py",
                           "data_quality.py", "config.py"):
            self.assertIn(dependency, report["primary_signal_source_sha256"])

    def test_end_to_end_orchestration_delegates_labels_and_gate_to_ml2(self):
        output = self.root / "reports"
        edge_path = self.root / "edge_features.db"
        edge = EdgeStore(edge_path)
        edge.close()
        args = builder.make_parser().parse_args([
            "--db", str(self.db_path), "--source", "futures", "--interval", "1h",
            "--symbols", "BTCUSDT,ETHUSDT", "--strategies", "trend",
            "--warmup", "60", "--edge-db", str(edge_path), "--edge-features",
            "--output-dir", str(output),
        ])

        def fake_backtest(frames, **kwargs):
            for symbol, frame in frames.items():
                kwargs["signal_log"].append({
                    "symbol": symbol, "timestamp": int(frame["timestamp"].iloc[80]),
                    "side": 1, "strategy": "trend", "regime": "TREND", "score": 75,
                })
            return {"research_only": True}

        def fake_ml2(ml_args):
            self.assertEqual(len(ml_args.input), 2)
            self.assertTrue(Path(ml_args.signals_csv).is_file())
            with Path(ml_args.signals_csv).open(encoding="utf-8", newline="") as handle:
                signal_rows = list(__import__("csv").DictReader(handle))
            self.assertEqual(len(signal_rows), 2)
            self.assertEqual(ml_args.period, "1h")
            self.assertEqual(ml_args.edge_db, str(edge_path))
            events = output / "events.csv"
            events.write_text("symbol,y,R\nBTCUSDT,1,1.0\n", encoding="utf-8")
            report_path = output / "evidence_report.json"
            report = {
                "inputs": {"BTCUSDT": {"file": "temporary"}, "ETHUSDT": {"file": "temporary"}},
                "gate": {"passed": False, "reasons": ["synthetic test evidence only"]},
                "n_events": 1, "n_symbols": 1,
            }
            report_path.write_text(json.dumps(report), encoding="utf-8")
            return report, str(events), str(report_path)

        with patch.object(builder, "run_portfolio_backtest", side_effect=fake_backtest), \
             patch.object(builder.ml2_research, "run", side_effect=fake_ml2):
            report, events_path, report_path = builder.run_research(args)

        self.assertTrue(Path(events_path).is_file())
        saved = json.loads(Path(report_path).read_text(encoding="utf-8"))
        self.assertEqual(saved["archive"]["research_source"], "read_only_training_archive")
        self.assertEqual(saved["primary_signal_generation"]["signal_count"], 2)
        self.assertEqual(saved["inputs"]["BTCUSDT"]["file"], "training_archive:futures/BTCUSDT/1h")
        self.assertEqual(saved["funding_history"]["events"], 0)
        self.assertFalse(saved["funding_history"]["complete_for_all_symbols"])
        self.assertEqual(
            saved["label_execution_scope"]["isolated_margin_liquidation"],
            "not_modeled",
        )
        self.assertTrue(any(
            "do not model isolated-margin liquidation" in reason
            for reason in saved["gate"]["reasons"]
        ))
        self.assertIn("EdgeStore:database", saved["reproducibility"]["input_sha256"])
        self.assertEqual(
            saved["reproducibility"]["input_sha256"]["EdgeStore:database"],
            builder._sha256(edge_path),
        )
        self.assertTrue(any("funding coverage" in reason for reason in saved["gate"]["reasons"]))


if __name__ == "__main__":
    unittest.main()
