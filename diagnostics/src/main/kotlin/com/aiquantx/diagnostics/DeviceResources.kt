package com.aiquantx.diagnostics

import android.app.ActivityManager
import android.content.Context
import android.os.BatteryManager
import android.os.Environment
import android.os.StatFs

data class DeviceResources(
    val availableRamBytes: Long,
    val totalRamBytes: Long,
    val availableStorageBytes: Long,
    val batteryPercent: Int?,
    val lowMemory: Boolean,
) {
    val ramPressure: Boolean
        get() = lowMemory || (totalRamBytes > 0 && availableRamBytes * 100L / totalRamBytes < 12L)

    val storagePressure: Boolean
        get() = availableStorageBytes < 1024L * 1024L * 1024L
}

class DeviceResourcesReader(private val context: Context) {
    fun read(): DeviceResources {
        val activity = requireNotNull(context.getSystemService(ActivityManager::class.java)) {
            "ActivityManager unavailable"
        }
        val memory = ActivityManager.MemoryInfo().also(activity::getMemoryInfo)
        val stat = StatFs(Environment.getDataDirectory().absolutePath)
        val battery = context.getSystemService(BatteryManager::class.java)
            ?.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)
            ?.takeIf { it in 0..100 }
        return DeviceResources(
            availableRamBytes = memory.availMem,
            totalRamBytes = memory.totalMem,
            availableStorageBytes = stat.availableBytes,
            batteryPercent = battery,
            lowMemory = memory.lowMemory,
        )
    }
}
