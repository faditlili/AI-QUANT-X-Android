from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class QwenDashboardEntryTests(unittest.TestCase):
    def test_qwen_entry_remains_in_header_and_five_tab_navigation_is_preserved(self):
        main = (ROOT / "app/src/main/java/com/aiquantx/android/MainActivity.kt").read_text(encoding="utf-8")
        core = (ROOT / "app/src/main/assets/original-dashboard/pro_core.js").read_text(encoding="utf-8")
        css = (ROOT / "app/src/main/assets/original-dashboard/pro.css").read_text(encoding="utf-8")
        i18n = (ROOT / "app/src/main/assets/original-dashboard/pro_i18n.js").read_text(encoding="utf-8")

        self.assertNotIn("position:fixed", main)
        self.assertIn("fun isQwenModelLoaded(): Boolean", main)
        self.assertIn("window.AIQXNative.openQwenAssistant()", core)
        self.assertIn("window.AIQXNative.isQwenModelLoaded()", core)
        self.assertIn('var TABS = ["overview", "markets", "signals", "positions", "more"]', core)
        self.assertNotIn(".qwen-entry", css)
        self.assertIn("qwen_loaded", i18n)
        self.assertIn("qwen_not_loaded", i18n)

    def test_assistant_workspace_exposes_model_state_badge(self):
        ui = (ROOT / "ui/src/main/kotlin/com/aiquantx/ui/AppRoot.kt").read_text(encoding="utf-8")
        self.assertIn("Qwen جاهز محلياً", ui)
        self.assertIn("modelRunning", ui)
        self.assertIn("MaterialTheme.colorScheme.primary", ui)


if __name__ == "__main__":
    unittest.main()
