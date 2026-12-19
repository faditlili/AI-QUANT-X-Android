package com.aiquantx.android

import com.aiquantx.core.ModelState
import com.aiquantx.core.RuntimeResult
import com.aiquantx.modelmanager.QwenRuntimeProvider
import kotlinx.coroutines.runBlocking
import org.json.JSONObject

/** Narrow JNI-to-Chaquopy bridge. It exposes text generation only, never trading or risk APIs. */
object QwenRuntimeBridge {
    @JvmStatic fun isModelLoaded(): Boolean = runCatching {
        QwenRuntimeProvider.controller().state.value.state == ModelState.RUNNING
    }.getOrDefault(false)

    @JvmStatic fun runtimeVersion(): String = "llama.cpp / Qwen3.5-2B local CPU runtime"

    @JvmStatic fun generate(prompt: String, maxTokens: Int): String = try {
        when (val result = runBlocking { QwenRuntimeProvider.controller().generate(prompt, maxTokens) }) {
            is RuntimeResult.Success -> JSONObject().put("ok", true).put("text", result.text).toString()
            is RuntimeResult.Failure -> JSONObject().put("ok", false).put("code", result.code).put("error", result.message).toString()
        }
    } catch (failure: Exception) {
        JSONObject().put("ok", false).put("code", "BRIDGE_EXCEPTION").put("error", failure.message ?: "Qwen generation failed").toString()
    }
}
