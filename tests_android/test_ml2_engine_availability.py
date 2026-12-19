"""Missing optional ML engines must be reported explicitly, never as empty CV evidence."""
import builtins
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from ml2 import meta
from ml2.gate import evaluate_meta


class TestML2EngineAvailability(unittest.TestCase):
    def test_available_engines_excludes_hgb_when_sklearn_is_missing(self):
        original_import = builtins.__import__

        def without_sklearn(name, *args, **kwargs):
            if name == "sklearn" or name.startswith("sklearn."):
                raise ModuleNotFoundError("No module named 'sklearn'")
            return original_import(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=without_sklearn):
            self.assertNotIn("hgb", meta.available_engines())

    def test_gate_reports_missing_engine_instead_of_no_usable_folds(self):
        n = 1500
        events = pd.DataFrame({
            "t0": np.arange(n),
            "exit_idx": np.arange(n) + 1,
            "x": np.arange(n) % 2,
            "R": np.where(np.arange(n) % 2, 0.2, -0.1),
            "y": np.arange(n) % 2,
        })
        with patch.object(meta, "make_engine", side_effect=meta.EngineUnavailable(
            "engine 'hgb' requires scikit-learn"
        )):
            verdict = evaluate_meta(events, features=["x"], n_splits=3)

        self.assertFalse(verdict["passed"])
        self.assertIn("model engine unavailable", verdict["reasons"][0])
        self.assertIn("scikit-learn", verdict["reasons"][0])
        self.assertNotEqual(verdict["reasons"], ["no usable folds"])


if __name__ == "__main__":
    unittest.main()
