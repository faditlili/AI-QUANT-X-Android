"""Tests for multiple-testing and backtest-overfitting diagnostics."""
import unittest

import numpy as np

from ml2.selection_bias import (
    deflated_sharpe_ratio,
    effective_trial_count,
    probability_backtest_overfitting,
)


class TestSelectionBiasDiagnostics(unittest.TestCase):
    def test_effective_trials_reflect_correlation(self):
        base = np.sin(np.arange(120, dtype=float) / 7.0)
        near_duplicate = base + 1e-8 * np.cos(np.arange(120, dtype=float))
        independent = np.cos(np.arange(120, dtype=float) / 3.0)
        matrix = np.vstack([base, near_duplicate, independent])
        effective = effective_trial_count(matrix)
        self.assertGreaterEqual(effective, 1.0)
        self.assertLessEqual(effective, 3.0)
        self.assertLess(effective, 2.5)

    def test_dsr_reports_raw_and_effective_trials(self):
        x = np.arange(240, dtype=float)
        matrix = np.vstack([
            np.sin(x / 9.0) * 0.01 + 0.0001,
            np.cos(x / 11.0) * 0.01 + 0.0002,
            np.sin(x / 5.0) * 0.012 - 0.0001,
        ])
        result = deflated_sharpe_ratio(matrix, 0)
        self.assertGreaterEqual(result["dsr"], 0.0)
        self.assertLessEqual(result["dsr"], 1.0)
        self.assertEqual(result["raw_trials"], 3)
        self.assertGreaterEqual(result["effective_trials"], 1.0)
        self.assertEqual(result["observations"], 240)

    def test_pbo_returns_valid_cscv_partition_summary(self):
        rng = np.random.default_rng(42)
        matrix = rng.normal(0.0002, 0.01, size=(6, 96))
        result = probability_backtest_overfitting(matrix, n_splits=8)
        self.assertEqual(result["partitions"], 70)
        self.assertEqual(result["raw_trials"], 6)
        self.assertGreaterEqual(result["pbo"], 0.0)
        self.assertLessEqual(result["pbo"], 1.0)

    def test_pbo_counts_exact_median_rank_as_overfit(self):
        # Identical candidate streams always tie at the OOS median (lambda == 0).
        # CSCV defines PBO using lambda <= 0, so every partition must count.
        base = np.array([0.01, -0.02, 0.03, -0.01, 0.02, -0.03, 0.04, -0.02])
        matrix = np.vstack([base, base])
        result = probability_backtest_overfitting(matrix, n_splits=4)
        self.assertEqual(result["partitions"], 6)
        self.assertEqual(result["below_median_partitions"], 6)
        self.assertEqual(result["pbo"], 1.0)

    def test_pbo_rejects_observation_count_that_cannot_form_equal_blocks(self):
        rng = np.random.default_rng(7)
        matrix = rng.normal(0.0, 0.01, size=(3, 21))
        with self.assertRaisesRegex(ValueError, "divisible by n_splits"):
            probability_backtest_overfitting(matrix, n_splits=4)

    def test_diagnostics_reject_malformed_inputs(self):
        with self.assertRaises(ValueError):
            effective_trial_count([[1, 1, 1], [2, 2, 2]])
        with self.assertRaises(ValueError):
            deflated_sharpe_ratio([[0.1, 0.2, 0.3], [0.2, 0.1, 0.3]], 3)
        with self.assertRaises(ValueError):
            probability_backtest_overfitting(np.ones((3, 20)), n_splits=5)
        with self.assertRaises(ValueError):
            probability_backtest_overfitting(np.random.default_rng(0).normal(size=(3, 20)), n_splits=5)

    def test_dsr_selected_index_normalizes_malformed_values_to_value_error(self):
        x = np.arange(24, dtype=float)
        matrix = np.vstack([np.sin(x), np.cos(x)])
        for value in (None, float("inf"), float("-inf"), [], "0"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    deflated_sharpe_ratio(matrix, value)

    def test_pbo_split_count_normalizes_malformed_values_to_value_error(self):
        rng = np.random.default_rng(11)
        matrix = rng.normal(size=(3, 24))
        for value in (None, float("inf"), float("-inf"), [], "4"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    probability_backtest_overfitting(matrix, n_splits=value)


if __name__ == "__main__":
    unittest.main()
