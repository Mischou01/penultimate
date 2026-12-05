package org.penultimate.format.model

import kotlinx.serialization.json.JsonArray
import org.penultimate.format.json.Py
import kotlin.math.cos
import kotlin.math.sin

/**
 * What a lasso loop takes, by the desktop's rules (`SelectionTool.on_release`,
 * `highlight_marks.marks_in`): ink with at least 18% of its points inside (a
 * stroke of up to three points: any), a text box with five of its nine
 * outline points inside, a card with seven, either with its centre inside;
 * highlights with half their lines inside, unless their card is taken whole.
 * The loop is closed and tested even-odd, as a QPainterPath fills.
 */
object Lasso {
    private const val STROKE_RATIO = 0.18
    private const val BOX_POINTS = 5
    private const val CARD_POINTS = 7

    /** [loop] is x0, y0, x1, y1, … in scene units. */
    fun pick(page: Page, loop: DoubleArray): Selection {
        if (loop.size < 6) return Selection()
        val cards = page.mediaItems.associateBy { it.uid }
        fun inside(x: Double, y: Double) = contains(loop, x, y)
        fun toScene(parent: String?, x: Double, y: Double): DoubleArray =
            parent?.let(cards::get)?.let { frame(it, x, y) } ?: doubleArrayOf(x, y)

        val strokes = page.strokes.filter { st ->
            val pts = st.points
            if (pts.isEmpty()) return@filter false
            val n = pts.count { raw ->
                val p = raw as JsonArray
                toScene(st.parentUid, Py.toFloat(p[0])!!, Py.toFloat(p[1])!!).let { inside(it[0], it[1]) }
            }
            n > 0 && (pts.size <= 3 || n.toDouble() / pts.size >= STROKE_RATIO)
        }.map { it.uid }.toSet()

        fun boxTaken(w: Double, h: Double, need: Int, map: (Double, Double) -> DoubleArray): Boolean {
            if (w <= 0 || h <= 0) return false
            val samples = listOf(0.0 to 0.0, w / 2 to 0.0, w to 0.0, w to h / 2, w to h, w / 2 to h, 0.0 to h, 0.0 to h / 2, w / 2 to h / 2)
            val n = samples.count { (x, y) -> map(x, y).let { inside(it[0], it[1]) } }
            return n >= need || map(w / 2, h / 2).let { inside(it[0], it[1]) }
        }
        val texts = page.textBoxes.filter { tb ->
            boxTaken(tb.width, tb.height, BOX_POINTS) { x, y ->
                val local = turn(tb.rotation, x, y)
                toScene(tb.parentUid, tb.x + local[0], tb.y + local[1])
            }
        }.map { it.uid }.toSet()
        val media = page.mediaItems.filter { m -> boxTaken(m.width, m.height, CARD_POINTS) { x, y -> frame(m, x, y) } }.map { it.uid }.toSet()

        val marks = page.mediaItems.filter { it.uid !in media }.flatMap { m ->
            m.highlights.filter { (Py.toInt(it["page"]) ?: -1L).toInt() == m.pageIndex }.mapNotNull { h ->
                val rects = rects(h)
                val n = rects.count { r -> frame(m, (r[0] + r[2] / 2) * m.width, (r[1] + r[3] / 2) * m.height).let { inside(it[0], it[1]) } }
                if (rects.isNotEmpty() && n * 2 >= rects.size) Selection.Mark.of(m.uid, h) else null
            }
        }.toSet()
        return Selection(strokes, texts, media, marks)
    }

    /** A highlight's lines, `[x, y, w, h]` as fractions of its card. */
    fun rects(highlight: kotlinx.serialization.json.JsonObject): List<DoubleArray> =
        (highlight["rects"] as? JsonArray).orEmpty().mapNotNull { r ->
            (r as? JsonArray)?.mapNotNull { Py.toFloat(it) }?.takeIf { it.size >= 4 }?.toDoubleArray()
        }

    /** Card-local ([x], [y]) in scene units. */
    fun frame(card: MediaItem, x: Double, y: Double): DoubleArray =
        turn(card.rotation, x, y).let { doubleArrayOf(it[0] + card.x, it[1] + card.y) }

    private fun turn(degrees: Double, x: Double, y: Double): DoubleArray {
        if (degrees % 360.0 == 0.0) return doubleArrayOf(x, y)
        val r = Math.toRadians(degrees)
        return doubleArrayOf(cos(r) * x - sin(r) * y, sin(r) * x + cos(r) * y)
    }

    /** Even-odd point in polygon; the polygon closes itself. */
    fun contains(loop: DoubleArray, x: Double, y: Double): Boolean {
        var inside = false
        val n = loop.size / 2
        var j = n - 1
        for (i in 0 until n) {
            val xi = loop[2 * i]
            val yi = loop[2 * i + 1]
            val xj = loop[2 * j]
            val yj = loop[2 * j + 1]
            if ((yi > y) != (yj > y) && x < (xj - xi) * (y - yi) / (yj - yi) + xi) inside = !inside
            j = i
        }
        return inside
    }
}
