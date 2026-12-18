package org.penultimate.format

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import org.penultimate.format.model.Page
import org.penultimate.format.model.PaperSheets
import org.penultimate.format.model.Rect
import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals

/** A page is cut into paper where the desktop's printer cuts it (spec/make_paper_golden.py). */
class PaperSheetsTest {
    private fun JsonElement?.rect() = (this as JsonArray).map { Py.toFloat(it)!! }.let { (x, y, w, h) -> Rect(x, y, w, h) }

    @Test
    fun `sheets are the desktop's`() {
        val cases = PyJson.parse(File(System.getProperty("fixtures") ?: "../../spec/fixtures", "paper_sheets.json").readText()) as JsonArray
        for (case in cases.map { it as JsonObject }) {
            val page = Page.read(case["page"] as JsonObject)
            val want = (case["sheets"] as JsonArray).map { it.rect() }
            val got = PaperSheets.of(page, case["content"].rect())
            assertEquals(want.size, got.size, page.title)
            for ((w, g) in want.zip(got)) for ((a, b) in listOf(w.x to g.x, w.y to g.y, w.width to g.width, w.height to g.height))
                assertEquals(a, b, 1e-5, "${page.title}: $want, not $got")
        }
    }
}
