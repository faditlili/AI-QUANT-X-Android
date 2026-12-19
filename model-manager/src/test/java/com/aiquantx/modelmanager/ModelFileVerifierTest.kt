package com.aiquantx.modelmanager

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class ModelFileVerifierTest {
    @Test fun sha256MatchesKnownVector() {
        val file = File.createTempFile("sha-test", ".txt")
        try {
            file.writeText("abc")
            assertEquals("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", ModelFileVerifier.sha256(file))
        } finally { file.delete() }
    }

    @Test fun acceptsOnlyGgufMagicAndMatchingDigest() {
        val file = File.createTempFile("gguf-test", ".gguf")
        try {
            val bytes = ByteArray(1024 * 1024 + 64)
            bytes[0] = 0x47; bytes[1] = 0x47; bytes[2] = 0x55; bytes[3] = 0x46
            file.writeBytes(bytes)
            val digest = ModelFileVerifier.sha256(file)
            assertTrue(ModelFileVerifier.isValidGguf(file))
            assertTrue(ModelFileVerifier.matches(file, digest))
            assertFalse(ModelFileVerifier.matches(file, "0".repeat(64)))
        } finally { file.delete() }
    }

    @Test fun rejectsNonGgufAndMalformedDigest() {
        val file = File.createTempFile("not-gguf", ".bin")
        try {
            file.writeBytes(ByteArray(1024 * 1024 + 64))
            assertFalse(ModelFileVerifier.isValidGguf(file))
            assertFalse(ModelFileVerifier.matches(file, "not-a-sha256"))
        } finally { file.delete() }
    }
}
