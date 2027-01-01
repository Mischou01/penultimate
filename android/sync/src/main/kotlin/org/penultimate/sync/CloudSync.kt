package org.penultimate.sync

import kotlinx.serialization.json.JsonObject
import org.penultimate.format.json.PyJson
import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.security.DigestInputStream
import java.security.MessageDigest
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.TimeUnit

/** What a notebook folder is made of, as far as syncing it goes (the desktop's `cloud_sync` helpers). */
internal object Folder {
    const val WORKSPACE = "workspace.json"
    const val SECTION = "section.json"
    const val AGENDA = "agenda.json"
    const val CALENDARS = "calendars.json"
    const val HISTORY = ".history"
    const val TEMP_SUFFIX = ".penultimate-dl"
    const val CONFLICT_MARKER = ".penultimate-conflict-"
    // Sync-client litter and this device's own past: nothing another device wants.
    private val SKIP_NAMES = setOf(".stfolder", ".stignore", ".stversions", ".DS_Store", "Thumbs.db", "desktop.ini")
    private val CONFLICT_MARKERS = listOf(CONFLICT_MARKER, ".sync-conflict-", " (conflicted copy", "_conflict-", " (case conflict")

    fun skipped(rel: String): Boolean {
        val parts = rel.split("/")
        val name = parts.last()
        return parts[0] == HISTORY || name in SKIP_NAMES || name.endsWith(".tmp") || name.endsWith(TEMP_SUFFIX)
    }

    fun isMetadata(rel: String) = rel == WORKSPACE || (rel.substringAfterLast('/') == SECTION && '/' in rel)

    /** The JSON files whose edits on two devices are merged, not picked between. */
    fun isMerged(rel: String) = isMetadata(rel) || rel == AGENDA || rel == CALENDARS

    fun isConflictName(name: String) = CONFLICT_MARKERS.any { it in name }

    fun isPage(rel: String): Boolean {
        val name = rel.substringAfterLast('/')
        return name.endsWith(".page") && !isConflictName(name)
    }

    fun sha256(f: File): String? = try {
        val md = MessageDigest.getInstance("SHA-256")
        DigestInputStream(f.inputStream(), md).use { it.copyTo(java.io.OutputStream.nullOutputStream()) }
        md.digest().joinToString("") { "%02x".format(it) }
    } catch (e: IOException) {
        null
    }

    /** `(mtime ns, size)`, or null when the file isn't there. */
    fun stamp(f: File): Pair<Long, Long>? = try {
        val path = f.toPath()
        Files.getLastModifiedTime(path).to(TimeUnit.NANOSECONDS) to Files.size(path)
    } catch (e: IOException) {
        null
    }

    fun pruneEmptyParents(root: File, file: File) {
        var parent = file.parentFile
        while (parent != null && parent != root && parent.delete()) parent = parent.parentFile // only empty ones go
    }
}

/**
 * Brings a notebook folder and its cloud folder level, the phone being its own
 * sync client: a port of the desktop's `src/io/cloud_sync.py`, held to it by
 * `spec/sync_scenarios/` (spec/format.md §13).
 *
 * What makes "changed" mean something on each side is [SyncState]: per file,
 * the digest and stamp it had here and the revision it had there the last time
 * both sides agreed. With no memory (a first sync, a lost state file) nothing
 * is ever deleted: both sides' files are kept, and where they disagree the
 * cloud's page is set aside as a conflict copy. workspace.json, section.json
 * and agenda.json changed on both sides are merged instead ([Merge]), and so
 * is a page, item by item over the copy both last agreed on
 * ([SyncState.pageBases]), unless the same item changed on both.
 */
class CloudSync private constructor(
    private val root: File,
    private val remote: Remote,
    private val state: SyncState,
    private var beforeOverwrite: (() -> Unit)?,
    private val keepVersion: ((ByteArray) -> Unit)? = null,
) {
    private val report = Report()
    private val local: MutableMap<String, Pair<Long, Long>> = scan(root)
    private val digests = HashMap<String, String?>()

    private fun file(rel: String) = File(root, rel)

    private fun localDigest(rel: String): String? = digests.getOrPut(rel) {
        val base = state.files[rel]
        val stamp = local[rel]
        if (base != null && stamp != null && base.m == stamp.first && base.s == stamp.second) base.d
        else Folder.sha256(file(rel))
    }

    /**
     * Called before this round first replaces or removes a local file, so what
     * is about to go can be kept somewhere. Once per round.
     */
    private fun replacing(rel: String) {
        val hook = beforeOverwrite ?: return
        beforeOverwrite = null
        if (file(rel).exists()) runCatching { hook() } // a failed backup must not stop the sync
    }

    private fun keep(raw: ByteArray) {
        runCatching { keepVersion?.invoke(raw) } // a failed backup must not stop the sync
    }

    /** The local file is still as this round found it (or still absent). */
    private fun unmoved(rel: String) = Folder.stamp(file(rel)) == local[rel]

    private fun temp(rel: String): File {
        val target = file(rel)
        target.parentFile.mkdirs()
        return File(target.parentFile, ".${target.name}${Folder.TEMP_SUFFIX}")
    }

    private fun move(from: File, to: File) {
        Files.move(from.toPath(), to.toPath(), StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE)
    }

    private fun record(rel: String, entry: RemoteFile) {
        val path = file(rel)
        val (m, s) = Folder.stamp(path) ?: return
        state.files[rel] = SyncState.Entry(Folder.sha256(path), m, s, entry.id, entry.rev)
        if (Folder.isMerged(rel)) {
            try {
                state.bases[rel] = path.readText()
            } catch (e: IOException) {
                state.bases.remove(rel)
            }
        } else if (Folder.isPage(rel)) {
            // Without it the next clash is a conflict copy, as before.
            try { state.keepPageBase(rel, path) } catch (e: IOException) {}
        }
    }

    // ── The moves ────────────────────────────────────────────────────

    private fun upload(rel: String) {
        val before = local[rel]
        val earlier = state.sent[rel]
        val sent = SyncState.Sent(Folder.sha256(file(rel)), null)
        state.sent[rel] = sent
        val entry = try {
            remote.put(rel, file(rel))
        } catch (e: Exception) {
            if (e !is Moved && file(rel).isFile) throw e
            // Changed there, or renamed or deleted here, since this round
            // looked: nothing was sent, and the next round sees both.
            if (earlier == null) state.sent.remove(rel) else state.sent[rel] = earlier
            report.deferred += rel
            return
        }
        if (Folder.stamp(file(rel)) != before) {
            // Saved again while it was on its way: the next round sends it.
            sent.r = entry.rev
            report.deferred += rel
            return
        }
        state.sent.remove(rel)
        record(rel, entry)
        report.uploaded++
    }

    private fun fetchTemp(rel: String, entry: RemoteFile): File = temp(rel).also { remote.fetch(entry, it) }

    /** Put a fetched file in place, unless the app wrote it meanwhile. */
    private fun land(rel: String, temp: File, entry: RemoteFile) {
        if (!unmoved(rel)) {
            temp.delete()
            report.deferred += rel
            return
        }
        replacing(rel)
        move(temp, file(rel))
        record(rel, entry)
        report.downloaded++
    }

    private fun download(rel: String, entry: RemoteFile) {
        val temp = fetchTemp(rel, entry)
        val base = state.files[rel]
        if (base != null && rel in local && Folder.sha256(temp) == localDigest(rel)) {
            // Only the cloud's revision moved (our own upload, reported
            // differently by the listing): nothing to write.
            temp.delete()
            state.files[rel] = base.copy(r = entry.rev, id = entry.id)
            return
        }
        land(rel, temp, entry)
    }

    private fun deleteHere(rel: String) {
        if (!unmoved(rel)) {
            report.deferred += rel
            return
        }
        replacing(rel)
        file(rel).delete()
        Folder.pruneEmptyParents(root, file(rel))
        state.forget(rel)
        report.deletedHere++
    }

    private fun deleteThere(rel: String, entry: RemoteFile) {
        try {
            remote.remove(entry)
        } catch (e: Moved) {
            report.deferred += rel // an edit there beats a deletion here
            return
        }
        state.forget(rel)
        report.deletedThere++
    }

    /** What the cloud holds is an upload of ours that was never recorded. */
    private fun sentByUs(rel: String, entry: RemoteFile, fetched: File? = null): Boolean {
        val sent = state.sent[rel] ?: return false
        if (sent.r != null && sent.r == entry.rev) return true
        return fetched != null && sent.d != null && sent.d == Folder.sha256(fetched)
    }

    private fun bothChanged(rel: String, entry: RemoteFile) {
        val temp = fetchTemp(rel, entry)
        if (Folder.sha256(temp) == localDigest(rel)) {
            temp.delete()
            record(rel, entry)
            return
        }
        if (sentByUs(rel, entry, temp)) {
            temp.delete()
            upload(rel)
            return
        }
        if (Folder.isMerged(rel)) {
            val base = state.bases[rel]?.let(::readJson)
            val ours = readJson(file(rel).readTextOrNull())
            val theirs = readJson(temp.readTextOrNull())
            if (ours == null || theirs == null) {
                // Unreadable on one side: the readable one stands.
                if (ours == null && theirs != null) land(rel, temp, entry)
                else {
                    temp.delete()
                    upload(rel)
                }
                return
            }
            val merged = when (rel) {
                Folder.AGENDA -> Merge.agenda(base, ours, theirs)
                Folder.CALENDARS -> Merge.calendars(base, ours, theirs)
                else -> Merge.metadata(base, ours, theirs)
            }
            temp.writeText(PyJson.indented(merged, 2, ascii = false))
            putMerged(rel, temp)
            return
        }
        if (Folder.isPage(rel)) {
            val base = readJson(state.pageBase(rel))
            val oursRaw = file(rel).readBytesOrNull()
            val theirsRaw = temp.readBytesOrNull()
            val ours = readJson(oursRaw?.toString(Charsets.UTF_8))
            val theirs = readJson(theirsRaw?.toString(Charsets.UTF_8))
            val merged = if (base != null && ours != null && theirs != null) Merge.page(base, ours, theirs) else null
            if (merged != null) {
                // Written as the apps write a page.
                temp.writeText(PyJson.compact(merged.page))
                if (putMerged(rel, temp)) {
                    report.merged++
                    // A clash settled against a side: that side's page stays in history.
                    for ((side, raw) in listOf("ours" to oursRaw, "theirs" to theirsRaw)) {
                        if (side in merged.overruled && raw != null) {
                            keep(raw)
                            report.overruled += rel
                        }
                    }
                }
                return
            }
            // Ours keeps the name; theirs becomes a conflict copy, decided in
            // the page's history like any other.
            val copy = conflictName(rel)
            move(temp, file(copy))
            Folder.stamp(file(copy))?.let { local[copy] = it }
            upload(copy)
            upload(rel)
            report.conflicts++
            return
        }
        // Assets are named by their content, so two of one name agree; the
        // rest (search index, trash records, templates) are ours to win.
        temp.delete()
        if (rel.startsWith("assets/")) record(rel, entry) else upload(rel)
    }

    /** Put a merge of both sides in place and send it, unless the app wrote the file meanwhile. */
    private fun putMerged(rel: String, temp: File): Boolean {
        if (!unmoved(rel)) {
            temp.delete()
            report.deferred += rel
            return false
        }
        replacing(rel)
        move(temp, file(rel))
        Folder.stamp(file(rel))?.let { local[rel] = it }
        digests.remove(rel)
        upload(rel)
        return true
    }

    // ── Guards ───────────────────────────────────────────────────────

    /** Refuse to mix two different notebooks, or to read an outage as deletions. */
    private fun checkIdentity(remoteFiles: Map<String, RemoteFile>) {
        val entry = remoteFiles[Folder.WORKSPACE]
        if (Folder.WORKSPACE !in local) {
            if (local.isEmpty() && state.files.isEmpty() && entry != null) return // an empty folder being filled
            throw SyncError("The notebook folder has no workspace.json — is it still there?")
        }
        if (entry == null) {
            if (Folder.WORKSPACE in state.files) throw SyncError("The notebook is gone from the cloud folder. Nothing was deleted here.")
            return
        }
        if (Folder.WORKSPACE in state.files) {
            checkMassDeletion(remoteFiles)
            return
        }
        val temp = fetchTemp(Folder.WORKSPACE, entry)
        val theirs = try { uid(temp) } finally { temp.delete() }
        val ours = uid(file(Folder.WORKSPACE))
        if (!theirs.isNullOrEmpty() && !ours.isNullOrEmpty() && theirs != ours) throw SyncError("The cloud folder holds a different notebook.")
    }

    /**
     * Most of the notebook gone from one side at once is an outage or a
     * half-answered listing far more often than a person's doing.
     */
    private fun checkMassDeletion(remoteFiles: Map<String, RemoteFile>) {
        val known = state.files.keys.filter { !Folder.skipped(it) }
        val limit = maxOf(10, known.size / 2)
        if (known.count { it !in remoteFiles } > limit) throw SyncError(
            "Most of the notebook seems to be missing from the cloud folder, so " +
                "nothing was deleted here. Check the folder on the drive.",
        )
        if (known.count { it !in local } > limit) throw SyncError(
            "Most of the notebook seems to be missing from this folder, so nothing was deleted in the cloud.",
        )
    }

    // ── One file ─────────────────────────────────────────────────────

    private fun settle(rel: String, there: RemoteFile?) {
        val base = state.files[rel]
        val here = rel in local
        if (!here && there == null) {
            state.forget(rel)
            return
        }
        var localChanged = here && (base == null || localDigest(rel) != base.d)
        var remoteChanged = there != null && (base == null || there.rev != base.r)
        if (here && remoteChanged && sentByUs(rel, there!!)) {
            // Our own save, sent while a newer one was being written: the cloud
            // is behind us, not ahead.
            localChanged = true
            remoteChanged = false
        }
        when {
            here && there != null -> when {
                localChanged && remoteChanged -> bothChanged(rel, there)
                localChanged -> upload(rel)
                remoteChanged -> download(rel, there)
                base != null && (base.m to base.s) != local[rel] -> record(rel, there) // touched, not changed
                // Agreed on before page bases were kept: the next clash can merge.
                base != null && Folder.isPage(rel) && !state.hasPageBase(rel) ->
                    try { state.keepPageBase(rel, file(rel)) } catch (e: IOException) {}
            }
            here -> if (base == null || localChanged) upload(rel) else deleteHere(rel)
            base == null || remoteChanged -> download(rel, there!!) // new there, or edited there after being deleted here
            else -> deleteThere(rel, there!!)
        }
    }

    companion object {
        /** Answers about one file rather than the drive: the others still go. */
        private val ONE_FILE = setOf(400, 404, 409, 413, 422)
        /** This many refusals in one round are about the drive after all. */
        private const val REFUSALS = 5

        /**
         * Bring [root] and [remote] level. Saves [state] as it goes. [progress]
         * hears `(done, total)` after each file; [beforeOverwrite] is called once,
         * just before the first local file is replaced or removed.
         *
         * A file the drive refuses doesn't hold up the others; the refusal is
         * thrown once they are through.
         */
        fun syncOnce(
            root: File,
            remote: Remote,
            state: SyncState,
            progress: (done: Int, total: Int) -> Unit = { _, _ -> },
            beforeOverwrite: (() -> Unit)? = null,
            keepVersion: ((ByteArray) -> Unit)? = null,
        ): Report {
            val round = CloudSync(root, remote, state, beforeOverwrite, keepVersion)
            val remoteFiles = remote.listing()
            round.checkIdentity(remoteFiles)
            // workspace.json and the section.json files first: a page should
            // not land before the section that lists it.
            val order = (round.local.keys + remoteFiles.keys + state.files.keys)
                .sortedWith(compareBy({ !Folder.isMetadata(it) }, { it }))
            val refused = mutableListOf<DriveError>()
            try {
                for ((i, rel) in order.withIndex()) {
                    if (state.retired) return round.report
                    val count = i + 1
                    if (Folder.skipped(rel)) continue
                    try {
                        round.settle(rel, remoteFiles[rel])
                    } catch (e: DriveError) {
                        if (e.status !in ONE_FILE || refused.size >= REFUSALS) throw e
                        round.report.deferred += rel
                        // 404: gone since the listing, which the next one will show.
                        if (e.status != 404) refused += DriveError("$rel: ${e.message}", e.status, e.code)
                    }
                    if (count % 25 == 0) state.save()
                    progress(count, order.size)
                }
            } finally {
                state.save()
            }
            refused.firstOrNull()?.let { throw it }
            state.prunePageBases()
            state.lastSync = System.currentTimeMillis() / 1000.0
            state.lastError = ""
            state.save()
            return round.report
        }

        /** Every file in the notebook folder worth sending: relative path → stamp. */
        private fun scan(root: File): MutableMap<String, Pair<Long, Long>> {
            val found = HashMap<String, Pair<Long, Long>>()
            if (!root.isDirectory) return found
            root.walkTopDown()
                .onEnter { it == root || !(it.parentFile == root && it.name == Folder.HISTORY) }
                .filter { it.isFile }
                .forEach { f ->
                    val rel = f.relativeTo(root).invariantSeparatorsPath
                    if (!Folder.skipped(rel)) Folder.stamp(f)?.let { found[rel] = it }
                }
            return found
        }

        private fun conflictName(rel: String): String {
            val stamp = SimpleDateFormat("yyyyMMdd-HHmmss", Locale.ROOT).format(Date())
            return rel.removeSuffix(".page") + Folder.CONFLICT_MARKER + stamp + ".page"
        }

        private fun File.readTextOrNull(): String? = try { readText() } catch (e: IOException) { null }

        private fun File.readBytesOrNull(): ByteArray? = try { readBytes() } catch (e: IOException) { null }

        private fun readJson(text: String?): JsonObject? =
            text?.let { runCatching { PyJson.parse(it) as? JsonObject }.getOrNull() }

        private fun uid(f: File): String? = (readJson(f.readTextOrNull())?.get("uid") as? kotlinx.serialization.json.JsonPrimitive)?.content
    }
}
