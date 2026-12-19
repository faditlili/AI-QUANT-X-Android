import sys
import unittest
from pathlib import Path

APP_PYTHON = Path(__file__).resolve().parents[1] / "app" / "src" / "main" / "python"
sys.path.insert(0, str(APP_PYTHON))

from telegram_notifier import TelegramNotifier


class FakeEngine:
    def __init__(self):
        self.paused = False
        self.risk = None
    def set_paused(self, value):
        self.paused = bool(value)


class FakeDatabase:
    def __init__(self, positions=None):
        self.positions = positions or []
    def get_open_positions(self):
        return list(self.positions)


class CapturingNotifier(TelegramNotifier):
    def __init__(self):
        super().__init__("123456:abcdefghijklmnopqrstuvwxyz", "123456789")
        self.messages = []
    async def send(self, text):
        self.messages.append(str(text))
        return {"ok": True}


class TelegramCommandSecurityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.notifier = CapturingNotifier()
        self.engine = FakeEngine()
        self.notifier._engine = self.engine
        self.notifier._database = FakeDatabase()

    async def test_authorized_private_user_can_pause_paper_engine(self):
        await self.notifier._handle_update({"message": {
            "chat": {"id": 123456789}, "from": {"id": 123456789}, "text": "/pause"
        }})
        self.assertTrue(self.engine.paused)
        self.assertEqual(len(self.notifier.messages), 1)
        self.assertIn("إيقاف فتح مراكز جديدة", self.notifier.messages[0])

    async def test_other_user_in_same_chat_is_not_authorized(self):
        await self.notifier._handle_update({"message": {
            "chat": {"id": 123456789}, "from": {"id": 999999999}, "text": "/resume"
        }})
        self.assertFalse(self.engine.paused)
        self.assertEqual(self.notifier.messages, [])

    async def test_other_chat_is_ignored(self):
        await self.notifier._handle_update({"message": {
            "chat": {"id": 555555555}, "from": {"id": 555555555}, "text": "/pause"
        }})
        self.assertFalse(self.engine.paused)
        self.assertEqual(self.notifier.messages, [])

    async def test_unknown_command_returns_help_hint(self):
        await self.notifier._handle_update({"message": {
            "chat": {"id": 123456789}, "from": {"id": 123456789}, "text": "/not-a-command"
        }})
        self.assertIn("/help", self.notifier.messages[0])

    async def test_force_exit_uses_only_a_fresh_market_price(self):
        class Trader:
            def __init__(self): self.closed = []
            def close_position(self, pid, price, reason):
                self.closed.append((pid, price, reason))
                return {"id": pid}
        class Engine(FakeEngine):
            def __init__(self, price):
                super().__init__(); self.price = price; self.trader = Trader(); self.flushed = []
            async def _live_price(self, symbol, source, cache): return self.price
            async def _flush_events(self, rows): self.flushed.extend(rows)
        position = {"id": 7, "symbol": "BTCUSDT", "source": "futures"}
        self.engine = Engine(None)
        self.notifier._engine = self.engine
        self.notifier._database = FakeDatabase([position])
        await self.notifier._handle_update({"message": {
            "chat": {"id": 123456789}, "from": {"id": 123456789}, "text": "/forceexit 7"
        }})
        self.assertEqual(self.engine.trader.closed, [])
        self.assertIn("تعذر إغلاق 1", self.notifier.messages[-1])

        self.notifier.messages.clear()
        self.engine = Engine(100_000.0)
        self.notifier._engine = self.engine
        await self.notifier._handle_update({"message": {
            "chat": {"id": 123456789}, "from": {"id": 123456789}, "text": "/forceexit 7"
        }})
        self.assertEqual(self.engine.trader.closed, [(7, 100_000.0, "TELEGRAM_FORCE_EXIT")])
        self.assertEqual(self.engine.flushed, [{"id": 7}])


if __name__ == "__main__":
    unittest.main()
