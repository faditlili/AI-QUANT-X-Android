package com.aiquantx.airuntime

/** Direct JNI bridge to the pinned llama.cpp CPU runtime. */
class NativeRuntime {
    external fun nativeRuntimeVersion(): String
    external fun nativeLoadModel(path: String, modelId: String, contextTokens: Int, threads: Int): String
    external fun nativeGenerate(prompt: String, maxTokens: Int, temperature: Float): String
    external fun nativeResetCancelFlag()
    external fun nativeCancelGeneration()
    external fun nativeUnloadModel(): Boolean
    external fun nativeIsLoaded(): Boolean

    companion object {
        val libraryAvailable: Boolean
        init {
            libraryAvailable = try {
                System.loadLibrary("aiquantx_runtime")
                true
            } catch (_: UnsatisfiedLinkError) {
                false
            }
        }
    }
}
