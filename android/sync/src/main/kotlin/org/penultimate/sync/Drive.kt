package org.penultimate.sync

import java.io.File

/** Something a drive said no to, in words that can be shown as they are. */
open class DriveError(message: String, val status: Int = 0, val code: String = "") : Exception(message)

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
class DriveFolder(val drive: Drive, val folderId: String) : Remote {
    private val dirs = HashMap<String, String>().apply { put("", folderId) }
    private val ids = HashMap<String, String>()

    override fun listing(): Map<String, RemoteFile> {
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
        return files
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
        val item = drive.upload(dirId(rel.substringBeforeLast('/', "")), rel.substringAfterLast('/'), source, ids[rel])
        ids[rel] = item.id
        return RemoteFile(item.id, rel, item.size, item.rev)
    }

    override fun remove(entry: RemoteFile) {
        drive.trash(entry.id)
        ids.remove(entry.rel)
    }
}
