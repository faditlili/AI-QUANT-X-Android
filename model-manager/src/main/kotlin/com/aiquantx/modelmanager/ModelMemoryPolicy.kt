package com.aiquantx.modelmanager

/** Advisory only: Android free RAM fluctuates and GGUF mmap/native overhead is device-dependent. */
object ModelMemoryPolicy {
    private const val FIXED_HEADROOM_BYTES = 512L * 1024 * 1024
    private const val MULTIPLIER_NUMERATOR = 3L
    private const val MULTIPLIER_DENOMINATOR = 2L

    fun recommendedMinimumAvailableBytes(modelFileBytes: Long): Long {
        require(modelFileBytes > 0) { "Model file size must be positive" }
        val scaled = if (modelFileBytes > Long.MAX_VALUE / MULTIPLIER_NUMERATOR) Long.MAX_VALUE
            else modelFileBytes * MULTIPLIER_NUMERATOR / MULTIPLIER_DENOMINATOR
        return if (scaled > Long.MAX_VALUE - FIXED_HEADROOM_BYTES) Long.MAX_VALUE
            else scaled + FIXED_HEADROOM_BYTES
    }

    fun isLowMemory(modelFileBytes: Long, availableRamBytes: Long): Boolean =
        availableRamBytes < recommendedMinimumAvailableBytes(modelFileBytes)
}
