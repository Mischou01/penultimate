package org.penultimate.sync

import java.io.File

/** Something a drive said no to, in words that can be shown as they are. */
open class DriveError(message: String, val status: Int = 0, val code: String = "") : Exception(message)

/** One file or directory on a drive, as the desktop's `io/drive.py` shapes it. */
data class Item(
    val id: Long,
    val name: String,
    val parentId: Long?,
    val dir: Boolean,
    val size: Long,
    /** Opaque: changes exactly when the content does. */
    val rev: String,
    val visibility: String = "",
)

/**
 * The calls a receiving mirror needs from a drive. The desktop's seam has six;
 * the phone only reads, so it never makes, uploads or trashes anything.
 */
interface Drive {
    val label: String
    fun children(dirId: Long): List<Item>
    /** Everything under [dirId], files and directories, at any depth. */
    fun tree(dirId: Long): List<Item>
    fun download(fileId: Long, target: File)
}

data class RemoteFile(val id: Long, val rel: String, val size: Long, val rev: String)

/** One directory on a drive, read by relative path. */
class DriveFolder(val drive: Drive, val folderId: Long) {
    fun listing(): Map<String, RemoteFile> {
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
        for (item in items) {
            if (item.dir) continue
            val rel = relOf(item) ?: continue
            files[rel] = RemoteFile(item.id, rel, item.size, item.rev)
        }
        return files
    }

    fun fetch(entry: RemoteFile, target: File) = drive.download(entry.id, target)
}
