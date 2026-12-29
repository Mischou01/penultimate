package org.penultimate.format.io

import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import java.io.File

/**
 * The copies a sync set aside when a page changed on two devices (§13), and
 * deciding them as the desktop's history panel does (`io/sync.list_conflicts`,
 * `HistoryController.apply_version`, `discard_conflict`).
 */
object Conflicts {
    /**
     * One waiting copy of the page in [page]. [arrived] is the copy's mtime in
     * seconds; [copyDevice] and [pageDevice] last edited each, when they say.
     */
    data class Copy(val file: File, val page: File, val uid: String, val title: String, val arrived: Double,
                    val copyDevice: History.Device? = null, val pageDevice: History.Device? = null)

    /** Restoring changes everything but who the page is (`_NOT_A_RESTORES_TO_GIVE`). */
    private val KEPT = listOf("uid", "created_at")

    /**
     * Every copy whose page is still here, newest first. A copy of a page
     * deleted here has nothing to be compared with, and is left alone.
     */
    fun list(folder: File): List<Copy> {
        // Most often there are none, and the names alone say so.
        if (Folder.children(folder).none { dir -> Folder.isSectionDir(dir) && Folder.children(dir).any { Folder.isConflictName(it.name) } }) return emptyList()
        val pages = HashMap<String, Pair<File, JsonObject>>()
        val copies = ArrayList<Pair<File, JsonObject>>()
        for (dir in Folder.children(folder)) {
            if (!Folder.isSectionDir(dir)) continue
            for (f in Folder.children(dir)) {
                if (!f.isFile || !f.name.endsWith(Folder.PAGE_SUFFIX)) continue
                val header = header(f) ?: continue
                if (Folder.isConflictName(f.name)) copies += f to header
                else Py.string(header["uid"])?.let { pages.putIfAbsent(it, f to header) }
            }
        }
        return copies.mapNotNull { (f, header) ->
            val uid = Py.string(header["uid"]) ?: return@mapNotNull null
            val (page, pageHeader) = pages[uid] ?: return@mapNotNull null
            Copy(f, page, uid, Py.string(header["title"]) ?: "Untitled", f.lastModified() / 1000.0,
                History.Device.of(header["edited_on"]), History.Device.of(pageHeader["edited_on"]))
        }.sortedByDescending { it.arrived }
    }

    /** Throws the copy away; the page stays as it is. */
    fun discard(copy: Copy): Boolean = Folder.isConflictName(copy.file.name) && copy.file.delete()

    /**
     * The copy becomes the page: what the page held goes into history first
     * (a "pre-restore" snapshot, so this can be undone from the laptop too),
     * then the copy's contents replace it, the page keeping its uid and
     * creation date, and stamped as edited [now]. False when the copy can't
     * be read; nothing is touched then.
     */
    fun keep(folder: File, copy: Copy, now: Double): Boolean {
        val body = Folder.readObject(copy.file) ?: return false
        val live = Folder.readObject(copy.page) ?: return false
        if (Py.string(body["uid"]) != copy.uid || Py.string(live["uid"]) != copy.uid) return false
        History.snapshot(folder, "pre-restore", now)
        val replaced = LinkedHashMap<String, JsonElement>(body)
        for (key in KEPT) live[key]?.let { if (key in replaced) replaced[key] = it }
        if ("modified_at" in replaced) replaced["modified_at"] = Py.float(now)
        Folder.writeAtomic(copy.page, PyJson.compact(JsonObject(replaced)))
        copy.file.delete()
        return true
    }

    private fun header(f: File): JsonObject? {
        val raw = try { f.readBytes() } catch (e: java.io.IOException) { return null }
        return PageHeader.cut(raw) ?: runCatching { PyJson.parse(String(raw, Charsets.UTF_8)) as? JsonObject }.getOrNull()
    }
}
