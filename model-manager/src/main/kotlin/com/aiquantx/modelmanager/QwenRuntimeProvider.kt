package com.aiquantx.modelmanager

import android.content.Context
import android.os.StatFs
import com.aiquantx.airuntime.QwenNativeRuntime
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import java.io.File
import java.io.FileOutputStream
import java.security.MessageDigest
import java.nio.file.Files
import java.nio.file.StandardCopyOption

/** One process-wide model session. The pinned GGUF is bundled in APK assets and installed atomically. */
object QwenRuntimeProvider {
    private const val ASSET_PATH = "models/${ModelCatalog.QWEN_FILE_NAME}"
    private const val RESERVE_BYTES = 128L * 1024L * 1024L
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val mutableInstallState = MutableStateFlow("جارٍ تجهيز نموذج Qwen المضمّن…")
    val installState: StateFlow<String> = mutableInstallState.asStateFlow()

    @Volatile private var instance: ModelSessionController? = null
    @Volatile private var installStarted = false

    fun initialize(context: Context): ModelSessionController {
        instance?.let { return it }
        val app = context.applicationContext
        val controller = synchronized(this) {
            instance ?: ModelSessionController(
                QwenNativeRuntime(),
                File(app.filesDir, "models").apply { mkdirs() }
            ).also { instance = it }
        }
        synchronized(this) {
            if (!installStarted) {
                installStarted = true
                scope.launch { installBundledModel(app) }
            }
        }
        return controller
    }

    private suspend fun installBundledModel(context: Context) {
        val directory = File(context.filesDir, "models").apply { mkdirs() }
        val target = File(directory, ModelCatalog.QWEN_FILE_NAME)
        try {
            if (target.isFile && target.length() == ModelCatalog.QWEN_SIZE_BYTES &&
                ModelFileVerifier.matches(target, ModelCatalog.QWEN_SHA256)) {
                mutableInstallState.value = "نموذج Qwen المضمّن جاهز ومتحقق منه."
                return
            }
            val available = StatFs(directory.absolutePath).availableBytes
            if (available < ModelCatalog.QWEN_SIZE_BYTES + RESERVE_BYTES) {
                mutableInstallState.value = "مساحة التخزين غير كافية لنسخ نموذج Qwen إلى مساحة التطبيق. يلزم نحو 1.4 جيجابايت إضافية."
                return
            }

            mutableInstallState.value = "جارٍ تثبيت نموذج Qwen المضمّن داخل التطبيق…"
            val temporary = File(directory, ".${ModelCatalog.QWEN_FILE_NAME}.bundled.part")
            try {
                val digest = MessageDigest.getInstance("SHA-256")
                var copied = 0L
                context.assets.open(ASSET_PATH).buffered().use { input ->
                    FileOutputStream(temporary).buffered().use { output ->
                        val buffer = ByteArray(1024 * 1024)
                        while (true) {
                            val count = input.read(buffer)
                            if (count < 0) break
                            copied += count
                            check(copied <= ModelCatalog.QWEN_SIZE_BYTES) { "Bundled Qwen asset is larger than expected" }
                            digest.update(buffer, 0, count)
                            output.write(buffer, 0, count)
                        }
                        output.flush()
                    }
                }
                check(copied == ModelCatalog.QWEN_SIZE_BYTES) { "Bundled Qwen asset size mismatch" }
                val actual = ModelFileVerifier.hex(digest.digest())
                check(actual.equals(ModelCatalog.QWEN_SHA256, ignoreCase = true)) { "Bundled Qwen SHA-256 mismatch" }
                check(ModelFileVerifier.isValidGguf(temporary)) { "Bundled model is not a valid GGUF file" }
                try {
                    Files.move(temporary.toPath(), target.toPath(), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
                } catch (_: java.nio.file.AtomicMoveNotSupportedException) {
                    Files.move(temporary.toPath(), target.toPath(), StandardCopyOption.REPLACE_EXISTING)
                }
                mutableInstallState.value = "تم تثبيت نموذج Qwen المضمّن والتحقق من SHA-256 بنجاح."
            } finally {
                temporary.delete()
            }
        } catch (failure: Exception) {
            mutableInstallState.value = "تعذر تجهيز نموذج Qwen المضمّن: ${failure.message ?: "خطأ غير معروف"}"
        }
    }

    fun controller(): ModelSessionController =
        instance ?: throw IllegalStateException("Qwen runtime provider is not initialized")
}
