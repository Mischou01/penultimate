package org.penultimate.app

import android.content.Context
import android.content.pm.ProviderInfo
import android.os.Looper
import android.provider.DocumentsContract
import androidx.test.core.app.ApplicationProvider
import androidx.work.Configuration
import androidx.work.NetworkType
import androidx.work.WorkInfo
import androidx.work.WorkManager
import androidx.work.impl.WorkManagerImpl
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.penultimate.app.data.DeviceFolder
import org.penultimate.app.data.NotebookStore
import org.penultimate.app.data.Settings
import org.penultimate.app.data.Sync
import org.penultimate.app.data.SyncWorker
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.io.File
import java.time.Duration

/** When [Sync] runs its rounds, against a picked folder. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class SyncTest {
    @get:Rule val tmp = TemporaryFolder()
    private val context: Context = ApplicationProvider.getApplicationContext()
    private val store = NotebookStore(context)
    private val main = shadowOf(Looper.getMainLooper())
    private lateinit var shared: File
    private lateinit var sync: Sync

    /** One [Sync] per process is right for the app; each test starts a new one. */
    private fun forgetInstance() = Sync::class.java.getDeclaredField("instance").apply { isAccessible = true }.set(null, null)

    @Before
    fun setUp() {
        shared = tmp.newFolder("Sync")
        File(shared, "Notes/Chemie").mkdirs()
        File(shared, "Notes/workspace.json").writeText("""{"uid": "nb", "section_order": []}""")
        File(shared, "Notes/Chemie/x.txt").writeText("1")
        DeviceFolderTest.Files.root = shared
        Robolectric.buildContentProvider(DeviceFolderTest.Files::class.java).create(ProviderInfo().apply {
            authority = "test.documents"; exported = true; grantUriPermissions = true
            readPermission = android.Manifest.permission.MANAGE_DOCUMENTS
            writePermission = android.Manifest.permission.MANAGE_DOCUMENTS
        })
        forgetInstance()
        // Android's startup does this in the app; a test's process outlives its database.
        WorkManagerImpl.setDelegate(null)
        WorkManager.initialize(context, Configuration.Builder().build())
        // The automatic rounds out of the way: what is left is what the edits ask for.
        Settings.get(context).updateSync(Settings.OPEN, 5, false)
        sync = Sync.get(context, store)
        val tree = DocumentsContract.buildTreeDocumentUri("test.documents", "Notes")
        val folder = DeviceFolder(context, tree)
        sync.link(tree, folder.item(folder.rootId, null))
        until("the first round") { sync.source != null && !sync.running && store.exists() }
    }

    @After
    fun tearDown() = forgetInstance()

    private fun until(what: String, condition: () -> Boolean) {
        val end = System.nanoTime() + 10_000_000_000
        while (true) {
            main.idle()
            if (condition()) return
            assertTrue("waited for $what", System.nanoTime() < end)
            Thread.sleep(10)
        }
    }

    private fun write(text: String) = sync.edit { File(store.folder, "Chemie/x.txt").writeText(text) }
    private fun there() = File(shared, "Notes/Chemie/x.txt").readText()
    private fun after(seconds: Long) = main.idleFor(Duration.ofSeconds(seconds))
    private fun soon() = WorkManager.getInstance(context).getWorkInfosForUniqueWork(SyncWorker.SOON).get().firstOrNull()
    private fun settled() = until("the round") { !sync.running }

    @Test
    fun `an edit goes out half a minute after the last one`() {
        sync.start(); settled()
        write("22")
        after(20)
        write("333")
        after(20)
        assertFalse(sync.running)
        assertEquals("1", there())
        after(11)
        until("the edit there") { there() == "333" }
    }

    @Test
    fun `writing without a pause does not hold it back for good`() {
        sync.start(); settled()
        for (i in 1..13) { write("x".repeat(i + 1)); after(10) }
        until("the edit there") { there() != "1" }
    }

    @Test
    fun `an edit whose round failed is tried again`() {
        sync.start(); settled()
        write("22")
        val away = File(shared, "Gone")
        assertTrue(File(shared, "Notes").renameTo(away))
        after(31); settled()
        assertTrue(sync.error.isNotEmpty())
        assertTrue(away.renameTo(File(shared, "Notes")))
        after(125)
        until("the edit there") { there() == "22" }
        settled()
        assertEquals("", sync.error)
    }

    @Test
    fun `leaving the app hands the edit to Android, which runs the round`() {
        sync.start(); settled()
        write("22")
        sync.stop()
        until("the edit there") { there() == "22" }
        until("the work") { soon()?.state == WorkInfo.State.SUCCEEDED }
        assertEquals(NetworkType.NOT_REQUIRED, soon()!!.constraints.requiredNetworkType)
    }

    @Test
    fun `a tick on the home screen waits with Android, not in the app`() {
        sync.edit(fromOutside = true) { File(store.folder, "Chemie/x.txt").writeText("22") }
        main.idle()
        assertEquals(WorkInfo.State.ENQUEUED, soon()?.state)
        assertEquals(30_000L, soon()?.initialDelayMillis)
    }

    @Test
    fun `nothing is handed over by hand only, or with nothing to send`() {
        sync.start(); settled()
        sync.stop()
        assertNull(soon())
        Settings.get(context).updateSync(Settings.HAND, 5, false)
        sync.start()
        write("22")
        sync.stop()
        main.idle()
        assertNull(soon())
    }

    @Test
    fun `stopping sync mid-round stays stopped`() {
        sync.start(); settled()
        sync.now()
        sync.unlink()
        assertNull(sync.source)
        settled()
        val state = File(context.filesDir, "sync/state.json")
        until("the link gone") { !state.exists() }
        Thread.sleep(100); main.idle()
        assertFalse(state.exists())
        assertNull(sync.source)
        assertEquals("1", File(store.folder, "Chemie/x.txt").readText())
    }
}
