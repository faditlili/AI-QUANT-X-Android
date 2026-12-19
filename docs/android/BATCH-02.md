# Batch 02 — Local persistence, model lifecycle and backup hardening

## Added
- `model-manager/.../ModelSessionController.kt`: serialized model lifecycle; verifies optional SHA-256; enforces one loaded model through a single controller; validates context and generation limits.
- `storage/.../ConversationRepository.kt`: creates conversations, persists first user prompt atomically, appends messages and deletes conversations.
- Room message foreign key with cascade delete and conversation/time indexes.
- `DatabaseFactory.kt`: application-scoped Room database factory without destructive migration fallback.
- `BackupArchive.kt`: atomic-ish ZIP export through a partial file, path validation, extraction staging, duplicate-entry rejection, entry-count and uncompressed-size limits, SHA-256 utility.
- Backup round-trip and ZIP-slip regression tests.

## Important limitations
- The JNI library is still a placeholder; no GGUF inference is implemented.
- The model controller is a lifecycle coordinator, not proof that either model loads on the target device.
- Backup extraction only stages files. The application must validate a backup manifest and perform a database-safe restore before replacing live user data.
- Room schema version remains 1 because the first batch has not been released. Before distributing an APK, schema export and migration tests must be added.
- No APK build or device test is claimed.
- `ModelSessionControllerTest.kt`: verifies controller load/stop flow and rejects a missing model before calling the runtime.
- Room schema is advanced to version 2 with an explicit 1→2 migration. The migration aborts if orphaned message rows exist instead of silently discarding them.
