import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PYTHON_APP = ROOT / "app" / "src" / "main" / "python"
sys.path.insert(0, str(PYTHON_APP))

import config
import engine


class AndroidMl2ResearchRuntimeTests(unittest.IsolatedAsyncioTestCase):
    def test_research_runner_and_dataset_builder_are_packaged(self):
        self.assertTrue((PYTHON_APP / "scripts" / "ml2_research.py").is_file())
        self.assertTrue((PYTHON_APP / "scripts" / "build_ml2_dataset.py").is_file())
        self.assertTrue(config.ML2_RESEARCH_ENABLED)
        self.assertFalse(config.ML2_ENABLED)

    async def test_background_research_records_abstention_without_activating_ml2(self):
        with tempfile.TemporaryDirectory() as directory:
            training_db = Path(directory) / "training_data.db"
            edge_db = Path(directory) / "edge_data.db"
            reports = Path(directory) / "ml2_reports"
            training_db.write_bytes(b"placeholder")
            edge_db.write_bytes(b"placeholder")

            subject = object.__new__(engine.Engine)
            subject.running = True
            subject.ml2_status = {
                "enabled": True, "available": False, "running": False,
                "research_only": True, "gate_passed": False, "active": False,
                "reason": "scheduled", "last_error": None,
            }
            report = {
                "research_only": True,
                "live_trading_touched": False,
                "n_events": 250,
                "n_symbols": 5,
                "gate": {
                    "passed": False,
                    "created_at": 1_800_000_000,
                    "reasons": [
                        "futures labels do not model isolated-margin liquidation from mark-price data"
                    ],
                    "stats": {},
                },
            }
            sleep_calls = 0

            async def controlled_sleep(delay):
                nonlocal sleep_calls
                sleep_calls += 1
                if sleep_calls > 1:
                    raise asyncio.CancelledError

            with patch.dict(os.environ, {
                "TRAINING_DB_PATH": str(training_db),
                "EDGE_DB_PATH": str(edge_db),
                "ML2_REPORT_DIR": str(reports),
            }), patch.object(config, "ML2_ENABLED", False), \
                 patch.object(config, "ML2_RESEARCH_EDGE_FEATURES", True), \
                 patch.object(config, "ML2_RESEARCH_START_DELAY_SECONDS", 1), \
                 patch.object(config, "ML2_RESEARCH_INTERVAL_SECONDS", 3600), \
                 patch("asyncio.sleep", side_effect=controlled_sleep), \
                 patch("scripts.build_ml2_dataset.run_research",
                       return_value=(report, str(reports / "events.csv"), str(reports / "report.json"))) as run:
                with self.assertRaises(asyncio.CancelledError):
                    await subject._ml2_research_loop()

            run.assert_called_once()
            self.assertTrue(subject.ml2_status["available"])
            self.assertTrue(subject.ml2_status["gate_passed"] is False)
            self.assertFalse(subject.ml2_status["active"])
            self.assertTrue(subject.ml2_status["research_only"])
            self.assertFalse(subject.ml2_status["live_trading_touched"])
            self.assertIn("isolated-margin liquidation", subject.ml2_status["reason"])
            self.assertEqual(subject.ml2_status["events"], 250)
            self.assertTrue(subject.ml2_status["report_path"].endswith("report.json"))

    async def test_ml2_research_task_is_cancelled_with_engine_background_tasks(self):
        subject = object.__new__(engine.Engine)
        subject.running = True
        subject.ml2_status = {"running": True}
        subject.task = subject.monitor_task = subject.ws_task = None
        subject.ml_task = subject.qwen_task = subject.diagnostics_task = None
        subject.training_task = subject.edge_task = None
        subject.ml2_task = asyncio.create_task(asyncio.sleep(3600), name="test-ml2")
        task = subject.ml2_task
        await subject._cancel_tasks()
        self.assertTrue(task.cancelled())
        self.assertIsNone(subject.ml2_task)
        self.assertFalse(subject.ml2_status["running"])


if __name__ == "__main__":
    unittest.main()
