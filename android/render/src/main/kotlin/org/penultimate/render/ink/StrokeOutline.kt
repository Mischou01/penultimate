package org.penultimate.render.ink

import kotlinx.serialization.json.JsonArray
import org.penultimate.format.json.Py
import org.penultimate.format.model.Stroke

/**
 * Everything needed to draw one stroke, worked out once: the pieces to stroke
 * and how wide, a dot, or a shape's outline. Plain data, no android.graphics.
 */
class StrokeOutline private constructor(
    val kind: Kind,
    /** Freehand and curves: each chunk's path and width. */
    val chunks: List<Pair<List<PathOp>, Double>>,
    /** The centre line: what a fill closes, and what dashes run along. */
    val center: List<PathOp>,
    /** A curved arrow's head, stroked at [shapeWidth]. */
    val head: List<PathOp>,
    val shapeWidth: Double,
    /** Width of a dashed or dotted stroke's pen: base width at the average raw pressure. */
    val styledWidth: Double,
    val dotX: Double = 0.0,
    val dotY: Double = 0.0,
    val dotRadius: Double = 0.0,
) {
    enum class Kind { EMPTY, DOT, FREEHAND, CURVE, SHAPE }

    companion object {
        private val SHAPES = setOf(
            "line", "rectangle", "ellipse", "triangle", "arrow", "double_arrow", "curve", "curved_arrow", "axes",
        )

        fun of(stroke: Stroke): StrokeOutline {
            val points = stroke.points
            val n = points.size
            val xs = DoubleArray(n)
            val ys = DoubleArray(n)
            val pr = DoubleArray(n)
            points.forEachIndexed { i, p ->
                val t = p as JsonArray
                xs[i] = Py.toFloat(t[0]) ?: 0.0
                ys[i] = Py.toFloat(t[1]) ?: 0.0
                pr[i] = Py.toFloat(t[2]) ?: 1.0
            }
            val base = stroke.baseWidth
            val shape = stroke.shape
            if (n == 0) return StrokeOutline(Kind.EMPTY, emptyList(), emptyList(), emptyList(), 0.0, 0.0)
            // A quick tap often records several samples on one spot: still a dot.
            if (shape == null && (1 until n).all { xs[it] == xs[0] && ys[it] == ys[0] }) {
                return StrokeOutline(
                    Kind.DOT, emptyList(), emptyList(), emptyList(), 0.0, 0.0,
                    xs[0], ys[0], InkGeometry.dotRadius(base, pr.max()),
                )
            }
            val avg = pr.average()
            val styled = maxOf(base * avg, 0.4)

            if (shape in SHAPES) {
                val width = InkGeometry.shapeWidth(base, avg)
                if (shape == "curve" || shape == "curved_arrow") {
                    val spans = InkGeometry.spans(xs, ys, DoubleArray(n) { avg })
                    val head = mutableListOf<PathOp>()
                    if (shape == "curved_arrow" && n >= 2) {
                        val (ux, uy) = InkGeometry.endTangent(xs, ys, maxOf(width * 3.0, 14.0))
                        InkGeometry.arrowhead(head, xs[n - 1], ys[n - 1], ux, uy, width, InkGeometry.pathLength(xs, ys))
                    }
                    return StrokeOutline(Kind.CURVE, chunks(spans, base), centerOf(spans), head, width, styled)
                }
                val center = when {
                    shape == "line" -> listOf(PathOp.Move(xs[0], ys[0]), PathOp.Line(xs[n - 1], ys[n - 1]))
                    shape == "arrow" || shape == "double_arrow" ->
                        InkGeometry.arrowPath(xs[0], ys[0], xs[n - 1], ys[n - 1], width, shape == "double_arrow")
                    shape == "axes" && n >= 3 -> InkGeometry.axesPath(xs[0], ys[0], xs[1], ys[1], xs[2], ys[2], width)
                    else -> InkGeometry.polygon(xs, ys)
                }
                return StrokeOutline(Kind.SHAPE, emptyList(), center, emptyList(), width, styled)
            }

            val spans = InkGeometry.spans(xs, ys, pr)
            return StrokeOutline(Kind.FREEHAND, chunks(spans, base), centerOf(spans), emptyList(), 0.0, styled)
        }

        private fun centerOf(spans: Spans): List<PathOp> = buildList {
            add(PathOp.Move(spans.startX, spans.startY))
            addAll(cubics(spans, 0, spans.count))
        }

        private fun chunks(spans: Spans, baseWidth: Double): List<Pair<List<PathOp>, Double>> =
            InkGeometry.chunkPlan(spans.nodePressures, baseWidth).map { chunk ->
                val start = if (chunk.first == 0) spans.startX to spans.startY
                else spans.controls[6 * chunk.first - 2] to spans.controls[6 * chunk.first - 1]
                buildList {
                    add(PathOp.Move(start.first, start.second))
                    addAll(cubics(spans, chunk.first, chunk.end))
                } to chunk.width
            }

        private fun cubics(spans: Spans, from: Int, to: Int): List<PathOp> = (from until to).map { i ->
            val c = spans.controls
            PathOp.Cubic(c[6 * i], c[6 * i + 1], c[6 * i + 2], c[6 * i + 3], c[6 * i + 4], c[6 * i + 5])
        }
    }
}
