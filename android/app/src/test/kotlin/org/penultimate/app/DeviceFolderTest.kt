package org.penultimate.app

import android.content.pm.ProviderInfo
import android.database.Cursor
import android.database.MatrixCursor
import android.os.CancellationSignal
import android.os.ParcelFileDescriptor
import android.provider.DocumentsContract
import android.provider.DocumentsContract.Document
import android.provider.DocumentsProvider
import androidx.test.core.app.ApplicationProvider
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.penultimate.app.data.DeviceFolder
import org.penultimate.sync.CloudSync
import org.penultimate.sync.DriveFolder
import org.penultimate.sync.Mirror
import org.penultimate.sync.SyncState
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File

/** [DeviceFolder] through Android's document calls, against a provider over a temp directory. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class DeviceFolderTest {
    @get:Rule val tmp = TemporaryFolder()
    private lateinit var shared: File
    private lateinit var phone: File
    private lateinit var folder: DeviceFolder
    private lateinit var state: SyncState

    @Before
    fun setUp() {
        shared = tmp.newFolder("Sync")
        File(System.getProperty("fixtures"), "notebook").copyRecursively(File(shared, "Notes"))
        File(shared, "Notes/.stversions").mkdirs()
        File(shared, "Notes/.stversions/old~20261101.page").writeText("{}")
        File(shared, "Notes/.stfolder").mkdirs()
        Files.root = shared
        Robolectric.buildContentProvider(Files::class.java).create(ProviderInfo().apply {
            authority = AUTHORITY; exported = true; grantUriPermissions = true
            readPermission = android.Manifest.permission.MANAGE_DOCUMENTS
            writePermission = android.Manifest.permission.MANAGE_DOCUMENTS
        })
        val tree = DocumentsContract.buildTreeDocumentUri(AUTHORITY, "Notes")
        folder = DeviceFolder(ApplicationProvider.getApplicationContext(), tree)
        phone = tmp.newFolder("phone")
        state = SyncState(File(tmp.root, "state.json"))
    }

    private fun remote() = DriveFolder(folder, folder.rootId)
    private fun round() = CloudSync.syncOnce(phone, remote(), state)

    @Test
    fun `a first round copies the notebook in, without the sync app's own files`() {
        Mirror.pull(phone, remote(), state)
        val there = File(shared, "Notes").walkTopDown().filter { it.isFile && ".st" !in it.path }
            .map { it.relativeTo(File(shared, "Notes")).path }.toSet()
        val here = phone.walkTopDown().filter { it.isFile }.map { it.relativeTo(phone).path }.toSet()
        assertEquals(there, here)
        assertTrue(here.isNotEmpty())
        assertFalse(File(phone, ".stversions").exists())
    }

    @Test
    fun `edits travel both ways, new folders and removals too`() {
        Mirror.pull(phone, remote(), state)
        val page = phone.walkTopDown().first { it.name.endsWith(".page") }
        val rel = page.relativeTo(phone).path

        File(phone, "assets/new.png").apply { parentFile.mkdirs(); writeBytes(byteArrayOf(1, 2, 3)) }
        File(phone, "Neu/deeper/x.txt").apply { parentFile.mkdirs(); writeText("hello") }
        page.appendText(" ")
        round()
        assertEquals(page.readText(), File(shared, "Notes/$rel").readText())
        assertEquals("hello", File(shared, "Notes/Neu/deeper/x.txt").readText())
        assertTrue(File(shared, "Notes/assets/new.png").readBytes().contentEquals(byteArrayOf(1, 2, 3)))

        // The sync app brings a newer copy, and drops a file.
        File(shared, "Notes/Neu/deeper/x.txt").apply { writeText("from the laptop"); setLastModified(lastModified() + 5000) }
        File(shared, "Notes/assets/new.png").delete()
        round()
        assertEquals("from the laptop", File(phone, "Neu/deeper/x.txt").readText())
        assertFalse(File(phone, "assets/new.png").exists())

        File(phone, "Neu/deeper/x.txt").delete()
        round()
        assertFalse(File(shared, "Notes/Neu/deeper/x.txt").exists())
        assertTrue(File(shared, "Notes/.stversions/old~20261101.page").exists())
    }

    /** A bare document provider over [root]: document ids are paths under it. */
    class Files : DocumentsProvider() {
        companion object { lateinit var root: File }

        private fun file(id: String) = File(root, id)
        private fun id(f: File) = f.relativeTo(root).invariantSeparatorsPath

        private fun row(c: MatrixCursor, f: File) {
            c.newRow().add(Document.COLUMN_DOCUMENT_ID, id(f)).add(Document.COLUMN_DISPLAY_NAME, f.name)
                .add(Document.COLUMN_MIME_TYPE, if (f.isDirectory) Document.MIME_TYPE_DIR else "application/octet-stream")
                .add(Document.COLUMN_SIZE, f.length()).add(Document.COLUMN_LAST_MODIFIED, f.lastModified())
                .add(Document.COLUMN_FLAGS, 0)
        }

        private fun cursor(projection: Array<out String>?) = MatrixCursor(projection ?: arrayOf(
            Document.COLUMN_DOCUMENT_ID, Document.COLUMN_DISPLAY_NAME, Document.COLUMN_MIME_TYPE,
            Document.COLUMN_SIZE, Document.COLUMN_LAST_MODIFIED, Document.COLUMN_FLAGS))

        override fun onCreate() = true
        override fun queryRoots(projection: Array<out String>?): Cursor = MatrixCursor(arrayOf(DocumentsContract.Root.COLUMN_ROOT_ID))
        override fun queryDocument(documentId: String, projection: Array<out String>?): Cursor =
            cursor(projection).also { row(it, file(documentId)) }
        override fun queryChildDocuments(parentDocumentId: String, projection: Array<out String>?, sortOrder: String?): Cursor =
            cursor(projection).also { c -> file(parentDocumentId).listFiles()!!.forEach { row(c, it) } }
        override fun isChildDocument(parentDocumentId: String, documentId: String) = documentId.startsWith("$parentDocumentId/")
        override fun openDocument(documentId: String, mode: String, signal: CancellationSignal?): ParcelFileDescriptor =
            ParcelFileDescriptor.open(file(documentId), ParcelFileDescriptor.parseMode(mode))
        override fun createDocument(parentDocumentId: String, mimeType: String, displayName: String): String {
            val f = File(file(parentDocumentId), displayName)
            if (mimeType == Document.MIME_TYPE_DIR) f.mkdir() else f.createNewFile()
            return id(f)
        }
        override fun deleteDocument(documentId: String) { file(documentId).deleteRecursively() }
    }

    private companion object {
        const val AUTHORITY = "test.documents"
    }
}

