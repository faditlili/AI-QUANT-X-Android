# Batch 09 — Database backup and restore integration

## Implemented
- Added `DatabaseBackupCoordinator` in the backup module.
- Export checks the runtime SQLite version (requires 3.27+) and uses SQLite `VACUUM INTO` to create a consistent standalone snapshot rather than copying a live database/WAL pair.
- The snapshot is checked with `PRAGMA integrity_check` and its SQLite `user_version` is restricted to supported schema versions 1–2.
- Snapshot is wrapped by `BackupArchive`, which writes a SHA-256 manifest and performs bounded, path-safe extraction.
- Restore requires exactly one expected database payload, validates it before touching the live database, closes Room, swaps files using a same-directory move, reopens Room, and runs a second integrity check.
- A rollback copy is retained until Room has opened and validated the replacement; failures restore the prior database when available.
- UI now exposes Android Storage Access Framework actions to create a ZIP and select a ZIP for restore. The model is stopped before restore and the Activity is recreated after success so Room repositories are rebuilt.

## Backup scope and limitations
- Includes only `ai_quant_x_local.db` (conversations and messages).
- Does not include GGUF model files, DataStore settings, or diagnostic logs.
- SHA-256 manifest detects corruption/tampering relative to the archive manifest; it is not a publisher signature or proof of provenance.
- Restore is destructive to the current conversation database. User confirmation is implicit in selecting the restore action and file; a future confirmation dialog is still recommended.
- `DatabaseBackupCoordinator` serializes its own operations. Callers must avoid concurrent writes during restore; the UI stops inference before replacement.

## Verification performed in this environment
- Compiled the pure-JVM `BackupArchive.kt` with kotlinc 1.9.0.
- Ran a JVM harness covering archive round-trip, manifest mismatch rejection, and staging cleanup: PASS.
- Full Android/Room/Compose/NDK build and on-device SQLite `VACUUM INTO` / restore tests were not possible because this environment has no Gradle executable, Android SDK, or NDK.

## Batch 10 — background device health

- Added `AIQuantXApplication` to schedule unique periodic WorkManager maintenance every 12 hours.
- Added `DeviceHealthWorker`, a read-only resource check that records only available RAM/storage buckets as numeric MB values when diagnostics are enabled.
- Work is constrained to run when the battery is not low; it does not require network access.
- The worker never starts/stops inference, changes model files, deletes user data, or performs a backup without the user's explicit action.
- Security failures are terminal; transient state/other failures receive at most two retries.
- Added WorkManager dependency to the application module and registered the Application class.

### Verification limits

Manifest XML was parsed and source-level wiring inspected. A real Android/Gradle build, WorkManager scheduler execution, and device battery/resource behavior remain unverified because this environment has no Android SDK/NDK or Gradle wrapper runtime.
