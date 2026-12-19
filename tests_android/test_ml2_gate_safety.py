"""Fail-closed safety tests for the ML2 evidence gate."""
import unittest

import numpy as np

from ml2.gate import (
    block_bootstrap_improvement, decide_active, judge, _fold_win_stats,
    _split_calibration_selection,
)
from ml2.meta import Platt


class TestML2GateSafety(unittest.TestCase):
    def test_calibration_and_threshold_selection_are_chronological_and_disjoint(self):
        timestamps = np.repeat(np.arange(10, 20), 2)
        positions = np.arange(len(timestamps))
        calibration, selection = _split_calibration_selection(positions, timestamps)
        self.assertGreater(len(calibration), 0)
        self.assertGreater(len(selection), 0)
        self.assertLess(timestamps[calibration].max(), timestamps[selection].min())
        self.assertEqual(set(calibration).intersection(selection), set())

    def test_calibration_split_keeps_shared_timestamps_together(self):
        timestamps = np.array([10, 10, 20, 20, 30, 30, 40, 40, 50, 50])
        calibration, selection = _split_calibration_selection(np.arange(10), timestamps, fraction=0.6)
        self.assertTrue(set(timestamps[calibration]).isdisjoint(set(timestamps[selection])))
        self.assertEqual(len(calibration), 6)
        self.assertEqual(len(selection), 4)

    def test_calibration_split_rejects_invalid_order_and_fraction(self):
        with self.assertRaises(ValueError):
            _split_calibration_selection([0, 1], [20, 10])
        with self.assertRaises(ValueError):
            _split_calibration_selection([0, 1], [10, 20], fraction=1.0)
        calibration, selection = _split_calibration_selection([0, 1], [10, 10])
        self.assertEqual(len(calibration), 0)
        self.assertEqual(len(selection), 0)

    def test_evaluation_rejects_fractional_labels_and_bar_indices(self):
        import pandas as pd
        from ml2.gate import evaluate_meta

        base = {
            "x": [0.1, 0.2, 0.3, 0.4],
            "t0": [0, 1, 2, 3],
            "exit_idx": [1, 2, 3, 4],
            "R": [0.5, -0.2, 0.1, -0.1],
            "y": [1, 0, 1, 0],
        }
        for column, value in (("y", 0.5), ("t0", 1.5), ("exit_idx", 2.5)):
            with self.subTest(column=column):
                data = {key: list(values) for key, values in base.items()}
                data[column][1] = value
                result = evaluate_meta(pd.DataFrame(data), features=["x"], n_splits=1)
                self.assertFalse(result["passed"])
                self.assertIn(
                    "event labels and bar indices must be finite integers",
                    result["reasons"],
                )

    def test_evaluation_rejects_boolean_labels_and_indices(self):
        import pandas as pd
        from ml2.gate import evaluate_meta

        base = {
            "x": [0.1, 0.2, 0.3, 0.4],
            "t0": [0, 1, 2, 3],
            "exit_idx": [1, 2, 3, 4],
            "R": [0.5, -0.2, 0.1, -0.1],
            "y": [1, 0, 1, 0],
        }
        for column in ("y", "t0", "exit_idx"):
            with self.subTest(column=column):
                data = {key: list(values) for key, values in base.items()}
                data[column][1] = True
                frame = pd.DataFrame(data)
                frame[column] = pd.Series(data[column], dtype=object)
                result = evaluate_meta(frame, features=["x"], n_splits=1)
                self.assertFalse(result["passed"])
                self.assertIn("not booleans", result["reasons"][0])

    def test_evaluation_rejects_labels_inconsistent_with_net_r(self):
        import pandas as pd
        from ml2.gate import evaluate_meta

        events = pd.DataFrame({
            "x": [0.1, 0.2, 0.3, 0.4],
            "t0": [0, 1, 2, 3],
            "exit_idx": [1, 2, 3, 4],
            "R": [0.5, -0.2, 0.1, -0.1],
            "y": [0, 1, 1, 0],
        })
        result = evaluate_meta(events, features=["x"], n_splits=1)
        self.assertFalse(result["passed"])
        self.assertIn(
            "event labels are inconsistent with realized net R outcomes",
            result["reasons"],
        )

    def valid_stats(self):
        return {
            "n_selected": 120,
            "mean_R_selected": 0.12,
            "improvement_ci_low": 0.03,
            "fold_win_rate": 0.8,
            "n_fold_usable": 4,
            "brier_model": 0.18,
            "brier_baseline": 0.24,
        }

    def test_sparse_selection_folds_count_as_non_wins(self):
        folds = [
            {"skipped": None, "n_selected": 20, "mean_R_selected": 0.2, "mean_R_all": 0.1},
            {"skipped": None, "n_selected": 20, "mean_R_selected": 0.3, "mean_R_all": 0.1},
            {"skipped": None, "n_selected": 20, "mean_R_selected": 0.2, "mean_R_all": 0.1},
            {"skipped": None, "n_selected": 0, "mean_R_selected": None, "mean_R_all": -0.1},
            {"skipped": None, "n_selected": 4, "mean_R_selected": 0.5, "mean_R_all": 0.1},
            {"skipped": "not enough data", "n_selected": 0},
        ]
        rate, evaluated = _fold_win_stats(folds)
        self.assertEqual(evaluated, 5)
        self.assertAlmostEqual(rate, 0.6)

    def test_valid_evidence_passes(self):
        self.assertEqual(judge(self.valid_stats()), [])

    def test_nan_or_infinity_never_passes(self):
        for key in ("mean_R_selected", "improvement_ci_low", "fold_win_rate", "brier_model", "brier_baseline"):
            with self.subTest(key=key):
                stats = self.valid_stats()
                stats[key] = float("nan")
                self.assertTrue(judge(stats))
                stats[key] = float("inf")
                self.assertTrue(judge(stats))

    def test_missing_metrics_fail_closed(self):
        for key in self.valid_stats():
            with self.subTest(key=key):
                stats = self.valid_stats()
                del stats[key]
                self.assertTrue(judge(stats))

    def test_single_usable_fold_cannot_pass(self):
        stats = self.valid_stats()
        stats["n_fold_usable"] = 1
        self.assertTrue(judge(stats))

    def test_malformed_numeric_strings_do_not_crash_or_pass(self):
        stats = self.valid_stats()
        stats["fold_win_rate"] = "0.8"
        stats["brier_model"] = "0.18"
        stats["brier_baseline"] = "0.24"
        self.assertEqual(judge(stats), [])
        stats["n_selected"] = "not-a-number"
        self.assertTrue(judge(stats))

    def test_bad_brier_values_fail_closed(self):
        stats = self.valid_stats()
        stats["brier_model"] = -0.1
        self.assertTrue(judge(stats))
        stats["brier_model"] = 0.25
        self.assertTrue(judge(stats))

    def test_future_or_malformed_verdict_is_inactive(self):
        valid = {"passed": True, "created_at": "90", "stats": self.valid_stats()}
        self.assertFalse(decide_active({"passed": True, "created_at": 200, "stats": self.valid_stats()}, True, now=100)[0])
        self.assertFalse(decide_active({"passed": True, "created_at": "yesterday", "stats": self.valid_stats()}, True, now=100)[0])
        self.assertFalse(decide_active({"passed": 1, "created_at": 90, "stats": self.valid_stats()}, True, now=100)[0])
        self.assertTrue(decide_active(valid, True, now="100")[0])

    def test_activation_requires_complete_valid_evidence(self):
        self.assertFalse(decide_active({"passed": True, "created_at": 90}, True, now=100)[0])
        bad = self.valid_stats()
        bad["improvement_ci_low"] = float("nan")
        verdict = {"passed": True, "created_at": 90, "stats": bad}
        self.assertFalse(decide_active(verdict, True, now=100)[0])

    def test_platt_rejects_invalid_raw_probabilities_before_clipping(self):
        for values in ([1.2], [-0.1], [float("nan")], [float("inf")]):
            with self.subTest(values=values):
                with self.assertRaises(ValueError):
                    Platt._z(values)
        z = Platt._z([0.0, 0.5, 1.0])
        self.assertTrue(np.isfinite(z).all())

    def test_bootstrap_wraps_blocks_circularly_at_end_of_series(self):
        # With seed=0, a sampled block starts near the final element and
        # must wrap to index 0 rather than indexing past the array.
        result = block_bootstrap_improvement(
            [0.1, -0.2, 0.3, -0.1, 0.2],
            [True, True, True, True, True],
            n_boot=10,
            block=3,
            seed=0,
        )
        self.assertEqual(len(result), 10)
        self.assertTrue(np.isfinite(result).all())

    def test_bootstrap_rejects_invalid_inputs(self):
        with self.assertRaises(ValueError):
            block_bootstrap_improvement([1.0, float("nan")], [True, False])
        with self.assertRaises(ValueError):
            block_bootstrap_improvement([1.0], [True, False])
        with self.assertRaises(ValueError):
            block_bootstrap_improvement([1.0], [True], block=0)
        with self.assertRaises(ValueError):
            block_bootstrap_improvement([1.0, 2.0], [True, 2])
        with self.assertRaises(ValueError):
            block_bootstrap_improvement([1.0, 2.0], [True, float("nan")])


    def test_platt_numpy_fallback_without_sklearn(self):
        from unittest import mock

        probabilities = np.array([0.03, 0.08, 0.15, 0.25, 0.65, 0.78, 0.90, 0.97])
        labels = np.array([0, 0, 0, 0, 1, 1, 1, 1])
        with mock.patch.dict("sys.modules", {"sklearn.linear_model": None}):
            first = Platt().fit(probabilities, labels)
            second = Platt().fit(probabilities, labels)
            result = first.transform(probabilities)
            repeated = second.transform(probabilities)

        self.assertIsNone(first._lr)
        self.assertTrue(np.isfinite(result).all())
        self.assertTrue(((result >= 0.0) & (result <= 1.0)).all())
        self.assertTrue(np.all(np.diff(result) > 0))
        np.testing.assert_allclose(result, repeated, rtol=0.0, atol=1e-12)

    def test_platt_numpy_fallback_rejects_invalid_labels(self):
        from unittest import mock

        with mock.patch.dict("sys.modules", {"sklearn.linear_model": None}):
            with self.assertRaises(ValueError):
                Platt().fit([0.1, 0.2, 0.8], [0, 0, 0])
            with self.assertRaises(ValueError):
                Platt().fit([0.1, 0.2, 0.8], [0, 1])
            with self.assertRaises(ValueError):
                Platt().fit([0.1, 0.2, float("nan")], [0, 1, 1])

    def test_platt_numpy_fallback_handles_extreme_raw_probabilities(self):
        from unittest import mock

        probabilities = np.array([0.0, 1e-12, 0.2, 0.8, 1.0])
        labels = np.array([0, 0, 0, 1, 1])
        with mock.patch.dict("sys.modules", {"sklearn.linear_model": None}):
            calibrated = Platt().fit(probabilities, labels).transform(probabilities)
        self.assertTrue(np.isfinite(calibrated).all())
        self.assertTrue(((calibrated >= 0.0) & (calibrated <= 1.0)).all())

if __name__ == "__main__":
    unittest.main()
