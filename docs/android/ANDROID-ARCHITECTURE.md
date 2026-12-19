# AI-QUANT-X Android — Standalone Architecture

## Runtime boundary

- Android UI and lifecycle: Kotlin + Jetpack Compose.
- Original trading/paper engine: Python 3.13 embedded with Chaquopy 17.2.
- Python is called in-process through android_bridge.py and PythonEngineController; no FastAPI, Uvicorn, loopback HTTP server, or external inference service is started.
- Native inference: llama.cpp release v1.2.0 at immutable commit `7b923e60af99239b876f33c192b736623ab573cf`, built as an Android C++ library and exposed through JNI. The adapter reads the Qwen chat template embedded in the GGUF and disables thinking mode for predictable text-only responses.
- Qwen3.5-2B is the sole supported model. The llama.cpp library is the inference engine only; no Llama-family model is included or selectable.
- The AI Assistant is separate from the trading engine. The Android specification does not authorize the local models to change trading signals, risk limits, or order decisions.

## Python engine

- The original Python modules are copied into app/src/main/python without changing the source project.
- android_bridge.py starts the original Engine and Database on a dedicated asyncio event-loop thread.
- The engine database is placed in app-private storage: filesDir/aiquantx/ai_quant_x.db.
- DB_PATH and ML_MODEL_PATH are set before importing the Python engine.
- Android packages NumPy, pandas, aiohttp, websockets, python-dotenv, scikit-learn 1.7.1, SciPy 1.16.1, joblib 1.6.0 and threadpoolctl for ARM64 Python 3.13. ML training is requested by default, but the trading filter remains fail-closed until a persisted model passes its out-of-sample edge gate. NLTK/VADER sentiment remains unavailable/no-op without a local lexicon; no runtime corpus download occurs. The APK does not package FastAPI, Uvicorn, python-telegram-bot or the Qwen HTTP client.
- The Android screen reports PAPER SIMULATION. It does not send live orders to Binance. Market prices are fetched directly from public Binance HTTPS/WSS endpoints; this is a direct market-data internet dependency, not a hosted AI/backend server. The single bundled Qwen GGUF runs in-process through JNI; no separate model app, localhost server or hosted inference service is required.
- Engine execution is user-controlled and remains subject to Android process/background limits. This design does not claim guaranteed 24/7 background execution.

## Local data and backup

- Android conversation/settings data remains in Room/DataStore.
- Original engine ledger and portfolio state remain in the Python SQLite database.
- Backup archives include the Room database, the Python engine database when present, installed GGUF model files, and a versioned JSON snapshot of DataStore preferences. Settings are restored in one DataStore transaction. Diagnostic logs and signing secrets are excluded.
- Every archive payload is SHA-256 protected by the backup manifest.
- Restore validates SQLite integrity, engine tables, settings schema, GGUF magic/size, and archive hashes; stops the local model and Python engine before replacement; preserves SQLite WAL/SHM sidecars during per-database rollback; and restores the exact model set. Each database/model-directory replacement has its own rollback, but the complete Room + engine DB + models + DataStore operation is not a single power-loss-atomic transaction and has not been device-instrumented. If an archive lacks an engine DB, the existing engine DB is preserved.
- The APK bundles only assets/models/Qwen3.5-2B-Q4_K_M.gguf, pinned to the verified upstream revision, exact 1,280,835,840-byte size and SHA-256 recorded in THIRD_PARTY_NOTICES.md. The app installs it into app-private model storage and checks integrity before use.

## Build toolchain

- JDK 21
- Gradle 9.1.0
- Android Gradle Plugin 9.0.1
- Kotlin 2.2.10
- Android SDK / Build Tools 36
- NDK 31.0.16996043
- CMake 3.22.1
- Chaquopy 17.2.0 with Python 3.13
- llama.cpp v1.2.0 commit `7b923e60af99239b876f33c192b736623ab573cf`
- ABI: arm64-v8a

The Colab build notebook installs these tools on Linux x86_64. The phone's Termux/PRoot environment is not the release native-build host.

## Explicit exclusions

- No Railway, VPS, private API server, or remote inference server.
- No .env, API keys, release keystore, database, or model weights in the source archive.
- No changes to the original GitHub main branch.
- No live-trading behaviour added by the Android wrapper.
