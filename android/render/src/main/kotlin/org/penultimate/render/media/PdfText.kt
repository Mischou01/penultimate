package org.penultimate.render.media

import org.penultimate.format.model.PdfHighlights
import kotlin.math.max
import kotlin.math.min

/**
 * One PDF page's characters, pdfium's numbering as the desktop's pypdfium2
 * counts them, and each one's box in page points from the top left
 * ([boxes] holds left, top, right, bottom per character; all zero for one
 * without a box). The rules are the desktop's `pdf_text_overlay.py`.
 */
class PdfText(val text: String, private val boxes: FloatArray, val width: Float, val height: Float) {
    val count: Int get() = text.length

    private fun has(i: Int) = boxes[i * 4 + 2] - boxes[i * 4] > 0 || boxes[i * 4 + 3] - boxes[i * 4 + 1] > 0

    /** The character nearest page point ([x], [y]) among those within a few points of it, or -1. */
    fun charAt(x: Float, y: Float): Int {
        var best = -1
        var bestDist = Float.MAX_VALUE
        for (i in 0 until count) {
            if (!has(i)) continue
            val l = boxes[i * 4]; val t = boxes[i * 4 + 1]; val r = boxes[i * 4 + 2]; val b = boxes[i * 4 + 3]
            if (x < l - TOLERANCE || x > r + TOLERANCE || y < t - TOLERANCE || y > b + TOLERANCE) continue
            val dx = x - (l + r) / 2
            val dy = y - (t + b) / 2
            val d = dx * dx + dy * dy
            if (d < bestDist) { bestDist = d; best = i }
        }
        return best
    }

    /** Character [i]'s box (left, top, right, bottom), in page points. */
    fun box(i: Int): FloatArray = boxes.copyOfRange(i * 4, i * 4 + 4)

    /** The word round character [i]: the run of letters and digits it sits in. */
    fun word(i: Int): IntRange {
        if (i !in 0 until count) return IntRange.EMPTY
        var a = i
        var b = i
        while (a > 0 && text[a - 1].isLetterOrDigit()) a--
        while (b < count - 1 && text[b + 1].isLetterOrDigit()) b++
        return a..b
    }

    /**
     * One box per line that characters [start]..[end] cross. Lines are runs of
     * glyphs sharing a band; a glyph whose middle falls outside the current
     * band, or that jumps back leftwards, starts the next one.
     */
    fun lineBoxes(start: Int, end: Int): List<FloatArray> {
        val lines = ArrayList<FloatArray>()
        for (i in max(0, start)..min(end, count - 1)) {
            val l = boxes[i * 4]; val t = boxes[i * 4 + 1]; val r = boxes[i * 4 + 2]; val b = boxes[i * 4 + 3]
            if (r - l <= 0 || b - t <= 0) continue
            val line = lines.lastOrNull()
            val mid = (t + b) / 2
            if (line != null && mid in line[1]..line[3] && l >= line[2] - (line[3] - line[1])) {
                line[0] = min(line[0], l); line[1] = min(line[1], t); line[2] = max(line[2], r); line[3] = max(line[3], b)
            } else lines += floatArrayOf(l, t, r, b)
        }
        return lines
    }

    /** The lines of [start]..[end] as a highlight's rects: `[x, y, w, h]`, fractions of the page. */
    fun highlightRects(start: Int, end: Int): List<DoubleArray> {
        val w = (if (width > 0) width else 1f).toDouble()
        val h = (if (height > 0) height else 1f).toDouble()
        return lineBoxes(start, end).map { (l, t, r, b) ->
            doubleArrayOf(
                PdfHighlights.round5(l / w), PdfHighlights.round5(t / h),
                PdfHighlights.round5((r - l) / w), PdfHighlights.round5((b - t) / h),
            )
        }
    }

    private companion object {
        /** How far off a character, in points, a press still finds it. */
        const val TOLERANCE = 5f
    }
}
