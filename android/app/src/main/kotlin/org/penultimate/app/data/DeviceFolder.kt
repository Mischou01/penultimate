package org.penultimate.app.data

import android.content.Context
import android.database.Cursor
import android.net.Uri
import android.os.Bundle
import android.provider.DocumentsContract
import android.provider.DocumentsContract.Document
import org.penultimate.sync.Drive
import org.penultimate.sync.DriveError
import org.penultimate.sync.Item
import java.io.File

/**
 * A folder on the phone that another app keeps in step (Syncthing, say),
 * picked through Android's folder picker, so no storage permission is needed.
 * The notebook itself stays in the app's storage and syncs with this folder
 * through the same engine as a cloud drive; ids are the picker's document ids.
 */
class DeviceFolder(context: Context, private val tree: Uri) : Drive {
    override val label = "folder"
    private val resolver = context.contentResolver

    /** The picked folder itself. */
    val rootId: String = DocumentsContract.getTreeDocumentId(tree)

    private fun uri(id: String) = DocumentsContract.buildDocumentUriUsingTree(tree, id)

    private fun item(c: Cursor, parentId: String?): Item {
        val size = if (c.isNull(3)) 0L else c.getLong(3)
        val modified = if (c.isNull(4)) 0L else c.getLong(4)
        return Item(c.getString(0), c.getString(1), parentId, c.getString(2) == Document.MIME_TYPE_DIR, size, "$modified:$size")
    }

    private fun query(uri: Uri, parentId: String?): List<Item> =
        (resolver.query(uri, COLUMNS, null as Bundle?, null) ?: throw DriveError("The folder can't be read any more. Pick it again."))
            .use { c -> buildList { while (c.moveToNext()) add(item(c, parentId)) } }

    fun item(id: String, parentId: String?): Item =
        query(uri(id), parentId).firstOrNull() ?: throw DriveError("Something in the folder went missing while syncing.")

    override fun children(dirId: String): List<Item> = query(DocumentsContract.buildChildDocumentsUriUsingTree(tree, dirId), dirId)

    override fun tree(dirId: String): List<Item> {
        val all = mutableListOf<Item>()
        val dirs = ArrayDeque(listOf(dirId))
        while (dirs.isNotEmpty()) {
            for (child in children(dirs.removeFirst())) {
                // Sync-client version stores and this phone's own history: never notebook files.
                if (child.dir && child.name in NOT_DESCENDED) continue
                all += child
                if (child.dir) dirs += child.id
            }
        }
        return all
    }

    private fun create(parentId: String, mime: String, name: String): Item {
        val made = DocumentsContract.createDocument(resolver, uri(parentId), mime, name)
            ?: throw DriveError("Couldn't make $name in the folder.")
        val item = item(DocumentsContract.getDocumentId(made), parentId)
        if (item.name != name) { // the provider renamed it ("name (1)"): something by that name came meanwhile
            DocumentsContract.deleteDocument(resolver, made)
            throw DriveError("$name appeared in the folder while syncing. Try again.")
        }
        return item
    }

    override fun makeDir(parentId: String, name: String) = create(parentId, Document.MIME_TYPE_DIR, name)

    override fun upload(dirId: String, name: String, source: File, existing: String?): Item {
        // A file the listing missed (just written by the sync app) is replaced, not doubled.
        val id = existing ?: children(dirId).firstOrNull { !it.dir && it.name == name }?.id
            ?: create(dirId, "application/octet-stream", name).id
        // The source first: opening the target empties it.
        source.inputStream().use { input ->
            (resolver.openOutputStream(uri(id), "wt") ?: throw DriveError("Couldn't write $name in the folder."))
                .use { input.copyTo(it) }
        }
        return item(id, dirId)
    }

    override fun download(fileId: String, target: File) {
        (resolver.openInputStream(uri(fileId)) ?: throw DriveError("Couldn't read a file in the folder."))
            .use { input -> target.outputStream().use { input.copyTo(it) } }
    }

    /** Gone for good: the sync app's own versioning is the folder's trash. */
    override fun trash(fileId: String) {
        DocumentsContract.deleteDocument(resolver, uri(fileId))
    }

    companion object {
        private val COLUMNS = arrayOf(
            Document.COLUMN_DOCUMENT_ID, Document.COLUMN_DISPLAY_NAME, Document.COLUMN_MIME_TYPE,
            Document.COLUMN_SIZE, Document.COLUMN_LAST_MODIFIED,
        )
        private val NOT_DESCENDED = setOf(".stversions", ".history")
    }
}
