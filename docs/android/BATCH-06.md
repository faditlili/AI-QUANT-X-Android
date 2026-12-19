# Batch 06 — Model lifecycle and local chat wiring

## Implemented in source

- Connected the Compose UI module to `ai-runtime` and instantiated one app-scoped `LlamaCppRuntime` plus `ModelSessionController`.
- Connected the Model Manager screen to the controller's `StateFlow` lifecycle snapshot.
- Added explicit local SHA-256 calculation before enabling the model-load action.
- The UI passes the calculated digest as a session baseline to `ModelSessionController`; this detects subsequent changes to that file during the load operation, but it does **not** authenticate the download source. Users must obtain model files from a source they trust. A publisher-provided digest should replace this local baseline before production distribution.
- Added load and stop controls. The controller serializes model switching and verifies the runtime's loaded/unloaded postconditions.
- Connected chat submission to local inference. User messages are saved in Room before inference; assistant responses are saved only after the native runtime returns a non-empty successful response. Failures are shown explicitly and do not fabricate assistant messages.
- Added bounded conversation context (last eight persisted messages) to the next local prompt.
- Prevented sending to a loaded model when the selected model in settings does not match the currently loaded model.
- Added regression tests for switching models and rejecting generation while no model is loaded.

## Validation performed in this authoring environment

- Compiled `ModelContracts`, `ModelFileVerifier`, `ModelCatalog`, `ModelSessionController`, `NativeRuntime`, and `LlamaCppRuntime` with the installed Kotlin 1.9 compiler and bundled coroutines JAR: passed.
- Reviewed UI wiring and Gradle module dependency statically.
- Confirmed the pinned upstream llama.cpp `v1.2.0` release exists on 16 Dec 2026. This confirms the tag, not Android ABI compatibility or the JNI build.

## Not verified

- Full Gradle configuration/build, Compose compilation, Room KSP generation, and unit-test task: not run because Gradle executable/wrapper JAR and Android SDK are unavailable in this environment.
- Android NDK/CMake build and `libaiquantx_runtime.so`: not built.
- GGUF loading, chat generation, Arabic output quality, model unload, memory use, thermals, battery, and Android 16 behavior: not tested on the Infinix device.
- No APK was produced.

## Safety boundary

The app remains separate from the original trading repository. It does not call trading strategies, order execution, account balances, or risk controls. Model output is local informational chat only.

## Batch 07 — Native inference audit (16 Dec 2026)

### Findings and fixes

The pinned upstream `v1.2.0` `include/llama.h` was inspected directly. It confirms the declarations used by the bridge for `llama_model_chat_template`, `llama_chat_apply_template`, model/context creation, sampler-chain sampling, KV-memory clearing, and the legacy `llama_batch_get_one` helper. The latter is marked deprecated in that pinned header but remains declared; migration to the extended batch API is deferred until the Android native build can be run against the actual fetched source.

A correctness issue was found in the previous prompt-evaluation path: CMake configures `n_batch` to at most 256, but the JNI bridge submitted the entire tokenized prompt as one batch. Prompts longer than that limit could fail despite fitting in the context window. The bridge now:

- Queries the runtime's actual `llama_n_batch()` value and evaluates the prompt in chunks no larger than that limit.
- Checks token-count conversion bounds before passing counts to the C API.
- Clears KV memory if prompt evaluation fails.
- Treats a generation decode error as a failure rather than silently returning partial output.
- Avoids decoding the final generated token when the requested output limit has been reached.

The ARM64 CMake profile now explicitly disables host-native CPU tuning, OpenMP, LLAMAFILE and OpenSSL/subprocess support, and enables KleidiAI for the `arm64-v8a` target. This follows the upstream Android build guidance; it is still pending a real NDK configure/build.

### Validation boundary

- Pinned-header API declarations reviewed from upstream `v1.2.0` source.
- Source-level review of chunked prompt evaluation and failure cleanup completed.
- No Android NDK/CMake build, `.so`, APK, GGUF load, real inference or device benchmark was possible in this environment. No native runtime success is claimed.
