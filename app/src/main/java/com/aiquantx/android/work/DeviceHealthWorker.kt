package com.aiquantx.android.work

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import com.aiquantx.diagnostics.DeviceResourcesReader
import com.aiquantx.diagnostics.LocalDiagnosticsLog
import com.aiquantx.storage.SettingsStore
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.first

/** Periodic, read-only health check. It never loads/unloads models or deletes user data. */
class DeviceHealthWorker(
    appContext: Context,
    params: WorkerParameters
) : CoroutineWorker(appContext, params) {
    override suspend fun doWork(): Result {
        return try {
            val settings = SettingsStore(applicationContext).settings.first()
            if (!settings.diagnosticsEnabled) return Result.success()
            val resources = DeviceResourcesReader(applicationContext).read()
            val log = LocalDiagnosticsLog(applicationContext)
            val availableRamMb = resources.availableRamBytes / (1024L * 1024L)
            val availableStorageMb = resources.availableStorageBytes / (1024L * 1024L)
            val level = when {
                availableRamMb < 384 || availableStorageMb < 512 -> LocalDiagnosticsLog.Level.WARN
                else -> LocalDiagnosticsLog.Level.INFO
            }
            // Deliberately omit model prompts, generated text, filenames and identifiers.
            log.record(level, "device_health", "periodic_check ram_available_mb=$availableRamMb storage_available_mb=$availableStorageMb")
            Result.success()
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (_: SecurityException) {
            Result.failure()
        } catch (_: IllegalStateException) {
            if (runAttemptCount < 2) Result.retry() else Result.failure()
        } catch (_: Exception) {
            if (runAttemptCount < 2) Result.retry() else Result.failure()
        }
    }
}
