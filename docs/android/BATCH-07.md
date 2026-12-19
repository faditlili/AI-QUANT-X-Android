# Batch 07 — Native inference correctness audit

## Changes

1. Reviewed the exact pinned upstream `llama.cpp` v1.2.0 public header.
2. Fixed prompt evaluation to split tokens into chunks bounded by `llama_n_batch(context)`; the previous implementation could submit more than the configured maximum batch size (256).
3. Added prompt token count bounds and KV-memory cleanup when prompt evaluation fails.
4. Generation decode failures now return an explicit JNI exception instead of silently returning a partial answer.
5. The final requested token is no longer needlessly decoded after the output limit has been reached.
6. Tightened the ARM64 native CMake profile: `GGML_NATIVE=OFF`, KleidiAI enabled, OpenMP/LLAMAFILE/OpenSSL/subprocess disabled.
7. Re-checked the exact v1.2.0 sampling contract: `llama_sampler_sample()` already accepts the token, so the JNI loop deliberately does not call `llama_sampler_accept()` a second time.
8. Pinned CMake FetchContent to the exact v1.2.0 commit SHA rather than only the release tag.
9. Added `docs/NATIVE-API-AUDIT.md` with confirmed APIs, deprecation notes and remaining verification boundaries.

## Validation performed

- `clang++ -fsyntax-only` against JNI headers and API-shaped llama/log stubs: passed. This is a syntax check, not an ABI or linker test.
- XML parsing: 10 files passed.
- Source invariants for chunked prompt evaluation and explicit failure paths: passed.
- Exact upstream header declarations reviewed for the pinned `v1.2.0` tag.

## Not performed

- No Android NDK/CMake configuration or build.
- No `libaiquantx_runtime.so`, APK, emulator or device installation.
- No GGUF loading, Arabic inference, memory/thermal/battery benchmark.
- The extended batch API migration is deferred; current pinned header still declares the deprecated `llama_batch_get_one` helper.

The original AI-QUANT-X trading repository remains separate and untouched.
