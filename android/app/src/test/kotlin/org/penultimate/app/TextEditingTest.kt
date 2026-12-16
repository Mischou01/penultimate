package org.penultimate.app

import android.app.Activity
import android.graphics.Bitmap
import android.graphics.Canvas
import android.os.SystemClock
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputConnection
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.penultimate.app.page.PageEditor
import org.penultimate.app.page.PageView
import org.penultimate.app.page.TextLook
import org.penultimate.format.html.QtHtml
import org.penultimate.format.html.TextEdit
import org.penultimate.format.io.PageFile
import org.penultimate.format.model.TextBox
import org.penultimate.render.PageScene
import org.penultimate.render.media.MediaLoader
import org.penultimate.render.text.Fonts
import org.penultimate.render.text.TextDrawable
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowLooper
import java.io.File

/** Typing in a text box on a page: what the keyboard and fingers do ends up on the page. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], qualifiers = "w411dp-h891dp-xxhdpi")
class TextEditingTest {
    @get:Rule val tmp = TemporaryFolder()
    private lateinit var view: PageView
    private lateinit var editor: PageEditor
    private lateinit var scene: PageScene
    private var look: TextLook? = null

    @Before
    fun open() = open("36a954296732.page")

    private fun open(page: String) {
        val notebook = File(System.getProperty("fixtures"), "notebook")
        val file = File(tmp.root, "p.page")
        notebook.walk().first { it.name == page }.copyTo(file, overwrite = true)
        editor = PageEditor(file, PageFile.load(file))
        val activity = Robolectric.buildActivity(Activity::class.java).setup().get()
        scene = PageScene(editor.page, notebook, Fonts(activity.assets), MediaLoader()) {}
        view = PageView(activity)
        activity.setContentView(view)
        view.measure(View.MeasureSpec.makeMeasureSpec(W, View.MeasureSpec.EXACTLY), View.MeasureSpec.makeMeasureSpec(H, View.MeasureSpec.EXACTLY))
        view.layout(0, 0, W, H)
        fun changed() { scene.update(editor.page); view.pageChanged() }
        view.onText = { box -> editor.edit { it.withTextBox(box) }; changed() }
        view.onTextGone = { uid -> editor.edit { it.withoutTextBox(uid) }; changed() }
        view.onTextLook = { look = it }
        view.onTextOpen = { view.tool = PageView.Tool.TEXT }
        view.onTextUndo = { redo -> view.commitText(); if (redo) editor.redo() else editor.undo(); changed() }
        view.show(scene, 200f)
        draw()
        view.tool = PageView.Tool.TEXT
    }

    private fun draw() = view.draw(Canvas(Bitmap.createBitmap(W, H, Bitmap.Config.ARGB_8888)))
    private fun pass(ms: Long) { ShadowLooper.idleMainLooper(ms, java.util.concurrent.TimeUnit.MILLISECONDS); draw() }

    private fun onScreen(x: Double, y: Double) = floatArrayOf(x.toFloat(), y.toFloat()).also(view.toScreen::mapPoints)

    private fun tap(x: Double, y: Double) {
        val (px, py) = onScreen(x, y)
        val t = SystemClock.uptimeMillis()
        view.dispatchTouchEvent(MotionEvent.obtain(t, t, MotionEvent.ACTION_DOWN, px, py, 0))
        view.dispatchTouchEvent(MotionEvent.obtain(t, t + 20, MotionEvent.ACTION_UP, px, py, 0))
        pass(600)
    }

    private fun connect(): InputConnection = view.onCreateInputConnection(EditorInfo())!!
    private fun plain(box: TextBox) = TextEdit(QtHtml.parse(box.html)).text

    /** An empty place on the page to start a new box in. */
    private fun emptySpot(): Pair<Double, Double> {
        for (y in 200..1000 step 20) for (x in 60..500 step 20) {
            if (scene.textAt(x.toFloat(), y.toFloat(), 30f) == null && scene.cardAt(x.toFloat(), y.toFloat()) == null) return x.toDouble() to y.toDouble()
        }
        error("no empty place")
    }

    private fun startNew(): InputConnection {
        val (x, y) = emptySpot()
        tap(x, y)
        assertTrue(view.editingText)
        return connect()
    }

    private fun newest() = editor.page.textBoxes.last()

    @Test
    fun `a tap starts a box, what is typed lands on the page and undo takes it off again`() {
        val before = editor.page.textBoxes
        val ic = startNew()
        assertEquals("nothing typed, nothing on the page", before, editor.page.textBoxes)
        ic.setComposingText("Hal", 1)
        ic.setComposingText("Hallo", 1)
        ic.commitText("Hallo ", 1)
        ic.commitText("Welt", 1)
        pass(1000)
        assertEquals(before.size + 1, editor.page.textBoxes.size)
        val box = newest()
        assertEquals("Hallo Welt", plain(box))
        assertTrue(box.autoWidth)
        assertTrue("as wide as its text, not ${box.width}", box.width in 60.0..80.0)
        assertEquals("Hallo Welt", ic.getTextBeforeCursor(50, 0).toString())
        view.onTextUndo!!(false)
        assertEquals(before, editor.page.textBoxes)
        assertFalse(view.editingText)
        assertNull(look)
    }

    @Test
    fun `a dash and a space make a list, and the keyboard is told`() {
        val ic = startNew()
        for (c in "- eins\nzwei") ic.commitText(c.toString(), 1)
        assertEquals("eins\nzwei", connect().getTextBeforeCursor(50, 0).toString())
        assertTrue(look!!.bullets)
        view.endText()
        val lines = QtHtml.parse(newest().html).blocks
        assertEquals(listOf(true, true), lines.map { it.list != null })
        assertTrue(lines[0].list === lines[1].list)
    }

    @Test
    fun `deleting back over the start of an item leaves the list, not the line`() {
        var ic = startNew()
        for (c in "- eins\nzwei") ic.commitText(c.toString(), 1)
        ic = connect()
        ic.setSelection(5, 5)
        ic.deleteSurroundingText(1, 0)
        assertFalse(look!!.bullets)
        assertEquals("eins\nzwei", connect().run { getTextBeforeCursor(50, 0).toString() + getTextAfterCursor(50, 0) })
    }

    @Test
    fun `bold from the row is worn by what comes next and is a step of its own`() {
        val ic = startNew()
        ic.commitText("a ", 1)
        view.format { toggleBold() }
        assertTrue(look!!.bold)
        ic.commitText("fett", 1)
        pass(1000)
        assertTrue("font-weight:700;\">fett" in newest().html)
        view.onTextUndo!!(false)
        assertTrue(view.editingText)
        assertEquals("a ", plain(newest()))
        assertEquals("a ", connect().getTextBeforeCursor(50, 0).toString())
    }

    @Test
    fun `a correction to the word before the caret keeps the rest`() {
        val ic = startNew()
        ic.commitText("ein teh", 1)
        ic.beginBatchEdit()
        ic.deleteSurroundingText(3, 0)
        ic.commitText("the ", 1)
        ic.endBatchEdit()
        view.endText()
        assertEquals("ein the ", plain(newest()))
    }

    @Test
    fun `a box opened and left alone stays as it was, byte for byte`() {
        for (name in listOf("36a954296732.page", "9e04e9a6e223.page", "a8ff2d6d0365.page")) {
            open(name)
            val page = editor.page
            assertTrue(page.textBoxes.isNotEmpty())
            for (box in page.textBoxes) {
                view.tool = PageView.Tool.TEXT
                val spot = scene.spot(TextDrawable(box, scene.fonts))
                val p = floatArrayOf(box.width.toFloat() - 2f, box.height.toFloat() - 2f).also(spot.toScene::mapPoints)
                tap(p[0].toDouble(), p[1].toDouble())
                assertTrue("$name ${box.uid}", view.editingText)
                val ic = connect()
                ic.setSelection(0, 0)
                ic.setSelection(1, 3)
                view.endText()
                pass(600)
            }
            assertTrue(name, page === editor.page)
            assertFalse(editor.canUndo)
        }
    }

    @Test
    fun `a box emptied is taken off the page when it is left`() {
        val ic = startNew()
        ic.commitText("weg", 1)
        pass(1000)
        val n = editor.page.textBoxes.size
        view.dispatchKeyEvent(KeyEvent(KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_DEL))
        ic.deleteSurroundingText(2, 0)
        view.endText()
        assertEquals(n - 1, editor.page.textBoxes.size)
    }

    @Test
    fun `the page comes close enough to read and goes back after`() {
        val zoom = view.zoom
        startNew()
        assertTrue("${view.zoom}", view.zoom > zoom)
        view.footInset = 1100f
        draw()
        view.endText()
        pass(600)
        assertEquals(zoom, view.zoom, 1e-3f)
    }

    @Test
    fun `another tool ends typing`() {
        startNew()
        assertNotNull(look)
        view.tool = PageView.Tool.PEN
        assertFalse(view.editingText)
        assertNull(look)
    }

    @Test
    fun `a checkbox is ticked by a tap while reading`() {
        val ic = startNew()
        for (c in "[] Milch") ic.commitText(c.toString(), 1)
        view.endText()
        pass(600)
        view.tool = null
        val box = newest()
        assertEquals("☐ Milch", plain(box))
        tap(box.x + 6, box.y + 8)
        assertEquals("☑ Milch", plain(newest()))
        assertFalse(view.editingText)
    }

    @Test
    fun `a double tap on text while reading opens it`() {
        val ic = startNew()
        ic.commitText("Wort", 1)
        view.endText()
        pass(600)
        view.tool = null
        val (x, y) = newest().let { onScreen(it.x + 10, it.y + 8) }
        val t = SystemClock.uptimeMillis()
        for (at in listOf(0L, 120L)) {
            view.dispatchTouchEvent(MotionEvent.obtain(t + at, t + at, MotionEvent.ACTION_DOWN, x, y, 0))
            view.dispatchTouchEvent(MotionEvent.obtain(t + at, t + at + 20, MotionEvent.ACTION_UP, x, y, 0))
        }
        assertTrue(view.editingText)
        assertEquals(PageView.Tool.TEXT, view.tool)
    }

    @Test
    fun `a copied formula comes along under an id of its own`() {
        val source = editor.page.textBoxes.first { b -> b.equations.isNotEmpty() && b.parentUid == null && QtHtml.parse(b.html).complete }
        tap(source.x + source.width / 2, source.y + source.height / 2)
        connect().performContextMenuAction(android.R.id.selectAll)
        connect().performContextMenuAction(android.R.id.copy)
        view.endText()
        pass(600)
        startNew().performContextMenuAction(android.R.id.paste)
        view.endText()
        val box = newest()
        assertEquals(plain(source), plain(box))
        assertTrue(box.uid != source.uid && box.equations.isNotEmpty())
        val ids = Regex("eqn:(\\w+)").findAll(box.html).map { it.groupValues[1] }.toSet()
        assertEquals(ids, box.equations.keys)
        assertTrue(ids.none { it in source.equations })
    }

    @Test
    fun `text changed elsewhere meanwhile is what is edited from then on`() {
        val ic = startNew()
        ic.commitText("hier", 1)
        pass(1000)
        val theirs = newest().let { it.written(it.html.replace("hier", "hier und dort"), it.equations, 1.0) }
        editor.edit { it.withTextBox(theirs) }
        scene = PageScene(editor.page, File(System.getProperty("fixtures"), "notebook"), scene.fonts, MediaLoader()) {}
        view.show(scene, 200f)
        assertTrue(view.editingText)
        connect().commitText("!", 1)
        view.endText()
        assertEquals("hier und dort!", plain(newest()))
    }

    private fun selection() = connect().getExtractedText(null, 0)!!.let { it.selectionStart to it.selectionEnd }

    private fun startWith(text: String): InputConnection {
        val ic = startNew()
        for (c in text) ic.commitText(c.toString(), 1)
        pass(1000)
        return ic
    }

    @Test
    fun `bold goes on and off again whichever way the text was selected`() {
        for ((from, to) in listOf(5 to 9, 9 to 5)) {
            startWith("eins zwei drei").setSelection(from, to)
            val before = newest().html
            view.format { toggleBold() }
            assertTrue("$from to $to", look!!.bold)
            assertTrue("font-weight:700;\">zwei<" in newest().html)
            view.format { toggleBold() }
            assertFalse("$from to $to", look!!.bold)
            assertEquals(before, newest().html)
            view.endText()
            pass(600)
        }
    }

    @Test
    fun `undoing a style keeps the selection`() {
        startWith("eins zwei drei").setSelection(9, 5)
        view.format { toggleBold() }
        view.onTextUndo!!(false)
        assertFalse("700" in newest().html)
        assertEquals(9 to 5, selection())
    }

    @Test
    fun `undoing a repeated word leaves the caret after the first`() {
        val ic = startWith("hallo")
        ic.commitText("hallo", 1)
        pass(1000)
        view.onTextUndo!!(false)
        assertEquals("hallo", plain(newest()))
        assertEquals(5 to 5, selection())
    }

    @Test
    fun `the page read again leaves the caret where it is`() {
        startWith("eins zwei drei").setSelection(6, 6)
        val box = newest()
        editor.edit { it.withTextBox(box.written(box.html, box.equations, 1.0)) }
        scene.update(editor.page)
        view.pageChanged()
        assertEquals(6 to 6, selection())
    }

    @Test
    fun `a long press keeps the whole word and drags on by words`() {
        startWith("eins zwei drei")
        val box = newest()
        val t = SystemClock.uptimeMillis()
        fun send(action: Int, x: Double, after: Long) =
            onScreen(box.x + x, box.y + 8).let { (px, py) -> view.dispatchTouchEvent(MotionEvent.obtain(t, t + after, action, px, py, 0)) }
        send(MotionEvent.ACTION_DOWN, box.width * 0.5, 0)
        pass(700)
        assertEquals(5 to 9, selection())
        send(MotionEvent.ACTION_MOVE, box.width * 0.5 + 0.5, 700)
        assertEquals("a finger is never quite still", 5 to 9, selection())
        send(MotionEvent.ACTION_MOVE, box.width * 0.85, 720)
        assertEquals(5 to 14, selection())
        send(MotionEvent.ACTION_MOVE, 8.0, 740)
        assertEquals(9 to 0, selection())
    }

    companion object {
        private const val W = 1233
        private const val H = 2673
    }
}
