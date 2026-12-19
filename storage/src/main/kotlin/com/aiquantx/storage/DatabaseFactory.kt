package com.aiquantx.storage

import android.content.Context
import androidx.room.Room

object DatabaseFactory {
    @Volatile private var instance: AppDatabase? = null

    fun get(context: Context): AppDatabase = instance ?: synchronized(this) {
        instance ?: Room.databaseBuilder(
            context.applicationContext,
            AppDatabase::class.java,
            "ai_quant_x_local.db"
        ).addMigrations(MIGRATION_1_2).build().also { instance = it }
    }

    /** Closes the singleton before a controlled on-disk database replacement. */
    @Synchronized
    fun closeForMaintenance() {
        instance?.close()
        instance = null
    }
}
