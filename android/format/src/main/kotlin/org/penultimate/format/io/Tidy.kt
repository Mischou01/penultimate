package org.penultimate.format.io

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import org.penultimate.format.json.fields
import org.penultimate.format.model.Page
import java.io.File
import java.time.LocalDate
import java.time.format.TextStyle
import java.util.Locale
import java.util.UUID

/**
 * Pages and sections made, renamed, moved, duplicated, deleted and restored,
 * written as the desktop writes them: its model operations (`Notebook`,
 * `Section`), `file_io`, `io/trash.py` and `TrashController.restore`, each
 * followed by the metadata checkpoint autosave makes. Pinned by
 * `spec/fixtures/tidy_edits.json`.
 *
 * One deliberate difference: a renamed section keeps its folder (the desktop
 * moves it), so a rename does not send every page of it through sync again.
 * The desktop finds a section by the uid inside its folder either way.
 */
class Tidy(
    private val dir: File,
    private val now: Double,
    /** Stamped as `edited_on` on pages this makes. */
    private val device: JsonObject?,
    private val newUid: () -> String = { UUID.randomUUID().toString().replace("-", "").take(12) },
) {
    private class Sec(
        val fields: LinkedHashMap<String, JsonElement>,
        var dir: File?,
        val pages: MutableList<String>,
        /** The pages it held as read: what the desktop's baseline knows about. */
        val held: Set<String>,
    ) {
        val uid: String get() = Py.string(fields["uid"]) ?: Py.toStr(fields.getValue("uid"))
        val title: String get() = Py.string(fields["title"]) ?: "Untitled Section"
        var parentUid: String?
            get() = fields["parent_uid"].takeIf { it != JsonNull }?.let { Py.string(it) ?: Py.toStr(it) }
            set(value) { fields["parent_uid"] = value?.let(Py::str) ?: JsonNull }

        fun touch(now: Double) { fields["modified_at"] = Py.float(now) }
    }

    private val notebook = NotebookReader.read(dir)
    private val refs = notebook.sections.flatMap { it.pages }.associateBy { it.uid }
    private val workspace = LinkedHashMap<String, JsonElement>(notebook.json)
    private val sections: MutableList<Sec> = notebook.sections.mapTo(mutableListOf()) { s ->
        Sec(LinkedHashMap(s.json), s.dir, s.pages.mapTo(mutableListOf()) { it.uid }, s.pages.mapTo(HashSet()) { it.uid })
    }

    private fun section(uid: String) = sections.firstOrNull { it.uid == uid }
    private fun owner(pageUid: String) = sections.firstOrNull { pageUid in it.pages }
    private fun touch() { workspace["modified_at"] = Py.float(now) }

    // ── Pages ────────────────────────────────────────────────────────

    /** `_on_page_renamed`: the title and the stamp, written in place. */
    fun renamePage(pageUid: String, title: String) {
        val file = refs.getValue(pageUid).file
        val page = LinkedHashMap(Folder.readObject(file) ?: return)
        page["title"] = Py.str(title)
        page["modified_at"] = Py.float(now)
        Folder.writeAtomic(file, PyJson.compact(JsonObject(page)))
        touch()
        checkpoint()
    }

    /**
     * `_on_new_page`: from the section's template (its own, else its
     * parent's), or a plain A4 column. Returns the new page's uid.
     */
    fun newPage(sectionUid: String, today: LocalDate): String {
        val sec = section(sectionUid) ?: error("no section $sectionUid")
        val n = sec.pages.size + 1
        val title = "Page $n"
        val uid = newUid()
        val template = templateFor(sec)
        val body = if (template != null) {
            val fill = { text: String -> fillIn(text, today, sec.title, n) }
            val page = template["page"] as? JsonObject ?: JsonObject(emptyMap())
            val boxes = (page["text_boxes"] as? JsonArray)?.map { box ->
                val html = (box as? JsonObject)?.get("html")
                if (html is JsonPrimitive && html.isString) JsonObject(box + ("html" to Py.str(fill(html.content)))) else box
            }
            val own = Py.string(template["title"])?.takeIf { it.isNotEmpty() }
            JsonObject(page + listOfNotNull(boxes?.let { "text_boxes" to JsonArray(it) }) +
                listOf("uid" to Py.str(uid), "title" to Py.str(own?.let(fill) ?: title)))
        } else {
            fields {
                this["uid"] = Py.str(uid)
                this["title"] = Py.str(title)
                this["layout"] = Py.str("a4_infinite")
                this["background"] = Py.str("dot_grid")
            }
        }
        return addPage(sectionUid, Page.read(body).with("created_at" to Py.float(now)).stamped(now, device))
    }

    /** A new page holding what was captured ([org.penultimate.format.model.Capture]), last in the section. Returns its uid. */
    fun capture(sectionUid: String, title: String, parts: List<org.penultimate.format.model.Capture.Part>): String =
        addPage(sectionUid, org.penultimate.format.model.Capture.page(newUid(), title, now, device, parts))

    /** A fresh uid, as this tidy-up makes them. */
    fun uid(): String = newUid()

    /** [page], made elsewhere (a [org.penultimate.format.model.Capture]), last in the section. Returns its uid. */
    fun addPage(sectionUid: String, page: Page): String {
        val sec = section(sectionUid) ?: error("no section $sectionUid")
        writePage(sec, page)
        sec.pages += page.uid
        sec.touch(now)
        touch()
        checkpoint()
        return page.uid
    }

    /** `Notebook.duplicate_page`: "<title> Copy", last in the same section. Returns its uid. */
    fun duplicatePage(pageUid: String): String {
        val sec = owner(pageUid) ?: error("no page $pageUid")
        val original = refs.getValue(pageUid).load()
        val uid = newUid()
        val copy = original.with(
            "uid" to Py.str(uid),
            "title" to Py.str("${original.title} Copy"),
            "created_at" to Py.float(now),
        ).stamped(now, device)
        writePage(sec, copy)
        sec.pages += uid
        sec.touch(now)
        touch()
        checkpoint()
        return uid
    }

    /**
     * `Notebook.move_page_to_section`: ahead of the page now at [index] in the
     * target ( -1 or past the end = last). Within one section this reorders.
     */
    fun movePage(pageUid: String, targetUid: String, index: Int) {
        val target = section(targetUid) ?: return
        val source = owner(pageUid) ?: return
        val from = source.pages.indexOf(pageUid)
        var at = if (index < 0 || index > target.pages.size) target.pages.size else index
        if (source === target) {
            if (at == from || at == from + 1) return
            if (at > from) at -= 1
        }
        source.pages.removeAt(from)
        target.pages.add(at, pageUid)
        source.touch(now)
        target.touch(now)
        touch()
        if (source !== target) {
            val file = refs.getValue(pageUid).file
            val into = sectionDir(target).apply { mkdirs() }
            file.renameTo(File(into, file.name))
        }
        checkpoint()
    }

    /** `delete_page_file`: into `.trash/` with where it was, then gone. */
    fun deletePage(pageUid: String) {
        val sec = owner(pageUid) ?: return
        val file = refs.getValue(pageUid).file
        sec.pages.remove(pageUid)
        sec.touch(now)
        touch()
        if (file.isFile) {
            val page = Folder.readObject(file)
            if (page != null) {
                val order = (Folder.readObject(File(file.parentFile, Folder.SECTION))?.get("page_order") as? JsonArray)
                val at = order?.indexOfFirst { Py.string(it) == pageUid }?.takeIf { it >= 0 }
                writeEntry(fields {
                    this["version"] = Py.int(1)
                    this["kind"] = Py.str("page")
                    this["uid"] = Py.str(Py.string(page["uid"])?.takeIf { it.isNotEmpty() } ?: file.name.removeSuffix(Folder.PAGE_SUFFIX))
                    this["title"] = page["title"] ?: Py.str("Untitled")
                    this["deleted_at"] = Py.float(now)
                    this["section_uid"] = Py.str(sec.uid)
                    this["section_title"] = Py.str(sec.title)
                    this["page_index"] = at?.let { Py.int(it.toLong()) } ?: JsonNull
                    this["page"] = page
                })
            }
            file.delete()
        }
        checkpoint()
    }

    // ── Sections ─────────────────────────────────────────────────────

    /** `_on_new_section` / `_on_new_subsection`: "Section N" or "Subsection N". Returns its uid. */
    fun newSection(parentUid: String?): String {
        val title = if (parentUid == null) "Section ${sections.size + 1}"
        else "Subsection ${sections.count { it.parentUid == parentUid } + 1}"
        val uid = newUid()
        val sec = Sec(
            linkedMapOf(
                "uid" to Py.str(uid), "title" to Py.str(title),
                "created_at" to Py.float(now), "modified_at" to Py.float(now),
                "hidden" to Py.bool(false), "parent_uid" to JsonNull, "default_template" to Py.str(""),
            ),
            null, mutableListOf(), emptySet(),
        )
        sections += sec
        touch()
        if (parentUid != null) place(sec, parentUid, null)
        checkpoint()
        return uid
    }

    /** A section, with all inside it, put into [parentUid] (null: the top level) ahead of [beforeUid], or last there. */
    fun moveSection(sectionUid: String, parentUid: String?, beforeUid: String?) {
        val sec = section(sectionUid) ?: return
        if (parentUid != null && (section(parentUid) == null || subtree(sectionUid).any { it.uid == parentUid })) return
        place(sec, parentUid, beforeUid)
        checkpoint()
    }

    /** `Notebook.move_section`. */
    private fun place(sec: Sec, parentUid: String?, beforeUid: String?) {
        val moving = subtree(sec.uid)
        val rest = sections.filter { it !in moving }
        var index = rest.indexOfFirst { it.uid == beforeUid && it.parentUid == parentUid }
        if (index < 0 && parentUid == null) index = rest.size
        else if (index < 0) {
            index = rest.indexOfFirst { it.uid == parentUid }.takeIf { it >= 0 } ?: (rest.size - 1)
            val inside = mutableSetOf(parentUid)
            while (index + 1 < rest.size && rest[index + 1].parentUid in inside) {
                index += 1
                inside += rest[index].uid
            }
            index += 1
        }
        val placed = rest.subList(0, index) + moving + rest.subList(index, rest.size)
        if (sec.parentUid == parentUid && placed == sections) return
        sections.clear()
        sections += placed
        sec.parentUid = parentUid
        sec.touch(now)
        touch()
    }

    /** The section's title; its folder stays where it is (see the class note). */
    fun renameSection(sectionUid: String, title: String) {
        val sec = section(sectionUid) ?: return
        sec.fields["title"] = Py.str(title)
        touch()
        checkpoint()
    }

    /** `_on_delete_section_requested`: the section and all inside it into `.trash/`, outermost first. */
    fun deleteSection(sectionUid: String) {
        val doomed = subtree(sectionUid)
        if (doomed.isEmpty()) return
        sections.removeAll(doomed.toSet())
        touch()
        for (sec in doomed) {
            val dirs = sectionDirs(sec)
            if (dirs.isEmpty()) continue
            trashSection(dirs)
            dirs.forEach { it.deleteRecursively() }
        }
        checkpoint()
    }

    /** `Notebook.section_subtree`: parents before children. */
    private fun subtree(uid: String): List<Sec> {
        val root = section(uid) ?: return emptyList()
        val byParent = sections.groupBy { it.parentUid }
        val out = mutableListOf<Sec>()
        fun walk(s: Sec) {
            if (s in out) return
            out += s
            byParent[s.uid].orEmpty().forEach(::walk)
        }
        walk(root)
        return out
    }

    /** `trash_section`: one entry for a section's metadata and every page its folders hold. */
    private fun trashSection(dirs: List<File>) {
        var meta: LinkedHashMap<String, JsonElement>? = null
        val newest = LinkedHashMap<String, Pair<Long, JsonObject>>()
        for (d in dirs) {
            val m = Folder.readObject(File(d, Folder.SECTION)) ?: continue
            if (meta == null) meta = LinkedHashMap(m)
            for (file in Folder.pageFiles(d)) {
                val page = Folder.readObject(file) ?: continue
                val uid = Py.string(page["uid"])?.takeIf { it.isNotEmpty() } ?: file.name.removeSuffix(Folder.PAGE_SUFFIX)
                val stamp = file.lastModified()
                val seen = newest[uid]
                if (seen == null || stamp > seen.first) newest[uid] = stamp to page
            }
        }
        val section = meta ?: return
        val order = (section["page_order"] as? JsonArray).orEmpty().mapNotNull { Py.string(it) }
        section["page_order"] = JsonArray((order.filter { it in newest } + newest.keys.filter { it !in order }).map(Py::str))
        writeEntry(fields {
            this["version"] = Py.int(1)
            this["kind"] = Py.str("section")
            this["uid"] = section["uid"]?.takeIf { Py.truthy(it) } ?: Py.str(dirs[0].name)
            this["title"] = section["title"] ?: Py.str("Untitled")
            this["deleted_at"] = Py.float(now)
            this["section"] = JsonObject(section)
            this["pages"] = JsonArray(newest.values.map { it.second })
        })
    }

    // ── Recently deleted ─────────────────────────────────────────────

    /**
     * `TrashController.restore`: a page back where it was (or into a section
     * named after it), a section back at the end. False when the entry is gone
     * or unreadable, or the section is already back; the entry then stays.
     */
    fun restore(entryUid: String): Boolean {
        val file = File(File(dir, Trash.DIR), "$entryUid.json")
        val entry = Folder.readObject(file) ?: return false
        val ok = if (Py.string(entry["kind"]) == "section") restoreSection(entry) else restorePage(entry)
        if (!ok) return false
        file.delete()
        checkpoint()
        return true
    }

    private fun restorePage(entry: JsonObject): Boolean {
        val body = entry["page"] as? JsonObject ?: return false
        val page = try { Page.read(body) } catch (e: Exception) { return false }
        val origin = Py.string(entry["section_uid"])?.takeIf { it.isNotEmpty() }?.let(::section)
        val sec = origin ?: run {
            val title = Py.string(entry["section_title"])?.takeIf { it.isNotEmpty() } ?: "Recovered"
            sections.firstOrNull { it.title == title } ?: Sec(
                linkedMapOf(
                    "uid" to Py.str(newUid()), "title" to Py.str(title),
                    "created_at" to Py.float(now), "modified_at" to Py.float(now),
                    "hidden" to Py.bool(false), "parent_uid" to JsonNull, "default_template" to Py.str(""),
                ),
                null, mutableListOf(), emptySet(),
            ).also { sections += it; touch() }
        }
        if (page.uid !in sec.pages) {
            val index = (entry["page_index"] as? JsonPrimitive)?.takeIf { !it.isString && it.content.all(Char::isDigit) }?.content?.toIntOrNull()
            if (index != null && index <= sec.pages.size) sec.pages.add(index, page.uid) else sec.pages += page.uid
            sec.touch(now)
        }
        touch()
        writePage(sec, page)
        return true
    }

    private fun restoreSection(entry: JsonObject): Boolean {
        val meta = entry["section"] as? JsonObject ?: return false
        val uid = meta["uid"]?.let { Py.string(it) ?: Py.toStr(it) } ?: return false
        if (section(uid) != null) return false
        val bodies = LinkedHashMap<String, Page>()
        for (p in (entry["pages"] as? JsonArray).orEmpty()) {
            val page = try { Page.read(p as JsonObject) } catch (e: Exception) { continue }
            bodies[page.uid] = page
        }
        val order = (meta["page_order"] as? JsonArray).orEmpty().mapNotNull { Py.string(it) }.filter { it in bodies }
        val sec = Sec(
            linkedMapOf(
                "uid" to meta.getValue("uid"),
                "title" to (meta["title"] ?: Py.str("Untitled Section")),
                "created_at" to (meta["created_at"] ?: Py.float(0.0)),
                "modified_at" to (meta["modified_at"] ?: Py.float(0.0)),
                "hidden" to Py.bool(Py.truthy(meta["hidden"])),
                "parent_uid" to (meta["parent_uid"]?.takeIf { Py.truthy(it) } ?: JsonNull),
                "default_template" to Py.str(meta["default_template"]?.takeIf { Py.truthy(it) }?.let { Py.string(it) ?: Py.toStr(it) } ?: ""),
            ),
            null, order.toMutableList(), emptySet(),
        )
        sections += sec
        touch()
        if (sec.parentUid != null && section(sec.parentUid!!) == null) sec.parentUid = null
        for (pageUid in order) writePage(sec, bodies.getValue(pageUid))
        return true
    }

    /** Forget a deleted page or section for good. */
    fun discard(entryUid: String) {
        File(File(dir, Trash.DIR), "$entryUid.json").delete()
    }

    // ── Files ────────────────────────────────────────────────────────

    private fun writePage(sec: Sec, page: Page) {
        val into = sectionDir(sec).apply { mkdirs() }
        Folder.writeAtomic(File(into, page.uid + Folder.PAGE_SUFFIX), PyJson.compact(page.toJson()))
    }

    private fun writeEntry(entry: JsonObject) {
        val uid = Py.string(entry["uid"]) ?: Py.toStr(entry.getValue("uid"))
        Folder.writeAtomic(File(File(dir, Trash.DIR).apply { mkdirs() }, "$uid.json"), PyJson.compact(entry))
    }

    /** `_resolve_section_dir_name`: the folder holding its uid, else its title, `-2`… past other sections'. */
    private fun sectionDir(sec: Sec): File {
        sec.dir?.let { return it }
        val holding = Folder.children(dir).firstOrNull { Folder.isSectionDir(it) && sectionUidIn(it) == sec.uid }
        val found = holding ?: run {
            val base = Folder.sanitizeDirName(sec.title)
            var candidate = base
            var counter = 1
            while (true) {
                val path = File(dir, candidate)
                if (!path.exists()) break
                val owner = sectionUidIn(path)
                if (owner == null || owner == sec.uid) break
                counter += 1
                candidate = "$base-$counter"
            }
            File(dir, candidate)
        }
        return found.also { sec.dir = it }
    }

    /** `section_dirs_for`: its folder first, then any other carrying its uid. */
    private fun sectionDirs(sec: Sec): List<File> {
        val primary = sectionDir(sec)
        return listOfNotNull(primary.takeIf { it.isDirectory }) +
            Folder.children(dir).filter { it != primary && Folder.isSectionDir(it) && sectionUidIn(it) == sec.uid }
    }

    private fun sectionUidIn(d: File): String? =
        Folder.readObject(File(d, Folder.SECTION))?.get("uid")?.let { Py.string(it) ?: Py.toStr(it) }

    /** `save_workspace_metadata_checkpoint`: every metadata file merged with what we hold, written if it changed. */
    private fun checkpoint() {
        val ours = fields {
            this["version"] = Py.int(4)
            putAll(workspace)
            this["section_order"] = JsonArray(sections.map { Py.str(it.uid) })
        }
        reconcile(File(dir, Folder.WORKSPACE), ours) { it }
        for (sec in sections) {
            val folder = sectionDir(sec).apply { mkdirs() }
            val payload = JsonObject(sec.fields + ("page_order" to JsonArray(sec.pages.map(Py::str))))
            reconcile(File(folder, Folder.SECTION), payload) { theirs ->
                // `_held_baseline`: pages listed but not here were never ours to drop.
                val order = theirs["page_order"] as? JsonArray
                if (order == null) theirs else JsonObject(theirs + ("page_order" to JsonArray(order.filter { Py.string(it) in sec.held })))
            }
        }
    }

    private fun reconcile(file: File, ours: JsonObject, baseline: (JsonObject) -> JsonObject) {
        val theirs = Folder.readObject(file)
        val merged = MetadataMerge.merge(theirs?.let(baseline), ours, theirs)
        if (theirs == null || !MetadataMerge.pyEq(merged, theirs)) {
            Folder.writeAtomic(file, PyJson.indented(merged, 2))
        }
    }

    // ── Templates ────────────────────────────────────────────────────

    /** `Notebook.template_for_section` + `find_template`. */
    private fun templateFor(start: Sec): JsonObject? {
        var sec: Sec? = start
        val seen = HashSet<String>()
        while (sec != null && seen.add(sec.uid)) {
            val chosen = Py.string(sec.fields["default_template"]).orEmpty()
            if (chosen.isNotEmpty()) {
                if (chosen == "none") return null
                return Folder.readObject(File(File(dir, TEMPLATES), "$chosen.json"))
                    ?.takeIf { it["page"] is JsonObject && it["name"] != null }
            }
            sec = sec.parentUid?.let(::section)
        }
        return null
    }

    companion object {
        const val TEMPLATES = ".templates"
        private val FILL_IN = Regex("""\{\{\s*(date|weekday|section|n)\s*\}\}""")

        /** `FillIns.expand`, with the C locale's English names as the desktop writes them. */
        fun fillIn(text: String, day: LocalDate, section: String, n: Int): String = FILL_IN.replace(text) { m ->
            when (m.groupValues[1]) {
                "date" -> "${day.dayOfMonth} ${day.month.getDisplayName(TextStyle.SHORT, Locale.ENGLISH)} ${day.year}"
                "weekday" -> day.dayOfWeek.getDisplayName(TextStyle.FULL, Locale.ENGLISH)
                "section" -> section
                else -> n.toString()
            }
        }
    }
}

/** What `.trash/` holds, listed from each entry's header (`io/trash.py:list_entries`). */
object Trash {
    const val DIR = ".trash"
    private val BODY_KEYS = listOf(",\"page\":", ",\"pages\":").map { it.toByteArray() }

    class Entry(val uid: String, val isSection: Boolean, val title: String, val deletedAt: Double, val sectionTitle: String?, val pageCount: Int?)

    /** Newest first. */
    fun list(notebook: File): List<Entry> = File(notebook, DIR).listFiles { f -> f.name.endsWith(".json") }.orEmpty()
        .mapNotNull { header(it) }
        .mapNotNull { e ->
            val uid = e["uid"]?.let { Py.string(it) ?: Py.toStr(it) } ?: return@mapNotNull null
            val section = Py.string(e["kind"]) == "section"
            Entry(
                uid, section, Py.string(e["title"]) ?: "Untitled", Py.toFloat(e["deleted_at"]) ?: 0.0,
                Py.string(e["section_title"]),
                if (!section) 1 else ((e["section"] as? JsonObject)?.get("page_order") as? JsonArray)?.size,
            )
        }
        .sortedByDescending { it.deletedAt }

    private fun header(file: File): JsonObject? {
        val raw = try { file.readBytes() } catch (e: Exception) { return null }
        val at = BODY_KEYS.map { indexOf(raw, it) }.filter { it >= 0 }.minOrNull()
        if (at != null) {
            try {
                return PyJson.parse(String(raw, 0, at, Charsets.UTF_8) + "}") as? JsonObject
            } catch (e: Exception) { /* not in the compact shape: read it whole */ }
        }
        return try { PyJson.parse(String(raw, Charsets.UTF_8)) as? JsonObject } catch (e: Exception) { null }
    }

    private fun indexOf(haystack: ByteArray, needle: ByteArray): Int {
        outer@ for (i in 0..haystack.size - needle.size) {
            for (j in needle.indices) if (haystack[i + j] != needle[j]) continue@outer
            return i
        }
        return -1
    }
}
