import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import sys

sys.path.insert(0, str(Path(__file__).parents[1] / "app" / "src" / "main" / "python"))
import engine
import config


class FakeMarket:
    def __init__(self, frame, now_ms):
        self.frame = frame
        self.now_ms = now_ms

    def exchange_now_ms(self):
        return self.now_ms

    async def get_klines(self, symbol, interval, limit, source):
        self.asserted = (symbol, interval, limit, source)
        return self.frame.copy()


class AndroidDataCollectorTests(unittest.IsolatedAsyncioTestCase):
    async def test_training_loop_archives_only_closed_candles_in_separate_db(self):
        with tempfile.TemporaryDirectory() as temp:
            old = (config.DB_PATH, config.ML_TRAIN_SYMBOLS, config.PRIMARY_TIMEFRAME,
                   config.KLINE_LIMIT, config.TRAINING_DATA_INTERVAL_SECONDS)
            try:
                config.DB_PATH = str(Path(temp) / "paper.db")
                config.ML_TRAIN_SYMBOLS = ("BTCUSDT",)
                config.PRIMARY_TIMEFRAME = "1h"
                config.KLINE_LIMIT = 2
                config.TRAINING_DATA_INTERVAL_SECONDS = 60
                now = 1_800_000_000_000
                start = now - 7_200_000
                frame = pd.DataFrame([
                    {"timestamp": start, "close_time": start + 3_599_999,
                     "open": 100, "high": 105, "low": 99, "close": 103,
                     "volume": 10, "quote_volume": 1000, "taker_buy_volume": 6},
                    {"timestamp": start + 3_600_000, "close_time": start + 7_199_999,
                     "open": 103, "high": 108, "low": 102, "close": 107,
                     "volume": 12, "quote_volume": 1200, "taker_buy_volume": 7},
                ])
                subject = object.__new__(engine.Engine)
                subject.running = True
                subject.market = FakeMarket(frame, now)
                subject.training_status = {"enabled": False, "available": False, "rows": 0, "last_error": None}
                task = asyncio.create_task(subject._training_data_loop())
                for _ in range(50):
                    if subject.training_status.get("rows") == 2:
                        break
                    await asyncio.sleep(0.01)
                self.assertEqual(subject.training_status["rows"], 2)
                self.assertEqual(subject.training_status["last_inserted"], 2)
                self.assertNotEqual(subject.training_status["path"], config.DB_PATH)
                self.assertTrue(Path(subject.training_status["path"]).is_file())
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                self.assertFalse(subject.training_status["available"])
            finally:
                (config.DB_PATH, config.ML_TRAIN_SYMBOLS, config.PRIMARY_TIMEFRAME,
                 config.KLINE_LIMIT, config.TRAINING_DATA_INTERVAL_SECONDS) = old

    async def test_edge_loop_uses_managed_runtime_and_stops_cleanly(self):
        subject = object.__new__(engine.Engine)
        subject.running = True
        subject.market = object()
        subject.edge_status = {"enabled": False, "available": False, "last_error": None}

        async def fake_runtime(market):
            self.assertIs(market, subject.market)
            subject.running = False

        with patch("edge.runtime.run_edge_collector", fake_runtime):
            await subject._edge_data_loop()
        self.assertTrue(subject.edge_status["enabled"])
        self.assertFalse(subject.edge_status["available"])


if __name__ == "__main__":
    unittest.main()
