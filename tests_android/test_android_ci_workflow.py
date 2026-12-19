from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class AndroidCiWorkflowTests(unittest.TestCase):
    def test_ci_builds_the_real_single_model_apk_and_uploads_it(self):
        workflow = (ROOT / ".github/workflows/android-ci.yml").read_text(encoding="utf-8")
        downloader = (ROOT / "scripts/download_qwen_model.sh").read_text(encoding="utf-8")

        for required in (
            "actions/checkout@v4",
            "actions/setup-java@v4",
            'java-version: "21"',
            "actions/setup-python@v5",
            'python-version: "3.13"',
            '"ndk;31.0.16996043"',
            '"cmake;3.22.1"',
            "python -m unittest discover -s tests_android",
            "bash scripts/download_qwen_model.sh",
            "testDebugUnitTest assembleDebug",
            "zipalign",
            "apksigner",
            "actions/upload-artifact@v4",
            "AI-QUANT-X-Android-Unified-Qwen-debug",
        ):
            self.assertIn(required, workflow)

        self.assertIn('REVISION="e16cafb2dd14c4371d49ba6447e0e9cb558b4bc9"', downloader)
        self.assertIn("EXPECTED_SIZE=1280835840", downloader)
        self.assertIn('EXPECTED_SHA256="aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223"', downloader)
        self.assertIn("curl --fail --location --retry 5", downloader)

        cmake = (ROOT / "ai-runtime/src/main/cpp/CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("URL_HASH SHA256=" + chr(36) + "{LLAMA_CPP_ARCHIVE_SHA256}", cmake)
        self.assertNotIn("GIT_SHALLOW    FALSE", cmake)


if __name__ == "__main__":
    unittest.main()
