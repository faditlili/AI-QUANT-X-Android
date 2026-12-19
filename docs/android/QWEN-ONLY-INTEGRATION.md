# Qwen-only Android integration

**Scope:** standalone Android application for ARM64 devices. This document supersedes earlier multi-model design notes. The only supported model is Qwen3.5-2B Q4_K_M.

## Architecture

- Android UI and lifecycle: Kotlin + Jetpack Compose.
- Trading/market engine: embedded Python through Chaquopy, running in the application process. It does not require Termux, localhost, a VPS, or a remote Python service.
- Local language model: Qwen3.5-2B Q4_K_M GGUF, loaded into app-private storage after SAF import.
- Native inference engine: pinned `llama.cpp` source at `7b923e60af99239b876f33c192b736623ab573cf`. This is an inference engine, **not a Llama model**. The app accepts only the Qwen model ID and its pinned file digest.
- Chat formatting: Jinja template embedded in the GGUF, rendered by `llama-common`. The current assistant interface is text-only (no image/vision input). The app rejects a model if the GGUF has no explicit chat template or if the template does not expose the thinking-control flag. `enable_thinking=false` is passed to the template. User message segments are tokenized as literal input, not as control tokens.
- Network: used by the trading engine for market-data services such as Binance. Qwen inference itself is local and has no HTTP server or remote inference endpoint.

## Model identity and licensing

- Source repository: `unsloth/Qwen3.5-2B-GGUF`.
- Pinned source revision: `1c466474d208da1a7c4b8cb87ebcdac78f160e34`.
- File: `Qwen3.5-2B-Q4_K_M.gguf`.
- Expected size: `1,280,835,840` bytes; the import flow checks this before hashing and loading.
- Expected SHA-256: `aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223`.
- Upstream Qwen model license: Apache-2.0. The exact license text and pinned GGUF README are retained under `docs/android/licenses/qwen/`.
- `llama.cpp` license: MIT. Its license and third-party notices are retained under `docs/android/licenses/llama.cpp/`.
- Model weights are deliberately not bundled into the APK or committed to Git. The app computes SHA-256 while copying and verifies it before atomically replacing any existing model; it verifies the digest again before loading and stores the imported file in its private model directory.

## Mobile safety limits

- Supported ABI: `arm64-v8a` only.
- Context window: 512–2048 tokens; default 2048.
- Qwen3.5 non-thinking text sampling: temperature 1.0, top-p 1.0, top-k 20, presence penalty 2.0, repetition penalty 1.0.
- Maximum generated tokens per response: 256.
- CPU threads: 1–4; default 4.
- CPU-only inference. No GPU layers, no `GGML_NATIVE`, and no KleidiAI/i8mm-specific build path are forced.
- `mmap=true`; `mlock=false`.
- Batch size capped at 256 and micro-batch at 128; one sequence.
- The model is loaded only while the app is foregrounded. Activity stop and Android memory-pressure callbacks request cancellation and unload the model.
- Cancellation uses a controller epoch plus an exclusive load/unload gate, is lock-free at the JNI boundary, and is checked during prompt evaluation and token generation; unload waits for the native generation lock only after signalling cancellation.
- The UI refuses model loading when the available-memory preflight is below the conservative model-size threshold. There is no user override for a low-memory refusal.
- Qwen is advisory only. It cannot place orders, modify risk limits, or block the trading engine. A model failure is an unavailable/neutral advisory, not a trading-engine failure. The scikit-learn filter is requested by default after adding compatible Python 3.13 ARM64 wheels, but it can affect a signal only when its persisted model passes the out-of-sample edge gate. Absent NLTK/VADER data yields no sentiment opinion rather than a fabricated neutral score.
- The embedded Python dependency set, including the ARM64 ML stack, is listed in `app/src/main/python/requirements-android.txt`; NLTK/VADER and optional LightGBM/XGBoost are intentionally omitted.

## Build environment

- Android Gradle Plugin 9.0.1; Gradle wrapper 9.1.0; Kotlin 2.2.10; Chaquopy 17.2.0; Python 3.13 for the Android runtime.
- Android SDK API 36; minSdk 28; NDK 31.0.16996043; CMake 3.22.1.
- Pass `-PllamaCppSource="$HOME/AI-MODELS/QWEN/llama.cpp"` (or set `AIQUANTX_LLAMA_CPP_SOURCE`) to reuse the local checkout. CMake verifies its Git commit against the pin and fails closed on a mismatch.

Example build invocation from the Ubuntu environment on the phone:

```bash
export ANDROID_HOME=/opt/android-sdk
export ANDROID_SDK_ROOT=/opt/android-sdk
export AIQUANTX_LLAMA_CPP_SOURCE="$HOME/AI-MODELS/QWEN/llama.cpp"
./gradlew --no-configuration-cache -PllamaCppSource="$HOME/AI-MODELS/QWEN/llama.cpp" :ai-runtime:externalNativeBuildDebug :app:assembleDebug
```

## Validation status

The source checkout and model metadata have been pinned. The model download is resumable and its final local SHA-256 check is mandatory. Kotlin tests, native NDK compilation, APK assembly, and on-device inference must each be recorded as separate results; a successful source review or CLI test alone is not proof that the APK inference path works.
