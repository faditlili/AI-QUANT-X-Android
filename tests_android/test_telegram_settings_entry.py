from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "app/src/main/assets/original-dashboard"

class TelegramSettingsEntryTests(unittest.TestCase):
    def test_more_hub_places_telegram_after_existing_five_cards(self):
        source = (ASSETS / "pro_more.js").read_text(encoding="utf-8")
        self.assertIn('["settings", "gear", Q.t("sub_settings"), Q.t("d_settings")]', source)
        self.assertIn('["telegram", "send", Q.t("telegram_settings"), Q.t("telegram_settings_desc")]', source)
        self.assertIn('data-act="telegram-settings"', source)

    def test_native_settings_action_and_localized_labels_exist(self):
        core = (ASSETS / "pro_core.js").read_text(encoding="utf-8")
        i18n = (ASSETS / "pro_i18n.js").read_text(encoding="utf-8")
        self.assertIn('a === "telegram-settings"', core)
        self.assertIn('window.AIQXNative.openSettings()', core)
        self.assertIn('"telegram_settings": "Telegram notifications"', i18n)
        self.assertIn('"telegram_settings": "إعدادات Telegram"', i18n)

    def test_secure_native_telegram_settings_remain_available(self):
        settings = (ROOT / "app/src/main/java/com/aiquantx/android/AppSettingsActivity.kt").read_text(encoding="utf-8")
        store = (ROOT / "app/src/main/java/com/aiquantx/android/TelegramSecretStore.kt").read_text(encoding="utf-8")
        self.assertIn("PythonEngineController.configureTelegram(token, chatId)", settings)
        self.assertIn("PythonEngineController.testTelegram()", settings)
        self.assertIn("TelegramSecretStore.save", settings)
        self.assertIn("AES/GCM/NoPadding", store)
