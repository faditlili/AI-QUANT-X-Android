package com.aiquantx.android

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.util.concurrent.atomic.AtomicBoolean

/** Keeps the user-started local engine alive independently of the dashboard Activity. */
class EngineForegroundService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val startRequested = AtomicBoolean(false)
    private var cpuWakeLock: PowerManager.WakeLock? = null

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
        val powerManager = getSystemService(PowerManager::class.java)
        cpuWakeLock = powerManager.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, WAKE_LOCK_TAG).apply {
            setReferenceCounted(false)
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                scope.launch {
                    runCatching { PythonEngineController.stop() }
                    withContext(Dispatchers.Main) {
                        releaseCpuWakeLock()
                        stopForeground(STOP_FOREGROUND_REMOVE)
                        stopSelf(startId)
                    }
                }
                return START_NOT_STICKY
            }
            ACTION_RESTART -> {
                startForegroundCompat()
                acquireCpuWakeLock()
                scope.launch {
                    runCatching { PythonEngineController.stop() }
                    startEngine()
                }
                return START_STICKY
            }
        }

        startForegroundCompat()
        acquireCpuWakeLock()
        if (startRequested.compareAndSet(false, true)) {
            scope.launch { startEngine() }
        }
        return START_STICKY
    }

    private suspend fun startEngine() {
        try {
            val db = File(filesDir, "aiquantx/ai_quant_x.db").apply { parentFile?.mkdirs() }
            TelegramSecretStore.load(this)?.let { (token, chatId) ->
                PythonEngineController.configureTelegram(token, chatId)
            }
            PythonEngineController.start(db.absolutePath)
            startRequested.set(true)
        } catch (failure: Exception) {
            startRequested.set(false)
            releaseCpuWakeLock()
            android.util.Log.e(TAG, "Paper engine startup failed", failure)
            val manager = getSystemService(NotificationManager::class.java)
            manager.notify(NOTIFICATION_ID, buildNotification("تعذر تشغيل المحرك؛ افتح التطبيق للتحقق من الحالة"))
        }
    }

    private fun acquireCpuWakeLock() {
        val lock = cpuWakeLock ?: return
        if (!lock.isHeld) {
            // Held only while this user-started foreground engine service is active.
            lock.acquire()
        }
    }

    private fun releaseCpuWakeLock() {
        cpuWakeLock?.let { if (it.isHeld) it.release() }
    }

    private fun startForegroundCompat() {
        val notification = buildNotification("محرك المحاكاة الورقية يعمل في الخلفية")
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
    }

    private fun buildNotification(message: String): Notification {
        val openIntent = PendingIntent.getActivity(
            this, 1, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val stopIntent = PendingIntent.getService(
            this, 2, Intent(this, EngineForegroundService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        return Notification.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_menu_info_details)
            .setContentTitle("AI-QUANT-X")
            .setContentText(message)
            .setContentIntent(openIntent)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .addAction(Notification.Action.Builder(null, "إيقاف المحرك", stopIntent).build())
            .build()
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= 26) {
            val channel = NotificationChannel(
                CHANNEL_ID, "AI-QUANT-X Engine", NotificationManager.IMPORTANCE_LOW
            ).apply { description = "إشعار دائم لمحرك المحاكاة الورقية" }
            getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        }
    }

    override fun onDestroy() {
        releaseCpuWakeLock()
        scope.cancel()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    companion object {
        private const val TAG = "AIQX.EngineService"
        private const val CHANNEL_ID = "aiqx_engine"
        private const val NOTIFICATION_ID = 4107
        private const val WAKE_LOCK_TAG = "AI-QUANT-X:Engine"
        const val ACTION_STOP = "com.aiquantx.android.action.STOP_ENGINE"
        const val ACTION_RESTART = "com.aiquantx.android.action.RESTART_ENGINE"

        fun requestRestart(context: android.content.Context) {
            val intent = Intent(context, EngineForegroundService::class.java).setAction(ACTION_RESTART)
            if (Build.VERSION.SDK_INT >= 26) context.startForegroundService(intent) else context.startService(intent)
        }
    }
}
