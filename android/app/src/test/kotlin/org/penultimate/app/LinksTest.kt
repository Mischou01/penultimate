package org.penultimate.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.penultimate.app.data.Links
import org.penultimate.sync.SyncState
import java.io.File

class LinksTest {
    @get:Rule val tmp = TemporaryFolder()

    private val kdrive = mapOf("provider" to "kdrive", "drive_id" to "7", "folder_id" to "42", "folder_label" to "Penultimate/Q13")

    private fun open(config: Map<String, String>?, page: String) {
        File(tmp.root, "notebook/Mathe").mkdirs()
        File(tmp.root, "notebook/workspace.json").writeText("{}")
        File(tmp.root, "notebook/Mathe/a.page").writeText(page)
        if (config == null) return
        SyncState(File(tmp.root, "sync/state.json")).apply { this.config = config; files["Mathe/a.page"] = SyncState.Entry(null, 1L, 2L, "x", "r1") }.save()
        File(tmp.root, "sync/token").writeText("sealed")
    }

    private fun page() = File(tmp.root, "notebook/Mathe/a.page").readText()

    @Test
    fun aKeptLinkComesBackWithItsNotebookStateAndSignIn() {
        val links = Links(tmp.root)
        open(kdrive, "kdrive copy")
        links.park()
        assertFalse(File(tmp.root, "notebook").exists())
        assertFalse(File(tmp.root, "sync").exists())

        val folder = mapOf("provider" to "folder", "tree" to "content://t", "folder_id" to "Notes", "folder_label" to "Notes")
        open(folder, "folder copy")
        links.park()
        assertEquals(2, links.list().size)
        assertTrue(links.keptSignIn())

        assertTrue(links.restore(Links.slotOf(kdrive)))
        assertEquals("kdrive copy", page())
        val state = SyncState.load(File(tmp.root, "sync/state.json"))
        assertEquals(kdrive, state.config)
        assertEquals(setOf("Mathe/a.page"), state.files.keys)
        assertEquals("sealed", File(tmp.root, "sync/token").readText())
        assertEquals(listOf(folder), links.list().map { it.config })
    }

    @Test
    fun aNotebookNotSyncingIsKeptToo() {
        val links = Links(tmp.root)
        open(null, "mine")
        File(tmp.root, "sync").mkdirs() // what Stop syncing leaves
        links.park()
        val kept = links.list().single()
        assertEquals(emptyMap<String, String>(), kept.config)
        assertFalse(links.keptSignIn())
        assertTrue(links.restore(kept.slot))
        assertEquals("mine", page())
        assertTrue(links.list().isEmpty())
    }

    @Test
    fun nothingOpenKeepsNothing() {
        Links(tmp.root).park()
        assertTrue(Links(tmp.root).list().isEmpty())
    }

    @Test
    fun restoringOverAnOpenNotebookIsRefused() {
        val links = Links(tmp.root)
        open(kdrive, "kdrive copy")
        links.park()
        open(null, "other")
        assertThrows(IllegalStateException::class.java) { links.restore(Links.slotOf(kdrive)) }
        assertEquals("other", page())
        assertFalse(links.restore("no-such-slot"))
    }

    @Test
    fun theSameNotebookOnTheSameDriveGetsTheSameSlot() {
        assertEquals(Links.slotOf(kdrive), Links.slotOf(kdrive + ("folder_label" to "renamed")))
        assertNotEquals(Links.slotOf(kdrive), Links.slotOf(kdrive + ("drive_id" to "8")))
    }
}
