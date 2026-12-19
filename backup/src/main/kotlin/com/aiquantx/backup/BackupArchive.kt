package com.aiquantx.backup

import java.io.File
import java.nio.charset.StandardCharsets
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.security.MessageDigest
import java.util.Base64
import java.util.UUID
import java.util.zip.ZipEntry
import java.util.zip.ZipFile
import java.util.zip.ZipOutputStream

/** Portable archive helper. Callers must create a consistent database snapshot before export. */
object BackupArchive {
    private const val MAX_ENTRIES = 10_000
    private const val MANIFEST_NAME = "META-INF/aqx-backup-manifest.v1"
    private const val MAX_MANIFEST_BYTES = 1L * 1024 * 1024
    private const val DEFAULT_MAX_UNCOMPRESSED_BYTES = 2L * 1024 * 1024 * 1024

    /** Creates an atomic ZIP with a SHA-256 manifest for every payload file. */
    fun create(output: File, files: List<Pair<File, String>>) {
        require(files.isNotEmpty()) { "Backup must contain at least one file" }
        require(files.all { it.first.isFile && it.first.canRead() }) { "Every backup input must be a readable regular file" }
        val names = files.map { validateArchiveName(it.second) }
        require(MANIFEST_NAME !in names) { "Reserved backup manifest path" }
        require(names.distinct().size == names.size) { "Duplicate archive entry names are not allowed" }
        require(files.none { it.first.canonicalFile == output.canonicalFile }) { "Output cannot be a backup input" }
        output.parentFile?.mkdirs()
        val temp = File(output.parentFile ?: File("."), output.name + ".${UUID.randomUUID()}.partial")
        try {
            val manifest = buildString {
                append("AQX-BACKUP\t1\n")
                files.indices.forEach { index ->
                    val path = Base64.getUrlEncoder().withoutPadding()
                        .encodeToString(names[index].toByteArray(StandardCharsets.UTF_8))
                    append(path).append('\t').append(sha256(files[index].first)).append('\n')
                }
            }.toByteArray(StandardCharsets.UTF_8)
            ZipOutputStream(temp.outputStream().buffered()).use { zip ->
                files.forEachIndexed { index, (source, _) ->
                    zip.putNextEntry(ZipEntry(names[index]))
                    source.inputStream().buffered().use { it.copyTo(zip) }
                    zip.closeEntry()
                }
                zip.putNextEntry(ZipEntry(MANIFEST_NAME))
                zip.write(manifest)
                zip.closeEntry()
            }
            try {
                Files.move(temp.toPath(), output.toPath(), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
            } catch (_: java.nio.file.AtomicMoveNotSupportedException) {
                Files.move(temp.toPath(), output.toPath(), StandardCopyOption.REPLACE_EXISTING)
            }
        } finally {
            temp.delete()
        }
    }

    /** Extracts into a new/empty staging directory; verifies manifests when present. */
    fun extractTo(
        archive: File,
        stagingDirectory: File,
        maxUncompressedBytes: Long = DEFAULT_MAX_UNCOMPRESSED_BYTES
    ): List<File> {
        require(archive.isFile && archive.canRead()) { "Backup archive is not readable" }
        require(maxUncompressedBytes > 0) { "Invalid extraction limit" }
        if (stagingDirectory.exists()) {
            require(stagingDirectory.isDirectory && stagingDirectory.listFiles().isNullOrEmpty()) {
                "Staging directory must be empty"
            }
        } else {
            require(stagingDirectory.mkdirs()) { "Could not create staging directory" }
        }
        val root = stagingDirectory.canonicalFile
        val extracted = mutableListOf<File>()
        val seen = mutableSetOf<String>()
        var totalBytes = 0L
        try {
            ZipFile(archive).use { zip ->
                val manifestEntry = zip.getEntry(MANIFEST_NAME)
                val expectedHashes = manifestEntry?.let {
                    require(it.size in 1..MAX_MANIFEST_BYTES) { "Invalid backup manifest size" }
                    zip.getInputStream(it).use { input -> parseManifest(input.readBytes()) }
                }
                val entries = zip.entries()
                var count = 0
                while (entries.hasMoreElements()) {
                    val entry = entries.nextElement()
                    count++
                    require(count <= MAX_ENTRIES) { "Backup contains too many entries" }
                    val name = validateArchiveName(entry.name)
                    require(seen.add(name)) { "Duplicate archive entry: $name" }
                    if (name == MANIFEST_NAME) continue
                    val target = File(root, name).canonicalFile
                    require(target.toPath().startsWith(root.toPath())) { "Archive entry escapes staging directory" }
                    if (entry.isDirectory) {
                        require(target.isDirectory || target.mkdirs()) { "Could not create backup directory" }
                        continue
                    }
                    target.parentFile?.let { require(it.isDirectory || it.mkdirs()) { "Could not create parent directory" } }
                    zip.getInputStream(entry).buffered().use { input ->
                        target.outputStream().buffered().use { output ->
                            val buffer = ByteArray(64 * 1024)
                            while (true) {
                                val read = input.read(buffer)
                                if (read < 0) break
                                totalBytes += read
                                require(totalBytes <= maxUncompressedBytes) { "Backup exceeds extraction size limit" }
                                output.write(buffer, 0, read)
                            }
                        }
                    }
                    extracted += target
                }
                if (expectedHashes != null) {
                    val actualNames = extracted.map { root.toPath().relativize(it.toPath()).toString().replace(File.separatorChar, '/') }.toSet()
                    require(actualNames == expectedHashes.keys) { "Backup contents do not match manifest" }
                    expectedHashes.forEach { (name, hash) ->
                        val file = File(root, name)
                        require(sha256(file).equals(hash, ignoreCase = true)) { "Backup integrity check failed: $name" }
                    }
                }
            }
            return extracted
        } catch (failure: Throwable) {
            stagingDirectory.listFiles()?.forEach { it.deleteRecursively() }
            throw failure
        }
    }

    fun sha256(file: File): String {
        require(file.isFile) { "File does not exist" }
        val digest = MessageDigest.getInstance("SHA-256")
        file.inputStream().buffered().use { input ->
            val buffer = ByteArray(64 * 1024)
            while (true) {
                val count = input.read(buffer)
                if (count < 0) break
                digest.update(buffer, 0, count)
            }
        }
        return digest.digest().joinToString("") { "%02x".format(it) }
    }

    private fun parseManifest(bytes: ByteArray): Map<String, String> {
        require(bytes.size <= MAX_MANIFEST_BYTES) { "Backup manifest is too large" }
        val lines = bytes.toString(StandardCharsets.UTF_8).lineSequence().toList()
        require(lines.firstOrNull() == "AQX-BACKUP\t1") { "Unsupported backup manifest" }
        val result = linkedMapOf<String, String>()
        lines.drop(1).filter { it.isNotEmpty() }.forEach { line ->
            val fields = line.split('\t')
            require(fields.size == 2 && fields[1].matches(Regex("[0-9a-fA-F]{64}"))) { "Malformed backup manifest" }
            val decoded = try { Base64.getUrlDecoder().decode(fields[0]).toString(StandardCharsets.UTF_8) }
            catch (_: IllegalArgumentException) { throw IllegalArgumentException("Malformed manifest path") }
            val name = validateArchiveName(decoded)
            require(name != MANIFEST_NAME && result.put(name, fields[1]) == null) { "Duplicate manifest path" }
        }
        require(result.isNotEmpty()) { "Empty backup manifest" }
        return result
    }

    private fun validateArchiveName(raw: String): String {
        require(raw.isNotBlank() && '\u0000' !in raw) { "Invalid archive path" }
        val normalized = raw.replace('\\', '/')
        require(!normalized.startsWith('/') && !Regex("^[A-Za-z]:").containsMatchIn(normalized)) {
            "Absolute archive paths are not allowed"
        }
        val parts = normalized.split('/')
        require(parts.none { it.isBlank() || it == "." || it == ".." }) { "Unsafe archive path" }
        return parts.joinToString("/")
    }
}
