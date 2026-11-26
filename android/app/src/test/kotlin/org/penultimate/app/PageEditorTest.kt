package org.penultimate.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.penultimate.app.page.PageEditor
import org.penultimate.format.io.PageFile
import org.penultimate.format.model.Stroke
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowLooper
import java.io.File

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class PageEditorTest {
    @get:Rule val tmp = TemporaryFolder()

    private fun open(): PageEditor {
        val file = File(tmp.root, "p.page")
        File(System.getProperty("fixtures"), "notebook/Mathe/59d7882b7cec.page").copyTo(file)
        return PageEditor(file, PageFile.load(file))
    }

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
}
