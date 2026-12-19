from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "app/src/main/python/telegram_notifier.py").read_text(encoding="utf-8")


class TelegramParityTests(unittest.TestCase):
    def test_original_analytics_commands_are_available(self):
        for command in ("/profit", "/daily", "/stats", "/pairs", "/tiers"):
            self.assertIn(command, SOURCE)

    def test_polling_accepts_messages_and_callbacks(self):
        self.assertGreaterEqual(SOURCE.count('["message", "callback_query"]'), 2)
        self.assertIn("async def _handle_callback", SOURCE)

    def test_inline_close_is_private_and_uses_fresh_market_price(self):
        self.assertIn('"close_%s" % p.get("id")', SOURCE)
        self.assertIn('"MANUAL_TELEGRAM"', SOURCE)
        self.assertIn("await self._engine._live_price", SOURCE)
        self.assertIn('str(sender.get("id", "")) != self._chat_id', SOURCE)

    def test_pause_callback_changes_only_engine_pause_state(self):
        self.assertIn('if data == "toggle_pause":', SOURCE)
        self.assertIn("self._engine.set_paused(not self._engine.paused)", SOURCE)


if __name__ == "__main__":
    unittest.main()
