package com.aiquantx.modelmanager

import com.aiquantx.core.LocalModelRuntime
import com.aiquantx.core.ModelDescriptor
import com.aiquantx.core.ModelId
import com.aiquantx.core.RuntimeMetrics
import com.aiquantx.core.RuntimeResult
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.async
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.yield
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class ModelSessionControllerTest {
    private class FakeRuntime : LocalModelRuntime {
        var loaded = false
        var loadCalls = 0
        var stopCalls = 0
        var cancelCalls = 0
        var generateStarted: CompletableDeferred<Unit>? = null
        var releaseGenerate: CompletableDeferred<Unit>? = null
        override fun cancelGeneration() { cancelCalls++ }
        override suspend fun load(model: ModelDescriptor, absolutePath: String, contextTokens: Int): RuntimeResult {
            loadCalls++
            loaded = true
            return RuntimeResult.Success("loaded", RuntimeMetrics(loadMillis = 10))
        }
        override suspend fun generate(prompt: String, maxTokens: Int): RuntimeResult {
            generateStarted?.complete(Unit)
            releaseGenerate?.await()
            return RuntimeResult.Success("answer", RuntimeMetrics())
        }
        override suspend fun stop(): RuntimeResult {
            stopCalls++
            loaded = false
            return RuntimeResult.Success("stopped", RuntimeMetrics())
        }
        override fun isLoaded() = loaded
    }

    @Test fun loadsAndStopsOneModel() = runBlocking {
        val directory = createTempDir(prefix = "aqx-model-test")
        try {
            File(directory, "Qwen3.5-2B-Q4_K_M.gguf").writeText("model")
            val runtime = FakeRuntime()
            val controller = ModelSessionController(runtime, directory) { _, _ -> true }
            val model = ModelDescriptor(ModelId.QWEN_3_5_2B, "Qwen", "Qwen3.5-2B-Q4_K_M.gguf", ModelCatalog.QWEN_SHA256)
            assertTrue(controller.load(model) is RuntimeResult.Success)
            assertEquals(1, runtime.loadCalls)
            assertTrue(runtime.loaded)
            assertTrue(controller.stop() is RuntimeResult.Success)
            assertFalse(runtime.loaded)
            assertEquals(2, runtime.cancelCalls)
            assertEquals(1, runtime.stopCalls)
        } finally { directory.deleteRecursively() }
    }

    @Test fun rejectsMissingModelWithoutCallingRuntime() = runBlocking {
        val directory = createTempDir(prefix = "aqx-model-missing")
        try {
            val runtime = FakeRuntime()
            val controller = ModelSessionController(runtime, directory) { _, _ -> true }
            val model = ModelDescriptor(ModelId.QWEN_3_5_2B, "Qwen", "Qwen3.5-2B-Q4_K_M.gguf", ModelCatalog.QWEN_SHA256)
            val result = controller.load(model)
            assertTrue(result is RuntimeResult.Failure)
            assertEquals(0, runtime.loadCalls)
        } finally { directory.deleteRecursively() }
    }
    @Test fun rejectsContextAbove2048() = runBlocking {
        val directory = createTempDir(prefix = "aqx-model-context")
        try {
            File(directory, "Qwen3.5-2B-Q4_K_M.gguf").writeText("model")
            val runtime = FakeRuntime()
            val controller = ModelSessionController(runtime, directory) { _, _ -> true }
            val model = ModelCatalog.qwen
            org.junit.Assert.assertThrows(IllegalArgumentException::class.java) {
                runBlocking { controller.load(model, 4096) }
            }
            assertEquals(0, runtime.loadCalls)
        } finally { directory.deleteRecursively() }
    }

    @Test fun stopCancelsInFlightGenerationBeforeUnloading() = runBlocking {
        val directory = createTempDir(prefix = "aqx-cancel")
        try {
            File(directory, ModelCatalog.QWEN_FILE_NAME).writeText("model")
            val runtime = FakeRuntime().apply {
                generateStarted = CompletableDeferred()
                releaseGenerate = CompletableDeferred()
            }
            val controller = ModelSessionController(runtime, directory) { _, _ -> true }
            assertTrue(controller.load(ModelCatalog.qwen) is RuntimeResult.Success)

            val generation = async { controller.generate("question") }
            runtime.generateStarted!!.await()
            val stopping = async { controller.stop() }
            yield() // ensure stop has raised the cancellation epoch before generation is released
            runtime.releaseGenerate!!.complete(Unit)

            val generationResult = generation.await()
            val stopResult = stopping.await()
            assertTrue(generationResult is RuntimeResult.Failure)
            assertEquals("GENERATION_CANCELLED", (generationResult as RuntimeResult.Failure).code)
            assertTrue(stopResult is RuntimeResult.Success)
            assertFalse(runtime.loaded)
        } finally { directory.deleteRecursively() }
    }

    @Test fun productionVerifierRejectsWrongSizedModelBeforeNativeLoad() = runBlocking {
        val directory = createTempDir(prefix = "aqx-model-size")
        try {
            File(directory, ModelCatalog.QWEN_FILE_NAME).writeText("not-the-pinned-model")
            val runtime = FakeRuntime()
            val controller = ModelSessionController(runtime, directory)
            val result = controller.load(ModelCatalog.qwen)
            assertTrue(result is RuntimeResult.Failure)
            assertEquals("MODEL_CHECKSUM_MISMATCH", (result as RuntimeResult.Failure).code)
            assertEquals(0, runtime.loadCalls)
        } finally { directory.deleteRecursively() }
    }

    @Test fun rejectsUnpinnedModelDescriptor() = runBlocking {
        val directory = createTempDir(prefix = "aqx-model-unpinned")
        try {
            File(directory, "other.gguf").writeText("model")
            val runtime = FakeRuntime()
            val controller = ModelSessionController(runtime, directory) { _, _ -> true }
            val unpinned = ModelDescriptor(ModelId.QWEN_3_5_2B, "Qwen", "other.gguf", "0".repeat(64))
            val result = controller.load(unpinned)
            assertTrue(result is RuntimeResult.Failure)
            assertEquals("MODEL_DESCRIPTOR_UNTRUSTED", (result as RuntimeResult.Failure).code)
            assertEquals(0, runtime.loadCalls)
        } finally { directory.deleteRecursively() }
    }

    @Test fun rejectsGenerationWhenNoModelIsLoaded() = runBlocking {
        val directory = createTempDir(prefix = "aqx-model-generate")
        try {
            val controller = ModelSessionController(FakeRuntime(), directory) { _, _ -> true }
            val result = controller.generate("مرحبا")
            assertTrue(result is RuntimeResult.Failure)
            assertEquals("MODEL_NOT_RUNNING", (result as RuntimeResult.Failure).code)
        } finally { directory.deleteRecursively() }
    }

}
