package org.penultimate.format.io

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonNull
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
    /** Labels the desktop gives its snapshots: the history list marks [BEFORE_SYNC] ones. */
    const val OPEN = "open"
    const val AUTOSAVE = "autosave"
    const val BEFORE_SYNC = "before-sync"
    const val PRE_RESTORE = "pre-restore"
    /** A page as it was before a sync merge settled a clash against it. */
    const val OVERRULED = "overruled"
    const val RETENTION_DAYS = 7
    const val MAX_BYTES = 500L * 1024 * 1024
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

    /**
     * Keeps one page's bytes as a version of it, in a snapshot of that page
     * alone (desktop `keep_page_version`): for another device's page a merge
     * settled against, which no whole-notebook snapshot here would have.
     */
    fun keepPageVersion(folder: File, raw: ByteArray, label: String, now: Double, zone: ZoneId = ZoneId.systemDefault()): String? {
        val page = PageHeader.cut(raw)
            ?: runCatching { PyJson.parse(String(raw, Charsets.UTF_8)) as? JsonObject }.getOrNull()
            ?: return null
        val uid = (page["uid"] as? JsonPrimitive)?.takeIf { it.isString }?.content ?: return null
        val root = File(folder, DIR)
        val previous = manifests(root).lastOrNull()?.let(Folder::readObject)
        val sectionUid = ((previous?.get("pages") as? JsonObject)?.get(uid) as? JsonObject)?.get("section_uid") ?: JsonNull
        val hash = Folder.sha256(raw)
        val manifest = fields {
            this["version"] = Py.int(1)
            this["created_at"] = Py.float(now)
            this["label"] = Py.str(label)
            this["workspace"] = JsonObject(emptyMap())
            this["sections"] = JsonArray(emptyList())
            this["pages"] = JsonObject(mapOf(uid to fields {
                this["hash"] = Py.str(hash)
                this["size"] = Py.int(raw.size.toLong())
                this["title"] = page["title"] ?: Py.str("Untitled")
                this["section_uid"] = sectionUid
                (page["edited_on"] as? JsonObject)?.let { this["edited_on"] = it }
            }))
        }
        val snapshots = File(root, "snapshots")
        File(root, "objects").mkdirs()
        snapshots.mkdirs()
        writeObject(root, hash, raw)
        val id = (0..59).asSequence().map { idAt(now + it, zone) }.firstOrNull { !File(snapshots, "$it.json").exists() }
            ?: idAt(now + 60, zone)
        Folder.writeAtomic(File(snapshots, "$id.json"), PyJson.compact(manifest))
        return id
    }

    /** One look a page had: a run of snapshots holding the same content, dated when it first appeared. */
    data class Version(val hash: String, val snapshotId: String, val createdAt: Double, val lastSeenAt: Double,
                       val size: Long, val title: String, val label: String, val editedOn: Device? = null)

    /** The device a version was last edited on (`edited_on`); kind is phone, tablet, laptop or desktop. */
    data class Device(val kind: String, val name: String) {
        companion object {
            val KINDS = setOf("phone", "tablet", "laptop", "desktop")

            fun of(e: JsonElement?): Device? {
                val o = e as? JsonObject ?: return null
                val kind = Py.string(o["kind"])?.takeIf { it in KINDS } ?: return null
                return Device(kind, Py.string(o["name"])?.trim().orEmpty())
            }
        }
    }

    /** A page's distinct versions, newest first (desktop `page_versions`). */
    fun versions(folder: File, uid: String): List<Version> {
        val runs = ArrayList<Version>()
        for (path in manifests(File(folder, DIR))) {
            val manifest = Folder.readObject(path) ?: continue
            val meta = (manifest["pages"] as? JsonObject)?.get(uid) as? JsonObject ?: continue
            val hash = Py.string(meta["hash"]) ?: continue
            val at = Py.toFloat(manifest["created_at"]) ?: 0.0
            val last = runs.lastOrNull()
            if (last != null && last.hash == hash) {
                // Our own page lost a merge: before-sync already held it, and
                // "overruled" is the more useful thing to say about it.
                val label = if (Py.string(manifest["label"]) == OVERRULED) OVERRULED else last.label
                runs[runs.lastIndex] = last.copy(lastSeenAt = at, label = label)
                continue
            }
            runs += Version(hash, path.name.removeSuffix(".json"), at, at, Py.toInt(meta["size"]) ?: 0,
                Py.string(meta["title"]) ?: "Untitled", Py.string(manifest["label"]).orEmpty(), Device.of(meta["edited_on"]))
        }
        return runs.asReversed()
    }

    /** The page file stored under [hash], as it was written, or null when gone or damaged. */
    fun read(folder: File, hash: String): ByteArray? = try {
        java.util.zip.InflaterInputStream(File(File(folder, "$DIR/objects/${hash.take(2)}"), hash.drop(2)).inputStream()).use { it.readBytes() }
            .takeIf { Folder.sha256(it) == hash }
    } catch (e: java.io.IOException) {
        null
    }

    /**
     * Puts the version [hash] of page [file] (uid [uid]) back, as the desktop's
     * restore does: what the page holds now goes to history first, the page
     * keeps its uid and creation time, and going back counts as an edit
     * (`modified_at` = [now]). False when that version is gone or isn't this page's.
     */
    fun restore(folder: File, file: File, uid: String, hash: String, now: Double): Boolean {
        if (versions(folder, uid).none { it.hash == hash }) return false
        val raw = read(folder, hash) ?: return false
        val body = runCatching { PyJson.parse(String(raw, Charsets.UTF_8)) as? JsonObject }.getOrNull() ?: return false
        if (Py.string(body["uid"]).let { it != null && it != uid }) return false
        val live = Folder.readObject(file)
        snapshot(folder, PRE_RESTORE, now)
        val restored = LinkedHashMap<String, JsonElement>(body)
        for (key in listOf("uid", "created_at")) live?.get(key)?.let { if (key in restored) restored[key] = it }
        if ("modified_at" in restored) restored["modified_at"] = Py.float(now)
        Folder.writeAtomic(file, PyJson.compact(JsonObject(restored)))
        return true
    }

    /** Bytes the store takes on disk. */
    fun usage(folder: File): Long = File(folder, DIR).walkTopDown().filter { it.isFile }.sumOf { it.length() }

    /** Empties the store: this device's history only, nothing syncs it. */
    fun clear(folder: File) {
        File(folder, DIR).deleteRecursively()
    }

    /**
     * Ages snapshots out past [retentionDays] and down to [maxBytes], then
     * drops objects nothing names (desktop `prune`). The newest snapshot always stays.
     */
    fun prune(folder: File, now: Double, retentionDays: Int = RETENTION_DAYS, maxBytes: Long = MAX_BYTES) {
        val root = File(folder, DIR)
        val paths = manifests(root)
        if (paths.isEmpty()) return
        if (retentionDays > 0) {
            val cutoff = now - retentionDays * 86_400.0
            for (path in paths.dropLast(1)) {
                val at = Folder.readObject(path)?.let { Py.toFloat(it["created_at"]) }
                if (at == null || at < cutoff) path.delete()
            }
        }
        sweep(root)
        while (maxBytes > 0 && usage(folder) > maxBytes) {
            val left = manifests(root)
            if (left.size <= 1 || !left[0].delete()) break
            sweep(root)
        }
    }

    /** Mark and sweep: objects no manifest names go. */
    private fun sweep(root: File) {
        val named = HashSet<String>()
        for (path in manifests(root)) {
            val pages = Folder.readObject(path)?.get("pages") as? JsonObject ?: continue
            for (meta in pages.values) Py.string((meta as? JsonObject)?.get("hash"))?.let(named::add)
        }
        val shards = File(root, "objects").listFiles { f -> f.isDirectory }.orEmpty()
        for (shard in shards) {
            for (entry in shard.listFiles().orEmpty()) {
                if (entry.isFile && !entry.name.startsWith(".") && shard.name + entry.name !in named) entry.delete()
            }
            shard.delete() // only when empty
        }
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
                    (page["edited_on"] as? JsonObject)?.let { this["edited_on"] = it }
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
