package com.aiquantx.diagnostics

import android.content.Context
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** Bounded app-private diagnostic log. Never pass prompts, credentials or model output here. */
class LocalDiagnosticsLog(context: Context) {
    private val directory = File(context.filesDir, "diagnostics").apply { mkdirs() }
    private val logFile = File(directory, "application.log")
    private val lock = Any()
    private val timestamp = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSSZ", Locale.US)
    private val maxBytes = 1L * 1024 * 1024

    fun record(level: Level, component: String, event: String) {
        require(component.matches(Regex("[A-Za-z0-9_.-]{1,48}"))) { "Invalid component name" }
        val safeEvent = event.replace(Regex("[\\r\\n\\t]"), " ").take(240)
        synchronized(lock) {
            if (logFile.length() >= maxBytes) {
                val previous = File(directory, "application.previous.log")
                if (previous.exists()) previous.delete()
                if (logFile.exists()) check(logFile.renameTo(previous)) { "Could not rotate diagnostics log" }
            }
            logFile.appendText("${timestamp.format(Date())} ${level.name} [$component] $safeEvent\n", Charsets.UTF_8)
        }
    }

    fun readRecent(maxCharacters: Int = 24_000): String {
        require(maxCharacters in 1..100_000)
        synchronized(lock) {
            val previous = File(directory, "application.previous.log").takeIf { it.isFile }
                ?.readText(Charsets.UTF_8).orEmpty()
            val current = logFile.takeIf { it.isFile }?.readText(Charsets.UTF_8).orEmpty()
            return (previous + current).takeLast(maxCharacters)
        }
    }

    fun clear() {
        synchronized(lock) {
            logFile.delete()
            File(directory, "application.previous.log").delete()
        }
    }

    enum class Level { DEBUG, INFO, WARN, ERROR }
}
