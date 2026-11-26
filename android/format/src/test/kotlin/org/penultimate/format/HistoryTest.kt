package org.penultimate.format

import kotlinx.serialization.json.JsonObject
import org.junit.jupiter.api.Assertions.assertArrayEquals
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertNotNull
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.io.TempDir
import org.penultimate.format.io.Folder
import org.penultimate.format.io.History
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import java.io.File
import java.time.ZoneOffset
import java.util.zip.InflaterInputStream

/** The phone's snapshots are the desktop's (spec/make_history_golden.py). */
class HistoryTest {
    private val fixtures = File(System.getProperty("fixtures") ?: "../../spec/fixtures")
    private val utc = ZoneOffset.UTC
    private val noon = 1795435200.0 // 2026-11-23 12:00 UTC

    private fun copy(tmp: File) = File(tmp, "notebook").also { File(fixtures, "notebook").copyRecursively(it) }

    @Test
    fun `a snapshot of the fixture notebook is the one the desktop takes`(@TempDir tmp: File) {
        val folder = copy(tmp)
        val id = History.snapshot(folder, "pre-restore", noon, utc)
        assertEquals("20261123T120000", id)
        val written = File(folder, ".history/snapshots/$id.json").readText()
        val manifest = PyJson.parse(written) as JsonObject
        assertEquals(noon, Py.toFloat(manifest["created_at"]))
        val golden = PyJson.parse(File(fixtures, "history_snapshot.json").readText()) as JsonObject
        assertEquals(JsonObject(golden - "created_at"), JsonObject(manifest - "created_at"))
        // Compact, keys in the desktop's order.
        assertEquals(PyJson.compact(manifest), written)
        assertEquals(golden.keys.toList(), manifest.keys.toList())

        for (child in Folder.children(folder).filter(Folder::isSectionDir)) for (page in Folder.pageFiles(child)) {
            val raw = page.readBytes()
            val hash = Folder.sha256(raw)
            val stored = File(folder, ".history/objects/${hash.take(2)}/${hash.drop(2)}")
            assertArrayEquals(raw, InflaterInputStream(stored.inputStream()).use { it.readBytes() }, page.name)
        }
    }

    @Test
    fun `nothing changed means no new snapshot, a changed page a new one a second on`(@TempDir tmp: File) {
        val folder = copy(tmp)
        assertNotNull(History.snapshot(folder, "a", noon, utc))
        assertNull(History.snapshot(folder, "b", noon + 30, utc))
        val page = Folder.children(folder).filter(Folder::isSectionDir).flatMap(Folder::pageFiles).first()
        page.writeText(page.readText().replaceFirst("\"title\":\"", "\"title\":\"X"))
        assertEquals("20261123T120001", History.snapshot(folder, "c", noon, utc))
        assertEquals(2, History.manifests(File(folder, History.DIR)).size)
        assertEquals(0, File(folder, History.DIR).walk().count { it.name.endsWith(".tmp") }, "temp files left behind")
    }
}
