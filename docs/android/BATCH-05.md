# Batch 05 — llama.cpp native inference integration

## Implemented in source

- Replaced the native placeholder with a JNI bridge for model load, generation, unload, loaded-state and runtime version.
- Pinned upstream `ggml-org/llama.cpp` to tag `v1.2.0` through CMake FetchContent.
- Configured a conservative Android CPU-only ARM64 build; GPU backends are explicitly disabled for the first device baseline.
- Native model loading validates the requested context range (512–4096), uses one sequence, and bounds thread count (1–8).
- Inference uses the model's embedded GGUF chat template; loading fails if the template is absent rather than silently using a wrong prompt format.
- Each request clears the previous KV memory. The JNI mutex serializes load/generate/unload operations.
- Added UTF-16/UTF-8 conversion so Arabic and supplementary Unicode characters cross JNI correctly.
- Added a Kotlin `LocalModelRuntime` adapter that executes native work on `Dispatchers.IO` and returns explicit failures when the library/model is unavailable.
- Added `responseMillis` to runtime metrics instead of incorrectly reporting generation latency as model load time.

## Important build behavior

CMake fetches the pinned llama.cpp source at build time. The APK does not run a server and does not need to fetch llama.cpp at runtime. An offline/air-gapped build must pre-populate the CMake FetchContent source cache or vendor the exact pinned source with its license files.

## Not yet verified

- No Android SDK/NDK/Gradle build was run in this authoring environment.
- No `libaiquantx_runtime.so` was produced here.
- No Qwen/Llama GGUF file was loaded.
- No inference or Arabic generation was run on the Infinix device.
- C++ syntax was checked with `g++ -fsyntax-only` against API-shaped llama/Android stubs and the JDK JNI headers. This checks C++ syntax only; it is not a substitute for compiling against the actual upstream llama.cpp headers and Android NDK.

## Model compatibility note

Qwen3.5-2B Q4_K_M GGUF is listed as a `qwen35` GGUF model with an embedded chat template in current model listings. Exact file provenance, license notices, SHA-256 and device inference must still be verified for the file selected for distribution.

## UI integration boundary

The chat UI is deliberately not yet connected to the native runtime. The native adapter is available to the app layer, but the model-load action remains disabled until an exact model source and trusted SHA-256 are recorded and the Android NDK build succeeds. This prevents a UI success state from being inferred from a file merely existing.
