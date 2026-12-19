# Batch 11 — foreground lifecycle and native memory safety

## Changes
- Added a lifecycle observer in the Compose root. On `ON_STOP`, it requests `ModelSessionController.stop()` so the native model is unloaded when the activity leaves the foreground.
- The controller serializes operations with a mutex. If inference is running, unload waits for generation to finish instead of freeing native memory underneath it.
- Added explicit `lifecycle-runtime-compose` dependency for `LocalLifecycleOwner`.
- Implemented `keepScreenOnDuringInference`: the display remains awake only while the model is loading/running and only when the user enabled the preference. The flag is cleared when the effect is disposed or state changes.
- Lifecycle unload failures are logged without prompts or generated text.

## Behavioural notes
- Returning to the app requires manually loading the selected model again. This is deliberate to limit background RAM and battery use.
- `ON_STOP` also occurs during configuration changes and some transient transitions; the model may unload in those cases. This favours memory safety over seamless continuation.
- The periodic WorkManager health check remains read-only and does not load models.

## Verification
- Source-level review performed. Full Android/Compose compilation and device lifecycle testing remain pending until a real Gradle + Android SDK/NDK build environment is available.
