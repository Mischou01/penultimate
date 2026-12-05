package org.penultimate.format.model

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.json.Py
import java.math.BigDecimal
import java.math.RoundingMode

/**
 * Highlights on a PDF page's text (§9), as the desktop's `pdf_highlights.py`
 * makes them: each a run of one page's characters in one colour,
 * `{"page", "color", "start", "end", "rects"}`, the range inclusive.
 */
object PdfHighlights {
    /** One rect per line, `[x, y, w, h]` as fractions of the page from its top left. */
    fun interface Rects {
        fun of(start: Int, end: Int): List<DoubleArray>
    }

    /**
     * [highlights] with characters [start]..[end] of [page] marked in [color].
     * Whatever the run wore before comes off first, so colours never stack; a
     * run that wore [color] throughout is left bare (marking twice unmarks).
     */
    fun toggled(highlights: List<JsonObject>, page: Int, start: Int, end: Int, color: String, rects: Rects): List<JsonObject> {
        val colour = color.lowercase()
        val out = ArrayList<JsonObject>()
        for (h in highlights) {
            val (p, a, b) = span(h)
            if (p != page || b < start || a > end) {
                out += h
                continue
            }
            for ((from, to) in listOf(a to start - 1, end + 1 to b)) {
                if (from > to) continue
                val r = rects.of(from, to)
                if (r.isNotEmpty()) out += JsonObject(h + mapOf("start" to Py.int(from.toLong()), "end" to Py.int(to.toLong()), "rects" to json(r)))
            }
        }
        val r = rects.of(start, end)
        // No rects: only spaces and line breaks, which have nothing to tint.
        if (r.isNotEmpty() && !covered(highlights, page, start, end, colour)) {
            out += JsonObject(mapOf(
                "page" to Py.int(page.toLong()), "color" to Py.str(colour),
                "start" to Py.int(start.toLong()), "end" to Py.int(end.toLong()), "rects" to json(r),
            ))
        }
        return out
    }

    /** Python's `round(x, 5)`: the exact value, halves to even. */
    fun round5(x: Double): Double = BigDecimal(x).setScale(5, RoundingMode.HALF_EVEN).toDouble()

    /** Every character of [start]..[end] already wears [color]. */
    private fun covered(highlights: List<JsonObject>, page: Int, start: Int, end: Int, color: String): Boolean {
        var at = start
        val worn = highlights.filter { span(it).first == page && Py.string(it["color"]) == color }.sortedBy { span(it).second }
        for (h in worn) {
            val (_, a, b) = span(h)
            if (a > at) break
            at = maxOf(at, b + 1)
        }
        return at > end
    }

    private fun span(h: JsonObject) = Triple(
        Py.toInt(h["page"])?.toInt() ?: -1, Py.toInt(h["start"])?.toInt() ?: 0, Py.toInt(h["end"])?.toInt() ?: -1,
    )

    private fun json(rects: List<DoubleArray>) = JsonArray(rects.map { r -> JsonArray(r.map { Py.float(it) }) })
}
