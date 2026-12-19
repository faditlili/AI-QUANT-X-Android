import unittest
from pathlib import Path
from unittest.mock import patch

import sentiment_engine

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PYTHON_APP = PROJECT_ROOT / "app" / "src" / "main" / "python"


class OfflineSentimentTests(unittest.TestCase):
    def test_qwen_only_uses_gguf_jinja_and_literal_user_content(self):
        native = (PROJECT_ROOT / "ai-runtime" / "src" / "main" / "cpp" / "native-lib.cpp").read_text(encoding="utf-8")
        self.assertIn('common_chat_templates_init(g_model, "")', native)
        self.assertIn('inputs.use_jinja = true', native)
        self.assertIn('inputs.enable_thinking = false', native)
        self.assertIn('common_chat_templates_was_explicit', native)
        self.assertIn('common_chat_templates_support_enable_thinking', native)
        self.assertIn('llama_sampler_init_penalties', native)
        self.assertIn('llama_sampler_init_top_k(20)', native)
        self.assertIn('tokenizeText(part.text, !part.is_input(), tokens)', native)
        self.assertIn('modelIdentifier != "QWEN_3_5_2B"', native)
        self.assertNotIn('LLAMA_3_2_3B', native)
        self.assertIn('contextTokens > 2048', native)
        self.assertIn('g_cancel_requested.store(true', native)
        self.assertIn('nativeCancelGeneration', native)

        catalog = (PROJECT_ROOT / "model-manager" / "src" / "main" / "kotlin" / "com" / "aiquantx" / "modelmanager" / "ModelCatalog.kt").read_text(encoding="utf-8")
        self.assertIn('aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223', catalog)
        self.assertIn('1_280_835_840L', catalog)
        provider = (PROJECT_ROOT / "model-manager" / "src" / "main" / "kotlin" / "com" / "aiquantx" / "modelmanager" / "QwenRuntimeProvider.kt").read_text(encoding="utf-8")
        verifier = (PROJECT_ROOT / "model-manager" / "src" / "main" / "kotlin" / "com" / "aiquantx" / "modelmanager" / "ModelFileVerifier.kt").read_text(encoding="utf-8")
        self.assertIn('digest.update(buffer, 0, count)', provider)
        self.assertIn('sha256(file).equals(expectedSha256, ignoreCase = true)', verifier)
        bridge = (PROJECT_ROOT / "app" / "src" / "main" / "python" / "android_bridge.py").read_text(encoding="utf-8")
        app_config = (PROJECT_ROOT / "app" / "src" / "main" / "python" / "config.py").read_text(encoding="utf-8")
        self.assertNotIn('config.USE_ML_FILTER = False', bridge)
        self.assertIn('_bool("USE_ML_FILTER", True)', app_config)
        self.assertNotIn('LLAMA_3_2_3B', catalog)

    def test_native_build_is_pinned_and_builds_jinja_common_without_server(self):
        cmake = (PROJECT_ROOT / "ai-runtime" / "src" / "main" / "cpp" / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn('7b923e60af99239b876f33c192b736623ab573cf', cmake)
        self.assertIn('set(LLAMA_CPP_ARCHIVE_SHA256 "f9de435f3b356d0be32198a3db551c100dcf2f6a4c85afb9c0f69a986a422fc0")', cmake)
        self.assertIn('URL_HASH SHA256=${LLAMA_CPP_ARCHIVE_SHA256}', cmake)
        self.assertNotIn('GIT_SHALLOW', cmake)
        self.assertIn('set(LLAMA_BUILD_COMMON ON', cmake)
        self.assertIn('set(LLAMA_BUILD_SERVER OFF', cmake)
        self.assertIn('set(LLAMA_SUBPROCESS OFF', cmake)
        self.assertIn('target_link_libraries(aiquantx_runtime PRIVATE llama-common llama', cmake)
        self.assertIn('max-page-size=16384', cmake)

    def test_server_and_loopback_clients_are_not_packaged(self):
        for name in ("main.py", "dashboard.py", "ui.py", "login_page.py", "telegram_bot.py", "preflight.py"):
            self.assertFalse((PYTHON_APP / name).exists(), name)
        app_gradle = (PROJECT_ROOT / "app" / "build.gradle.kts").read_text(encoding="utf-8")
        for package in ("fastapi", "uvicorn", "python-telegram-bot", "scipy"):
            self.assertNotIn(f'install("{package}")', app_gradle)

    def test_missing_vader_lexicon_does_not_trigger_download(self):
        if not sentiment_engine.NLTK_AVAILABLE:
            self.assertIsNone(sentiment_engine._get_analyzer())
            return
        old_analyzer = sentiment_engine._analyzer
        sentiment_engine._analyzer = None
        try:
            with patch.object(sentiment_engine.nltk.data, "find", side_effect=LookupError("not packaged")), \
                 patch.object(sentiment_engine.nltk, "download") as download:
                self.assertIsNone(sentiment_engine._get_analyzer())
                download.assert_not_called()
        finally:
            sentiment_engine._analyzer = old_analyzer


if __name__ == "__main__":
    unittest.main()
