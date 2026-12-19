package com.aiquantx.backup

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test
import java.io.File
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import java.util.zip.ZipFile

class BackupArchiveTest {
    @Test fun createAndExtractRoundTrip() {
        val root = createTempDir(prefix = "aqx-backup-test")
        try {
            val input = File(root, "chat.json").apply { writeText("{\"ok\":true}") }
            val archive = File(root, "backup.zip")
            BackupArchive.create(archive, listOf(input to "data/chat.json"))
            val output = File(root, "restore")
            val files = BackupArchive.extractTo(archive, output)
            assertEquals(1, files.size)
            assertEquals(input.readText(), File(output, "data/chat.json").readText())
        } finally { root.deleteRecursively() }
    }

    @Test fun replacesExistingArchiveWithoutLosingNewContent() {
        val root = createTempDir(prefix = "aqx-backup-replace-test")
        try {
            val archive = File(root, "backup.zip").apply { writeText("old-content") }
            val input = File(root, "settings.json").apply { writeText("{\"version\":2}") }
            BackupArchive.create(archive, listOf(input to "settings.json"))
            val restored = BackupArchive.extractTo(archive, File(root, "restore"))
            assertEquals(1, restored.size)
            assertEquals(input.readText(), File(root, "restore/settings.json").readText())
            assertEquals(false, File(root, "backup.zip.partial").exists())
        } finally { root.deleteRecursively() }
    }


    @Test fun rejectsPayloadTamperingUsingManifest() {
        val root = createTempDir(prefix = "aqx-backup-tamper-test")
        try {
            val input = File(root, "chat.json").apply { writeText("{\"ok\":true}") }
            val archive = File(root, "backup.zip")
            BackupArchive.create(archive, listOf(input to "data/chat.json"))
            val tampered = File(root, "tampered.zip")
            ZipFile(archive).use { source ->
                ZipOutputStream(tampered.outputStream()).use { target ->
                    val entries = source.entries()
                    while (entries.hasMoreElements()) {
                        val entry = entries.nextElement()
                        target.putNextEntry(ZipEntry(entry.name))
                        val bytes = source.getInputStream(entry).use { it.readBytes() }
                        target.write(if (entry.name == "data/chat.json") "{\"ok\":false}".toByteArray() else bytes)
                        target.closeEntry()
                    }
                }
            }
            val staging = File(root, "restore-tampered")
            assertThrows(IllegalArgumentException::class.java) {
                BackupArchive.extractTo(tampered, staging)
            }
            assertEquals(true, staging.listFiles().isNullOrEmpty())
        } finally { root.deleteRecursively() }
    }

    @Test fun rejectsZipSlipEntry() {
        val root = createTempDir(prefix = "aqx-zipslip-test")
        try {
            val archive = File(root, "bad.zip")
            ZipOutputStream(archive.outputStream()).use { zip ->
                zip.putNextEntry(ZipEntry("../escape.txt")); zip.write("bad".toByteArray()); zip.closeEntry()
            }
            assertThrows(IllegalArgumentException::class.java) {
                BackupArchive.extractTo(archive, File(root, "restore"))
            }
            assertEquals(false, File(root.parentFile, "escape.txt").exists())
        } finally { root.deleteRecursively() }
    }
}
