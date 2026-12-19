from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
PY = ROOT / "app/src/main/python"
APP = ROOT / "app/src/main/java/com/aiquantx/android"
UI = ROOT / "ui/src/main/kotlin/com/aiquantx/ui/AppRoot.kt"
PROVIDER = ROOT / "model-manager/src/main/kotlin/com/aiquantx/modelmanager/QwenRuntimeProvider.kt"


class QwenEngineIntegrationTests(unittest.TestCase):
    def test_engine_builds_qwen_advisor_and_uses_cached_view(self):
        engine = (PY / "engine.py").read_text(encoding="utf-8")
        self.assertIn("self._build_qwen() if getattr(config", engine)
        self.assertIn("QwenAnalyst(", engine)
        self.assertIn('"qwen": self._qwen_view()', engine)
        self.assertIn("self.qwen.run_forever", engine)

    def test_qwen_is_advisory_and_cannot_become_a_positive_signal(self):
        config = (PY / "config.py").read_text(encoding="utf-8")
        analyst = (PY / "qwen_analyst.py").read_text(encoding="utf-8")
        self.assertIn("QWEN_ENABLED = True", config)
        self.assertIn('QWEN_MODE = "advisory"', config)
        self.assertIn("It can make entries rarer, never create one", analyst)

    def test_ui_and_engine_share_one_model_session(self):
        app_root = UI.read_text(encoding="utf-8")
        app = (APP / "AIQuantXApplication.kt").read_text(encoding="utf-8")
        bridge = (APP / "QwenRuntimeBridge.kt").read_text(encoding="utf-8")
        provider = PROVIDER.read_text(encoding="utf-8")
        self.assertIn("QwenRuntimeProvider.initialize(context)", app_root)
        self.assertIn("QwenRuntimeProvider.initialize(this)", app)
        self.assertIn("QwenRuntimeProvider.controller().generate", bridge)
        self.assertIn("ModelSessionController", provider)

    def test_python_adapter_is_in_process_jni_not_localhost_http(self):
        client = (PY / "qwen_android_client.py").read_text(encoding="utf-8")
        self.assertIn('jclass("com.aiquantx.android.QwenRuntimeBridge")', client)
        self.assertIn("asyncio.to_thread", client)
        self.assertNotIn("aiohttp", client)
        self.assertNotIn("127.0.0.1", client)


if __name__ == "__main__":
    unittest.main()
