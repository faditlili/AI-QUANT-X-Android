package com.aiquantx.android

import android.content.Context

/** Remembers the first successful unlock for this installation; internal navigation never relocks. */
internal object AppLockSession {
    private const val PREFS = "aiqx_access_session"
    private const val KEY_UNLOCKED = "unlocked_once"
    @Volatile var unlocked: Boolean = false
        private set

    fun restore(context: Context) {
        unlocked = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .getBoolean(KEY_UNLOCKED, false)
    }

    fun unlock(context: Context) {
        unlocked = true
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .edit().putBoolean(KEY_UNLOCKED, true).apply()
    }
}
