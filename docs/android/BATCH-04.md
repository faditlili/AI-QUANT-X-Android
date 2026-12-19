# Batch 04 — Persistent settings, diagnostics and backup hardening

## Added / changed

- `storage/.../SettingsStore.kt`: persistent `AppSettings` flow and validated setters for context size, selected model, diagnostic logging and keep-screen-on preference.
- `diagnostics/.../LocalDiagnosticsLog.kt`: app-private bounded log, one rotated file, input sanitization and explicit warning in API contract not to record prompts, credentials or generated content.
- `ui/.../AppRoot.kt`: settings now load from DataStore; selected model is persisted; context size has an explicit save action; diagnostics page displays and clears the local log; toggles persist preferences.
- `backup/.../BackupArchive.kt`: unique temporary output and atomic replacement where supported, avoiding deletion of a valid prior archive before the new archive is finalized.
- `backup/.../BackupArchiveTest.kt`: regression test for replacing an existing archive.

## Validation

A standalone Kotlin/JVM harness compiled and executed `BackupArchive.kt`. It passed archive replacement, round-trip extraction and ZIP traversal rejection. The new JUnit test was added but not run. Android-dependent code has not been compiled or executed because Gradle and Android SDK are unavailable in the authoring environment.

## Remaining limitations

- Backup archive helper is not yet connected to Android document picker or a full consistent Room/DataStore export/restore workflow.
- The keep-screen-on preference is persisted but not yet applied to an active inference lifecycle; inference is not implemented yet.
- Diagnostic logs are local and bounded; no log upload is implemented.
- llama.cpp is still not integrated; native runtime remains a scaffold.
