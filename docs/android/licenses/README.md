# Android model and native-engine licenses

- `qwen/LICENSE-APACHE-2.0.txt`: Apache License 2.0 from the upstream Qwen3.5-2B model repository. The GGUF conversion README pinned alongside it documents the Qwen3.5 GGUF distribution and its `--jinja` chat-template requirement.
- `llama.cpp/LICENSE-MIT.txt`: MIT license for the pinned llama.cpp inference engine source.
- `llama.cpp/third-party/`: notices/licenses shipped with the pinned llama.cpp source tree.

The GGUF weights are not included in the APK or Git repository. The app accepts only the pinned file digest documented in `QWEN-ONLY-INTEGRATION.md`.
