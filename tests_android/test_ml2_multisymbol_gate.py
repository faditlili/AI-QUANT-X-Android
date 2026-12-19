"""Regression coverage for UTC-safe multi-symbol ML2 evidence evaluation."""
import unittest

import numpy as np
import pandas as pd

from ml2.gate import block_bootstrap_improvement, evaluate_meta


class _DeterministicModel:
    def fit(self, X, y):
        return self

    def predict_proba(self, X):
        p = np.where(X[:, 0] > 0.5, 0.99, 0.01)
        return np.column_stack((1.0 - p, p))


class TestMultiSymbolGate(unittest.TestCase):
    def make_events(self, n_times=750):
        rows = []
        base = 1_700_000_000_000
        for i in range(n_times):
            y = i % 2
            signal_ts = base + i * 300_000
            rows.append({
                "symbol": "BTCUSDT", "t0": i, "exit_idx": i + 1,
                "signal_ts_ms": signal_ts, "exit_ts_ms": signal_ts + 60_000,
                "x": float(y), "R": 0.2 if y else -0.1, "y": y,
            })
            # ETH has a different local bar index and a sparser event cadence.
            if i % 2 == 0:
                eth_t0 = i // 2
                rows.append({
                    "symbol": "ETHUSDT", "t0": eth_t0, "exit_idx": eth_t0 + 1,
                    "signal_ts_ms": signal_ts, "exit_ts_ms": signal_ts + 60_000,
                    "x": float(y), "R": 0.2 if y else -0.1, "y": y,
                })
        return pd.DataFrame(rows).sample(frac=1.0, random_state=7).reset_index(drop=True)

    def test_gate_uses_utc_splits_and_keeps_same_timestamp_symbols_together(self):
        events = self.make_events()
        verdict = evaluate_meta(
            events, features=["x"], n_splits=4, min_selected=100,
            min_fold_win=0.6, n_boot=100, seed=7,
            engine_factory=_DeterministicModel,
        )
        self.assertTrue(verdict["multi_symbol"])
        usable = [fold for fold in verdict["folds"] if fold.get("skipped") is None]
        self.assertGreaterEqual(len(usable), 3)
        for fold in usable:
            self.assertLess(fold["fit_max_exit_ts_ms"], fold["cal_min_signal_ts_ms"])
            self.assertLess(fold["cal_max_exit_ts_ms"], fold["test_min_signal_ts_ms"])
            start = (fold["cal_min_signal_ts_ms"] - 1_700_000_000_000) // 300_000
            end = (fold["cal_max_signal_ts_ms"] - 1_700_000_000_000) // 300_000
            expected_events = (end - start + 1) + sum(1 for i in range(start, end + 1) if i % 2 == 0)
            self.assertEqual(fold["n_cal"], expected_events)
            self.assertEqual(fold["n_cal_unique_times"], end - start + 1)

    def test_multi_symbol_gate_rejects_missing_utc_timestamps(self):
        events = self.make_events(n_times=20).drop(columns=["signal_ts_ms", "exit_ts_ms"])
        verdict = evaluate_meta(events, features=["x"], n_splits=2)
        self.assertFalse(verdict["passed"])
        self.assertIn("multi-symbol events require UTC", verdict["reasons"][0])

    def test_multi_symbol_gate_rejects_duplicate_symbol_events(self):
        events = self.make_events(n_times=20)
        events = pd.concat([events, events.iloc[[0]]], ignore_index=True)
        verdict = evaluate_meta(events, features=["x"], n_splits=2)
        self.assertFalse(verdict["passed"])
        self.assertIn("duplicate event", verdict["reasons"][0])

    def test_gate_rejects_utc_timestamps_outside_int64_range(self):
        events = self.make_events(n_times=20)
        events["signal_ts_ms"] = events["signal_ts_ms"].astype(object)
        events["exit_ts_ms"] = events["exit_ts_ms"].astype(object)
        events.loc[events.index[0], "signal_ts_ms"] = 2 ** 63
        events.loc[events.index[0], "exit_ts_ms"] = 2 ** 63 + 1
        verdict = evaluate_meta(events, features=["x"], n_splits=2)
        self.assertFalse(verdict["passed"])
        self.assertIn("int64", verdict["reasons"][0])

    def test_group_bootstrap_resamples_all_symbols_at_a_timestamp_together(self):
        returns = np.array([0.2, -0.1] * 6)
        selected = np.array([True, False] * 6)
        timestamps = np.repeat(np.arange(100, 700, 100), 2)
        result = block_bootstrap_improvement(
            returns, selected, n_boot=50, block=2, seed=3, groups=timestamps,
        )
        self.assertEqual(len(result), 50)
        self.assertTrue(np.isfinite(result).all())
        self.assertTrue((result > 0).all())

    def test_group_bootstrap_rejects_unsorted_or_misaligned_groups(self):
        with self.assertRaises(ValueError):
            block_bootstrap_improvement([0.1, -0.1], [True, False],
                                        groups=[200, 100])
        with self.assertRaises(ValueError):
            block_bootstrap_improvement([0.1, -0.1], [True, False],
                                        groups=[100])


if __name__ == "__main__":
    unittest.main()
