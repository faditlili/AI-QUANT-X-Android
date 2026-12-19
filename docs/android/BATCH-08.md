# Batch 08 — backup integrity and memory preflight

## Implemented

1. `BackupArchive.create` writes a versioned `META-INF/aqx-backup-manifest.v1` manifest containing each payload path and SHA-256 digest.
2. `BackupArchive.extractTo` verifies manifest format, exact payload file set, and all SHA-256 values. A mismatch or extraction failure removes staged children before rethrowing.
3. ZIP traversal, duplicate entry, entry-count, and expanded-size limits remain enforced. Archives created before Batch 08 that lack a manifest remain extractable for compatibility, without a digest-integrity guarantee.
4. Added `ModelMemoryPolicy`, an advisory estimate using 1.5× GGUF file size plus 512 MiB headroom. The Model Manager shows a confirmation dialog when available RAM is below that estimate.

## Tests performed in this environment

- Standalone Kotlin/JVM harness: backup create/extract round-trip — PASS.
- Tampered payload with unchanged manifest — rejected; staging cleaned — PASS.
- ZIP-slip path — rejected — PASS.
- Standalone Kotlin/JVM harness: memory estimate, low-memory threshold, invalid file size — PASS.

## Limitations

- No Android SDK/NDK/Gradle executable or wrapper JAR is available in this build environment; no Android/Compose build or APK build was performed.
- The memory estimate is advisory; available RAM can change and native allocation/mmap behavior varies by model and device.
- Backup archive integrity is not authenticity: the manifest is not signed. An attacker able to replace both payload and manifest can recompute hashes.
- This batch does not yet create a transactionally consistent Room snapshot or replace the live database on restore. Extraction is staging only.
