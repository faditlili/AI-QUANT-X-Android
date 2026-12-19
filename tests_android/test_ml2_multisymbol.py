"""Safety tests for UTC-aligned multi-symbol event assembly and purging."""
import unittest

import pandas as pd

from ml2.multisymbol import (
    attach_symbol_timestamps,
    combine_symbol_events,
    purged_time_walk_forward,
)


class TestML2MultiSymbol(unittest.TestCase):
    def _events(self, t0, exits):
        return pd.DataFrame({
            "t0": t0,
            "exit_idx": exits,
            "R": [0.1] * len(t0),
            "y": [1] * len(t0),
            "feature": [0.5] * len(t0),
        })

    def test_local_indices_are_mapped_to_utc_before_combining(self):
        btc = attach_symbol_timestamps(
            self._events([0, 2], [1, 3]), "btcusdt",
            [1_700_000_000_000, 1_700_000_300_000, 1_700_000_600_000, 1_700_000_900_000],
        )
        eth = attach_symbol_timestamps(
            self._events([0, 1], [1, 2]), "ETHUSDT",
            [1_700_000_300_000, 1_700_000_600_000, 1_700_000_900_000],
        )
        combined = combine_symbol_events([btc, eth])
        self.assertEqual(combined["signal_ts_ms"].tolist(), sorted(combined["signal_ts_ms"].tolist()))
        self.assertEqual(combined.iloc[0]["symbol"], "BTCUSDT")
        self.assertEqual(combined.iloc[1]["symbol"], "ETHUSDT")
        self.assertEqual(int(combined.iloc[1]["signal_ts_ms"]), 1_700_000_300_000)

    def test_walk_forward_uses_global_time_and_purges_touching_labels(self):
        btc = attach_symbol_timestamps(
            self._events([0, 1, 2, 3], [1, 2, 3, 4]), "BTCUSDT",
            [100, 200, 300, 400, 500],
        )
        eth = attach_symbol_timestamps(
            self._events([0, 1, 2, 3], [1, 2, 3, 4]), "ETHUSDT",
            [110, 210, 310, 410, 510],
        )
        events = combine_symbol_events([btc, eth])
        folds = purged_time_walk_forward(events, n_splits=1)
        fold = folds[0]
        boundary = fold["test_start_ts_ms"]
        self.assertTrue((events.iloc[fold["train"]]["exit_ts_ms"] < boundary).all())
        self.assertTrue((events.iloc[fold["test"]]["signal_ts_ms"] >= boundary).all())
        # Both symbols appear in the same global test window.
        self.assertEqual(set(events.iloc[fold["test"]]["symbol"]), {"BTCUSDT", "ETHUSDT"})
        # Events ending exactly at the boundary are not admitted to training.
        self.assertFalse(((events.iloc[fold["train"]]["exit_ts_ms"]) == boundary).any())

    def test_rejects_bad_timestamp_alignment_and_order(self):
        events = self._events([0], [1])
        with self.assertRaises(ValueError):
            attach_symbol_timestamps(events, "BTCUSDT", [100])
        with self.assertRaises(ValueError):
            attach_symbol_timestamps(events, "BTCUSDT", [200, 100])
        with self.assertRaises(ValueError):
            attach_symbol_timestamps(events, "", [100, 200])
        with self.assertRaises(ValueError):
            attach_symbol_timestamps(self._events([True], [1]), "BTCUSDT", [100, 200])

    def test_rejects_duplicate_symbol_event_and_unsorted_combined_input(self):
        one = attach_symbol_timestamps(self._events([0, 1], [1, 2]), "BTCUSDT", [100, 200, 300])
        with self.assertRaises(ValueError):
            combine_symbol_events([one, one])
        combined = combine_symbol_events([one])
        with self.assertRaises(ValueError):
            purged_time_walk_forward(combined.iloc[::-1], n_splits=1)

    def test_preserves_adjacent_int64_timestamps_above_float_exact_range(self):
        base = 2 ** 53
        events = pd.DataFrame({
            "symbol": ["BTCUSDT"] * 4,
            "signal_ts_ms": [base + i for i in range(4)],
            "exit_ts_ms": [base + i + 1 for i in range(4)],
        })
        folds = purged_time_walk_forward(events, n_splits=1)
        self.assertEqual(folds[0]["test_start_ts_ms"], base + 2)
        self.assertEqual(events.iloc[folds[0]["test"]]["signal_ts_ms"].tolist(),
                         [base + 2, base + 3])

    def test_rejects_values_outside_int64_timestamp_range(self):
        events = self._events([0], [1])
        with self.assertRaises(ValueError):
            attach_symbol_timestamps(events, "BTCUSDT", [100, 2 ** 63])

    def test_requires_enough_distinct_global_times(self):
        events = pd.DataFrame({
            "symbol": ["BTCUSDT", "ETHUSDT"],
            "signal_ts_ms": [100, 100],
            "exit_ts_ms": [110, 120],
        })
        with self.assertRaises(ValueError):
            purged_time_walk_forward(events, n_splits=1)


if __name__ == "__main__":
    unittest.main()
