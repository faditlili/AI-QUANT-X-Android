"""Regression tests for truthful missing-component reporting in edge snapshots."""
import os
import tempfile
import unittest

from edge.context import edge_snapshot
from edge.store import EdgeStore, make_row


class SnapshotMissingComponents(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.unlink(self.path)
        self.store = EdgeStore(self.path)

    def tearDown(self):
        self.store.close()
        if os.path.exists(self.path):
            os.unlink(self.path)

    def test_empty_liquidation_window_is_not_misclassified_as_missing(self):
        # No event may mean a quiet market or an inactive stream. Without a
        # stream-coverage marker, the snapshot cannot distinguish those cases.
        snap = edge_snapshot(self.store, "BTCUSDT", 10_000)
        self.assertIsNone(snap["liquidations"])
        self.assertNotIn("liquidations", snap["missing"])

    def test_insufficient_oi_history_is_reported_separately(self):
        self.store.insert_rows([
            make_row("oi_hist", "BTCUSDT", 1_000, {"oi": 100}, "5m", 300_000,
                     fetched_at=1_000)
        ])
        snap = edge_snapshot(self.store, "BTCUSDT", 400_000, oi_bars_back=1)
        self.assertEqual(snap["oi_latest"], 100)
        self.assertIsNone(snap["oi_change_pct"])
        self.assertIn("oi_change", snap["missing"])

    def test_ratio_only_taker_history_does_not_claim_imbalance_available(self):
        self.store.insert_rows([
            make_row("taker", "BTCUSDT", 1_000, {"ratio": 1.2}, "5m", 300_000,
                     fetched_at=1_000)
        ])
        snap = edge_snapshot(self.store, "BTCUSDT", 400_000, cvd_bars_n=1)
        self.assertEqual(snap["taker_ratio_latest"], 1.2)
        self.assertIsNone(snap["taker_imbalance"])
        self.assertIn("taker_imbalance", snap["missing"])

    def test_zero_taker_volume_does_not_claim_imbalance_available(self):
        self.store.insert_rows([
            make_row("taker", "BTCUSDT", 1_000,
                     {"ratio": 1.0, "buy_vol": 0.0, "sell_vol": 0.0},
                     "5m", 300_000, fetched_at=1_000)
        ])
        snap = edge_snapshot(self.store, "BTCUSDT", 400_000, cvd_bars_n=1)
        self.assertIsNone(snap["taker_imbalance"])
        self.assertIn("taker_imbalance", snap["missing"])


if __name__ == "__main__":
    unittest.main()
