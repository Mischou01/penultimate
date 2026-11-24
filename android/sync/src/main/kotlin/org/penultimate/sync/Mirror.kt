package org.penultimate.sync

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.longOrNull
import kotlinx.serialization.json.put
import java.io.File
import java.security.DigestInputStream
import java.security.MessageDigest

/** Something that stops a round before it touches anything. */
class SyncError(message: String) : Exception(message)

/** What one round did. */
data class Report(var downloaded: Int = 0, var deleted: Int = 0) {
    val moved get() = downloaded + deleted
}

/**
 * Where the notebook syncs from, and what each file was when it last arrived:
 * `{"d": sha256, "m": mtime ns, "s": size, "id", "r": rev}` per relative path,
 * the shape of the desktop's `SyncState`, so the two-way mirror the phone gets
 * once it edits can take this file over as it is.
 */
class SyncState(val file: File) {
    var config: Map<String, String> = emptyMap()
    val files = HashMap<String, Entry>()
    var lastSync = 0.0
    var lastError = ""

    data class Entry(val d: String, val m: Long, val s: Long, val id: Long, val r: String)

    fun save() {
        val json = buildJsonObject {
            put("version", 1)
            put("config", JsonObject(config.mapValues { JsonPrimitive(it.value) }))
            put("files", JsonObject(files.mapValues { (_, e) ->
                buildJsonObject { put("d", e.d); put("m", e.m); put("s", e.s); put("id", e.id); put("r", e.r) }
            }))
            put("bases", JsonObject(emptyMap()))
            put("sent", JsonObject(emptyMap()))
            put("last_sync", lastSync)
            put("last_error", lastError)
        }
        file.parentFile?.mkdirs()
        val tmp = File(file.path + ".tmp")
        tmp.writeText(json.toString())
        if (!tmp.renameTo(file)) throw SyncError("Couldn't save the sync state.")
    }

    companion object {
        fun load(file: File): SyncState {
            val state = SyncState(file)
            val data = try { Json.parseToJsonElement(file.readText()) as? JsonObject } catch (e: Exception) { null } ?: return state
            if ((data["version"] as? JsonPrimitive)?.longOrNull != 1L) return state
            state.config = (data["config"] as? JsonObject)?.mapNotNull { (k, v) -> (v as? JsonPrimitive)?.contentOrNull?.let { k to it } }?.toMap().orEmpty()
            (data["files"] as? JsonObject)?.forEach { (rel, v) ->
                val o = v as? JsonObject ?: return@forEach
                fun p(k: String) = o[k] as? JsonPrimitive
                state.files[rel] = Entry(p("d")?.contentOrNull ?: "", p("m")?.longOrNull ?: 0, p("s")?.longOrNull ?: 0,
                    p("id")?.longOrNull ?: 0, p("r")?.contentOrNull ?: "")
            }
            state.lastSync = (data["last_sync"] as? JsonPrimitive)?.doubleOrNull ?: 0.0
            state.lastError = (data["last_error"] as? JsonPrimitive)?.contentOrNull ?: ""
            return state
        }
    }
}

/**
 * Makes a folder on the phone a copy of a notebook folder on a drive. Receive
 * only: the phone doesn't write notes yet, so the cloud always wins and nothing
 * is ever sent, changed or deleted there.
 *
 * Files land whole (a dot-temp, then a rename). Pages and assets come before
 * the `section.json` files that list them and `workspace.json` comes last, so a
 * notebook being read meanwhile never lists a page that isn't there yet, and a
 * first download only counts as a notebook once it is complete.
 */
object Mirror {
    const val WORKSPACE = "workspace.json"
    private const val SECTION = "section.json"
    private const val HISTORY = ".history"
    private const val TEMP_SUFFIX = ".penultimate-dl"
    private val SKIP_NAMES = setOf(".stfolder", ".stignore", ".stversions", ".DS_Store", "Thumbs.db", "desktop.ini")

    /** The desktop's `cloud_sync.skipped`: sync-client litter and the other device's own past. */
    fun skipped(rel: String): Boolean {
        val parts = rel.split("/")
        val name = parts.last()
        return parts[0] == HISTORY || name in SKIP_NAMES || name.endsWith(".tmp") || name.endsWith(TEMP_SUFFIX)
    }

    fun pull(root: File, remote: DriveFolder, state: SyncState, progress: (done: Int, total: Int) -> Unit = { _, _ -> }): Report {
        val there = remote.listing().filterKeys { !skipped(it) }
        if (WORKSPACE !in there) throw SyncError("The cloud folder holds no notebook. Nothing was changed here.")
        val here = scan(root)
        guardMassDeletion(state, there)

        val report = Report()
        val order = there.keys.sortedWith(compareBy({ rank(it) }, { it }))
        val fetch = order.filter { rel -> needs(root, rel, there.getValue(rel), state) }
        try {
            for ((n, rel) in fetch.withIndex()) {
                fetch(root, rel, there.getValue(rel), remote, state)
                report.downloaded++
                if (n % 25 == 24) state.save()
                progress(n + 1, fetch.size)
            }
        } finally {
            state.save() // a round cut off part way starts again where it stopped
        }
        for (rel in here) if (rel !in there) {
            delete(root, rel)
            state.files.remove(rel)
            report.deleted++
        }
        state.files.keys.retainAll(there.keys)
        state.lastSync = System.currentTimeMillis() / 1000.0
        state.lastError = ""
        state.save()
        return report
    }

    /** Pages and assets, then the sections that list them, then the notebook itself. */
    private fun rank(rel: String) = when {
        rel == WORKSPACE -> 2
        rel.endsWith("/$SECTION") -> 1
        else -> 0
    }

    /**
     * Most of the notebook gone from the cloud at once is an outage or a
     * half-answered listing far more often than anyone's doing.
     */
    private fun guardMassDeletion(state: SyncState, there: Map<String, RemoteFile>) {
        val known = state.files.keys.filter { !skipped(it) }
        if (known.count { it !in there } > maxOf(10, known.size / 2))
            throw SyncError("Most of the notebook seems to be missing from the cloud folder, so nothing was deleted here.")
    }

    private fun needs(root: File, rel: String, entry: RemoteFile, state: SyncState): Boolean {
        val base = state.files[rel] ?: return true
        val f = File(root, rel)
        return base.r != entry.rev || !f.isFile || stampOf(f) != base.m to base.s
    }

    private fun fetch(root: File, rel: String, entry: RemoteFile, remote: DriveFolder, state: SyncState) {
        val target = File(root, rel)
        target.parentFile.mkdirs()
        val temp = File(target.parentFile, ".${target.name}$TEMP_SUFFIX")
        try {
            remote.fetch(entry, temp)
            if (!temp.renameTo(target)) throw SyncError("Couldn't put $rel in place.")
        } finally {
            temp.delete()
        }
        val (m, s) = stampOf(target)
        state.files[rel] = SyncState.Entry(sha256(target), m, s, entry.id, entry.rev)
    }

    private fun delete(root: File, rel: String) {
        val f = File(root, rel)
        f.delete()
        var parent = f.parentFile
        while (parent != null && parent != root && parent.delete()) parent = parent.parentFile // only empty ones go
    }

    /** Every file in [root] the mirror looks after, by relative path; what a stopped round left half-written goes. */
    private fun scan(root: File): List<String> {
        if (!root.isDirectory) return emptyList()
        return root.walkTopDown()
            .onEnter { it == root || !(it.parentFile == root && it.name == HISTORY) }
            .filter { it.isFile && !(it.name.endsWith(TEMP_SUFFIX) && it.delete()) }
            .map { it.relativeTo(root).invariantSeparatorsPath }
            .filter { !skipped(it) }
            .toList()
    }

    private fun stampOf(f: File) = f.lastModified() * 1_000_000 to f.length()

    private fun sha256(f: File): String {
        val md = MessageDigest.getInstance("SHA-256")
        DigestInputStream(f.inputStream(), md).use { it.copyTo(java.io.OutputStream.nullOutputStream()) }
        return md.digest().joinToString("") { "%02x".format(it) }
    }
}
