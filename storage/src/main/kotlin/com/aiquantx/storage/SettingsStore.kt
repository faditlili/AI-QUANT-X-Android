package com.aiquantx.storage

import android.content.Context
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.intPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map

private val Context.dataStore by preferencesDataStore(name = "ai_quant_x_settings")

data class AppSettings(
    val contextTokens: Int = 2048,
    val selectedModelId: String = "QWEN_3_5_2B",
    val keepScreenOnDuringInference: Boolean = true,
    val diagnosticsEnabled: Boolean = true
)

/** Persistent, validated user settings. Defaults are applied when keys are absent. */
class SettingsStore(private val context: Context) {
    private object Keys {
        val contextTokens = intPreferencesKey("context_tokens")
        val selectedModel = stringPreferencesKey("selected_model_id")
        val keepScreenOn = booleanPreferencesKey("keep_screen_on_during_inference")
        val diagnostics = booleanPreferencesKey("diagnostics_enabled")
    }

    val settings: Flow<AppSettings> = context.dataStore.data.map { prefs ->
        AppSettings(
            contextTokens = (prefs[Keys.contextTokens] ?: 2048).coerceIn(512, 2048),
            selectedModelId = "QWEN_3_5_2B",
            keepScreenOnDuringInference = prefs[Keys.keepScreenOn] ?: true,
            diagnosticsEnabled = prefs[Keys.diagnostics] ?: true
        )
    }

    val contextTokenFlow: Flow<Int> = settings.map { it.contextTokens }

    suspend fun setContextTokens(value: Int) {
        require(value in 512..2048) { "Context must be between 512 and 2048 tokens" }
        context.dataStore.edit { it[Keys.contextTokens] = value }
    }

    suspend fun setSelectedModel(modelId: String) {
        require(modelId == "QWEN_3_5_2B") { "Only Qwen3.5-2B is supported" }
        context.dataStore.edit { it[Keys.selectedModel] = modelId }
    }

    suspend fun setKeepScreenOnDuringInference(enabled: Boolean) {
        context.dataStore.edit { it[Keys.keepScreenOn] = enabled }
    }

    suspend fun setDiagnosticsEnabled(enabled: Boolean) {
        context.dataStore.edit { it[Keys.diagnostics] = enabled }
    }

    /** Restores a complete, validated settings snapshot in one DataStore transaction. */
    suspend fun restore(snapshot: AppSettings) {
        require(snapshot.contextTokens in 512..2048) { "Context must be between 512 and 2048 tokens" }
        require(snapshot.selectedModelId == "QWEN_3_5_2B") { "Only Qwen3.5-2B is supported" }
        context.dataStore.edit { prefs ->
            prefs[Keys.contextTokens] = snapshot.contextTokens
            prefs[Keys.selectedModel] = snapshot.selectedModelId
            prefs[Keys.keepScreenOn] = snapshot.keepScreenOnDuringInference
            prefs[Keys.diagnostics] = snapshot.diagnosticsEnabled
        }
    }
}
