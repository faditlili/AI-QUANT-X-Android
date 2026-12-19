package com.aiquantx.android

import com.chaquo.python.Python
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/** Calls the original paper engine in-process. No HTTP server or localhost listener is created. */
object PythonEngineController {
    private fun bridge() = Python.getInstance().getModule("android_bridge")
    suspend fun start(databasePath: String): String = withContext(Dispatchers.IO) {
        bridge().callAttr("start_engine", databasePath).toString()
    }
    suspend fun stop(): String = withContext(Dispatchers.IO) { stopBlocking() }
    fun stopBlocking(): String = bridge().callAttr("stop_engine").toString()
    suspend fun setPaused(paused: Boolean): String = withContext(Dispatchers.IO) {
        bridge().callAttr("set_paused", paused).toString()
    }
    suspend fun snapshot(): String = withContext(Dispatchers.IO) {
        bridge().callAttr("get_snapshot").toString()
    }
    suspend fun status(): String = withContext(Dispatchers.IO) {
        bridge().callAttr("get_engine_status").toString()
    }
    suspend fun configureTelegram(token: String, chatId: String): String = withContext(Dispatchers.IO) {
        bridge().callAttr("configure_telegram", token, chatId).toString()
    }
    suspend fun testTelegram(): String = withContext(Dispatchers.IO) {
        bridge().callAttr("test_telegram").toString()
    }
    fun dashboardApiBlocking(path: String, method: String): String =
        bridge().callAttr("dashboard_api", path, method).toString()
}
