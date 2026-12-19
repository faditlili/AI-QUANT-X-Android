# Bundled Qwen model asset

The production/debug APK variant named Unified Qwen is built with the verified GGUF stored here locally. Git intentionally ignores `*.gguf` because the file is 1.28 GB and exceeds ordinary Git blob limits.

Expected file: `Qwen3.5-2B-Q4_K_M.gguf`
Expected size: `1280835840` bytes
Expected SHA-256: `aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223`

Place the exact verified file in this directory before building an APK that must contain the model.
