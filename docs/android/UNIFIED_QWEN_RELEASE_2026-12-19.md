# Unified Qwen Android build — 2026-12-19

## Delivered in the local debug APK

- Qwen3.5-2B-Q4_K_M GGUF embedded uncompressed at `assets/models/Qwen3.5-2B-Q4_K_M.gguf`.
- Automatic installation into app-private model storage with size, SHA-256, GGUF magic, free-space, temporary-file and atomic-publication checks.
- A process-wide runtime provider shared by Compose assistant and the Python trading engine through a narrow JNI bridge.
- Qwen advisory-only; no trade execution, exchange-order, portfolio-write, or risk-limit mutation API is exposed through the bridge.
- Removed the model picker/import screen and made Qwen3.5-2B the fixed model.
- Unified assistant navigation with the Pro dashboard; old legacy home is not shown in the Qwen workspace.
- PIN session persistence to avoid repeated PIN prompts on each Activity return/reopen; this deliberately reduces repeated app-level gating, so rely on Android device lock for physical access protection.
- Dark black/lime protection palette; Telegram settings shortcut aligned with the PIN field.
- Back navigation sends the activity to background; engine foreground service declared for persistent operation with Android notification.

## Build evidence

- Gradle result: `BUILD SUCCESSFUL in 1m 58s`; 194 actionable tasks (10 executed, 184 up-to-date).
- APK size: `1,495,715,231` bytes.
- APK SHA-256: `6e4c532fd4cc3c996ceca762bfcabe300fb13020aa624c479532b91102209256`.
- Packaged GGUF size: `1,280,835,840` bytes.
- Packaged GGUF SHA-256: `aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223`.
- `zipalign -c 4` passed; `apksigner verify` passed.
- APK was copied to device Downloads as `AI-QUANT-X-Android-Unified-Qwen-debug.apk`; copied checksum matched build output.
- Text check confirmed removal of model selection/import UI.

## Not yet verified

- APK was not installed or visually exercised on the phone in this session; ADB device was unavailable.
- On-device Qwen JNI inference and automatic model load into RAM have not been proven. The bundled asset installation starts when the Qwen runtime provider initializes; inference is not automatically generated at app launch.
- Foreground-service survival under Android battery policies, process death, force-stop and reboot is untested.
- Persistent PIN session behavior after full process death/reboot is untested.
- Telegram live polling/callbacks are untested on-device.
- The APK is a debug build, not a signed production release.

## Reproduction note

The 1.28 GB GGUF and 1.50 GB APK are not committed as ordinary Git objects. The model is ignored by `.gitignore`; provide the exact verified model file locally before rebuilding a bundled-model APK. Do not silently substitute another model.
