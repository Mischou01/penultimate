package org.penultimate.sync

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.longOrNull
import kotlinx.serialization.json.put
import java.io.File

/** Something that stops a round before it touches anything. */
class SyncError(message: String) : Exception(message)

/** What one round did. */
data class Report(
    var uploaded: Int = 0,
    var downloaded: Int = 0,
    var deletedHere: Int = 0,
    var deletedThere: Int = 0,
    var conflicts: Int = 0,
    /** Pages changed on both sides whose edits were folded together here. */
    var merged: Int = 0,
    /** Files left for the next round: changed under us mid-sync. */
    val deferred: MutableList<String> = mutableListOf(),
    /** Merged pages where a clash went against a side, whose page was kept in history. */
    val overruled: MutableList<String> = mutableListOf(),
) {
    val moved get() = uploaded + downloaded + deletedHere + deletedThere
}

/**
 * Where the notebook syncs to, and the last state both sides agreed on, in the
 * shape of the desktop's `cloud_sync.SyncState`. Per device, never in the
 * notebook folder: it describes this copy of the folder.
 */
class SyncState(val file: File) {
    var config: Map<String, String> = emptyMap()
    /** Per relative path: `{"d": sha256, "m": mtime ns, "s": size, "id", "r": rev}`. */
    val files = HashMap<String, Entry>()
    /** The last agreed text of each merged file: the base a three-way merge needs. */
    val bases = HashMap<String, String>()
    /** Uploads that went out without being agreed on, so finding them in the cloud reads as ours. */
    val sent = HashMap<String, Sent>()
    var lastSync = 0.0
    var lastError = ""
    /** The link was taken back: a round still running on it stops, and must not write it to disk again. */
    @Volatile var retired = false

    data class Entry(val d: String?, val m: Long, val s: Long, val id: String, val r: String)
    data class Sent(val d: String?, var r: String?)

    fun forget(rel: String) {
        files.remove(rel)
        bases.remove(rel)
        sent.remove(rel)
    }

    /**
     * Where the last agreed copy of each page is kept, named by its digest:
     * files rather than [bases], as pages are too big to rewrite into this
     * state on every save of it.
     */
    val pageBases get() = File(file.parentFile, file.nameWithoutExtension + ".bases")

    fun keepPageBase(rel: String, path: File) {
        val name = files[rel]?.d ?: return
        val target = File(pageBases, name)
        if (target.exists()) return
        pageBases.mkdirs()
        val tmp = File(pageBases, "$name.tmp")
        path.copyTo(tmp, overwrite = true)
        if (!tmp.renameTo(target)) tmp.delete()
    }

    fun hasPageBase(rel: String) = files[rel]?.d?.let { File(pageBases, it).isFile } == true

    fun pageBase(rel: String): String? = files[rel]?.d?.let { File(pageBases, it) }?.takeIf { it.isFile }?.readText()

    /** Drop the copies no page is at any more. */
    fun prunePageBases() {
        val wanted = files.filterKeys { Folder.isPage(it) }.values.mapTo(HashSet()) { it.d }
        pageBases.listFiles()?.forEach { if (it.name !in wanted) it.delete() }
    }

    fun save() {
        if (retired) return
        fun str(v: String?) = v?.let(::JsonPrimitive) ?: JsonNull
        val json = buildJsonObject {
            put("version", 1)
            put("config", JsonObject(config.mapValues { JsonPrimitive(it.value) }))
            put("files", JsonObject(files.mapValues { (_, e) ->
                buildJsonObject { put("d", str(e.d)); put("m", e.m); put("s", e.s); put("id", idJson(e.id)); put("r", e.r) }
            }))
            put("bases", JsonObject(bases.mapValues { JsonPrimitive(it.value) }))
            put("sent", JsonObject(sent.mapValues { (_, s) -> buildJsonObject { put("d", str(s.d)); put("r", str(s.r)) } }))
            put("last_sync", lastSync)
            put("last_error", lastError)
        }
        file.parentFile?.mkdirs()
        val tmp = File(file.path + ".tmp")
        tmp.writeText(json.toString())
        if (!tmp.renameTo(file)) throw SyncError("Couldn't save the sync state.")
    }

    companion object {
        /** kDrive's numbers stay numbers, as the desktop writes them; Google's ids are text. */
        private fun idJson(id: String) = id.toLongOrNull()?.let(::JsonPrimitive) ?: JsonPrimitive(id)

        fun load(file: File): SyncState {
            val state = SyncState(file)
            val data = try { Json.parseToJsonElement(file.readText()) as? JsonObject } catch (e: Exception) { null } ?: return state
            if ((data["version"] as? JsonPrimitive)?.longOrNull != 1L) return state
            fun JsonObject.p(k: String) = this[k] as? JsonPrimitive
            fun JsonObject.s(k: String) = p(k)?.takeIf { it.isString }?.contentOrNull
            state.config = (data["config"] as? JsonObject)?.mapNotNull { (k, v) -> (v as? JsonPrimitive)?.contentOrNull?.let { k to it } }?.toMap().orEmpty()
            (data["files"] as? JsonObject)?.forEach { (rel, v) ->
                val o = v as? JsonObject ?: return@forEach
                state.files[rel] = SyncState.Entry(o.s("d"), o.p("m")?.longOrNull ?: 0, o.p("s")?.longOrNull ?: 0,
                    o.p("id")?.contentOrNull ?: "", o.p("r")?.contentOrNull ?: "")
            }
            (data["bases"] as? JsonObject)?.forEach { (rel, v) -> (v as? JsonPrimitive)?.contentOrNull?.let { state.bases[rel] = it } }
            (data["sent"] as? JsonObject)?.forEach { (rel, v) ->
                val o = v as? JsonObject ?: return@forEach
                state.sent[rel] = Sent(o.s("d"), o.s("r"))
            }
            state.lastSync = data.p("last_sync")?.doubleOrNull ?: 0.0
            state.lastError = data.p("last_error")?.contentOrNull ?: ""
            return state
        }
    }
}
