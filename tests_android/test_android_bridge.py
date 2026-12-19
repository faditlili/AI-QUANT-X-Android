import json
import sys
import tempfile
import unittest
import threading
from pathlib import Path

PYTHON_SOURCE = Path(__file__).parents[1] / "app" / "src" / "main" / "python"
sys.path.insert(0, str(PYTHON_SOURCE))

import android_bridge
import engine


class FakeMarket:
    async def start(self):
        return None

    async def close(self):
        return None


class FakeNews:
    async def start(self):
        return None

    async def close(self):
        return None


async def idle_task():
    import asyncio
    while True:
        await asyncio.sleep(0.05)


class AndroidBridgeLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp.name) / "private" / "ai_quant_x.db")
        engine.MarketData = FakeMarket
        engine.NewsEngine = FakeNews
        engine.start_price_stream = idle_task
        engine.Engine._run = lambda self: idle_task()
        engine.Engine._monitor_loop = lambda self: idle_task()
        engine.resource_monitor.snapshot = lambda _path: {}
        import config
        config.USE_ML_FILTER = False
        config.TRAINING_DATA_ENABLED = False
        config.EDGE_ENABLED = False
        android_bridge._engine = None
        android_bridge._database = None
        android_bridge._db_path = None

    def tearDown(self):
        try:
            android_bridge.stop_engine()
        except Exception:
            pass
        self.temp.cleanup()

    def test_start_snapshot_pause_stop_and_persistence(self):
        started = json.loads(android_bridge.start_engine(self.db_path))
        self.assertTrue(started["running"])
        self.assertEqual(started["status"]["mode"], "PAPER SIMULATION")
        self.assertIn("ml", started["status"])
        self.assertFalse(started["status"]["ml"]["requested"])
        self.assertFalse(started["status"]["ml"]["enabled"])
        self.assertIn("training_data", started["status"])
        self.assertIn("edge", started["status"])
        self.assertFalse(started["status"]["training_data"]["enabled"])
        self.assertFalse(started["status"]["edge"]["enabled"])
        self.assertIn("equity", started["portfolio"])
        self.assertTrue(Path(self.db_path).is_file())

        original_set_paused = engine.Engine.set_paused
        observed_threads = []
        def checked_set_paused(instance, value):
            observed_threads.append(threading.current_thread().name)
            return original_set_paused(instance, value)
        engine.Engine.set_paused = checked_set_paused
        try:
            paused = json.loads(android_bridge.set_paused(True))
            self.assertTrue(paused["paused"])
            resumed = json.loads(android_bridge.set_paused(False))
            self.assertFalse(resumed["paused"])
            self.assertEqual(observed_threads, ["AIQUANTX-Python-Engine", "AIQUANTX-Python-Engine"])
            self.assertTrue(json.loads(android_bridge.get_engine_status())["running"])
        finally:
            engine.Engine.set_paused = original_set_paused

        snapshot = json.loads(android_bridge.get_snapshot())
        self.assertTrue(snapshot["running"])
        self.assertEqual(snapshot["integrity"]["cash_minus_ledger"], 0.0)

        stopped = json.loads(android_bridge.stop_engine())
        self.assertTrue(stopped["stopped"])
        self.assertFalse(json.loads(android_bridge.get_snapshot())["running"])

        restarted = json.loads(android_bridge.start_engine(self.db_path))
        self.assertTrue(restarted["running"])
        self.assertEqual(restarted["portfolio"]["equity"], started["portfolio"]["equity"])


if __name__ == "__main__":
    unittest.main()
