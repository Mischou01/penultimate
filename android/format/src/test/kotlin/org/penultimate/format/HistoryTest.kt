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

    private fun firstPage(folder: File) = Folder.children(folder).filter(Folder::isSectionDir).flatMap(Folder::pageFiles).first()

    private fun uidOf(page: File) = Py.string(Folder.readObject(page)!!["uid"])!!

    @Test
    fun `untouched snapshots are one version, dated when the content first appeared`(@TempDir tmp: File) {
        val folder = copy(tmp)
        val page = firstPage(folder)
        val uid = uidOf(page)
        History.snapshot(folder, History.OPEN, noon, utc)
        // Another page changes: a new snapshot, but this page looks the same.
        val other = Folder.children(folder).filter(Folder::isSectionDir).flatMap(Folder::pageFiles).first { it != page }
        other.appendText(" ")
        History.snapshot(folder, History.AUTOSAVE, noon + 900, utc)
        page.appendText(" ")
        History.snapshot(folder, History.BEFORE_SYNC, noon + 1800, utc)

        val versions = History.versions(folder, uid)
        assertEquals(2, versions.size)
        assertEquals(History.BEFORE_SYNC, versions[0].label)
        assertEquals(noon, versions[1].createdAt)
        assertEquals(noon + 900, versions[1].lastSeenAt)
        assertEquals(History.OPEN, versions[1].label)
    }

    @Test
    fun `a restore brings the bytes back, keeps the uid, stamps the edit and saves what was there`(@TempDir tmp: File) {
        val folder = copy(tmp)
        val page = firstPage(folder)
        val uid = uidOf(page)
        History.snapshot(folder, History.OPEN, noon, utc)
        val old = History.versions(folder, uid).single()
        val changed = PyJson.parse(page.readText()) as JsonObject
        page.writeText(PyJson.compact(JsonObject(changed + ("title" to Py.str("Renamed")))))

        assertEquals(true, History.restore(folder, page, uid, old.hash, noon + 60))
        val back = PyJson.parse(page.readText()) as JsonObject
        val stored = PyJson.parse(String(History.read(folder, old.hash)!!)) as JsonObject
        assertEquals(stored["title"], back["title"])
        assertEquals(changed.keys.toList(), back.keys.toList())
        if ("modified_at" in back) assertEquals(noon + 60, Py.toFloat(back["modified_at"]))
        // The renamed page went to history first.
        assertEquals(listOf("Renamed", old.title), History.versions(folder, uid).map { it.title })
        assertEquals(History.PRE_RESTORE, History.versions(folder, uid)[0].label)
        assertEquals(false, History.restore(folder, page, uid, "0".repeat(64), noon + 120))
    }

    @Test
    fun `pruning ages snapshots out but keeps the newest, and sweeps their objects`(@TempDir tmp: File) {
        val folder = copy(tmp)
        val page = firstPage(folder)
        History.snapshot(folder, History.OPEN, noon, utc)
        page.appendText(" ")
        History.snapshot(folder, History.AUTOSAVE, noon + 60, utc)
        val objects = { File(folder, ".history/objects").walkTopDown().count { it.isFile } }
        val before = objects()

        History.prune(folder, now = noon + 30 * 86_400.0)
        assertEquals(listOf("20261123T120100.json"), History.manifests(File(folder, ".history")).map { it.name })
        assertEquals(before - 1, objects())

        History.prune(folder, now = noon + 60 * 86_400.0)
        assertEquals(1, History.manifests(File(folder, ".history")).size)
        History.clear(folder)
        assertEquals(0L, History.usage(folder))
    }

    @Test
    fun `another device's page a merge went against is a labelled version of its own`(@TempDir tmp: File) {
        val folder = copy(tmp)
        val page = firstPage(folder)
        val uid = uidOf(page)
        History.snapshot(folder, History.BEFORE_SYNC, 1_000.0, ZoneOffset.UTC)
        val theirs = """{"uid":"$uid","title":"From the laptop","strokes":[]}""".toByteArray()
        History.keepPageVersion(folder, theirs, History.OVERRULED, 1_001.0, ZoneOffset.UTC)
        page.writeText(page.readText().replaceFirst("\"title\":", "\"title\":\"merged\",\"was\":"))
        History.snapshot(folder, History.AUTOSAVE, 1_002.0, ZoneOffset.UTC)

        val versions = History.versions(folder, uid)
        assertEquals(listOf(History.AUTOSAVE, History.OVERRULED, History.BEFORE_SYNC), versions.map { it.label })
        assertEquals("From the laptop", versions[1].title)
        assertArrayEquals(theirs, History.read(folder, versions[1].hash))
        // Other pages see no gap in their history.
        val other = Folder.children(folder).filter(Folder::isSectionDir).flatMap(Folder::pageFiles).drop(1).firstOrNull()
        if (other != null) assertEquals(1, History.versions(folder, uidOf(other)).size)
    }

    @Test
    fun `our own page a merge went against says so over before-sync`(@TempDir tmp: File) {
        val folder = copy(tmp)
        val page = firstPage(folder)
        History.snapshot(folder, History.BEFORE_SYNC, 1_000.0, ZoneOffset.UTC)
        History.keepPageVersion(folder, page.readBytes(), History.OVERRULED, 1_001.0, ZoneOffset.UTC)
        assertEquals(listOf(History.OVERRULED), History.versions(folder, uidOf(page)).map { it.label })
    }

    @Test
    fun `a version says which device it was last edited on`(@TempDir tmp: File) {
        val folder = copy(tmp)
        val page = firstPage(folder)
        History.snapshot(folder, History.AUTOSAVE, 1_000.0, ZoneOffset.UTC)
        // The fixtures were written by "Spec laptop" (spec/make_fixtures.py).
        page.writeText(page.readText().replace("{\"kind\":\"laptop\",\"name\":\"Spec laptop\"}", "{\"kind\":\"phone\",\"name\":\"Pixel\"}"))
        History.snapshot(folder, History.AUTOSAVE, 1_001.0, ZoneOffset.UTC)
        assertEquals(
            listOf(History.Device("phone", "Pixel"), History.Device("laptop", "Spec laptop")),
            History.versions(folder, uidOf(page)).map { it.editedOn },
        )
    }
}
