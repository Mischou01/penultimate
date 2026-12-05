package org.penultimate.format

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.DynamicTest
import org.junit.jupiter.api.TestFactory
import org.penultimate.format.io.PageFile
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import org.penultimate.format.model.PdfHighlights
import java.io.File

/** PDF text marked here is what the desktop makes of it, and writes (spec/make_highlight_golden.py). */
class HighlightEditTest {
    private val fixtures = File(System.getProperty("fixtures") ?: "../../spec/fixtures")
    private val golden = PyJson.parse(File(fixtures, "highlight_edits.json").readText()) as JsonObject

    /** The golden's `rects_for`. */
    private val rects = PdfHighlights.Rects { start, end ->
        (start / 40..end / 40).mapNotNull { line ->
            var a = maxOf(start, line * 40)
            var b = minOf(end, line * 40 + 39)
            if (line == 0) if (a < 30) b = minOf(b, 29) else a = maxOf(a, 35)
            if (a > b) null
            else doubleArrayOf(
                PdfHighlights.round5(0.1 + (a % 40) / 57.0), PdfHighlights.round5(0.0855 + line * 0.0213),
                PdfHighlights.round5((b - a + 1) / 57.0), 0.0189,
            )
        }
    }

    @TestFactory
    fun `a marked card is the desktop's text`() = (golden["cases"] as JsonArray).map { raw ->
        val case = raw as JsonObject
        DynamicTest.dynamicTest(Py.string(case["name"])!!) {
            var page = PageFile.load(File(fixtures, "notebook/${Py.string(case["page"])}")).page
            val uid = Py.string(case["card"])
            val after = case["after"] as JsonArray
            (case["marks"] as JsonArray).forEachIndexed { i, m ->
                m as JsonObject
                val card = page.mediaItems.first { it.uid == uid }
                val marks = PdfHighlights.toggled(card.highlights, card.pageIndex, Py.toInt(m["start"])!!.toInt(),
                    Py.toInt(m["end"])!!.toInt(), Py.string(m["color"])!!, rects)
                page = page.withMedia(page.mediaItems.map { if (it.uid == uid) it.withHighlights(marks) else it })
                assertEquals(PyJson.compact(after[i]), PyJson.compact(JsonArray(marks)), "after mark $i")
            }
            val edited = page.stamped(Py.toFloat(case["modified_at"])!!)
            assertEquals(Py.string(case["written"]), PyJson.compact(edited.toJson()))
        }
    }
}
