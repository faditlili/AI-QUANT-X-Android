# Native API audit — llama.cpp v1.2.0

Audit target: upstream commit `7b923e60af99239b876f33c192b736623ab573cf` (release tag `v1.2.0`), `include/llama.h`.

## Confirmed declarations

- `llama_model_load_from_file` and `llama_model_free`
- `llama_init_from_model` and `llama_free`
- `llama_model_get_vocab`, `llama_tokenize`, `llama_token_to_piece`
- `llama_memory_clear` and `llama_get_memory`
- `llama_n_ctx` and `llama_n_batch`
- `llama_sampler_chain_init`, sampler-chain add/free, and `llama_sampler_sample`
- `llama_vocab_is_eog`
- `llama_batch_get_one` and `llama_decode`

`llama_batch_get_one` is explicitly deprecated in this tag in favor of the extended batch API. It remains available in the pinned header and is used here as a transitional helper. A later migration should use `llama_batch_ext_init` / `llama_batch_ext_add_token` / `llama_process` and must be compiled against the pinned source before adoption.

## Prompt batching invariant

The exact pinned header documents `llama_sampler_sample()` as “sample and accept a token”. The JNI loop must not call `llama_sampler_accept()` again; doing so would double-advance stateful samplers.

The JNI adapter uses explicit ChatML (Qwen 3.5) and Llama 3 header formatting based on the catalog model ID. Qwen is prompted with the non-thinking assistant prefix (no `<think>` marker). `llama_tokenize()` uses `parse_special=true` so template control tokens become real tokens; user-supplied `<|` sequences are escaped first.

The configured logical batch size is capped at 256. Every prompt chunk submitted to `llama_decode` is now bounded by the runtime-reported `llama_n_batch(context)`. The context-window check is separate: `prompt_tokens + max_output_tokens` must fit within `llama_n_ctx(context)`.

## Android build profile

Target ABI is `arm64-v8a`. `GGML_NATIVE=OFF` avoids host-CPU tuning during cross-compilation. `GGML_CPU_KLEIDIAI=ON` requests ARM64 optimized kernels. OpenMP, LLAMAFILE, OpenSSL and subprocess support are disabled to keep the Android native dependency surface conservative.

## Explicitly unverified

Header review is not a compile or link test. The explicit Qwen/Llama fallback strings have not yet been exercised against the actual GGUF weights. The pinned CMake FetchContent dependency has not been configured or built with an Android NDK in this environment. JNI ABI compatibility, shared-library packaging, runtime model loading, inference correctness, memory use and thermal behavior remain unverified.
