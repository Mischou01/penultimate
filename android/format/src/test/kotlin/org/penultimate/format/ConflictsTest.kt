package org.penultimate.format

import kotlinx.serialization.json.JsonObject
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.io.TempDir
import org.penultimate.format.io.Conflicts
import org.penultimate.format.io.Folder
import org.penultimate.format.io.History
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import java.io.File

class ConflictsTest {
    private val fixtures = File(System.getProperty("fixtures") ?: "../../spec/fixtures")
    private val now = 1795435200.0

    /** The fixture notebook with one page set aside as another device had it: retitled. */
    private fun withCopy(tmp: File): Triple<File, File, File> {
        val folder = File(tmp, "notebook").also { File(fixtures, "notebook").copyRecursively(it) }
        val page = Folder.children(folder).filter(Folder::isSectionDir).flatMap(Folder::pageFiles).first()
        val copy = File(page.parentFile, page.name.removeSuffix(".page") + ".penultimate-conflict-20261123-110000.page")
        copy.writeText(page.readText().replaceFirst("\"title\":\"", "\"title\":\"Laptop: "))
        return Triple(folder, page, copy)
    }

    @Test
    fun `a copy is listed with its page and title, unless its page is gone`(@TempDir tmp: File) {
        val (folder, page, copy) = withCopy(tmp)
        val found = Conflicts.list(folder).single()
        assertEquals(copy, found.file)
        assertEquals(page, found.page)
        assertTrue(found.title.startsWith("Laptop: "))
        page.delete()
        assertEquals(emptyList<Conflicts.Copy>(), Conflicts.list(folder))
    }

    @Test
    fun `keeping the copy snapshots the page first, then takes the copy's contents`(@TempDir tmp: File) {
        val (folder, page, copy) = withCopy(tmp)
        val before = page.readBytes()
        val live = Folder.readObject(page)!!
        assertTrue(Conflicts.keep(folder, Conflicts.list(folder).single(), now))
        assertFalse(copy.exists())
        val kept = Folder.readObject(page)!!
        assertTrue(Py.string(kept["title"])!!.startsWith("Laptop: "))
        assertEquals(live["uid"], kept["uid"])
        assertEquals(live["created_at"], kept["created_at"])
        assertEquals(now, Py.toFloat(kept["modified_at"]))
        // Keys stay in the file's order, so the header read still works.
        assertEquals(live.keys.toList(), kept.keys.toList())
        val manifest = PyJson.parse(History.manifests(File(folder, History.DIR)).single().readText()) as JsonObject
        assertEquals("pre-restore", Py.string(manifest["label"]))
        val stored = (manifest["pages"] as JsonObject)[Py.string(live["uid"])!!] as JsonObject
        assertEquals(Folder.sha256(before), Py.string(stored["hash"]))
        assertEquals(emptyList<Conflicts.Copy>(), Conflicts.list(folder))
    }

    @Test
    fun `discarding the copy leaves the page as it is`(@TempDir tmp: File) {
        val (folder, page, copy) = withCopy(tmp)
        val before = page.readText()
        assertTrue(Conflicts.discard(Conflicts.list(folder).single()))
        assertFalse(copy.exists())
        assertEquals(before, page.readText())
    }
}
