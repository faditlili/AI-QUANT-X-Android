package com.aiquantx.backup

import android.content.Context
import android.database.sqlite.SQLiteDatabase
import com.aiquantx.storage.DatabaseFactory
import com.aiquantx.storage.AppSettings
import com.aiquantx.storage.SettingsStore
import com.aiquantx.modelmanager.ModelCatalog
import com.aiquantx.modelmanager.ModelFileVerifier
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.json.JSONObject
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.util.UUID

/**
 * Backs up both application databases and installed GGUF files.
 * Every archive payload is SHA-256 verified by BackupArchive.
 */
class DatabaseBackupCoordinator(context: Context) {
    private val appContext = context.applicationContext
    private val operationLock = Mutex()
    private val databaseFile: File get() = appContext.getDatabasePath("ai_quant_x_local.db")
    private val engineDatabaseFile: File get() = File(appContext.filesDir, "aiquantx/ai_quant_x.db")
    private val modelsDirectory: File get() = File(appContext.filesDir, "models")

    suspend fun createBackup(destination: File): File = withContext(Dispatchers.IO) {
        operationLock.withLock {
            val settings = SettingsStore(appContext).settings.first()
            require(destination.parentFile?.let { it.exists() || it.mkdirs() } != false) {
                "Could not create backup directory"
            }
            require(destination.canonicalFile != databaseFile.canonicalFile) {
                "Backup destination cannot be the live database"
            }
            val work = File(appContext.cacheDir, "aqx-backup-${UUID.randomUUID()}")
            check(work.mkdirs()) { "Could not create temporary backup directory" }
            try {
                val entries = mutableListOf<Pair<File, String>>()

                DatabaseFactory.get(appContext).openHelper.writableDatabase
                val roomSnapshot = File(work, "ai_quant_x_local.db")
                snapshotSqlite(databaseFile, roomSnapshot)
                verifyRoomDatabase(roomSnapshot)
                entries += roomSnapshot to "database/ai_quant_x_local.db"

                if (engineDatabaseFile.isFile) {
                    val engineSnapshot = File(work, "ai_quant_x_engine.db")
                    snapshotSqlite(engineDatabaseFile, engineSnapshot)
                    verifyEngineDatabase(engineSnapshot)
                    entries += engineSnapshot to "engine/ai_quant_x.db"
                }

                val qwenFile = File(modelsDirectory, ModelCatalog.QWEN_FILE_NAME)
                if (qwenFile.isFile) {
                    require(ModelFileVerifier.matches(qwenFile, ModelCatalog.QWEN_SHA256)) {
                        "The installed Qwen model does not match the pinned SHA-256 digest"
                    }
                    val modelStage = File(work, "models")
                    val copy = File(modelStage, ModelCatalog.QWEN_FILE_NAME)
                    copy.parentFile?.mkdirs()
                    qwenFile.copyTo(copy, overwrite = false)
                    entries += copy to "models/${ModelCatalog.QWEN_FILE_NAME}"
                }

                val settingsSnapshot = File(work, "app_settings.json")
                settingsSnapshot.writeText(JSONObject()
                    .put("version", 1)
                    .put("contextTokens", settings.contextTokens)
                    .put("selectedModelId", settings.selectedModelId)
                    .put("keepScreenOnDuringInference", settings.keepScreenOnDuringInference)
                    .put("diagnosticsEnabled", settings.diagnosticsEnabled)
                    .toString(), Charsets.UTF_8)
                entries += settingsSnapshot to "settings/app_settings.json"

                BackupArchive.create(destination, entries)
                destination
            } finally {
                work.deleteRecursively()
            }
        }
    }

    suspend fun restoreBackup(archive: File) = withContext(Dispatchers.IO) {
        operationLock.withLock {
            val stage = File(appContext.cacheDir, "aqx-restore-${UUID.randomUUID()}")
            check(stage.mkdirs()) { "Could not create restore staging directory" }
            try {
                val extracted = BackupArchive.extractTo(
                    archive,
                    stage,
                    maxUncompressedBytes = 16L * 1024 * 1024 * 1024
                )
                val roomPath = "database/ai_quant_x_local.db"
                val roomSnapshot = extracted.singleOrNull {
                    it.relativeTo(stage).invariantSeparatorsPath == roomPath
                } ?: error("Backup is missing the Android application database")
                // Validate every structured payload before replacing any live file.
                verifyRoomDatabase(roomSnapshot)

                val enginePath = "engine/ai_quant_x.db"
                val engineSnapshot = extracted.singleOrNull {
                    it.relativeTo(stage).invariantSeparatorsPath == enginePath
                }
                engineSnapshot?.let(::verifyEngineDatabase)

                val settingsPath = "settings/app_settings.json"
                val settingsSnapshot = extracted.singleOrNull {
                    it.relativeTo(stage).invariantSeparatorsPath == settingsPath
                }
                val restoredSettings = settingsSnapshot?.let(::readSettingsSnapshot)

                val modelFiles = extracted.filter {
                    it.relativeTo(stage).invariantSeparatorsPath.startsWith("models/")
                }
                require(modelFiles.all {
                    it.isFile && it.relativeTo(stage).invariantSeparatorsPath == "models/${ModelCatalog.QWEN_FILE_NAME}" &&
                        ModelFileVerifier.matches(it, ModelCatalog.QWEN_SHA256)
                }) {
                    "Backup contains a model other than the pinned Qwen3.5-2B GGUF"
                }

                installRoomDatabase(roomSnapshot)
                engineSnapshot?.let(::installEngineDatabase)
                installModels(stage)
                restoredSettings?.let { SettingsStore(appContext).restore(it) }
            } finally {
                stage.deleteRecursively()
            }
        }
    }

    private fun readSettingsSnapshot(file: File): AppSettings {
        val json = JSONObject(file.readText(Charsets.UTF_8))
        require(json.getInt("version") == 1) { "Unsupported settings backup version" }
        val savedModelId = json.getString("selectedModelId")
        require(savedModelId in setOf("QWEN_3_5_2B", "LLAMA_3_2_3B")) { "Unknown model in settings backup" }
        return AppSettings(
            contextTokens = json.getInt("contextTokens"),
            selectedModelId = "QWEN_3_5_2B", // migrate older multi-model backups to the sole supported model
            keepScreenOnDuringInference = json.getBoolean("keepScreenOnDuringInference"),
            diagnosticsEnabled = json.getBoolean("diagnosticsEnabled")
        ).also { settings ->
            require(settings.contextTokens in 512..2048) { "Invalid context length in settings backup" }
        }
    }

    private fun snapshotSqlite(source: File, destination: File) {
        val db = SQLiteDatabase.openDatabase(source.absolutePath, null, SQLiteDatabase.OPEN_READWRITE)
        try {
            snapshotSqlite(db, destination)
        } finally {
            db.close()
        }
    }

    private fun snapshotSqlite(source: SQLiteDatabase, destination: File) {
        val sqliteVersion = source.rawQuery("SELECT sqlite_version()", null).use { cursor ->
            check(cursor.moveToFirst()) { "Could not determine SQLite version" }
            cursor.getString(0)
        }
        val versionParts = sqliteVersion.split('.')
        val major = versionParts.getOrNull(0)?.toIntOrNull() ?: 0
        val minor = versionParts.getOrNull(1)?.toIntOrNull() ?: 0
        check(major > 3 || (major == 3 && minor >= 27)) {
            "SQLite $sqliteVersion does not support VACUUM INTO; use a newer Android system"
        }
        destination.parentFile?.mkdirs()
        val escapedPath = destination.absolutePath.replace("'", "''")
        source.execSQL("VACUUM INTO '$escapedPath'")
    }

    private fun verifyRoomDatabase(file: File) {
        verifyIntegrity(file)
        val db = SQLiteDatabase.openDatabase(file.absolutePath, null, SQLiteDatabase.OPEN_READONLY)
        try {
            db.rawQuery("PRAGMA user_version", null).use { cursor ->
                require(cursor.moveToFirst() && cursor.getInt(0) in 1..2) {
                    "Unsupported Android database schema version"
                }
            }
        } finally {
            db.close()
        }
    }

    private fun verifyEngineDatabase(file: File) {
        verifyIntegrity(file)
        val db = SQLiteDatabase.openDatabase(file.absolutePath, null, SQLiteDatabase.OPEN_READONLY)
        try {
            val required = setOf("state", "positions", "ledger", "decisions")
            val present = mutableSetOf<String>()
            db.rawQuery(
                "SELECT name FROM sqlite_master WHERE type='table'",
                null
            ).use { cursor ->
                while (cursor.moveToNext()) present += cursor.getString(0)
            }
            require(present.containsAll(required)) {
                "Python engine database is missing required trading-ledger tables"
            }
        } finally {
            db.close()
        }
    }

    private fun verifyIntegrity(file: File) {
        require(file.isFile && file.length() > 0L) { "Database snapshot is missing or empty" }
        val db = SQLiteDatabase.openDatabase(file.absolutePath, null, SQLiteDatabase.OPEN_READONLY)
        try {
            db.rawQuery("PRAGMA integrity_check", null).use { cursor ->
                require(cursor.moveToFirst() && cursor.getString(0) == "ok") {
                    "Database snapshot failed SQLite integrity_check"
                }
            }
        } finally {
            db.close()
        }
    }

    private fun installRoomDatabase(staged: File) {
        replaceDatabaseFile(
            staged = staged,
            live = databaseFile,
            validate = ::verifyRoomDatabase,
            beforeInstall = { DatabaseFactory.closeForMaintenance() },
            afterInstall = {
                DatabaseFactory.get(appContext).openHelper.writableDatabase
                    .query("PRAGMA integrity_check").use { cursor ->
                        check(cursor.moveToFirst() && cursor.getString(0) == "ok") {
                            "Restored Android database failed SQLite integrity_check"
                        }
                    }
            },
            beforeRollback = { DatabaseFactory.closeForMaintenance() }
        )
    }

    private fun installEngineDatabase(staged: File) {
        replaceDatabaseFile(
            staged = staged,
            live = engineDatabaseFile,
            validate = ::verifyEngineDatabase
        )
    }

    /**
     * Replace a SQLite database together with its WAL/SHM sidecars. The previous
     * trio is retained until the new database has passed validation and Room has
     * reopened it successfully. If rollback itself fails, rollback files are
     * deliberately preserved rather than deleted in finally.
     */
    private fun replaceDatabaseFile(
        staged: File,
        live: File,
        validate: (File) -> Unit,
        beforeInstall: () -> Unit = {},
        afterInstall: () -> Unit = {},
        beforeRollback: () -> Unit = {}
    ) {
        check(live.parentFile?.let { it.exists() || it.mkdirs() } != false) {
            "Could not create database directory"
        }
        val transactionId = UUID.randomUUID().toString()
        val replacement = File(live.parentFile, live.name + ".$transactionId.new")
        val originals = listOf(File(live.path + "-wal"), File(live.path + "-shm"), live)
        val rollbackFiles = originals.map { original ->
            original to File(original.parentFile, original.name + ".$transactionId.rollback")
        }
        try {
            staged.copyTo(replacement, overwrite = false)
            validate(replacement)
        } catch (failure: Throwable) {
            replacement.delete()
            throw failure
        }
        val moved = mutableListOf<Pair<File, File>>()
        var newDatabaseInstalled = false
        var committed = false
        try {
            beforeInstall()
            rollbackFiles.forEach { (original, rollback) ->
                if (original.exists()) {
                    move(original, rollback)
                    moved += original to rollback
                }
            }
            move(replacement, live)
            newDatabaseInstalled = true
            validate(live)
            afterInstall()
            committed = true
        } catch (failure: Throwable) {
            try {
                beforeRollback()
                if (newDatabaseInstalled) {
                    originals.forEach { current ->
                        if (current.exists() && !current.delete()) {
                            error("Could not remove failed replacement file ${current.name}")
                        }
                    }
                }
                moved.asReversed().forEach { (original, rollback) ->
                    if (rollback.exists()) {
                        if (original.exists() && !original.delete()) {
                            error("Could not clear ${original.name} for rollback")
                        }
                        move(rollback, original)
                    }
                }
            } catch (rollbackFailure: Throwable) {
                failure.addSuppressed(rollbackFailure)
            }
            throw failure
        } finally {
            replacement.delete()
            if (committed) rollbackFiles.forEach { (_, rollback) -> rollback.delete() }
        }
    }

    private fun hasGgufMagic(file: File): Boolean {
        if (!file.isFile || file.length() < 4L) return false
        val magic = ByteArray(4)
        return file.inputStream().use { it.read(magic) == 4 } &&
            magic.contentEquals(byteArrayOf(0x47, 0x47, 0x55, 0x46))
    }

    private fun installModels(stage: File) {
        val stagedModels = File(stage, "models")
        val live = modelsDirectory
        val replacement = File(appContext.filesDir, "models.${UUID.randomUUID()}.new")
        val rollback = File(appContext.filesDir, "models.${UUID.randomUUID()}.rollback")
        check(replacement.mkdirs()) { "Could not create model restore directory" }
        var committed = false
        try {
            if (stagedModels.isDirectory) {
                stagedModels.walkTopDown().filter { it.isFile }.forEach { source ->
                    val target = File(replacement, source.relativeTo(stagedModels).path)
                    target.parentFile?.mkdirs()
                    source.copyTo(target, overwrite = false)
                }
            }
            val hadOriginal = live.exists()
            try {
                if (hadOriginal) move(live, rollback)
                move(replacement, live)
                committed = true
            } catch (failure: Throwable) {
                try {
                    if (rollback.exists()) {
                        live.deleteRecursively()
                        move(rollback, live)
                    } else if (!hadOriginal) {
                        live.deleteRecursively()
                    }
                } catch (rollbackFailure: Throwable) {
                    failure.addSuppressed(rollbackFailure)
                }
                throw failure
            }
        } finally {
            replacement.deleteRecursively()
            if (committed) rollback.deleteRecursively()
        }
    }

    private fun move(source: File, target: File) {
        try {
            Files.move(source.toPath(), target.toPath(), StandardCopyOption.ATOMIC_MOVE)
        } catch (_: java.nio.file.AtomicMoveNotSupportedException) {
            Files.move(source.toPath(), target.toPath(), StandardCopyOption.REPLACE_EXISTING)
        }
    }
}
