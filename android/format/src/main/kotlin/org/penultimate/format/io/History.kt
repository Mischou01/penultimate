package org.penultimate.format.io

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import org.penultimate.format.json.fields
import java.io.File
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.zip.Deflater
import java.util.zip.DeflaterOutputStream

/**
 * Snapshots of the notebook's pages in `.history/` (§13), as the desktop takes
 * them (`io/history.snapshot`): each page file stored whole, zlib'd, under its
 * SHA-256 in `objects/ab/cdef…` (no extension, so no reader takes one for a
 * page), and a manifest in `snapshots/<yyyyMMddTHHmmss>.json` naming them.
 * The desktop's history panel reads what the phone writes. Pinned by
 * `spec/fixtures/history_snapshot.json`.
 */
object History {
    const val DIR = ".history"
    private val ID = DateTimeFormatter.ofPattern("yyyyMMdd'T'HHmmss")

    /**
     * Captures [folder] as it sits on disk, labelled [label] ("pre-restore");
     * [now] is seconds. Returns the snapshot's id, or null when nothing changed
     * since the last one.
     */
    fun snapshot(folder: File, label: String, now: Double, zone: ZoneId = ZoneId.systemDefault()): String? {
        if (!folder.isDirectory) return null
        val (pages, sections) = scan(folder)
        if (pages.isEmpty() && sections.isEmpty()) return null
        val manifest = fields {
            this["version"] = Py.int(1)
            this["created_at"] = Py.float(now)
            this["label"] = Py.str(label)
            this["workspace"] = Folder.readObject(File(folder, Folder.WORKSPACE)) ?: JsonObject(emptyMap())
            this["sections"] = JsonArray(sections)
            this["pages"] = JsonObject(pages.mapValues { (_, p) -> p.meta })
        }
        val root = File(folder, DIR)
        val snapshots = File(root, "snapshots")
        val previous = manifests(root).lastOrNull()?.let(Folder::readObject)
        if (previous != null && state(previous) == state(manifest)) return null

        File(root, "objects").mkdirs()
        snapshots.mkdirs()
        for (p in pages.values) writeObject(root, p.hash, p.raw)
        val id = (0..59).asSequence().map { idAt(now + it, zone) }.firstOrNull { !File(snapshots, "$it.json").exists() }
            ?: idAt(now + 60, zone)
        Folder.writeAtomic(File(snapshots, "$id.json"), PyJson.compact(manifest))
        return id
    }

    /** Manifests oldest first: ids are times, so name order is time order. */
    fun manifests(root: File): List<File> =
        File(root, "snapshots").listFiles { f -> f.isFile && f.name.endsWith(".json") }.orEmpty().sortedBy { it.name }

    private class Scanned(val hash: String, val raw: ByteArray, val meta: JsonObject)

    private fun scan(folder: File): Pair<Map<String, Scanned>, List<JsonObject>> {
        val pages = LinkedHashMap<String, Scanned>()
        val sections = ArrayList<JsonObject>()
        for (child in Folder.children(folder)) {
            if (!Folder.isSectionDir(child)) continue
            val section = Folder.readObject(File(child, Folder.SECTION)) ?: continue
            val sectionUid: JsonElement = section["uid"]?.takeIf(Py::truthy) ?: Py.str(child.name)
            sections += fields {
                this["uid"] = sectionUid
                this["title"] = section["title"] ?: Py.str("Untitled")
                this["hidden"] = JsonPrimitive(Py.truthy(section["hidden"]))
                this["page_order"] = when (val order = section["page_order"]) {
                    is JsonArray -> order
                    is JsonPrimitive if order.isString -> JsonArray(order.content.map { Py.str(it.toString()) })
                    else -> JsonArray(emptyList())
                }
            }
            for (file in Folder.pageFiles(child)) {
                val raw = try { file.readBytes() } catch (e: java.io.IOException) { continue }
                val page = PageHeader.cut(raw)
                    ?: runCatching { PyJson.parse(String(raw, Charsets.UTF_8)) as? JsonObject }.getOrNull()
                    ?: continue
                val uid = page["uid"]?.takeIf(Py::truthy)?.let(Py::toStr) ?: file.name.removeSuffix(Folder.PAGE_SUFFIX)
                val hash = Folder.sha256(raw)
                pages[uid] = Scanned(hash, raw, fields {
                    this["hash"] = Py.str(hash)
                    this["size"] = Py.int(raw.size.toLong())
                    this["title"] = page["title"] ?: Py.str("Untitled")
                    this["section_uid"] = sectionUid
                })
            }
        }
        return pages to sections
    }

    /** What decides whether anything changed: each page's hash, and the sections. */
    private fun state(manifest: JsonObject): Pair<Set<Pair<String, String?>>, JsonElement?> {
        val pages = (manifest["pages"] as? JsonObject).orEmpty()
        return pages.map { (uid, meta) -> uid to Py.string((meta as? JsonObject)?.get("hash")) }.toSet() to
            (manifest["sections"] ?: JsonArray(emptyList()))
    }

    private fun writeObject(root: File, hash: String, raw: ByteArray) {
        val file = File(File(root, "objects/${hash.take(2)}"), hash.drop(2))
        if (file.exists()) return
        file.parentFile.mkdirs()
        val temp = File(file.parentFile, ".${file.name}.tmp")
        try {
            DeflaterOutputStream(temp.outputStream(), Deflater(6)).use { it.write(raw) }
            Files.move(temp.toPath(), file.toPath(), StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE)
        } finally {
            temp.delete()
        }
    }

    private fun idAt(seconds: Double, zone: ZoneId): String =
        Instant.ofEpochSecond(kotlin.math.floor(seconds).toLong()).atZone(zone).format(ID)
}
