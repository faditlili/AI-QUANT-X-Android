package com.aiquantx.modelmanager

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ModelMemoryPolicyTest {
    @Test fun includesNativeHeadroomBeyondModelFileSize() {
        val fileBytes = 1L * 1024 * 1024 * 1024
        assertEquals(2L * 1024 * 1024 * 1024, ModelMemoryPolicy.recommendedMinimumAvailableBytes(fileBytes))
    }

    @Test fun flagsLowMemoryButAllowsSufficientHeadroom() {
        val fileBytes = 1L * 1024 * 1024 * 1024
        assertTrue(ModelMemoryPolicy.isLowMemory(fileBytes, 1_900_000_000L))
        assertFalse(ModelMemoryPolicy.isLowMemory(fileBytes, 2_200_000_000L))
    }

    @Test fun rejectsInvalidFileSize() {
        org.junit.Assert.assertThrows(IllegalArgumentException::class.java) {
            ModelMemoryPolicy.recommendedMinimumAvailableBytes(0)
        }
    }
}
