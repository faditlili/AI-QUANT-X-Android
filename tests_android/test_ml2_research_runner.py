"""Input and timestamp safety tests for the offline ML2 research runner."""
import os
import tempfile
import unittest
from types import SimpleNamespace

import _env  # noqa: F401
import numpy as np
import pandas as pd
from scripts.ml2_research import (
    attach_primary_signals,
    load_funding_events,
    load_market_frame,
    run,
    _sha256_file,
)


class ResearchRunnerInputTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _ohlcv(self, *, timestamp_kind="open"):
        path = os.path.join(self.tmp.name, "bars.csv")
        base = 2 ** 53 + 1000
        timestamps = [base + i * 300_000 for i in range(4)]
        pd.DataFrame({
            "timestamp": [str(x) for x in timestamps],
            "open": [100, 101, 102, 103],
            "high": [101, 102, 103, 104],
            "low": [99, 100, 101, 102],
            "close": [100.5, 101.5, 102.5, 103.5],
            "volume": [1000, 1000, 1000, 1000],
        }).to_csv(path, index=False)
        frame = load_market_frame(path, timestamp_kind=timestamp_kind, period="5m")
        frame.attrs["source_timestamp_ms"] = timestamps
        return path, frame, timestamps

    def test_open_timestamps_are_converted_to_exact_bar_close_times(self):
        _, frame, timestamps = self._ohlcv()
        self.assertEqual(frame["timestamp"].tolist(), timestamps)
        self.assertEqual(
            list(frame.attrs["bar_close_ts_ms"]),
            [x + 300_000 for x in timestamps],
        )

    def test_close_timestamps_are_converted_back_to_open_for_funding_clock(self):
        path, _, opens = self._ohlcv()
        closes_path = os.path.join(self.tmp.name, "close_bars.csv")
        data = pd.read_csv(path, dtype={"timestamp": "string"})
        data["timestamp"] = [str(int(x) + 300_000) for x in opens]
        data.to_csv(closes_path, index=False)
        frame = load_market_frame(closes_path, timestamp_kind="close", period="5m")
        self.assertEqual(frame["timestamp"].tolist(), opens)
        self.assertEqual(list(frame.attrs["bar_close_ts_ms"]), [x + 300_000 for x in opens])

    def test_external_signals_align_by_exact_timestamp(self):
        _, frame, timestamps = self._ohlcv()
        path = os.path.join(self.tmp.name, "signals.csv")
        pd.DataFrame({
            "symbol": ["BTCUSDT", "BTCUSDT"],
            "timestamp": [str(timestamps[1]), str(timestamps[3])],
            "side": [1, -1],
        }).to_csv(path, index=False)
        attach_primary_signals(frame, "BTCUSDT", signals_path=path)
        self.assertEqual(frame["side"].tolist(), [0, 1, 0, -1])

    def test_signal_timestamp_not_in_market_data_is_rejected(self):
        _, frame, timestamps = self._ohlcv()
        path = os.path.join(self.tmp.name, "signals_bad.csv")
        pd.DataFrame({
            "symbol": ["BTCUSDT"],
            "timestamp": [str(timestamps[-1] + 1)],
            "side": [1],
        }).to_csv(path, index=False)
        with self.assertRaisesRegex(ValueError, "absent"):
            attach_primary_signals(frame, "BTCUSDT", signals_path=path)

    def test_funding_timestamps_keep_adjacent_int64_values(self):
        base = 2 ** 53
        path = os.path.join(self.tmp.name, "funding.csv")
        pd.DataFrame({
            "symbol": ["BTCUSDT", "BTCUSDT"],
            "fundingTime": [str(base + 1), str(base + 2)],
            "fundingRate": ["0.001", "0.002"],
        }).to_csv(path, index=False)
        events = load_funding_events(path)["BTCUSDT"]
        self.assertEqual([e["fundingTime"] for e in events], [base + 1, base + 2])

    def test_runner_writes_auditable_outputs_and_abstains_on_small_sample(self):
        n = 130
        idx = np.arange(n)
        close = 100.0 + idx * 0.04 + np.sin(idx / 3.0) * 0.2
        path = os.path.join(self.tmp.name, "BTCUSDT.csv")
        pd.DataFrame({
            "timestamp": [str((1_700_000_000_000 // 300_000) * 300_000 + i * 300_000) for i in idx],
            "open": close,
            "high": close + 0.6,
            "low": close - 0.6,
            "close": close,
            "volume": 1000.0 + idx * 2.0,
            "side": [1 if i in (100, 104, 108, 112, 116, 120, 124) else 0 for i in idx],
        }).to_csv(path, index=False)
        args = SimpleNamespace(
            input=[("BTCUSDT", path)], signals_csv=None, funding_csv=None,
            edge_db=None, output_dir=os.path.join(self.tmp.name, "report"),
            period="5m", timestamp_kind="open", source="futures",
            tp_atr=2.0, sl_atr=1.0, horizon=2, fee=None,
            slippage_bps=None, impact_coeff=0.0, quantity=1.0,
            oi_bars_back=12, cvd_bars_n=12, max_age_ms=None,
            engine="hgb", n_splits=5, min_selected=100,
            min_fold_win=0.6, n_boot=20, seed=0,
        )
        report, events_path, report_path = run(args)
        self.assertGreater(report["n_events"], 0)
        self.assertFalse(report["live_trading_touched"])
        self.assertFalse(report["gate"]["passed"])
        self.assertTrue(os.path.isfile(events_path))
        self.assertTrue(os.path.isfile(report_path))
        self.assertEqual(report["inputs"]["BTCUSDT"]["funding_events"], 0)
        self.assertEqual(report["selection_bias"]["status"], "not_computed")
        self.assertIn("candidate", report["selection_bias"]["reason"])
        self.assertEqual(len(report["reproducibility"]["input_sha256"][path]), 64)
        source_hashes = report["reproducibility"]["source_sha256"]
        required_sources = {
            "scripts/ml2_research.py", "ml2/gate.py", "ml2/features.py",
            "ml2/labeling.py", "ml2/meta.py", "ml2/multisymbol.py",
            "ml2/validation.py", "ml2/selection_bias.py", "ml2/edge_features.py",
            "edge/client.py", "edge/context.py", "edge/orderflow.py",
            "edge/liquidations.py", "edge/store.py",
            "bt2/execution.py", "bt2/funding.py",
            "accounting.py", "config.py", "data_quality.py",
            "timestamp_utils.py",
        }
        self.assertTrue(required_sources.issubset(source_hashes))
        for source in required_sources:
            self.assertRegex(source_hashes[source], r"^[0-9a-f]{64}$")

    def test_sha256_file_is_stable_and_content_sensitive(self):
        first = os.path.join(self.tmp.name, "first.bin")
        second = os.path.join(self.tmp.name, "second.bin")
        with open(first, "wb") as handle:
            handle.write(b"alpha")
        with open(second, "wb") as handle:
            handle.write(b"beta")
        self.assertEqual(_sha256_file(first), _sha256_file(first))
        self.assertNotEqual(_sha256_file(first), _sha256_file(second))

    def test_missing_primary_signal_source_fails_closed(self):
        _, frame, _ = self._ohlcv()
        with self.assertRaisesRegex(ValueError, "does not fabricate"):
            attach_primary_signals(frame, "BTCUSDT")


if __name__ == "__main__":
    unittest.main()
