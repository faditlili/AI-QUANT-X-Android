# AI-QUANT-X Android Standalone — Implementation Baseline

## Governing specification
This project follows the owner's AI-QUANT-X ANDROID – STANDALONE APPLICATION v1.0 specification.

## Non-negotiable boundaries
- The original Python trading project remains unchanged and is not imported into the Android execution path.
- No trading, order execution, portfolio, or risk-management functions are modified or connected to either local assistant.
- The Android app is standalone. It must not require Termux, a local Termux server, or a remote inference server.
- Qwen 3.5 2B and IBM Granite 3.3 2B Instruct are separate local assistants. Only one model is resident in memory by default.
- Both model files are intended to be bundled in the installable application package, subject to verified Android packaging/install feasibility. No silent switch to post-install download.
- Arabic and RTL are first-class UI requirements.
- No release is accepted based on a successful Gradle task alone; the APK must be inspected, installed, and functionally tested.

## Target
- Android 16 / API 36; minimum API 28 pending final device compatibility review.
- Kotlin, Jetpack Compose, Room, DataStore, WorkManager, Android Connectivity APIs, Android Keystore.
- Native inference runtime through JNI/C++ with llama.cpp, subject to Android 16 and 16 KB page-size validation.

## Modules
- app: application entry point and dependency composition.
- core: shared domain models and interfaces.
- ui: Compose screens, navigation, Arabic/RTL presentation.
- storage: Room database, DataStore and repositories.
- network: connectivity state and network transition monitoring.
- ai-runtime: native inference bridge and model session lifecycle.
- model-manager: model metadata, integrity checks, load/unload and resource policy.
- diagnostics: memory, CPU, storage, battery, latency and logs.
- backup: local backup and restore.

## Required screens
Splash, Home Dashboard, AI Assistant, Model Manager, Local Storage, Network Status, Device Resources, Settings, Backup & Restore, Logs & Diagnostics.

## Model policy
- Qwen: retain the user's already-tested Qwen 3.5 2B GGUF asset.
- Second assistant candidate: IBM Granite 3.3 2B Instruct GGUF.
- Verify exact GGUF filenames, model metadata, tokenizer/chat template, licenses/notices, hashes, native runtime compatibility and device memory before release.
- Model files are not yet included in this baseline commit.

## Release gates
1. Source and dependency review.
2. Native ARM64 build and 16 KB ELF alignment verification.
3. APK structure, signature, package ID, SDK levels and asset inspection.
4. Install/launch/navigation tests on Android 16.
5. Local Arabic generation tests for both models, one at a time.
6. Persistence, backup/restore, network loss/reconnect, background/low-memory and restart tests.
7. Final APK SHA-256 and reproducible build notes.

## Current implementation status (2026-12-16)

Implemented in source:
- Kotlin/Compose Android application shell, RTL Arabic navigation, splash, home and separate Qwen/Granite assistant routes.
- Room conversation/message persistence and DataStore settings.
- Android default-network monitoring for Wi-Fi/cellular/ethernet, validated internet and metered status.
- Device RAM, storage and battery diagnostics.
- Model file SHA-256 verification, free-memory guard, single-model lifecycle policy and uncompressed APK asset extraction.
- Pinned upstream llama.cpp Android JNI/Kotlin binding source from commit `add4be32f486fccc6fa992d6bb8ea4c70cb37340`, with configurable context size and ARM64 CMake integration.
- Password-encrypted AES-256-GCM backup/restore for database and settings, with bounded archive extraction and database validation.
- Android Keystore-backed device key used to encrypt the local model-installation audit.
- Colab build script that fetches the pinned native source, downloads the pinned Qwen artifact and official Granite GGUF, embeds both as APK assets, builds ARM64 and performs static APK/16 KB alignment checks.

Not yet verified:
- No APK has been built in this execution environment because Android SDK/NDK and Gradle are unavailable here.
- The GGUF files are intentionally not committed to Git; the Colab script downloads and embeds them at build time.
- The Granite GGUF repository page currently reports a parameter-count label inconsistent with the “2B” model name. The exact downloaded revision and SHA-256 are recorded, but metadata and generation must be checked on-device before release.
- The Colab build script has not yet been executed. Kotlin/Gradle/CMake compilation is therefore not claimed as passing.
- No installation, Android 16 runtime, Arabic generation, unload/reload, low-memory, backup/restore or network-transition device test has yet passed.
- JVM tests for model SHA-256 validation and Android instrumentation tests for Room persistence/deletion and Keystore encryption have been added, but none have been executed yet.
- The screens for backup, model extraction and chat are implemented in source but still require build and end-to-end verification.

The branch is an implementation candidate, not a release APK. Do not merge or publish until every release gate below has passed on the target phone.
