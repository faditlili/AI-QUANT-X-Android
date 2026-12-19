package com.aiquantx.android

import android.app.Application
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import com.aiquantx.android.work.DeviceHealthWorker
import com.aiquantx.modelmanager.QwenRuntimeProvider
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.util.concurrent.TimeUnit

class AIQuantXApplication : Application() {
    override fun onCreate() {
        super.onCreate()
        AppLockSession.restore(this)
        if (!Python.isStarted()) {
            Python.start(AndroidPlatform(this))
        }
        QwenRuntimeProvider.initialize(this)
        val constraints = Constraints.Builder()
            .setRequiredNetworkType(NetworkType.NOT_REQUIRED)
            .setRequiresBatteryNotLow(true)
            .build()
        val request = PeriodicWorkRequestBuilder<DeviceHealthWorker>(12, TimeUnit.HOURS)
            .setConstraints(constraints)
            .build()
        WorkManager.getInstance(this).enqueueUniquePeriodicWork(
            "ai_quant_x_device_health",
            ExistingPeriodicWorkPolicy.KEEP,
            request
        )
    }
}
