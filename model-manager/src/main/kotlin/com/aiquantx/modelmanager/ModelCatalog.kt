package com.aiquantx.modelmanager

import com.aiquantx.core.ModelDescriptor
import com.aiquantx.core.ModelId

object ModelCatalog {
    const val QWEN_SHA256 = "aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223"
    const val QWEN_FILE_NAME = "Qwen3.5-2B-Q4_K_M.gguf"
    const val QWEN_SIZE_BYTES = 1_280_835_840L

    val qwen = ModelDescriptor(
        id = ModelId.QWEN_3_5_2B,
        displayName = "Qwen3.5-2B",
        fileName = QWEN_FILE_NAME,
        expectedSha256 = QWEN_SHA256
    )
    val all = listOf(qwen)
}
