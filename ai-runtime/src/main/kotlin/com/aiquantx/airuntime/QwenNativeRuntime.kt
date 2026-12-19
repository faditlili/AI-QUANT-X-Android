package com.aiquantx.airuntime

import com.aiquantx.core.LocalModelRuntime
import com.aiquantx.core.ModelDescriptor
import com.aiquantx.core.ModelId
import com.aiquantx.core.RuntimeMetrics
import com.aiquantx.core.RuntimeResult
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Local-only inference adapter. Native calls are moved off the UI thread.
 * Calls are serialized here and again in native code to protect llama_context.
 */
class QwenNativeRuntime(
    private val native: NativeRuntime = NativeRuntime(),
    private val threadCount: Int = 4
) : LocalModelRuntime {
    private val loaded = AtomicBoolean(false)
    @Volatile private var activeModelId: ModelId? = null

    override suspend fun load(
        model: ModelDescriptor,
        absolutePath: String,
        contextTokens: Int
    ): RuntimeResult = withContext(Dispatchers.IO) {
        if (!NativeRuntime.libraryAvailable) {
            activeModelId = null
            loaded.set(false)
            return@withContext RuntimeResult.Failure(
                "NATIVE_LIBRARY_UNAVAILABLE",
                "مكتبة محرك الذكاء الاصطناعي غير موجودة في حزمة التطبيق"
            )
        }
        if (model.id != ModelId.QWEN_3_5_2B || !model.expectedSha256.matches(Regex("[0-9a-fA-F]{64}"))) {
            return@withContext RuntimeResult.Failure("MODEL_NOT_ALLOWED", "Only the pinned Qwen3.5-2B model is supported")
        }
        if (contextTokens !in 512..2048) {
            return@withContext RuntimeResult.Failure("CONTEXT_OUT_OF_RANGE", "حجم السياق يجب أن يكون بين 512 و2048")
        }
        val file = File(absolutePath)
        if (!file.isFile || !file.canRead()) {
            return@withContext RuntimeResult.Failure("MODEL_FILE_UNREADABLE", "ملف النموذج غير قابل للقراءة")
        }
        val startNanos = System.nanoTime()
        activeModelId = model.id
        val nativeError = try {
            native.nativeLoadModel(file.absolutePath, model.id.name, contextTokens, threadCount.coerceIn(1, 4))
        } catch (error: LinkageError) {
            loaded.set(false)
            activeModelId = null
            return@withContext RuntimeResult.Failure(
                "NATIVE_ABI_MISMATCH", error.message ?: "تعذر ربط واجهة JNI بالمكتبة الأصلية"
            )
        } catch (error: Exception) {
            loaded.set(false)
            activeModelId = null
            return@withContext RuntimeResult.Failure("NATIVE_LOAD_EXCEPTION", error.message ?: "فشل تحميل النموذج")
        }
        val elapsed = (System.nanoTime() - startNanos) / 1_000_000L
        val nativeConfirmedLoaded = try {
            native.nativeIsLoaded()
        } catch (error: LinkageError) {
            loaded.set(false)
            activeModelId = null
            return@withContext RuntimeResult.Failure(
                "NATIVE_ABI_MISMATCH", error.message ?: "تعذر التحقق من حالة مكتبة JNI"
            )
        }
        if (nativeError.isNotEmpty() || !nativeConfirmedLoaded) {
            loaded.set(false)
            activeModelId = null
            RuntimeResult.Failure(nativeError.ifEmpty { "NATIVE_LOAD_STATE_MISMATCH" }, nativeError.ifEmpty { "لم يؤكد المحرك تحميل النموذج" })
        } else {
            loaded.set(true)
            RuntimeResult.Success(
                "تم تحميل ${model.displayName} محلياً",
                RuntimeMetrics(loadMillis = elapsed, residentBytes = null)
            )
        }
    }

    private val cancelRequested = AtomicBoolean(false)

    override fun cancelGeneration() {
        cancelRequested.set(true)
        if (NativeRuntime.libraryAvailable) {
            try { native.nativeCancelGeneration() } catch (_: LinkageError) { /* keep loaded state truthful; stop() will report ABI failure */ }
        }
    }

    override fun resetGenerationCancellation(): Boolean {
        cancelRequested.set(false)
        if (!NativeRuntime.libraryAvailable) return false
        return try {
            native.nativeResetCancelFlag()
            true
        } catch (_: LinkageError) {
            false
        }
    }

    override suspend fun generate(prompt: String, maxTokens: Int): RuntimeResult = withContext(Dispatchers.IO) {
        if (cancelRequested.get()) {
            return@withContext RuntimeResult.Failure("GENERATION_CANCELLED", "تم إيقاف الاستدلال")
        }
        val nativeLoaded = isLoaded()
        if (!nativeLoaded) {
            loaded.set(false)
            return@withContext RuntimeResult.Failure("MODEL_NOT_RUNNING", "لا يوجد نموذج محلي يعمل")
        }
        if (prompt.isBlank()) return@withContext RuntimeResult.Failure("EMPTY_PROMPT", "الرسالة فارغة")
        if (maxTokens !in 1..256) return@withContext RuntimeResult.Failure("TOKEN_LIMIT_INVALID", "حد التوليد غير صالح")
        return@withContext try {
            if (cancelRequested.get()) return@withContext RuntimeResult.Failure("GENERATION_CANCELLED", "تم إيقاف الاستدلال")
            val startNanos = System.nanoTime()
            val answer = native.nativeGenerate(prompt, maxTokens, 1.0f)
            val elapsed = (System.nanoTime() - startNanos) / 1_000_000L
            if (answer == "__AQX_NATIVE_CANCELLED__" || cancelRequested.get()) {
                RuntimeResult.Failure("GENERATION_CANCELLED", "تم إيقاف الاستدلال وتحرير سياق التوليد")
            } else if (answer.isBlank()) {
                RuntimeResult.Failure("EMPTY_GENERATION", "لم ينتج النموذج نصاً")
            } else {
                RuntimeResult.Success(answer, RuntimeMetrics(responseMillis = elapsed))
            }
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (error: LinkageError) {
            loaded.set(false)
            activeModelId = null
            RuntimeResult.Failure("NATIVE_ABI_MISMATCH", error.message ?: "تعذر ربط واجهة JNI أثناء الاستدلال")
        } catch (error: Exception) {
            RuntimeResult.Failure("INFERENCE_FAILED", error.message ?: "فشل الاستدلال المحلي")
        }
    }

    override suspend fun stop(): RuntimeResult = withContext(Dispatchers.IO) {
        if (!NativeRuntime.libraryAvailable) {
            loaded.set(false)
            activeModelId = null
            return@withContext RuntimeResult.Success("Native library was not loaded", RuntimeMetrics())
        }
        val releasedAndUnloaded = try {
            val released = native.nativeUnloadModel()
            val stillLoaded = native.nativeIsLoaded()
            released && !stillLoaded
        } catch (error: LinkageError) {
            loaded.set(false)
            activeModelId = null
            return@withContext RuntimeResult.Failure(
                "NATIVE_ABI_MISMATCH", error.message ?: "تعذر ربط واجهة JNI أثناء تحرير النموذج"
            )
        } catch (error: Exception) {
            return@withContext RuntimeResult.Failure("NATIVE_UNLOAD_EXCEPTION", error.message ?: "فشل تحرير النموذج")
        }
        loaded.set(!releasedAndUnloaded)
        if (releasedAndUnloaded) activeModelId = null
        if (releasedAndUnloaded) {
            RuntimeResult.Success("تم تحرير ذاكرة النموذج", RuntimeMetrics())
        } else {
            RuntimeResult.Failure("NATIVE_UNLOAD_FAILED", "لم يتمكن المحرك من تأكيد تحرير النموذج")
        }
    }

    override fun isLoaded(): Boolean {
        if (!NativeRuntime.libraryAvailable) return false
        return try {
            val nativeLoaded = native.nativeIsLoaded()
            loaded.set(nativeLoaded)
            if (!nativeLoaded) activeModelId = null
            nativeLoaded
        } catch (_: LinkageError) {
            loaded.set(false)
            activeModelId = null
            false
        }
    }

    fun version(): String = if (!NativeRuntime.libraryAvailable) {
        "Native runtime unavailable"
    } else {
        try { native.nativeRuntimeVersion() } catch (_: LinkageError) { "Native runtime JNI ABI mismatch" }
    }
}
