import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PYTHON_APP = ROOT / "app" / "src" / "main" / "python"
sys.path.insert(0, str(PYTHON_APP))

import android_dashboard_api
import config
import engine
import ml_filter


class FakeHistoryMarket:
    async def fetch_history(self, symbol, timeframe, source, limit):
        return pd.DataFrame({"close": [100.0, 101.0, 102.0]})


class AndroidMlRuntimeTests(unittest.IsolatedAsyncioTestCase):
    def test_android_ml_dependencies_are_declared_and_available(self):
        requirements = (PYTHON_APP / "requirements-android.txt").read_text(encoding="utf-8")
        self.assertIn("scikit-learn==1.7.1", requirements)
        self.assertIn("joblib==1.6.0", requirements)
        self.assertTrue(ml_filter.ML_AVAILABLE)
        import sklearn
        import scipy
        import joblib
        self.assertEqual(sklearn.__version__, "1.7.1")
        self.assertTrue(scipy.__version__)
        self.assertTrue(joblib.__version__)

    def test_model_is_active_only_after_the_out_of_sample_gate(self):
        with patch.object(ml_filter, "_load_bundle", return_value={"valid": False}):
            self.assertFalse(ml_filter.model_is_valid())
        with patch.object(ml_filter, "_load_bundle", return_value={"valid": True}):
            self.assertTrue(ml_filter.model_is_valid())
        with patch.object(ml_filter, "_load_bundle", return_value=None):
            self.assertFalse(ml_filter.model_is_valid())

    def test_model_summary_reports_metrics_and_absence_safely(self):
        bundle = {"valid": True, "accuracy": 0.62, "baseline": 0.51, "rows": 1200}
        with patch.object(ml_filter, "_load_bundle", return_value=bundle), \
             patch.object(ml_filter, "model_age_seconds", return_value=7200):
            summary = ml_filter.model_summary()
        self.assertTrue(summary["present"])
        self.assertTrue(summary["valid"])
        self.assertAlmostEqual(summary["accuracy"], 0.62)
        self.assertAlmostEqual(summary["baseline"], 0.51)
        self.assertEqual(summary["age_hours"], 2.0)
        self.assertEqual(summary["rows"], 1200)
        with patch.object(ml_filter, "_load_bundle", return_value=None):
            self.assertFalse(ml_filter.model_summary()["present"])

    async def test_system_endpoint_exposes_the_real_ml_model_status(self):
        fake_engine = SimpleNamespace(
            running=True,
            get_status=lambda: {"ml": {
                "requested": True, "available": True, "enabled": True,
                "reason": "validated model active",
            }},
            risk=SimpleNamespace(
                protection_status=lambda: (False, ""),
                brain=SimpleNamespace(is_strategy_healthy=lambda name: True),
            ),
        )
        fake_db = SimpleNamespace(
            storage_info=lambda: {},
            integrity_report=lambda: {},
            get_state=lambda key: None,
        )
        bridge = SimpleNamespace(_engine=fake_engine, _database=fake_db)
        summary = {
            "present": True, "valid": True, "accuracy": 0.62,
            "baseline": 0.51, "age_hours": 2.0, "rows": 1200,
        }
        with patch.object(ml_filter, "model_summary", return_value=summary):
            response = await android_dashboard_api._dispatch("/api/pro/system", "GET", bridge)
        self.assertEqual(response["status"], 200)
        self.assertTrue(response["body"]["ml"]["present"])
        self.assertTrue(response["body"]["ml"]["valid"])
        self.assertTrue(response["body"]["ml"]["enabled"])
        self.assertEqual(response["body"]["ml"]["rows"], 1200)

    async def test_engine_training_result_requires_a_validated_model(self):
        subject = object.__new__(engine.Engine)
        subject.market = FakeHistoryMarket()
        old_symbols = config.ML_TRAIN_SYMBOLS
        try:
            config.ML_TRAIN_SYMBOLS = ("BTCUSDT",)
            with patch.object(engine, "compute_frame", side_effect=lambda frame: frame), \
                 patch.object(engine, "train_model", return_value={"valid": False}):
                self.assertFalse(await subject._train_ml())
            with patch.object(engine, "compute_frame", side_effect=lambda frame: frame), \
                 patch.object(engine, "train_model", return_value={"valid": True}):
                self.assertTrue(await subject._train_ml())
        finally:
            config.ML_TRAIN_SYMBOLS = old_symbols


if __name__ == "__main__":
    unittest.main()
