package org.penultimate.format

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.DynamicTest
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.TestFactory
import org.junit.jupiter.api.io.TempDir
import org.penultimate.format.io.Folder
import org.penultimate.format.io.PageFile
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import org.penultimate.format.model.Page
import org.penultimate.format.model.Stroke
import java.io.File
import java.time.Instant
import java.time.ZoneOffset

/** Ink drawn and erased here is written as the desktop writes it (spec/make_ink_golden.py). */
class InkEditTest {
    private val fixtures = File(System.getProperty("fixtures") ?: "../../spec/fixtures")
    private val golden = PyJson.parse(File(fixtures, "ink_edits.json").readText()) as JsonObject

    @TestFactory
    fun `an edited page is the desktop's text`() = (golden["cases"] as JsonArray).map { raw ->
        val case = raw as JsonObject
        val name = Py.string(case["page"])!!
        DynamicTest.dynamicTest(name) {
            val page = PageFile.load(File(fixtures, "notebook/$name")).page
            val removed = (case["remove"] as JsonArray).map { Py.string(it)!! }.toSet()
            val added = (case["add"] as JsonArray).map { s ->
                s as JsonObject
                Stroke.create(
                    color = Py.string(s["color"])!!,
                    baseWidth = Py.toFloat(s["base_width"])!!,
                    tool = Py.string(s["tool"])!!,
                    points = (s["points"] as JsonArray).map { p -> (p as JsonArray).map { Py.toFloat(it)!! }.toDoubleArray() },
                    createdAt = Py.toFloat(s["created_at"])!!,
                    parentUid = Py.string(s["parent_uid"]),
                    uid = Py.string(s["uid"])!!,
                )
            }
            val edited = page.withStrokes(page.strokes.filter { it.uid !in removed } + added)
                .stamped(Py.toFloat(case["modified_at"])!!)
            assertEquals(Py.string(case["written"]), PyJson.compact(edited.toJson()))
        }
    }

    private fun copy(tmp: File): File = File(tmp, "p.page").also { File(fixtures, "notebook/Mathe/59d7882b7cec.page").copyTo(it) }

    @Test
    fun `saving over the file it read leaves no copy`(@TempDir tmp: File) {
        val file = copy(tmp)
        val loaded = PageFile.load(file)
        val saved = PageFile.save(file, loaded.page.withStrokes(emptyList()), loaded.digest)
        assertNull(saved.conflict)
        assertEquals(Folder.sha256(file.readBytes()), saved.digest)
        assertEquals(listOf("p.page"), tmp.list()!!.toList())
        // and again, from the digest the first save gave
        assertNull(PageFile.save(file, loaded.page, saved.digest).conflict)
    }

    @Test
    fun `a version synced in meanwhile is parked, ours keeps the name`(@TempDir tmp: File) {
        val file = copy(tmp)
        val loaded = PageFile.load(file)
        val theirs = file.readText().replace("\"title\":\"", "\"title\":\"Laptop ")
        file.writeText(theirs)
        val noon = Instant.parse("2026-11-26T12:00:00Z")
        val saved = PageFile.save(file, loaded.page.withStrokes(emptyList()), loaded.digest, noon, ZoneOffset.UTC)
        val parked = saved.conflict!!
        assertEquals("p.penultimate-conflict-20261126-120000.page", parked.name)
        assertEquals(theirs, parked.readText())
        assertEquals(0, (PageFile.load(file).page).strokes.size)
        assertEquals(true, Folder.isConflictName(parked.name))
        // a second one in the same second gets a suffix
        file.writeText(theirs)
        val again = PageFile.save(file, loaded.page, saved.digest, noon, ZoneOffset.UTC)
        assertEquals("p.penultimate-conflict-20261126-120000-1.page", again.conflict!!.name)
    }

    @Test
    fun `stamping touches only modified_at`() {
        val page = PageFile.load(File(fixtures, "notebook/Mathe/59d7882b7cec.page")).page
        val before = page.toJson().keys.toList()
        val after = page.stamped(5.5).toJson()
        assertEquals(before, after.keys.toList())
        assertEquals("5.5", after["modified_at"].toString())
        assertEquals(Page.read(page.toJson()).strokes.size, page.stamped(5.5).strokes.size)
    }
}
