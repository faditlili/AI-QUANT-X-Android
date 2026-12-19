# AI-QUANT-X Android — Original Project Parity

## Scope

Android is a native, offline-capable application shell around the original AI-QUANT-X paper-trading engine. It must not start the original HTTP dashboard server, depend on localhost, or ship a remote Qwen server client. The original Dashboard Pro HTML/CSS/JS bundle remains byte-for-byte identical and is served through Android WebView with an in-process API bridge.

## Ported from the original project

- Strict timestamp validation, OHLCV quality assessment, and higher-timeframe constituent completeness checks.
- Bounded market-data integrity ledger, exchange-clock skew estimation, single-flight request sharing, request lanes, bounded stale dashboard reads, and safe HTTP-session shutdown.
- Hardened accounting validation, SQLite transactional/read-snapshot handling, atomic drawdown protection, fee calculation inside database transactions, and idempotent funding settlement.
- Safer paper-trade fills, stop/target handling from observed WebSocket price ranges, plausible-tick filtering, and price-outage reporting per open market.
- Original strategy behavior that treats unusual candle volume as an observation, not proof of a whale or an independent reason to forcibly close a position.
- Full original backtest helpers, including annualization, cost sensitivity, walk-forward analysis, and explicit spread assumptions.
- ML feature/training validation code and the trained-timeframe guard. Android still forces the ML filter OFF until a compatible dependency set and a validated model artifact are actually shipped.
- RSS XML hardening and the original news engine's stale-data/outage behavior.
- Telegram notifications plus authorized private-chat commands, using the Bot API over aiohttp rather than bundling python-telegram-bot.

## Android-native adaptations

- The original Dashboard Pro assets are packaged under `app/src/main/assets/original-dashboard/`; API calls are dispatched in-process.
- Qwen uses the native llama.cpp/JNI runtime and a local GGUF selected by the user. The model is not embedded in the APK. The native assistant remains separate from trade execution and cannot place orders or alter risk limits.
- PIN app lock uses Android Keystore-backed verification and lockout; its screen now follows the AI-QUANT-X visual identity.
- Telegram credentials are encrypted by Android Keystore. Command polling is restricted to the configured private chat/user ID and runs only while the app's engine is active. Group chats are not supported by this single-ID authorization mode. Telegram commands use `getUpdates`; an existing webhook or a second polling client for the same bot prevents command polling, while outbound alerts can still work.
- Local database/model backup and restore replace server/remote-backup assumptions.

## Deliberately not ported as-is

- `qwen_client.py` / `qwen_analyst.py`: they depend on an external llama-server. Android uses the native local runtime instead.
- `main.py`, `dashboard.py`, `ui.py`, `login_page.py`, and the server authentication/CSRF stack: Android uses the bundled dashboard and app-native PIN gate, not a loopback HTTP server.
- GitHub training-data publication and optional Edge collectors: these need separate Android storage/network/lifecycle design and must not silently upload user data.
- Live exchange order execution: this Android build remains PAPER SIMULATION only.

## Validation

- `tests_android`: 23 tests cover source integrity, original dashboard bundle/route mapping, engine bridge lifecycle, HTF fail-closed behavior, RSS safety, Qwen model-manager navigation, lock-screen identity, and Telegram command authorization/force-exit price checks.
- 262 original source regression tests passed against the Android-packaged Python modules, not merely the repository-root modules.
- A successful Gradle build does not prove runtime behavior on the phone. APK installation, lock lifecycle, Telegram polling, and Qwen GGUF inference still require on-device testing; ADB was not connected during this integration pass.

## Safety defaults

- PAPER SIMULATION only; no live order endpoints.
- `USE_ML_FILTER=False` in Android and enforced again by the bridge.
- Qwen is advisory/chat-only and isolated from the trading decision path.
- Missing, malformed, stale, or incomplete market data must not be treated as healthy input.

## Build artifact

- Gradle: `BUILD SUCCESSFUL` for the debug APK on ARM64.
- Package: `com.aiquantx.android`, version `0.5.0-parity-hardening` (versionCode 5), target SDK 36.
- APK copied to `/storage/emulated/0/Download/AI-QUANT-X-Android-0.5.0-parity-hardening-debug.apk`.
- SHA-256: `4edef861cc376cbe4cd74e170453fe1e528a03f7cacd390fc1f4a7720bf679f2`.
- `zipalign` and `apksigner verify` succeeded. This is a debug-signed build, not a release-signed APK.
