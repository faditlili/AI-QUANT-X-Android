# Batch 03 — Application UI and local data wiring

## Added in this batch

- Replaced the initial placeholder navigation with nine Arabic RTL application sections.
- Connected the dashboard to Room conversation count, Android connectivity state, and a device-resource snapshot.
- Connected the assistant screen to the Room conversation repository. User messages are persisted locally; no fake assistant answer is generated.
- Added a local model inventory view based on the app-private `filesDir/models` directory.
- Added SHA-256 calculation for present model files on a background coroutine dispatcher.
- Added explicit UI messaging that inference is unavailable until the real native engine is integrated.
- Added project dependencies from `ui` to the existing storage, network, diagnostics, core and model-manager modules.

## Important implementation boundaries

- This batch does **not** integrate llama.cpp and does not run Qwen or Llama inference.
- A model file being present or having a calculated digest does not prove that its format, license, tokenizer/chat template, or runtime compatibility is valid.
- The settings context slider is currently UI state only; DataStore persistence is a follow-up task.
- The backup screen is informational; complete database export/import integration remains pending.
- CPU utilization and thermal telemetry are not claimed; the resources screen shows RAM, available data-partition storage, and battery percentage snapshots only.

## Validation status

- Source tree and manifest inspected after changes.
- Static checks and archive integrity checks are run for this batch before delivery.
- Android Gradle compilation, KSP, APK assembly, emulator installation, and physical-device testing remain unverified because this environment does not provide the Android SDK/Gradle toolchain.
