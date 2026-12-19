# AI-QUANT-X Android repair progress — 2026-12-19

## Scope and safety
- Working branch: `integration/qwen35-android-standalone`.
- Starting HEAD: `8a7fd59c706df8d24300edae43a867f0a85f2cd6`.
- No changes were made to `main`, and nothing was pushed or merged.
- Existing working-tree changes were preserved. Before repairs, created:
  - `~/AIQX_SAFE_BACKUPS/android-work-20261219_010217.bundle`
  - `~/AIQX_SAFE_BACKUPS/android-worktree-20261219_010217.tar.gz`

## Repairs completed

### Engine and Python runtime
- Added serialized, idempotent Engine start/stop lifecycle transitions.
- Added startup rollback, cancellation/draining of owned background tasks, and independent market/news close attempts.
- Restored optional Qwen task ownership when an advisor is explicitly injected.
- Restored ML model-loadability checks in maintenance. Android ML remains disabled by default (see limitations).
- Restored insufficient-history warm-up deferral instead of counting it as a normal failure.
- Restored symbol-scanner retry semantics: failed refreshes do not advance the refresh clock, and API cooldown propagates.
- Restored canonical coverage retry/backoff, strict indicator timestamp validation, order-book validation, correlation cooldown propagation, optimizer safeguards, and shared MarketData scanner usage.
- Added periodic diagnostics refresh and cached operational/system-integrity snapshots.
- Moved synchronous dashboard DB/risk reads and writes off the engine event loop.
- Added read-only `/api/pro/market-intelligence` aggregation with explicit limitations; it does not influence trading decisions.

### Dashboard
- Replaced the Android dashboard bundle with the 12 canonical Dashboard Pro assets from the audited trading-main snapshot, including separate `pro_boot.js`.
- Added `pro_boot.js` to the WebView asset map.
- Regenerated `SOURCE-SHA256SUMS`; all 12 files passed checksum verification.

### Android lifecycle
- Added `EngineForegroundService` with an ongoing notification and explicit stop action.
- MainActivity now starts the service and no longer stops the engine merely because the dashboard Activity finishes.
- Declared the Android `specialUse` foreground-service type and subtype.
- Added an after-restore callback to restart the engine after a backup restore.

## Validation evidence
- Android source tests: **27 passed**.
- Isolated original-module regression selection: **84 passed, 36 subtests passed**.
- Selected original Engine lifecycle tests: **4 passed** (2 intentionally deselected because they require the missing training-data subsystem).
- Python `compileall`: passed.
- `node --check` across all bundled Dashboard Pro JS files: passed.
- `git diff --check`: passed.
- Gradle `:app:assembleDebug`: **BUILD SUCCESSFUL** using the installed Android SDK/NDK and the pinned local llama.cpp checkout.
- APK `zipalign -c -P 16`: passed.
- APK `apksigner verify`: passed (debug signature, v2 scheme).
- Package: `com.aiquantx.android`, version `0.5.0-parity-hardening`, versionCode 5, target SDK 36.
- APK SHA-256: `1afa84de3d4c4f45298e91045d2735c6d92317afee0f6e394362fc1a9e34d108`.
- APK copied to `/storage/emulated/0/Download/AI-QUANT-X-Android-debug.apk`.

## Remaining blockers — do not call this a final production release yet
- `adb devices -l` returned no attached devices. The APK has **not** been installed or launched on Android in this session.
- The native Qwen runtime and model-import UI are packaged, but actual GGUF import and inference on the phone remain unverified. The Android Qwen chat/model-manager is still separate from the Engine's advisory context; the optional Engine Qwen task hook is not yet connected to the Android model manager.
- ML remains fail-closed and disabled (`USE_ML_FILTER=False`) because the Android runtime does not currently ship the required scikit-learn/joblib stack and there is no validated on-device model artifact. Do not enable it or display a fabricated confidence threshold.
- Telegram credential storage and notifier code are present, but live polling/commands have not been end-to-end tested on the installed APK.
- Foreground-service code compiles and is declared in the manifest, but notification behavior, process recovery, and sustained background operation still need real-device testing.
- This is a debug-signed APK, not a release-signed production APK.
- The current branch remains uncommitted; no existing user changes were staged or discarded.

## Next required validation
1. Install and launch on the target Android device; test PIN creation/lockout/background relock.
2. Import the exact pinned Qwen3.5-2B GGUF, verify SHA-256, and run generation; then connect the model manager to the Engine's advisory-only context.
3. Test foreground-service start/stop, notification, app task removal, OS process recovery, and backup restore.
4. Test Telegram polling and supported commands end-to-end.
5. Keep ML disabled until a validated model/dependency path and evidence-based performance gate exist.
6. Only after these checks, prepare a release-signed APK and consider a separate commit/merge decision.


## Follow-up repair — Qwen engine integration and rebuilt APK

### Qwen integration now present in source
- Added a process-wide `QwenRuntimeProvider` in the model-manager module. The Compose model/chat UI and Python trading engine share the same `ModelSessionController` and same loaded GGUF.
- Added `QwenRuntimeBridge` with a deliberately narrow interface: model-loaded status, runtime version, and text generation only. It exposes no database, trade, portfolio, or risk APIs.
- Added `qwen_android_client.py`, a Chaquopy adapter that invokes the Kotlin/JNI bridge in a worker thread. It does not open localhost or make HTTP calls.
- Ported the canonical `qwen_analyst.py` structured analysis, sanitization, confidence/age checks, and headline collection logic.
- Engine now constructs the Android Qwen analyst, runs its background refresh task, supplies only the cached validated Qwen view to strategy context, and includes Qwen status in `/api/status`.
- Qwen is enabled in advisory mode by default. It does not modify scoring or open trades; the original strategy's Qwen soft-caution path remains inactive in advisory mode.
- Removed the original HTTP `qwen_client.py` from the Android package. The app uses the in-process JNI runtime only.
- Changed the Compose UI to use the same process-wide model controller rather than creating a second native session. The model is no longer automatically unloaded just because the assistant Activity goes to background; explicit memory-pressure handling can still unload it.

### Additional validation
- Android source tests: **31 passed**.
- Python compileall: passed.
- Python Qwen analyst/adapter smoke: passed (configuration, parser, prompt construction, unavailable-model fail-closed path).
- Engine construction smoke: confirmed the Qwen analyst is created and reports `loaded=false` safely when run outside Android; this was an expected host-environment check, not an inference test.
- Gradle `:app:assembleDebug`: **BUILD SUCCESSFUL** after Qwen bridge integration.
- APK zipalign and apksigner: passed; v2 debug signature verified.
- Qwen native runtime library is included in the APK (`lib/arm64-v8a/libaiquantx_runtime.so`). Chaquopy app archive contains `qwen_analyst.pyc` and `qwen_android_client.pyc`.
- New APK SHA-256: `2c54a527255801374dd59a55ea99b8a988095c67f83f7cc751a2885f86f11b5e`.
- New APK copied to `/storage/emulated/0/Download/AI-QUANT-X-Android-debug.apk` (205 MB); copied file hash matches build output.

### Still not verified / release blockers
- `adb devices -l` still reports no attached device. This APK has not been installed/launched, so the Kotlin-to-Chaquopy JNI call, actual Qwen inference, app-lock lifecycle, Telegram polling, and sustained foreground-service behavior remain unverified on the phone.
- No production release signing credentials were supplied to the build. This artifact is debug-signed and is not a production release APK.
- ML remains deliberately disabled; do not advertise it as active or set an arbitrary confidence threshold.
- The Qwen model must still be imported from the user-selected GGUF file and pass the pinned 1,280,835,840-byte / SHA-256 check before the engine can use it. The UI and engine share the same runtime after successful load.
- Existing worktree changes remain uncommitted on `integration/qwen35-android-standalone`; no push, merge, reset, or clean was performed.


## Follow-up repair — Telegram command and callback parity

- Added `/profit`, `/daily [days]`, `/stats`, `/pairs`, and `/tiers` to the Android Bot API notifier, using the app database's closed-trade history and metadata.
- Added inline pause/resume and per-position close buttons; callback queries are polled and authorized against both the configured private chat and sender ID.
- Manual close callbacks and `/forceexit` use a fresh market price and the paper trader only. No real exchange order endpoint is called.
- `/help` now lists the restored analytics commands; `/status` exposes the pause toggle button.
- Android source tests: **35 passed**. Telegram analytics helper smoke: passed.
- Rebuilt APK: Gradle `:app:assembleDebug` successful; zipalign and apksigner v2 verification passed.
- Current APK SHA-256: `b213831c3c00a4c1c1edb06b7871c4b5557791b57f8e2974b90e762f2e2e18f2`.
- Copied to `/storage/emulated/0/Download/AI-QUANT-X-Android-debug.apk`; copied hash matches build output.
- Live Telegram polling and callbacks still require an installed-device test and a configured bot/private chat. Only one Telegram getUpdates poller can own a bot token at a time.


## Follow-up repair — visible Qwen / Telegram entry points and Ubuntu build

- Corrected the build environment: the earlier failed attempt was launched from Termux, not from Ubuntu. The project was then built inside Ubuntu 24.04.5 on aarch64 using Java 21 and `/opt/android-sdk`.
- Installed Android NDK `28.2.13676358` with Ubuntu's SDK Manager. The AI runtime's ARM64 CMake build used the installed ARM64-capable NDK `31.0.16996043` declared by `ai-runtime`; `:ai-runtime:configureCMakeDebug[arm64-v8a]` and `:ai-runtime:buildCMakeDebug[arm64-v8a]` both completed successfully.
- Added a persistent bottom navigation dock in `MainActivity` with visible `Qwen AI` and `الإعدادات · Telegram` buttons. The Qwen entry opens the assistant/model-management path; the settings entry opens the native encrypted Telegram token/private-chat configuration screen. The Kotlin source compiled successfully.
- Ubuntu Gradle build: `:app:assembleDebug` **BUILD SUCCESSFUL** (1m 45s; 194 actionable tasks, 7 executed).
- Android source tests: **35 passed** via `unittest discover` (0.596s).
- APK size: `214831068` bytes. SHA-256: `0fa7281beae68baffd8b6f2f35d1dd278f7fb21751bc48624899a35f7af0abae`.
- `zipalign -c -v 4`: passed. `apksigner verify --verbose --print-certs`: passed with v2 debug signature. APK includes `lib/arm64-v8a/libaiquantx_runtime.so` (126,198,616 bytes).
- Copied to `/storage/emulated/0/Download/AI-QUANT-X-Android-debug.apk`; destination size and SHA-256 match the build output exactly.
- This is a debug-signed APK, not a production release. No actual install/launch or device UI validation was performed; ADB has no attached device. Real Qwen inference, app-lock lifecycle, Telegram polling/callbacks, and sustained foreground-service behavior still require on-device validation.
- No push, merge, reset, or clean was performed. Existing worktree changes and backups were preserved.


## Follow-up repair — native Android quick-action bar (not WebView-injected)

- The user reported that the previous APK update produced no visible UI change. Inspection showed the Qwen/Telegram entry points depended on JavaScript injection into the dashboard WebView.
- Replaced that fragile path with a native Android `FrameLayout` overlay containing two native buttons, created directly by `MainActivity`: `Qwen AI` and `الإعدادات · Telegram`. They launch `QwenAssistantActivity` and `AppSettingsActivity` directly and no longer depend on dashboard DOM timing or JavaScript injection.
- Removed the prior WebView `onPageFinished` injection so duplicate/hidden JS controls are not relied on.
- Ubuntu Gradle build: `:app:assembleDebug` **BUILD SUCCESSFUL** (1m 17s).
- Android source tests: **35 passed**.
- APK zipalign and apksigner v2 verification: passed.
- APK SHA-256: `dda098a42871d067505614571a14f2baa16ff0a291d569171230e8c222857697`.
- APK size: `214831068` bytes. Copied to `/storage/emulated/0/Download/AI-QUANT-X-Android-debug.apk`; phone copy SHA-256 and size exactly match build output.
- Still not device-UI tested because ADB reports no attached device. This APK is debug-signed, not a production release.

## PIN screen shortcuts relocation — 2026-12-19
- Removed the native quick-action dock from `MainActivity`; the dashboard now uses the full WebView surface again.
- Added `Qwen AI` and `الإعدادات · Telegram` destination shortcuts to the AppLock PIN card.
- Security is preserved: selecting a shortcut only chooses the post-authentication destination. The user must still enter a valid PIN and press the main secure-open button before either activity launches. The dashboard remains the default destination.
- Created source backups before editing: `MainActivity.kt.before-pin-shortcuts` and `AppLockActivity.kt.before-pin-shortcuts`.
- `:app:assembleDebug` succeeded. APK zipalign check and apksigner verification passed (v2 signature).
- Copied APK to `/storage/emulated/0/Download/AI-QUANT-X-Android-debug.apk`.
- SHA-256 (build and phone copy): `ca35bf272848b2f4d59e1f685a4e2b2e88d2577d04105ed54873a6451224b7c5`.
- Android source suite: `35 tests`, all passed.
- Actual on-device visual/click validation is still pending; ADB is not connected, so do not claim the screen was verified on-device.


## Continuation — 2026-12-19 (Android completion branch)

This section supersedes earlier ML/Edge packaging notes above; those notes describe the state before the final Python 3.13 and ML2/Edge parity work.

- Active worktree remains on `integration/android-completion-20261219`. No merge, push, or change to `main` was made.
- Chaquopy now embeds Python 3.13. The Android ARM64 build resolves scikit-learn 1.7.1, SciPy 1.16.1, joblib 1.6.0, threadpoolctl, NumPy and pandas. The legacy ML filter is requested by default, but a model affects strategy decisions only after its out-of-sample edge gate passes. The dashboard system endpoint now reports the real model presence, validity, accuracy, baseline, age and training-row count; it no longer hardcodes ML as absent.
- A synthetic ML training smoke test successfully exercised feature preparation, training and model persistence. The synthetic model failed the out-of-sample edge test, so it correctly remained inactive. This is a fail-closed result, not evidence of a profitable model.
- Restored the current original-project ML2 and Edge implementations in the Android Python payload, including strict timestamp validation, point-in-time Edge alignment, complete funding-coverage checks, multi-symbol validation, and the original ML2 research/dataset builders. Added the Android collector adapter so the legacy engine source itself does not import Edge directly.
- Engine background tasks now include closed-candle Training Data collection, the isolated Edge collector, and a read-only ML2 archive research worker. ML2 research starts after a 15-minute warm-up and then runs every six hours (or retries after an error). ML2 trade activation remains disabled by default. The original futures research gate deliberately abstains until labels account for isolated-margin liquidation using mark-price data; this restriction was preserved rather than bypassed.
- BT2 core and adapter files were restored to the original implementation. The dashboard's existing Backtest action now appends a bounded four-candidate BT2 experiment report on the same fixed historical window and cost model. It does not auto-select or apply a candidate. The simulator's aligned net-return stream is covered by tests.
- Copied the original ML2 dataset/research and Edge regression tests into the Android test suite. The full Android Python suite completed **251 tests, all passing** under Python 3.13. The original Dashboard Pro assets passed all recorded SHA-256 checks; no UI redesign or icon-layout change was made.
- Telegram settings and notifier tests pass, but no real Telegram message was sent. Foreground-service lifecycle tests pass, but screen-off runtime has not yet been verified on-device. The newly built APK has not been installed over the user's working app.


### Final build verification

- Gradle: `BUILD SUCCESSFUL` (309 actionable tasks; 10 executed, 299 up-to-date).
- APK: `app/build/outputs/apk/debug/app-debug.apk` — 1,473,653,747 bytes.
- SHA-256: `94be06a4c269f47d4337470d5b0e696de5840de88c955ae281512134a7b63e7a`.
- APK Signature Scheme v2 verification passed; `zipalign -c -v 4` verification passed.
- The packaged Python payload includes Python 3.13, scikit-learn/SciPy ARM64 native extensions, ML2 research scripts, Edge collector adapter, and BT2 experiment runner. ML2, Edge and BT2 core source directories match the current original repository versions; Android-specific adapters and tests are separate.
- This APK remains a build artifact only. It has not been installed or pushed, and real Telegram delivery plus screen-off runtime still require device-level verification.
