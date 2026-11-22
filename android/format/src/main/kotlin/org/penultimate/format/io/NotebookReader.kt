package org.penultimate.format.io

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import org.penultimate.format.json.fields
import org.penultimate.format.model.Page
import java.io.File
import java.io.FileNotFoundException

/** A page as listed: its header, and where to read the rest from. */
class PageRef(val file: File, val header: Page, val digest: String, val mtime: Long) {
    val uid: String get() = header.uid

    /** The whole page, read now. */
    fun load(): Page = Page.read(PyJson.parse(file.readText(Charsets.UTF_8)) as JsonObject)
}

/** A section as the desktop reads it (§4). [json] holds its fields in the desktop's order. */
class Section internal constructor(
    private val fields: LinkedHashMap<String, JsonElement>,
    /** The folder its metadata came from; null for a recovered section. */
    val dir: File?,
    val pages: List<PageRef>,
) {
    val json: JsonObject get() = JsonObject(fields)
    val uid: String get() = key(fields["uid"]!!)
    val title: String get() = Py.string(fields["title"]) ?: "Untitled Section"
    val hidden: Boolean get() = Py.truthy(fields["hidden"])
    val parentUid: String? get() = fields["parent_uid"].takeIf { it != JsonNull }?.let { key(it) }

    internal fun clearParent() {
        fields["parent_uid"] = JsonNull
    }
}

class Notebook internal constructor(val dir: File, val json: JsonObject, val sections: List<Section>) {
    val uid: String get() = Py.string(json["uid"]) ?: ""
    val title: String get() = Py.string(json["title"]) ?: "Untitled"
}

/** A dictionary key the way Python would use one: strings as they are, other values by their text. */
private fun key(value: JsonElement): String = Py.string(value) ?: Py.toStr(value)

/**
 * Reads a notebook folder the way the desktop's `load_workspace` does, pages as
 * headers only. Read-only: unlike the desktop it never renames a legacy folder.
 */
object NotebookReader {
    private class Group(var sec: JsonObject, var dir: File?) {
        val pages = LinkedHashMap<String, PageRef>()
    }

    fun read(dir: File): Notebook {
        val workspace = Folder.readObject(File(dir, Folder.WORKSPACE))
            ?: throw FileNotFoundException("not a notebook: no readable ${Folder.WORKSPACE} in $dir")

        val groups = LinkedHashMap<String, Group>()
        val pageOwners = HashMap<String, MutableList<String>>()
        val dirOwner = HashMap<String, String>()
        val sectionDirs = Folder.children(dir).filter { Folder.isSectionDir(it) }

        for (child in sectionDirs) {
            val sec = File(child, Folder.SECTION).takeIf { it.isFile }?.let { Folder.readObject(it) } ?: continue
            val uid = sec["uid"]?.takeIf { Py.truthy(it) }?.let { key(it) } ?: child.name
            val canonical = child.name == Folder.sanitizeDirName(Py.string(sec["title"]) ?: "")
            val group = groups[uid]
            if (group == null) {
                groups[uid] = Group(sec, child)
            } else if (canonical) {
                // The folder named after the title speaks for the section.
                group.sec = sec
                group.dir = child
            }
            dirOwner[child.name] = uid
            for (pageUid in strings(sec["page_order"])) {
                val owners = pageOwners.getOrPut(pageUid) { mutableListOf() }
                if (uid !in owners) owners += uid
            }
        }

        val titleToGroup = groups.entries.associate { (key, g) ->
            Folder.sanitizeDirName(Py.string(g.sec["title"]) ?: "") to key
        }

        fun recovered(base: String): String {
            val key = "__recovered__:$base"
            groups.getOrPut(key) {
                Group(fields { this["uid"] = Py.str(key); this["title"] = Py.str(base.ifEmpty { "Recovered" }) }, null)
            }
            return key
        }

        for (child in sectionDirs) {
            for (file in Folder.pageFiles(child)) {
                val raw = try { file.readBytes() } catch (e: Exception) { continue }
                val page = PageHeader.cut(raw) ?: try {
                    PyJson.parse(String(raw, Charsets.UTF_8)) as? JsonObject
                } catch (e: Exception) {
                    null
                } ?: continue
                val pageUid = Py.string(page["uid"]) ?: ""
                // Listed by two sections, a page belongs to the one whose folder holds it.
                val owners = pageOwners[pageUid].orEmpty()
                val here = dirOwner[child.name]
                val key = (if (here in owners) here else owners.firstOrNull() ?: here)
                    ?: titleToGroup[Folder.sanitizeDirName(stripSuffix(child.name))]
                    ?: recovered(stripSuffix(child.name))
                val store = groups.getValue(key).pages
                val mtime = file.lastModified()
                val previous = store[pageUid]
                if (previous == null || mtime >= previous.mtime) {
                    store[pageUid] = PageRef(file, Page.read(page, withContent = false), Folder.sha256(raw), mtime)
                }
            }
        }

        val order = LinkedHashSet<String>()
        for (uid in strings(workspace["section_order"])) if (uid in groups) order += uid
        order += groups.keys

        val sections = order.map { key ->
            val group = groups.getValue(key)
            val sec = group.sec
            val listed = strings(sec["page_order"]).filter { it in group.pages }.distinct()
            val rest = group.pages.keys.filter { it !in listed }.sortedBy { group.pages.getValue(it).file.name }
            Section(
                linkedMapOf(
                    "uid" to (sec["uid"] ?: Py.str(key)),
                    "title" to (sec["title"] ?: Py.str("Untitled Section")),
                    "created_at" to (sec["created_at"] ?: Py.float(0.0)),
                    "modified_at" to (sec["modified_at"] ?: Py.float(0.0)),
                    "hidden" to Py.bool(Py.truthy(sec["hidden"])),
                    "parent_uid" to (sec["parent_uid"]?.takeIf { Py.truthy(it) } ?: JsonNull),
                    "default_template" to Py.str(sec["default_template"]?.takeIf { Py.truthy(it) }?.let { Py.toStr(it) } ?: ""),
                ),
                group.dir,
                (listed + rest).map { group.pages.getValue(it) },
            )
        }
        normalizeParents(sections)

        val json = fields {
            this["uid"] = workspace["uid"] ?: Py.str("")
            this["title"] = workspace["title"] ?: Py.str("Untitled")
            this["created_at"] = workspace["created_at"] ?: Py.float(0.0)
            this["modified_at"] = workspace["modified_at"] ?: Py.float(0.0)
        }
        return Notebook(dir, json, sections)
    }

    /**
     * Cut each broken parent link where it breaks (`Notebook.normalize_section_parents`):
     * a missing parent sends only that section to the top level, and a cycle
     * sends back its member first in section order.
     */
    private fun normalizeParents(sections: List<Section>) {
        val byUid = sections.associateBy { it.uid }
        val order = sections.withIndex().associate { (i, s) -> s.uid to i }
        for (section in sections) {
            val path = mutableListOf(section.uid)
            while (true) {
                val last = byUid.getValue(path.last())
                val parentUid = last.parentUid ?: break
                when {
                    parentUid !in byUid -> last.clearParent()
                    parentUid in path -> {
                        val cycle = path.subList(path.indexOf(parentUid), path.size)
                        byUid.getValue(cycle.minBy { order.getValue(it) }).clearParent()
                    }
                    else -> {
                        path += parentUid
                        continue
                    }
                }
                break
            }
        }
    }

    private fun strings(value: JsonElement?): List<String> =
        (value as? JsonArray).orEmpty().mapNotNull { Py.string(it) }

    private fun stripSuffix(name: String) = name.replace(Regex("-\\d+$"), "")
}
