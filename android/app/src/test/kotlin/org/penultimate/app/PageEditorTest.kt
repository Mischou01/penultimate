package org.penultimate.app

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.penultimate.app.page.PageEditor
import org.penultimate.format.io.PageFile
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import org.penultimate.format.model.Page
import org.penultimate.format.model.Stroke
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowLooper
import java.io.File

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class PageEditorTest {
    @get:Rule val tmp = TemporaryFolder()

    private val kept = mutableListOf<Page>()

    private fun open(): PageEditor {
        val file = File(tmp.root, "p.page")
        File(System.getProperty("fixtures"), "notebook/Mathe/59d7882b7cec.page").copyTo(file)
        return PageEditor(file, PageFile.load(file)) { kept += page(String(it)) }
    }

    private fun page(text: String) = Page.read(PyJson.parse(text) as JsonObject)

    /** A sync brings the page as another device changed it. */
    private fun PageEditor.synced(change: (Page) -> Page) =
        file.writeText(PyJson.compact(change(PageFile.load(file).page).stamped(1_900_000_000.0).toJson()))

    private fun PageEditor.written() = PageFile.load(file).page.strokes.map { it.uid }

    private fun files() = tmp.root.list()!!.toList()

    private fun dot(x: Double) = Stroke.create("#000000", 2.5, "pen", listOf(doubleArrayOf(x, 0.0, 1.0, 0.0)), 1.0)

    /** Runs a save's write at once, then its completion. */
    private fun PageEditor.saveNow(): Boolean {
        var wrote = false
        save({ work -> wrote = true; work() })
        ShadowLooper.idleMainLooper()
        return wrote
    }

    @Test
    fun `a page only looked at is never written`() {
        val e = open()
        val before = e.file.readBytes()
        assertFalse(e.saveNow())
        assertTrue(before.contentEquals(e.file.readBytes()))
    }

    @Test
    fun `one eraser drag is one step back`() {
        val e = open()
        val original = e.page.strokes
        e.add(dot(1.0))
        e.erase(original[0], merge = false)
        e.erase(original[1], merge = true)
        assertEquals(original.size - 1, e.page.strokes.size)
        e.undo()
        assertEquals(original.size + 1, e.page.strokes.size)
        e.undo()
        assertEquals(original, e.page.strokes)
        assertFalse(e.canUndo)
        e.redo()
        e.redo()
        assertEquals(original.size - 1, e.page.strokes.size)
        assertFalse(e.canRedo)
    }

    @Test
    fun `a drawn stroke is written once, stamped, and reads back`() {
        val e = open()
        e.add(dot(5.0))
        assertTrue(e.saveNow())
        assertFalse(e.saveNow())
        val back = PageFile.load(e.file).page
        assertEquals(e.page.strokes.map { it.uid }, back.strokes.map { it.uid })
        assertTrue(back.modifiedAt > 1_700_000_000.0)
        assertEquals(listOf("p.page"), tmp.root.list()!!.toList())
        // Nothing changed on disk since: no fresh read to adopt.
        assertEquals(null, e.reread())
    }

    @Test
    fun `a version synced in while drawing is merged, and shown once read`() {
        val e = open()
        val there = e.page.strokes.map { it.uid }
        val ours = dot(1.0)
        val theirs = dot(2.0)
        e.add(ours)
        e.synced { it.withStrokes(it.strokes.drop(1) + theirs) }
        assertFalse("ours is still to be written", e.adopt(e.reread()!!))
        e.saveNow()
        val both = there.drop(1).toSet() + ours.uid + theirs.uid
        assertEquals(both, e.written().toSet())
        assertEquals(listOf("p.page"), files())
        assertEquals(1, e.merged)
        assertTrue(e.adopt(e.reread()!!))
        assertEquals(both, e.page.strokes.map { it.uid }.toSet())
        assertEquals(null, e.reread())
        // From here on it saves as any page does.
        val later = dot(3.0)
        e.add(later)
        e.saveNow()
        assertEquals(both + later.uid, e.written().toSet())
        assertEquals(1, e.merged)
        assertTrue(kept.isEmpty())
    }

    @Test
    fun `drawn on while the merge is written, nothing is lost`() {
        val e = open()
        val (first, second, theirs) = List(3) { dot(it.toDouble()) }
        val gone = e.page.strokes[0]
        e.add(first)
        e.synced { it.withStrokes(it.strokes + theirs) }
        e.save({ work -> work(); e.add(second); e.erase(gone, merge = false) })
        ShadowLooper.idleMainLooper()
        assertFalse(e.adopt(e.reread()!!))
        e.saveNow()
        val held = e.written()
        assertTrue(held.containsAll(listOf(first.uid, second.uid, theirs.uid)))
        assertFalse(gone.uid in held)
        assertEquals(held.size, held.toSet().size)
        assertTrue(e.adopt(e.reread()!!))
        assertEquals(held, e.page.strokes.map { it.uid })
        assertEquals(listOf("p.page"), files())
    }

    @Test
    fun `a clash goes as in a sync, and what lost is kept`() {
        val e = open()
        val clash = e.page.strokes[0]
        e.erase(clash, merge = false)
        e.synced { p ->
            val body = p.toJson()
            val strokes = body["strokes"] as JsonArray
            Page.read(JsonObject(body + ("strokes" to JsonArray(listOf(JsonObject(strokes[0] as JsonObject + ("color" to Py.str("#123456")))) + strokes.drop(1)))))
        }
        e.saveNow()
        val stroke = PageFile.load(e.file).page.toJson()["strokes"].let { it as JsonArray }.map { it as JsonObject }.single { Py.string(it["uid"]) == clash.uid }
        assertEquals("#123456", Py.string(stroke["color"]))
        assertFalse(clash.uid in kept.single().strokes.map { it.uid })
        assertEquals(listOf("p.page"), files())
    }

    @Test
    fun `a version that can't be read is still parked beside the page`() {
        val e = open()
        e.add(dot(1.0))
        e.file.writeText("half a pa")
        e.saveNow()
        assertEquals(2, files().size)
        assertEquals("half a pa", File(tmp.root, files().single { it != "p.page" }).readText())
        assertEquals(e.page.strokes.map { it.uid }, e.written())
        assertEquals(0, e.merged)
        assertEquals(null, e.reread())
    }
}
