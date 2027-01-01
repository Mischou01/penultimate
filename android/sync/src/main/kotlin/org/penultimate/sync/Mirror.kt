package org.penultimate.sync

import java.io.File

/**
 * Makes a folder on the phone a copy of a notebook folder on a drive. Receive
 * only: the phone doesn't write notes yet, so the cloud always wins and nothing
 * is ever sent, changed or deleted there. [CloudSync] is the two-way mirror
 * that takes over once the phone edits; this keeps its state in the same shape
 * (bases included), so the switch needs no fresh download.
 *
 * Files land whole (a dot-temp, then a rename). Pages and assets come before
 * the `section.json` files that list them and `workspace.json` comes last, so a
 * notebook being read meanwhile never lists a page that isn't there yet, and a
 * first download only counts as a notebook once it is complete.
 */
object Mirror {
    const val WORKSPACE = Folder.WORKSPACE

    fun skipped(rel: String) = Folder.skipped(rel)

    fun pull(root: File, remote: Remote, state: SyncState, progress: (done: Int, total: Int) -> Unit = { _, _ -> }): Report {
        val there = remote.listing().filterKeys { !skipped(it) }
        if (WORKSPACE !in there) throw SyncError("The cloud folder holds no notebook. Nothing was changed here.")
        val here = scan(root)
        guardMassDeletion(state, there)

        val report = Report()
        val order = there.keys.sortedWith(compareBy({ rank(it) }, { it }))
        val fetch = order.filter { rel -> needs(root, rel, there.getValue(rel), state) }
        try {
            for ((n, rel) in fetch.withIndex()) {
                if (state.retired) return report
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
            state.forget(rel)
            report.deletedHere++
        }
        state.files.keys.retainAll(there.keys)
        state.bases.keys.retainAll(there.keys)
        for (rel in there.keys) if (Folder.isMerged(rel) && rel !in state.bases) {
            File(root, rel).takeIf { it.isFile }?.let { state.bases[rel] = it.readText() }
        }
        state.lastSync = System.currentTimeMillis() / 1000.0
        state.lastError = ""
        state.save()
        return report
    }

    /** Pages and assets, then the sections that list them, then the notebook itself. */
    private fun rank(rel: String) = when {
        rel == WORKSPACE -> 2
        Folder.isMetadata(rel) -> 1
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

    private fun fetch(root: File, rel: String, entry: RemoteFile, remote: Remote, state: SyncState) {
        val target = File(root, rel)
        target.parentFile.mkdirs()
        val temp = File(target.parentFile, ".${target.name}${Folder.TEMP_SUFFIX}")
        try {
            remote.fetch(entry, temp)
            if (!temp.renameTo(target)) throw SyncError("Couldn't put $rel in place.")
        } finally {
            temp.delete()
        }
        val (m, s) = stampOf(target)
        state.files[rel] = SyncState.Entry(Folder.sha256(target), m, s, entry.id, entry.rev)
        if (Folder.isMerged(rel)) state.bases[rel] = target.readText()
    }

    private fun delete(root: File, rel: String) {
        val f = File(root, rel)
        f.delete()
        Folder.pruneEmptyParents(root, f)
    }

    /** Every file in [root] the mirror looks after, by relative path; what a stopped round left half-written goes. */
    private fun scan(root: File): List<String> {
        if (!root.isDirectory) return emptyList()
        return root.walkTopDown()
            .onEnter { it == root || !(it.parentFile == root && it.name == Folder.HISTORY) }
            .filter { it.isFile && !(it.name.endsWith(Folder.TEMP_SUFFIX) && it.delete()) }
            .map { it.relativeTo(root).invariantSeparatorsPath }
            .filter { !skipped(it) }
            .toList()
    }

    // Millisecond stamps: the phone's state was first written with these, and
    // changing them would make every file look touched and fetch it again.
    private fun stampOf(f: File) = f.lastModified() * 1_000_000 to f.length()
}
