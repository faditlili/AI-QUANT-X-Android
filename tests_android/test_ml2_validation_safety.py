"""Input and boundary safety tests for ML2 purged walk-forward validation."""
import unittest

import numpy as np

from ml2.validation import _integer_array, purge, purged_walk_forward


class TestML2ValidationSafety(unittest.TestCase):
    def test_forward_folds_purge_labels_touching_test_boundary(self):
        t0 = np.arange(12, dtype=int) * 10
        exits = t0 + 3
        exits[3] = 40  # reaches the first test boundary and must be purged
        folds = purged_walk_forward(t0, exits, n_splits=2)
        first = folds[0]
        self.assertTrue(np.all(exits[first["train"]] < t0[first["test"][0]]))
        self.assertTrue(np.all(first["train"] < first["test"][0]))

    def test_rejects_misaligned_or_unsorted_event_arrays(self):
        with self.assertRaises(ValueError):
            purged_walk_forward([0, 1, 2], [1, 2], n_splits=1)
        with self.assertRaises(ValueError):
            purged_walk_forward([0, 2, 1, 3], [1, 3, 2, 4], n_splits=1)

    def test_rejects_invalid_event_indices(self):
        bad_cases = (
            ([0, 1, np.nan, 3], [1, 2, 3, 4]),
            ([0, 1, 2.5, 3], [1, 2, 3, 4]),
            ([0, 1, 2, 3], [1, 2, np.inf, 4]),
            ([0, 1, 2, 3], [1, 2, 2, 4]),
            ([False, 1, 2, 3], [1, 2, 3, 4]),
            ([-1, 1, 2, 3], [1, 2, 3, 4]),
        )
        for t0, exits in bad_cases:
            with self.subTest(t0=t0, exits=exits):
                with self.assertRaises(ValueError):
                    purged_walk_forward(t0, exits, n_splits=1)

    def test_rejects_int64_overflow_without_wrapping(self):
        for value in (2**63, 2**63 + 1, float(2**63)):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    _integer_array([value], "indices")

    def test_accepts_int64_max_without_float_rounding(self):
        result = _integer_array([2**63 - 1], "indices")
        np.testing.assert_array_equal(result, np.array([np.iinfo(np.int64).max], dtype=np.int64))

    def test_rejects_boolean_or_non_integer_split_count(self):
        for value in (True, 1.5, 0, -1, "bad"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    purged_walk_forward(np.arange(8), np.arange(8) + 1, n_splits=value)

    def test_purge_rejects_bad_positions_and_boundary(self):
        with self.assertRaises(ValueError):
            purge([0, 4], [1, 2, 3], 5)
        with self.assertRaises(ValueError):
            purge([True], [1, 2], 3)
        with self.assertRaises(ValueError):
            purge([0], [1, 2], np.nan)
        np.testing.assert_array_equal(purge([0, 1, 2], [2, 4, 5], 5), [0, 1])


if __name__ == "__main__":
    unittest.main()
