import asyncio
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
APP_PYTHON = ROOT / "app" / "src" / "main" / "python"
sys.path.insert(0, str(APP_PYTHON))

import config
import data_quality
import news_engine
import rss_safe
from data_integrity import DataIntegritySentinel
from htf_quality import validate_htf_constituents
from timestamp_utils import integer_vector


class AndroidSourceIntegrityTests(unittest.TestCase):
    def test_engine_dependency_closure_imports(self):
        import shadow_intel
        import shadow_report
        import strategy_decay
        import resource_monitor
        import engine
        import market_data
        self.assertTrue(callable(data_quality.assess))
        self.assertTrue(callable(data_quality.require_usable))
        self.assertTrue(callable(shadow_intel.evaluate))
        self.assertTrue(callable(shadow_report.summarize))
        self.assertTrue(callable(strategy_decay.analyze))
        self.assertTrue(callable(resource_monitor.snapshot))
        self.assertTrue(hasattr(engine, "Engine"))
        self.assertTrue(hasattr(market_data.MarketData, "integrity_snapshot"))

    def test_engine_holds_when_higher_timeframe_is_not_fully_covered(self):
        import pandas as pd
        from engine import Engine

        class FakeDatabase:
            def __init__(self): self.decisions = []
            def add_decision(self, *args): self.decisions.append(args)

        class FakeMarket:
            async def get_klines(self, symbol, interval, limit, source):
                rows = {
                    "15m": [0, 900_000, 1_800_000, 2_700_000],
                    "1h": [0],
                    "4h": [0],
                }[interval]
                return pd.DataFrame({"timestamp": rows})

        instance = Engine.__new__(Engine)
        instance.db = FakeDatabase()
        instance.market = FakeMarket()
        previous = config.TIMEFRAMES
        try:
            config.TIMEFRAMES = ("15m", "1h", "4h")
            asyncio.run(instance._analyze("BTCUSDT", "futures", {}))
        finally:
            config.TIMEFRAMES = previous
        self.assertEqual(instance.db.decisions[0][2], "HOLD")
        self.assertIn("Incomplete higher-timeframe data", instance.db.decisions[0][4])

    def test_timestamp_validation_module_is_packaged(self):
        values = integer_vector([2**53 + 1, 2**53 + 2], "timestamp")
        self.assertEqual(values.tolist(), [2**53 + 1, 2**53 + 2])

    def test_market_integrity_ledger_tracks_failures_without_erasing_success(self):
        ledger = DataIntegritySentinel(max_series=2)
        ledger.record_success("spot", "BTCUSDT", "1h",
                              {"status": "VALID", "reasons": [], "rows": 60},
                              3_600_000, now_ms=1_000_000)
        ledger.record_failure("spot", "BTCUSDT", "1h", TimeoutError(), now_ms=1_001_000)
        item = ledger.snapshot(now_ms=1_002_000)["series"][0]
        self.assertEqual(item["health"], "DEGRADED")
        self.assertEqual(item["last_success_ms"], 1_000_000)
        self.assertEqual(item["consecutive_failures"], 1)

    def test_higher_timeframe_requires_complete_base_candles(self):
        m15, h1, h4 = 900_000, 3_600_000, 14_400_000
        import pandas as pd
        frames = {
            "15m": pd.DataFrame({"timestamp": [x * m15 for x in range(128)]}),
            "1h": pd.DataFrame({"timestamp": [x * h1 for x in range(32)]}),
            "4h": pd.DataFrame({"timestamp": [x * h4 for x in range(8)]}),
        }
        self.assertTrue(validate_htf_constituents(frames)["usable"])
        frames["15m"] = frames["15m"][frames["15m"]["timestamp"] != 28 * h1 + 3 * m15]
        result = validate_htf_constituents(frames)
        self.assertFalse(result["usable"])
        self.assertIn("missing 1 15m constituent", result["reason"])

    def test_rss_parser_rejects_dtd_and_oversized_feed(self):
        with self.assertRaisesRegex(ValueError, "DTD/entity"):
            rss_safe.parse_rss("<!DOCTYPE rss [<!ENTITY x 'boom'>]><rss />")
        with self.assertRaisesRegex(ValueError, "too large"):
            rss_safe.parse_rss(" " * (rss_safe.MAX_FEED_CHARS + 1))

    def test_news_feed_outage_does_not_fabricate_fresh_zero_risk(self):
        class Response:
            status = 503
            async def __aenter__(self): return self
            async def __aexit__(self, *_): return False

        class Session:
            closed = False
            def get(self, _url): return Response()
            async def close(self): self.closed = True

        previous = config.NEWS_ENABLED
        config.NEWS_ENABLED = True
        try:
            item = news_engine.NewsEngine()
            item.session = Session()
            item.items = ["Bitcoin hacked"]
            item.updated = time.time() - 10000
            result = asyncio.run(item.get_news_risk("BTCUSDT"))
            self.assertFalse(result["available"])
            self.assertEqual(result["risk"], 0.0)
            self.assertEqual(item.items, ["Bitcoin hacked"])
            self.assertLess(item.updated, time.time() - 9000)
            self.assertGreater(item.retry_at, time.time())
        finally:
            config.NEWS_ENABLED = previous

    def test_fixed_qwen_model_is_selected_without_a_model_picker(self):
        ui = (ROOT / "ui/src/main/kotlin/com/aiquantx/ui/AppRoot.kt").read_text()
        catalog = (ROOT / "model-manager/src/main/kotlin/com/aiquantx/modelmanager/ModelCatalog.kt").read_text()
        self.assertIn('val selectedModel = ModelId.QWEN_3_5_2B.name', ui)
        self.assertIn('AppPage("المساعد الذكي", "assistant")', ui)
        self.assertIn('qwenWorkspaceOnly', ui)
        self.assertIn('QWEN_3_5_2B', catalog)
        self.assertNotIn('إضافة / إدارة نموذج Qwen المحلي', ui)

    def test_app_lock_uses_project_identity_and_keystore_copy(self):
        lock = (ROOT / "app/src/main/java/com/aiquantx/android/AppLockActivity.kt").read_text()
        self.assertIn('R.drawable.aiquantx_android_mascot', lock)
        self.assertIn('SECURE ACCESS', lock)
        self.assertIn('AppLockStore.verify', lock)
        self.assertIn('AppLockStore.setPin', lock)


if __name__ == "__main__":
    unittest.main()
