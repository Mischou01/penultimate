package org.penultimate.format.io

import kotlinx.serialization.json.JsonObject
import org.penultimate.format.json.PyJson
import java.io.File
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.security.MessageDigest
import java.text.Normalizer

/** Names and shapes of things in a notebook folder (spec/format.md §1, §4.2, §13). */
object Folder {
    const val WORKSPACE = "workspace.json"
    const val SECTION = "section.json"
    const val AGENDA = "agenda.json"
    const val CALENDARS = "calendars.json"
    const val ASSETS = "assets"
    const val PAGE_SUFFIX = ".page"

    private val CONFLICT_MARKERS = listOf(
        ".penultimate-conflict-",
        ".sync-conflict-", // Syncthing
        " (conflicted copy", // Dropbox
        "_conflict-", // Nextcloud / ownCloud
        " (case conflict", // Dropbox
    )

    /** A file some sync client (or the desktop) parked beside the real one. */
    fun isConflictName(name: String): Boolean = CONFLICT_MARKERS.any { it in name }

    /** Every directory except `assets/` and dot-folders may hold a section. */
    fun isSectionDir(dir: File): Boolean = dir.isDirectory && dir.name != ASSETS && !dir.name.startsWith(".")

    /** The folder name a section titled [title] gets: NFKD, unsafe characters out, trimmed. */
    fun sanitizeDirName(title: String): String {
        val name = UNSAFE.replace(Normalizer.normalize(title, Normalizer.Form.NFKD), "").trim('.', ' ')
        return name.ifEmpty { "Untitled" }
    }

    private val UNSAFE = Regex("[\\u0000-\\u001f\\u007f<>:\"/\\\\|?*]")

    /** Real page files in [dir], conflict copies left out, by name. */
    fun pageFiles(dir: File): List<File> =
        dir.listFiles { f -> f.isFile && f.name.endsWith(PAGE_SUFFIX) && !isConflictName(f.name) }
            .orEmpty()
            .sortedBy { it.name }

    /** Children of [dir] sorted by name, as the desktop walks them. */
    fun children(dir: File): List<File> = dir.listFiles().orEmpty().sortedBy { it.name }

    fun sha256(bytes: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }

    fun readObject(file: File): JsonObject? = try {
        PyJson.parse(file.readText(Charsets.UTF_8)) as? JsonObject
    } catch (e: Exception) {
        null
    }

    /**
     * [text] in [file], whole or not at all (§2): a `.<name>.<random>.tmp` beside
     * it, then a rename over it.
     */
    fun writeAtomic(file: File, text: String) {
        val temp = File(file.parentFile, ".${file.name}.${java.util.UUID.randomUUID().toString().take(8)}.tmp")
        try {
            temp.outputStream().use { out ->
                out.write(text.toByteArray(Charsets.UTF_8))
                out.fd.sync()
            }
            Files.move(temp.toPath(), file.toPath(), StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE)
        } finally {
            temp.delete()
        }
    }
}

/**
 * A page's own fields, read without parsing the ink after them (§5): the bytes
 * up to the first `,"strokes":`, closed with `}`. Null for anything not in the
 * compact shape, or cut off mid-copy; the caller then reads the whole file.
 */
object PageHeader {
    private val BODY_KEY = ",\"strokes\":".toByteArray()

    fun cut(raw: ByteArray): JsonObject? {
        if (raw.isEmpty() || raw.last() != '}'.code.toByte()) return null
        val at = indexOf(raw, BODY_KEY)
        if (at < 0) return null
        return try {
            PyJson.parse(String(raw, 0, at, Charsets.UTF_8) + "}") as? JsonObject
        } catch (e: Exception) {
            null
        }
    }

    private val TEXT_KEY = ",\"text_boxes\":".toByteArray()

    /**
     * What a page holds besides its ink, the bulk of the file, which is skipped
     * unparsed. Null as [cut]. A quote inside a string is written `\"`, so the
     * key can't turn up in one.
     */
    fun afterInk(raw: ByteArray): JsonObject? {
        val ink = indexOf(raw, BODY_KEY)
        val at = if (ink < 0) -1 else indexOf(raw, TEXT_KEY, ink)
        if (at < 0) return null
        return try {
            PyJson.parse("{" + String(raw, at + 1, raw.size - at - 1, Charsets.UTF_8)) as? JsonObject
        } catch (e: Exception) {
            null
        }
    }

    private fun indexOf(haystack: ByteArray, needle: ByteArray, from: Int = 0): Int {
        outer@ for (i in from..haystack.size - needle.size) {
            for (j in needle.indices) if (haystack[i + j] != needle[j]) continue@outer
            return i
        }
        return -1
    }
}
