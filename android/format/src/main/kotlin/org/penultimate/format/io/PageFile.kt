package org.penultimate.format.io

import kotlinx.serialization.json.JsonObject
import org.penultimate.format.json.PyJson
import org.penultimate.format.model.Page
import java.io.File
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/**
 * One page opened to be changed: read whole with the digest of the bytes it
 * came from, and written back as the desktop's `save_page` writes it.
 */
object PageFile {
    class Loaded(val page: Page, val digest: String)

    /** [digest] is what is on disk now; [conflict] where another device's copy was parked, if one was; [merged] when it went in with ours instead. */
    class Saved(val digest: String, val conflict: File?, val merged: Boolean = false)

    fun load(file: File): Loaded {
        val raw = file.readBytes()
        return Loaded(Page.read(PyJson.parse(String(raw, Charsets.UTF_8)) as JsonObject), Folder.sha256(raw))
    }

    /**
     * Writes [page] to [file]. When the file is no longer the one read or last
     * written ([known] digest), a sync brought another device's version in
     * meanwhile: [merge] makes one page of it and ours, given its bytes. Where
     * it can't (null), that version is parked beside the page as a conflict
     * copy first, and ours keeps the name (`_guard_page_file`).
     */
    fun save(file: File, page: Page, known: String, now: Instant = Instant.now(), zone: ZoneId = ZoneId.systemDefault(),
             merge: (ByteArray) -> JsonObject? = { null }): Saved {
        val theirs = if (file.isFile) file.readBytes().takeIf { Folder.sha256(it) != known } else null
        val merged = theirs?.let { runCatching { merge(it) }.getOrNull() }
        val conflict = if (theirs != null && merged == null) stash(file, now, zone) else null
        val text = PyJson.compact(merged ?: page.toJson())
        Folder.writeAtomic(file, text)
        return Saved(Folder.sha256(text.toByteArray(Charsets.UTF_8)), conflict, merged != null)
    }

    private val STAMP = DateTimeFormatter.ofPattern("yyyyMMdd-HHmmss")

    /** `sync.stash_conflict`: `<uid>.penultimate-conflict-<yyyyMMdd-HHmmss>[-n].page`, beside the page. */
    fun stash(file: File, now: Instant, zone: ZoneId): File? {
        val base = file.name.removeSuffix(Folder.PAGE_SUFFIX)
        val stamp = now.atZone(zone).format(STAMP)
        var target = File(file.parentFile, "$base$CONFLICT_MARKER$stamp${Folder.PAGE_SUFFIX}")
        var suffix = 1
        while (target.exists()) target = File(file.parentFile, "$base$CONFLICT_MARKER$stamp-${suffix++}${Folder.PAGE_SUFFIX}")
        return target.takeIf { file.renameTo(it) }
    }

    const val CONFLICT_MARKER = ".penultimate-conflict-"
}
