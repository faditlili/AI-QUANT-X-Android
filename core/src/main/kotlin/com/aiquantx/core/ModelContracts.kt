package com.aiquantx.core

enum class ModelId { QWEN_3_5_2B }
enum class ModelState { NOT_INSTALLED, VERIFYING, READY, LOADING, RUNNING, STOPPING, ERROR }
data class ModelDescriptor(val id: ModelId, val displayName: String, val fileName: String, val expectedSha256: String)
data class RuntimeMetrics(
    val loadMillis: Long? = null,
    val responseMillis: Long? = null,
    val tokensPerSecond: Double? = null,
    val residentBytes: Long? = null
)

sealed interface RuntimeResult {
    data class Success(val text: String, val metrics: RuntimeMetrics) : RuntimeResult
    data class Failure(val code: String, val message: String) : RuntimeResult
}

interface LocalModelRuntime {
    suspend fun load(model: ModelDescriptor, absolutePath: String, contextTokens: Int): RuntimeResult
    suspend fun generate(prompt: String, maxTokens: Int): RuntimeResult
    suspend fun stop(): RuntimeResult
    fun isLoaded(): Boolean
    fun cancelGeneration() {}
    fun resetGenerationCancellation(): Boolean = true
}
