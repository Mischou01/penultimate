package org.penultimate.format

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.DynamicTest
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.TestFactory
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import org.penultimate.format.model.Arrange
import org.penultimate.format.model.Lasso
import org.penultimate.format.model.Page
import org.penultimate.format.model.Selection
import java.io.File
import kotlin.math.abs

/** A selection moved or scaled here lands where the desktop's own overlay puts it (spec/make_selection_golden.py). */
class SelectionEditTest {
    private val fixtures = File(System.getProperty("fixtures") ?: "../../spec/fixtures")
    private val golden = PyJson.parse(File(fixtures, "selection_edits.json").readText()) as JsonObject
    private val now = Py.toFloat(golden["now"])!!
    private val before = Page.read(golden["before"] as JsonObject)

    private fun select(page: Page, uids: List<String>) = Selection(
        page.strokes.map { it.uid }.filter { it in uids }.toSet(),
        page.textBoxes.map { it.uid }.filter { it in uids }.toSet(),
        page.mediaItems.map { it.uid }.filter { it in uids }.toSet(),
    )

    @TestFactory
    fun `a moved or scaled selection is the desktop's`() = (golden["cases"] as JsonArray).map { raw ->
        val case = raw as JsonObject
        DynamicTest.dynamicTest(Py.string(case["name"])!!) {
            val sel = select(before, (case["select"] as JsonArray).map { Py.string(it)!! })
            val move = case["move"] as? JsonArray
            val after: Page
            if (move != null) {
                after = Arrange.move(before, sel, Py.toFloat(move[0])!!, Py.toFloat(move[1])!!, now)
            } else {
                val mode = Py.string((case["scale"] as JsonArray)[0])!!
                val pivot = case["pivot"] as JsonArray
                val f = Py.toFloat(case["factor"])!!
                after = Arrange.scale(before, sel, Py.toFloat(pivot[0])!!, Py.toFloat(pivot[1])!!, f, if (mode in setOf("e", "w")) 1.0 else f, now)
            }
            val want = case["after"] as JsonObject
            val turned = sel.strokes.any { uid -> before.strokes.first { it.uid == uid }.parentUid == "ca7d00000002" }
            val exact = move != null && !turned
            val ours = after.toJson()
            val ignore = setOf("html", "height")
            close(want["media_items"]!!, ours["media_items"]!!, "media", ignore)
            if (sel.media.size == 1 && move == null) {
                // A resized card takes what is drawn on it along; the desktop leaves it behind.
                val f = Py.toFloat(case["factor"])!!
                val c = before.strokes.first { it.parentUid == sel.media.first() }
                val grown = after.strokes.first { it.uid == c.uid }
                assertEquals(Py.toFloat((c.points[1] as JsonArray)[0])!! * f, Py.toFloat((grown.points[1] as JsonArray)[0])!!, 1e-9)
                val t = before.textBoxes.first { it.parentUid == sel.media.first() }
                assertEquals(t.y * f, after.textBoxes.first { it.uid == t.uid }.y, 1e-9)
                return@dynamicTest
            }
            if (exact) {
                // A plain move writes the very same numbers.
                assertEquals(PyJson.compact(want["strokes"]!!), PyJson.compact(ours["strokes"]!!))
                assertEquals(PyJson.compact(want["media_items"]!!), PyJson.compact(ours["media_items"]!!))
            } else {
                close(want["strokes"]!!, ours["strokes"]!!, "strokes")
            }
            close(want["text_boxes"]!!, ours["text_boxes"]!!, "text", ignore)
        }
    }

    /** Equal, numbers within a whisker; keys in [ignore] are not compared. */
    private fun close(want: JsonElement, got: JsonElement, at: String, ignore: Set<String> = emptySet()) {
        when (want) {
            is JsonObject -> {
                got as JsonObject
                assertEquals(want.keys - ignore, got.keys - ignore, at)
                for (k in want.keys - ignore) close(want[k]!!, got[k]!!, "$at.$k", ignore)
            }
            is JsonArray -> {
                got as JsonArray
                assertEquals(want.size, got.size, at)
                want.indices.forEach { close(want[it], got[it], "$at[$it]", ignore) }
            }
            is JsonPrimitive -> {
                val a = if (want.isString) null else Py.toFloat(want)
                val b = if ((got as JsonPrimitive).isString) null else Py.toFloat(got)
                if (a != null && b != null) assertTrue(abs(a - b) <= 1e-9 * maxOf(1.0, abs(a)), "$at: $a vs $b")
                else assertEquals(want, got, at)
            }
        }
    }

    @Test
    fun `a card goes with what is drawn on it, highlights come off their words`() {
        val card = before.mediaItems.first().uid
        val page = before.withMedia(before.mediaItems.map {
            if (it.uid != card) it else it.withHighlights(listOf(
                PyJson.parse("""{"page":0,"start":1,"end":4,"color":"#ffdd00","rects":[]}""") as JsonObject,
                PyJson.parse("""{"page":0,"start":9,"end":12,"color":"#ffdd00","rects":[]}""") as JsonObject,
            ))
        })
        val gone = Arrange.delete(page, Selection(media = setOf(card)))
        assertTrue(gone.strokes.none { it.parentUid == card } && gone.textBoxes.none { it.parentUid == card })
        assertEquals(before.mediaItems.size - 1, gone.mediaItems.size)

        val mark = Selection.Mark(card, 0, 9, 12)
        val unmarked = Arrange.delete(page, Selection(marks = setOf(mark)))
        assertEquals(listOf(1L), unmarked.mediaItems.first().highlights.map { Py.toInt(it["start"]) })
        val recoloured = Arrange.recolour(page, Selection(strokes = setOf("a00000000001"), marks = setOf(mark)), "#C0392B")
        assertEquals("#C0392B", recoloured.strokes.first { it.uid == "a00000000001" }.color)
        assertEquals(listOf("#ffdd00", "#c0392b"), recoloured.mediaItems.first().highlights.map { Py.string(it["color"]) })
    }

    @Test
    fun `a duplicate comes off its card into the scene, nudged and on top`() {
        var n = 0
        val (page, copy) = Arrange.duplicate(before, Selection(strokes = setOf("c00000000003"), texts = setOf("7e0000000002")), uid = { "copy${n++}" })
        val stroke = page.strokes.last()
        assertEquals(setOf("copy0"), copy.strokes)
        assertEquals(null, stroke.parentUid)
        // (20.5, 30.25) on the card at (300.25, 400.5), then 24 down and right.
        assertEquals(listOf(344.75, 454.75), (stroke.points[0] as JsonArray).take(2).map { Py.toFloat(it) })
        val box = page.textBoxes.last()
        assertEquals(listOf(354.25, 535.0, null), listOf(box.x, box.y, box.parentUid))
        assertEquals(before.strokes.size + 1, page.strokes.size)
    }

    @Test
    fun `a loop takes what is mostly inside it`() {
        fun loop(l: Double, t: Double, r: Double, b: Double) = doubleArrayOf(l, t, r, t, r, b, l, b)
        // Around stroke a (100-160, 190-215) and the free box (120-300, 320-360).
        val sel = Lasso.pick(before, loop(80.0, 180.0, 320.0, 370.0))
        assertEquals(setOf("a00000000001", "b00000000002"), sel.strokes)
        assertEquals(setOf("7e0000000001"), sel.texts)
        assertTrue(sel.media.isEmpty())
        // The card at (300.25, 400.5) 240×180 with all that is on it.
        val card = Lasso.pick(before, loop(290.0, 390.0, 560.0, 600.0))
        assertEquals(setOf("ca7d00000001"), card.media)
        assertEquals(setOf("c00000000003"), card.strokes)
        assertEquals(setOf("7e0000000002"), card.texts)
        // Only the left third of the box: its centre is out, three of nine points in.
        assertTrue(Lasso.pick(before, loop(110.0, 310.0, 170.0, 370.0)).texts.isEmpty())
        // A loop that crosses itself: both lobes of the bow tie are in, the gap between them out.
        val bow = doubleArrayOf(0.0, 0.0, 10.0, 10.0, 10.0, 0.0, 0.0, 10.0)
        assertTrue(Lasso.contains(bow, 2.0, 5.0) && Lasso.contains(bow, 8.0, 5.0) && !Lasso.contains(bow, 5.0, 2.0))
    }

    @Test
    fun `the paper's edge pushes a selection back as one shift`() {
        val a4 = Page.read(PyJson.parse("""{"uid":"x","layout":"a4","strokes":[],"text_boxes":[],"media_items":[]}""") as JsonObject)
        assertEquals(listOf(10.0, 0.0), Arrange.correction(a4, -10.0, 50.0, 40.0, 90.0).toList())
        assertEquals(listOf(0.0, 0.0), Arrange.correction(a4, -10.0, 50.0, 2000.0, 90.0).toList(), "wider than the paper: left alone")
        val open = Page.read(PyJson.parse("""{"uid":"x","layout":"infinite","strokes":[],"text_boxes":[],"media_items":[]}""") as JsonObject)
        assertEquals(listOf(0.0, 0.0), Arrange.correction(open, -1e6, -1e6, 0.0, 0.0).toList())
    }
}
