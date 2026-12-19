# AI-QUANT-X Android validation report — 2026-12-17

## Scope and preservation
- Work was performed in `AI-QUANT-X-ANDROID-RELEASE-WORK`.
- The original `AI-QUANT-X-ANDROID` checkout and GitHub `main` were not modified.
- No model weights, database files, secrets, or signing keys were added to the source archive.
- The Android app is configured for PAPER SIMULATION only; no live exchange orders are enabled.

## Verified results
- Original project full pytest suite: **528 passed, 3 skipped, 36 subtests passed** (271.40 seconds).
- Android embedded Python source: **74 Python files compiled successfully**.
- Android bridge lifecycle test: **1 passed**.
- Android model-manager JVM tests: **8 passed, 0 failures**.
- Android backup archive JVM tests: **4 passed, 0 failures** after the settings-backup update. These are archive-format tests; Android DataStore restore is compile-validated but not device-instrumented.
- All Android library Kotlin modules and the app Kotlin sources were compiled through Gradle dependency tasks; explicit `:app:compileDebugKotlin` completed successfully.
- UI library bundle contains the public `com.aiquantx.ui.AppRootKt` class.
- llama.cpp tag `v1.2.0` resolves to commit `7b923e60af99239b876f33c192b736623ab573cf`. The JNI source's referenced public API declarations were checked against that tag's `include/llama.h`.
- Colab notebook JSON structure was validated. The Python-only portions of its code cells compile after excluding expected Colab shell-magic lines (`!` commands). The notebook has not been executed.

## Not yet verified / blockers
- Native llama.cpp CMake/NDK compilation has not run. Android SDK on the phone lacks NDK 28.2.13676358 and CMake 3.22.1, and the relevant SDK license is not installed locally.
- Android Gradle full resource/APK build cannot complete on this Termux host: AGP attempts to run the Linux x86_64 AAPT2 binary on Android aarch64. The host also reports an unaccepted/missing Platform-Tools license.
- No APK has been assembled, installed, or run on Android 16.
- Qwen and Llama native generation inside the APK have not been tested. The previously noted Qwen GGUF path was not present in the current Termux home when checked; this does not establish that the file is absent from all phone storage.
- The Colab notebook has not been executed. A valid notebook is not evidence of a successful Colab build.
- No release signing key was generated; a production release still requires the owner's existing key.

## Source archive
- File: `AI-QUANT-X-ANDROID-STANDALONE-SOURCE.zip`
- ZIP integrity: passed.
- Entries: 200 (at time of packaging; regenerated after this report is added).
- Excludes model weights, databases, environment files, local SDK paths, build outputs, and signing keys.

## Next required validation
Run the prepared notebook in Google Colab with the regenerated source archive. Complete NDK/CMake native build, APK assembly and signature/manifest checks, then install on Android 16 and perform actual Qwen/Llama load, generation, unload, backup/restore, network-transition, and lifecycle tests.


## Follow-up hardening performed after the baseline

- Backup now exports and restores all four DataStore preferences (context length, selected model, keep-screen-on, diagnostics) in a versioned JSON payload. Restore validates Room, engine database, settings, and model payloads before replacing live files.
- Backup/restore operations now use a coroutine `Mutex`, so the DataStore suspension points remain serialized without blocking a monitor lock.
- Corrected the backup screen description: GGUF model files and app settings are included; diagnostic logs and signing secrets are excluded.
- Revalidation on the Android ARM64 host: `:storage:compileDebugKotlin`, `:backup:compileDebugKotlin`, `:ui:compileDebugKotlin`, and `:backup:testDebugUnitTest` all completed successfully (`BUILD SUCCESSFUL`, 72 actionable tasks; 6 executed, 66 up-to-date). The four backup archive unit tests passed.
- A full app Kotlin compile was then completed successfully with `:app:compileDebugKotlin` while explicitly excluding Chaquopy’s `:app:installDebugPythonRequirements` task (`-x`), because this Termux host does not have the configured `python3.13` executable. Chaquopy also warned that it could not compile embedded Python to `.pyc` on this host. The Colab notebook installs Python 3.13 and remains the intended full-build environment.
- Full Android APK assembly, NDK/JNI compilation, installation, and actual local GGUF generation remain unverified.


## Final source audit follow-up

- Audited the Android app entry points, model manager, JNI adapter, Python bridge, embedded engine import closure, local storage, and backup/restore path. The application uses direct Android APIs and app-private storage; no Termux executable, Railway/VPS endpoint, FastAPI/Uvicorn listener, or loopback inference service is required at runtime. Binance public HTTPS/WSS market-data endpoints remain direct internet dependencies of the optional paper-trading engine.
- Fixed Python bridge thread-affinity: pause/status calls now execute on the engine's owning asyncio loop; loop creation no longer races concurrent callers; failed engine startup now attempts cleanup.
- Removed the implicit NLTK VADER corpus download. If the lexicon is not packaged, sentiment reports no opinion instead of attempting a runtime download.
- Backup restore now validates GGUF extension, size, and magic before replacement, and restores the exact model set represented by the archive (including clearing stale models when the archive has no models).
- Audited the exact `v1.2.0` public header and corrected the sampler contract in the audit: `llama_sampler_sample()` already accepts the selected token, so the JNI loop does not make a second acceptance call. The CMake dependency is now pinned to the exact upstream commit SHA rather than a tag name.
- New Android-side Python regression checks: **2 passed** (`test_android_bridge.py`, `test_android_standalone_constraints.py`). All **74 embedded Python files** compile with no syntax errors.
- Re-ran `:backup:compileDebugKotlin`, `:backup:testDebugUnitTest`, and `:ui:compileDebugKotlin`: **BUILD SUCCESSFUL**, 72 actionable tasks; six executed and 66 up-to-date.
- Still a hard release gate: no NDK/CMake native build, no APK assembly/install, and no Qwen/Llama generation on the physical phone. This work is source-level hardening, not proof of a working installed app.

- Native tokenizer audit found and fixed a critical chat-format issue: formatted GGUF special tokens were previously tokenized as ordinary text (`parse_special=false`). The tokenizer now parses special tokens, while user-provided `<|` markers are escaped to prevent control-token injection. Regression checks cover this contract.
- Exact upstream `v1.2.0` header verification confirmed `llama_sampler_sample()` is the sample-and-accept helper; no separate acceptance call is made.


## Final Android packaging/runtime-source review

- Removed unused server-oriented Python entry points from the Android APK source set: FastAPI dashboard/main/login UI, Qwen HTTP client/analyst, Telegram bot, and deployment-only preflight script. Their Android pip packages (FastAPI, Uvicorn, python-telegram-bot, SciPy, NLTK, joblib) are not installed. The embedded engine's local import closure remains present; optional ML and VADER sentiment fall back to neutral/no-op.
- The Android package has no active `localhost`/`127.0.0.1` inference endpoint. Public Binance HTTPS/WSS endpoints are used directly for market data; there is no hosted inference/backend server.
- Verified the pinned llama.cpp v1.2.0 header at the exact commit. The C API's legacy chat-template helper is not a general Jinja parser, so native generation now uses explicit Qwen 3.5 ChatML / Llama 3.2 header formats keyed by the selected ModelId; Qwen uses the non-thinking assistant prefix. The JNI load signature now passes ModelId.
- Corrected tokenizer mode: chat-template control tokens are tokenized with `parse_special=true`; user-provided `<|` sequences are escaped to prevent injecting model control tokens. `llama_sampler_sample()` is confirmed by the pinned header to sample and accept, so no duplicate `llama_sampler_accept()` call is made.
- Llama 3.2 loading now requires an explicit in-app confirmation that the user has obtained the model and accepted Meta's applicable license.
- Backup database replacement now retains the original SQLite main/WAL/SHM files until the new database has been reopened and validated; failed rollback files are preserved rather than deleted. Model-directory rollback files are likewise retained if recovery fails.
- Coroutine cancellation is rethrown rather than swallowed in model inference, model import, backup/restore, paper-engine UI actions, and the periodic WorkManager health task.
- Android-specific static/regression checks: **5 passed**. Final curated embedded-engine Python suite: **350 passed, 3 skipped, 36 subtests passed**. It excludes nine root-project-only/server/deployment tests that require web/preflight files intentionally not packaged in the standalone Android APK. Android-specific regression tests: **5 passed**.
- Final Kotlin verification after JNI signature, cancellation, license gate, and restore changes: `:ai-runtime:compileDebugKotlin`, `:backup:compileDebugKotlin`, `:ui:compileDebugKotlin`, and `:app:compileDebugKotlin` succeeded. `:backup:testDebugUnitTest` passed all **4** archive tests. `:app:mergeDebugPythonSources` succeeded; it warned that Python 3.13 was not installed on the phone, so `.pyc` compilation and `:app:installDebugPythonRequirements` were not run here. Native NDK build, APK assembly/install, and actual GGUF generation remain unverified.
