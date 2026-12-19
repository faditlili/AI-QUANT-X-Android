package com.aiquantx.modelmanager

import java.io.File
import java.security.MessageDigest

object ModelFileVerifier {
    fun sha256(file: File): String {
        require(file.isFile) { "Model file does not exist" }
        val digest = MessageDigest.getInstance("SHA-256")
        file.inputStream().buffered().use { input ->
            val buffer = ByteArray(1024 * 1024)
            while (true) {
                val count = input.read(buffer)
                if (count < 0) break
                digest.update(buffer, 0, count)
            }
        }
        return hex(digest.digest())
    }

    fun hex(bytes: ByteArray): String = bytes.joinToString("") { "%02x".format(it.toInt() and 0xff) }

    fun isValidGguf(file: File): Boolean {
        if (!file.isFile || file.length() < 1024L * 1024L) return false
        return runCatching {
            file.inputStream().use { input ->
                val magic = ByteArray(4)
                input.read(magic) == 4 && magic.contentEquals(byteArrayOf(0x47, 0x47, 0x55, 0x46))
            }
        }.getOrDefault(false)
    }

    fun matches(file: File, expectedSha256: String): Boolean {
        if (!expectedSha256.matches(Regex("[0-9a-fA-F]{64}")) || !isValidGguf(file)) return false
        return sha256(file).equals(expectedSha256, ignoreCase = true)
    }
}
