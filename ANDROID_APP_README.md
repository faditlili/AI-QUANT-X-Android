# AI-QUANT-X Android application

This is the native Android application workspace. It embeds the Python trading/market engine in-process and provides an optional local Qwen3.5-2B advisory assistant.

- No Termux dependency at runtime.
- No localhost or remote AI inference service.
- Qwen3.5-2B Q4_K_M is the only supported model. The native `llama.cpp` library is the inference engine, not a Llama model.
- Import the pinned GGUF through the in-app model manager. The app checks its SHA-256 and stores it privately; model weights are not bundled in the APK.
- Qwen is advisory only and cannot execute trades or change risk controls.

See [`docs/android/QWEN-ONLY-INTEGRATION.md`](docs/android/QWEN-ONLY-INTEGRATION.md) for the model identity, mobile limits, licenses, build instructions, and validation requirements.
