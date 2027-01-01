package org.penultimate.sync

import java.io.File

/** Something a drive said no to, in words that can be shown as they are. */
open class DriveError(message: String, val status: Int = 0, val code: String = "") : Exception(message)

/** Another device changed the file since the listing, so it was left alone. */
class Moved(message: String) : DriveError(message)

/** One file or directory on a drive, as the desktop's `io/drive.py` shapes it. */
data class Item(
    /** kDrive numbers its files, Google Drive names them: an id is text either way. */
    val id: String,
    val name: String,
    val parentId: String?,
    val dir: Boolean,
    val size: Long,
    /** Opaque: changes exactly when the content does. */
    val rev: String,
    val visibility: String = "",
    /** When it last changed, as the drive spells it: Google Drive keeps the newer of two twins by it. */
    val modified: String = "",
)

/** The six calls the desktop's seam has: every drive the mirror talks to offers them. */
interface Drive {
    val label: String
    fun children(dirId: String): List<Item>
    /** Everything under [dirId], files and directories, at any depth. */
    fun tree(dirId: String): List<Item>
    fun makeDir(parentId: String, name: String): Item
    /** [source] as [name] in [dirId], replacing what is there (as a new version). */
    fun upload(dirId: String, name: String, source: File, existing: String?): Item
    fun download(fileId: String, target: File)
    /** Into the drive's own trash, where it can still be restored for a while. */
    fun trash(fileId: String)
}

data class RemoteFile(val id: String, val rel: String, val size: Long, val rev: String)

/** The cloud side of a notebook, by relative path: what [CloudSync] sees of a drive. */
interface Remote {
    fun listing(): Map<String, RemoteFile>
    fun fetch(entry: RemoteFile, target: File)
    fun put(rel: String, source: File): RemoteFile
    fun remove(entry: RemoteFile)
}

/** One directory on a drive, read and written by relative path. */
class DriveFolder(val drive: Drive, val folderId: String, private val clock: () -> Long = { System.nanoTime() / 1_000_000 }) : Remote {
    private val dirs = HashMap<String, String>().apply { put("", folderId) }
    private val ids = HashMap<String, String>()
    private val revs = HashMap<String, String>()
    private var listed = 0L

    /** A folder looked at again since the listing: when, and name → revision. */
    private class Seen(val at: Long, val revs: MutableMap<String, String>)
    private val seen = HashMap<String, Seen>()

    override fun listing(): Map<String, RemoteFile> {
        listed = clock()
        val items = drive.tree(folderId)
        val byId = items.associateBy { it.id }
        fun relOf(item: Item): String? {
            val parts = mutableListOf(item.name)
            var parent = item.parentId
            while (parent != folderId) {
                val above = byId[parent] ?: return null // outside the folder: not ours
                parts += above.name
                parent = above.parentId
            }
            return parts.asReversed().joinToString("/")
        }
        val files = HashMap<String, RemoteFile>()
        dirs.clear()
        dirs[""] = folderId
        for (item in items) {
            val rel = relOf(item) ?: continue
            if (item.dir) dirs[rel] = item.id else files[rel] = RemoteFile(item.id, rel, item.size, item.rev)
        }
        ids.clear()
        files.mapValuesTo(ids) { it.value.id }
        revs.clear()
        files.mapValuesTo(revs) { it.value.rev }
        seen.clear()
        return files
    }

    /**
     * Throws [Moved] when [rel] is no longer as the listing had it: a long round
     * writes minutes after it listed, and a device that saved in between would
     * lose its edit without a word.
     */
    private fun checkUnmoved(rel: String) {
        val dir = rel.substringBeforeLast('/', "")
        val id = dirs[dir] ?: return
        var last = seen[dir]
        if (clock() - (last?.at ?: listed) >= FRESH_MS) {
            val at = clock()
            last = Seen(at, drive.children(id).filter { !it.dir }.associateTo(HashMap()) { it.name to it.rev })
            seen[dir] = last
        }
        val name = rel.substringAfterLast('/')
        if (last != null && last.revs[name] != revs[rel]) throw Moved("$name changed on the drive meanwhile.")
    }

    private fun dirId(relDir: String): String {
        dirs[relDir]?.let { return it }
        val parent = dirId(relDir.substringBeforeLast('/', ""))
        val name = relDir.substringAfterLast('/')
        val made = try {
            drive.makeDir(parent, name)
        } catch (e: DriveError) {
            // Made since the listing (by the other device, say): look it up.
            drive.children(parent).firstOrNull { it.dir && it.name == name } ?: throw e
        }
        dirs[relDir] = made.id
        return made.id
    }

    override fun fetch(entry: RemoteFile, target: File) = drive.download(entry.id, target)

    override fun put(rel: String, source: File): RemoteFile {
        checkUnmoved(rel)
        val dir = rel.substringBeforeLast('/', "")
        val item = drive.upload(dirId(dir), rel.substringAfterLast('/'), source, ids[rel])
        ids[rel] = item.id
        revs[rel] = item.rev
        seen[dir]?.revs?.put(item.name, item.rev)
        return RemoteFile(item.id, rel, item.size, item.rev)
    }

    override fun remove(entry: RemoteFile) {
        checkUnmoved(entry.rel)
        drive.trash(entry.id)
        ids.remove(entry.rel)
    }

    private companion object {
        /** How long what a folder was last seen to hold is trusted before writing over it. */
        const val FRESH_MS = 5_000L
    }
}
