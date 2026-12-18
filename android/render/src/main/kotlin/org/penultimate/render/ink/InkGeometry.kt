package org.penultimate.render.ink

import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.sin

/** One step of a path, in scene units. */
sealed interface PathOp {
    data class Move(val x: Double, val y: Double) : PathOp
    data class Line(val x: Double, val y: Double) : PathOp
    data class Cubic(val x1: Double, val y1: Double, val x2: Double, val y2: Double, val x: Double, val y: Double) : PathOp
    data object Close : PathOp
}

/**
 * A smoothed centre line: [startX]/[startY], then one cubic per input segment
 * (six numbers each in [controls]: c1, c2, end), and a pressure per node.
 */
class Spans(val startX: Double, val startY: Double, val controls: DoubleArray, val nodePressures: DoubleArray) {
    val count: Int get() = controls.size / 6
}

/** One overlapping piece a stroke is stroked in: spans [first, end) at [width]. */
data class Chunk(val first: Int, val end: Int, val width: Double)

/**
 * The desktop's stroke geometry (`src/core/stroke_item.py`), number for
 * number: centripetal Catmull-Rom centre lines, a smoothed pressure-to-width
 * profile stroked in overlapping chunks, and the fixed geometry of snapped
 * shapes. spec/render/strokes.json pins it.
 */
object InkGeometry {
    private const val CR_ALPHA = 0.5
    private const val WIDTH_MIN_FRAC = 0.75
    private const val WIDTH_SMOOTH_RADIUS = 8
    private const val STROKE_CHUNK = 18
    private const val STROKE_OVERLAP = 4

    /** The width fraction a pressure paints: freehand ink never drops below 75 %. */
    fun effectivePressure(pressure: Double): Double = WIDTH_MIN_FRAC + (1.0 - WIDTH_MIN_FRAC) * pressure

    fun dotRadius(baseWidth: Double, pressure: Double): Double =
        max(baseWidth * effectivePressure(max(pressure, 0.0)) / 2.0, 0.6)

    fun shapeWidth(baseWidth: Double, averagePressure: Double): Double =
        max(baseWidth * effectivePressure(averagePressure), 0.4)

    /** `_bezier_spans`: smooth needs three or more points, else straight cubics. */
    fun spans(xs: DoubleArray, ys: DoubleArray, pressures: DoubleArray, smooth: Boolean = true): Spans {
        val n = xs.size
        if (n < 2) return Spans(xs.firstOrNull() ?: 0.0, ys.firstOrNull() ?: 0.0, DoubleArray(0), pressures.copyOf())
        val out = DoubleArray(6 * (n - 1))
        val nodePr = DoubleArray(n)
        nodePr[0] = pressures[0]
        val last = n - 2
        if (smooth && n >= 3) {
            val chord = DoubleArray(n - 1) { i -> max(hypot(xs[i + 1] - xs[i], ys[i + 1] - ys[i]).pow(CR_ALPHA), 1e-9) }
            val c = DoubleArray(4)
            for (i in 0 until n - 1) {
                val j0 = if (i > 0) i - 1 else 0
                val j3 = if (i < last) i + 2 else n - 1
                val t1 = if (i > 0) chord[i - 1] else 1e-9
                val t2 = t1 + chord[i]
                val t3 = t2 + (if (i < last) chord[i + 1] else 1e-9)
                crControls(xs[j0], ys[j0], xs[i], ys[i], xs[i + 1], ys[i + 1], xs[j3], ys[j3], t1, t2, t3, c)
                out[6 * i] = c[0]; out[6 * i + 1] = c[1]; out[6 * i + 2] = c[2]; out[6 * i + 3] = c[3]
                out[6 * i + 4] = xs[i + 1]; out[6 * i + 5] = ys[i + 1]
                nodePr[i + 1] = pressures[i + 1]
            }
        } else {
            for (i in 0 until n - 1) {
                val dx = (xs[i + 1] - xs[i]) / 3.0
                val dy = (ys[i + 1] - ys[i]) / 3.0
                out[6 * i] = xs[i] + dx; out[6 * i + 1] = ys[i] + dy
                out[6 * i + 2] = xs[i + 1] - dx; out[6 * i + 3] = ys[i + 1] - dy
                out[6 * i + 4] = xs[i + 1]; out[6 * i + 5] = ys[i + 1]
                nodePr[i + 1] = pressures[i + 1]
            }
        }
        return Spans(xs[0], ys[0], out, nodePr)
    }

    /** `_cr_controls`: the cubic's control points for span p1→p2, sampled at 1/3 and 2/3. */
    private fun crControls(
        x0: Double, y0: Double, x1: Double, y1: Double, x2: Double, y2: Double, x3: Double, y3: Double,
        t1: Double, t2: Double, t3: Double, out: DoubleArray,
    ) {
        val dx01 = x1 - x0; val dy01 = y1 - y0
        val dx12 = x2 - x1; val dy12 = y2 - y1
        val dx23 = x3 - x2; val dy23 = y3 - y2
        val span = t2 - t1
        var c1x = 0.0; var c1y = 0.0; var c2x = 0.0; var c2y = 0.0
        for (k in 0..1) {
            val t = if (k == 0) 1.0 / 3.0 else 2.0 / 3.0
            val tt = t1 + span * t
            val w1 = tt / t1
            val w2 = (tt - t1) / span
            val w3 = (tt - t2) / (t3 - t2)
            val w4 = tt / t2
            val w5 = (tt - t1) / (t3 - t1)
            val a1x = x0 + dx01 * w1; val a1y = y0 + dy01 * w1
            val a2x = x1 + dx12 * w2; val a2y = y1 + dy12 * w2
            val a3x = x2 + dx23 * w3; val a3y = y2 + dy23 * w3
            val b1x = a1x + (a2x - a1x) * w4; val b1y = a1y + (a2y - a1y) * w4
            val b2x = a2x + (a3x - a2x) * w5; val b2y = a2y + (a3y - a2y) * w5
            val sx = b1x + (b2x - b1x) * w2; val sy = b1y + (b2y - b1y) * w2
            if (k == 0) { c1x = sx; c1y = sy } else { c2x = sx; c2y = sy }
        }
        out[0] = (-5.0 * x1 + 18.0 * c1x - 9.0 * c2x + 2.0 * x2) / 6.0
        out[1] = (-5.0 * y1 + 18.0 * c1y - 9.0 * c2y + 2.0 * y2) / 6.0
        out[2] = (2.0 * x1 - 9.0 * c1x + 18.0 * c2x - 5.0 * x2) / 6.0
        out[3] = (2.0 * y1 - 9.0 * c1y + 18.0 * c2y - 5.0 * y2) / 6.0
    }

    /** `_smooth_series`: a symmetric moving average over prefix sums. */
    fun smoothSeries(values: DoubleArray, radius: Int): DoubleArray {
        val n = values.size
        if (n < 3 || radius < 1) return values.copyOf()
        val prefix = DoubleArray(n + 1)
        for (i in 0 until n) prefix[i + 1] = prefix[i] + values[i]
        return DoubleArray(n) { i ->
            val a = if (i > radius) i - radius else 0
            val b = if (i + radius + 1 < n) i + radius + 1 else n
            (prefix[b] - prefix[a]) / (b - a)
        }
    }

    /** `_chunk_plan`: the overlapping chunks and each one's averaged width. */
    fun chunkPlan(nodePressures: DoubleArray, baseWidth: Double): List<Chunk> {
        val eff = smoothSeries(DoubleArray(nodePressures.size) { effectivePressure(nodePressures[it]) }, WIDTH_SMOOTH_RADIUS)
        val widths = DoubleArray(eff.size) { max(baseWidth * eff[it], 0.4) }
        val nspans = nodePressures.size - 1
        val advance = max(1, STROKE_CHUNK - STROKE_OVERLAP)
        val plan = ArrayList<Chunk>()
        var i = 0
        while (i < nspans) {
            val end = min(i + STROKE_CHUNK, nspans)
            var sum = 0.0
            for (k in i..end) sum += widths[k]
            plan += Chunk(i, end, sum / (end + 1 - i))
            i += advance
        }
        return plan
    }

    /** `_append_arrowhead`: an open V at the tip, barbs folding back from (ux, uy). */
    fun arrowhead(out: MutableList<PathOp>, tipX: Double, tipY: Double, ux: Double, uy: Double, width: Double, refLen: Double) {
        if (refLen <= 1e-6) return
        val headLen = minOf(max(refLen * 0.24, width * 2.4 + 6.0), refLen * 0.55, 44.0)
        val angle = Math.toRadians(27.0)
        val cosA = cos(angle)
        val sinA = sin(angle)
        for (sgn in doubleArrayOf(1.0, -1.0)) {
            val rx = -ux * cosA + uy * (sgn * sinA)
            val ry = -ux * (sgn * sinA) - uy * cosA
            out += PathOp.Move(tipX + headLen * rx, tipY + headLen * ry)
            out += PathOp.Line(tipX, tipY)
        }
    }

    /** `_build_arrow_path`: the shaft, a head at the end, and one at the start if [double]. */
    fun arrowPath(tx: Double, ty: Double, hx: Double, hy: Double, width: Double, double: Boolean): List<PathOp> {
        val out = mutableListOf<PathOp>(PathOp.Move(tx, ty), PathOp.Line(hx, hy))
        val len = hypot(hx - tx, hy - ty)
        if (len <= 1e-6) return out
        val ux = (hx - tx) / len
        val uy = (hy - ty) / len
        arrowhead(out, hx, hy, ux, uy, width, len)
        if (double) arrowhead(out, tx, ty, -ux, -uy, width, len)
        return out
    }

    /**
     * `_build_axes_path`: arms from the origin, the second point, to every other
     * point. Each has a head at its tip, but for one that carries an earlier arm
     * on past the origin: that is the axis's negative end.
     */
    fun axesPath(xs: DoubleArray, ys: DoubleArray, width: Double): List<PathOp> {
        val out = mutableListOf<PathOp>()
        val drawn = mutableListOf<Pair<Double, Double>>()
        for (i in xs.indices) {
            if (i == 1) continue
            val len = hypot(xs[i] - xs[1], ys[i] - ys[1])
            out += PathOp.Move(xs[1], ys[1])
            out += PathOp.Line(xs[i], ys[i])
            if (len <= 1e-6) continue
            val ux = (xs[i] - xs[1]) / len
            val uy = (ys[i] - ys[1]) / len
            if (drawn.all { (vx, vy) -> ux * vx + uy * vy > -0.9999 }) arrowhead(out, xs[i], ys[i], ux, uy, width, len)
            drawn += ux to uy
        }
        return out
    }

    /** `_end_tangent`: the direction into the last point, over the final [backDist] of path. */
    fun endTangent(xs: DoubleArray, ys: DoubleArray, backDist: Double): Pair<Double, Double> {
        val n = xs.size
        var acc = 0.0
        var rx = xs[0]
        var ry = ys[0]
        for (i in n - 2 downTo 0) {
            rx = xs[i]; ry = ys[i]
            acc += hypot(xs[i + 1] - rx, ys[i + 1] - ry)
            if (acc >= backDist) break
        }
        val dx = xs[n - 1] - rx
        val dy = ys[n - 1] - ry
        val norm = hypot(dx, dy)
        return if (norm <= 1e-6) 1.0 to 0.0 else dx / norm to dy / norm
    }

    fun pathLength(xs: DoubleArray, ys: DoubleArray): Double {
        var total = 0.0
        for (i in 0 until xs.size - 1) total += hypot(xs[i + 1] - xs[i], ys[i + 1] - ys[i])
        return total
    }

    /** A closed polygon through the points (triangle, rectangle, ellipse). */
    fun polygon(xs: DoubleArray, ys: DoubleArray): List<PathOp> = buildList {
        add(PathOp.Move(xs[0], ys[0]))
        for (i in 1 until xs.size) add(PathOp.Line(xs[i], ys[i]))
        add(PathOp.Close)
    }
}
