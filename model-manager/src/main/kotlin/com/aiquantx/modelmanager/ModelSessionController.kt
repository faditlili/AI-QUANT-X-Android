package com.aiquantx.modelmanager

import com.aiquantx.core.LocalModelRuntime
import com.aiquantx.core.ModelDescriptor
import com.aiquantx.core.ModelId
import com.aiquantx.core.ModelState
import com.aiquantx.core.RuntimeMetrics
import com.aiquantx.core.RuntimeResult
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.io.File
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong

/** Serializes model lifecycle operations and rejects work during load/unload transitions. */
class ModelSessionController(
    private val runtime: LocalModelRuntime,
    private val modelDirectory: File,
    private val verifier: (File, String) -> Boolean = { file, expected ->
        file.length() == ModelCatalog.QWEN_SIZE_BYTES && ModelFileVerifier.matches(file, expected)
    }
) {
    data class Snapshot(
        val state: ModelState = ModelState.NOT_INSTALLED,
        val modelId: ModelId? = null,
        val message: String? = null,
        val metrics: RuntimeMetrics? = null
    )

    private val mutex = Mutex()
    private val cancelEpoch = AtomicLong(0)
    private val exclusiveOperations = AtomicInteger(0)
    private val mutableState = MutableStateFlow(Snapshot())
    val state: StateFlow<Snapshot> = mutableState.asStateFlow()

    fun cancelGeneration() {
        cancelEpoch.incrementAndGet()
        try { runtime.cancelGeneration() } catch (_: Exception) { } catch (_: LinkageError) { }
    }

    suspend fun load(model: ModelDescriptor, contextTokens: Int = 2048): RuntimeResult {
        exclusiveOperations.incrementAndGet()
        cancelGeneration()
        return try {
            mutex.withLock {
                require(contextTokens in 512..2048) { "Context must be between 512 and 2048 tokens" }
                if (model.id != ModelId.QWEN_3_5_2B || model.fileName != ModelCatalog.qwen.fileName ||
                    model.expectedSha256 != ModelCatalog.QWEN_SHA256) {
                    mutableState.value = Snapshot(ModelState.ERROR, model.id, "تعريف النموذج أو بصمته غير معتمد")
                    return@withLock RuntimeResult.Failure(
                        "MODEL_DESCRIPTOR_UNTRUSTED", "Only the pinned Qwen3.5-2B model is allowed"
                    )
                }

                val file = File(modelDirectory, model.fileName).canonicalFile
                val root = modelDirectory.canonicalFile
                require(file.parentFile == root) { "Model path must be directly inside the model directory" }
                if (!file.isFile || !file.canRead()) {
                    mutableState.value = Snapshot(ModelState.NOT_INSTALLED, model.id, "ملف النموذج غير موجود أو غير قابل للقراءة")
                    return@withLock RuntimeResult.Failure("MODEL_MISSING", "Model file is missing or unreadable")
                }

                mutableState.value = Snapshot(ModelState.VERIFYING, model.id, "التحقق من سلامة الملف")
                val digestMatches = withContext(Dispatchers.IO) {
                    runCatching { verifier(file, model.expectedSha256) }.getOrDefault(false)
                }
                if (!digestMatches) {
                    mutableState.value = Snapshot(ModelState.ERROR, model.id, "فشل التحقق من SHA-256 أو حجم الملف")
                    return@withLock RuntimeResult.Failure("MODEL_CHECKSUM_MISMATCH", "Model size or SHA-256 does not match the pinned Qwen file")
                }

                if (runtime.isLoaded()) {
                    mutableState.value = mutableState.value.copy(state = ModelState.STOPPING, message = "إيقاف النموذج السابق")
                    val stopped = runtime.stop()
                    if (stopped is RuntimeResult.Failure) {
                        mutableState.value = Snapshot(ModelState.ERROR, mutableState.value.modelId, stopped.message)
                        return@withLock stopped
                    }
                }

                mutableState.value = Snapshot(ModelState.LOADING, model.id, "تحميل النموذج في الذاكرة")
                val result = try {
                    runtime.load(model, file.absolutePath, contextTokens)
                } catch (cancelled: CancellationException) {
                    throw cancelled
                } catch (failure: Exception) {
                    RuntimeResult.Failure("RUNTIME_LOAD_EXCEPTION", failure.message ?: "تعذر تحميل النموذج")
                }
                mutableState.value = when (result) {
                    is RuntimeResult.Success -> {
                        if (runtime.isLoaded()) {
                            Snapshot(ModelState.RUNNING, model.id, "النموذج يعمل محلياً", result.metrics)
                        } else {
                            Snapshot(ModelState.ERROR, model.id, "أبلغ المحرك عن نجاح التحميل لكنه لا يؤكد وجود نموذج محمّل")
                            return@withLock RuntimeResult.Failure(
                                "RUNTIME_STATE_MISMATCH", "Runtime reported successful load but isLoaded() is false"
                            )
                        }
                    }
                    is RuntimeResult.Failure -> Snapshot(ModelState.ERROR, model.id, result.message)
                }
                result
            }
        } finally {
            exclusiveOperations.decrementAndGet()
        }
    }

    suspend fun generate(prompt: String, maxTokens: Int = 256): RuntimeResult = mutex.withLock {
        require(prompt.isNotBlank()) { "Prompt must not be blank" }
        require(maxTokens in 1..256) { "maxTokens must be between 1 and 256" }
        if (exclusiveOperations.get() > 0) {
            return@withLock RuntimeResult.Failure("MODEL_TRANSITION_IN_PROGRESS", "يجري تحميل النموذج أو إيقافه")
        }
        if (!runtime.isLoaded()) {
            return@withLock RuntimeResult.Failure("MODEL_NOT_RUNNING", "No local model is loaded")
        }

        val epoch = cancelEpoch.get()
        val reset = try { runtime.resetGenerationCancellation() } catch (_: Exception) { false } catch (_: LinkageError) { false }
        if (!reset) return@withLock RuntimeResult.Failure("NATIVE_ABI_MISMATCH", "تعذر إعادة تهيئة إلغاء الاستدلال في محرك JNI")
        if (exclusiveOperations.get() > 0 || cancelEpoch.get() != epoch) {
            runtime.cancelGeneration()
            return@withLock RuntimeResult.Failure("GENERATION_CANCELLED", "تم إيقاف الاستدلال قبل بدئه")
        }

        val result = try {
            runtime.generate(prompt, maxTokens)
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (failure: Exception) {
            RuntimeResult.Failure("RUNTIME_GENERATION_EXCEPTION", failure.message ?: "فشل الاستدلال المحلي")
        }
        if (exclusiveOperations.get() > 0 || cancelEpoch.get() != epoch) {
            RuntimeResult.Failure("GENERATION_CANCELLED", "تم إيقاف الاستدلال")
        } else result
    }

    suspend fun stop(): RuntimeResult {
        exclusiveOperations.incrementAndGet()
        cancelGeneration()
        return try {
            mutex.withLock {
                if (!runtime.isLoaded()) {
                    mutableState.value = Snapshot(ModelState.NOT_INSTALLED, message = "لا يوجد نموذج قيد التشغيل")
                    return@withLock RuntimeResult.Success("Already stopped", RuntimeMetrics())
                }
                val current = mutableState.value
                mutableState.value = current.copy(state = ModelState.STOPPING, message = "تحرير الذاكرة")
                val result = runtime.stop()
                mutableState.value = when (result) {
                    is RuntimeResult.Success -> if (!runtime.isLoaded()) {
                        Snapshot(ModelState.READY, current.modelId, "تم إيقاف النموذج وتحرير موارد المحرك", result.metrics)
                    } else {
                        Snapshot(ModelState.ERROR, current.modelId, "لم يؤكد المحرك تحرير النموذج")
                    }
                    is RuntimeResult.Failure -> Snapshot(ModelState.ERROR, current.modelId, result.message)
                }
                if (result is RuntimeResult.Success && runtime.isLoaded()) {
                    RuntimeResult.Failure("RUNTIME_STOP_MISMATCH", "Runtime reported stop success but remains loaded")
                } else result
            }
        } finally {
            exclusiveOperations.decrementAndGet()
        }
    }
}
