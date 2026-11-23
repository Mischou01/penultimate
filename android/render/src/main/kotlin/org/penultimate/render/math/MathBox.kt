package org.penultimate.render.math

/** A face of the note font at a pixel size, as `QFont` with `setPixelSize`. */
data class MFont(val px: Float, val weight: Int = 400, val italic: Boolean = false) {
    fun withPx(px: Float) = copy(px = px)
}

/** A glyph run's ink about its origin on the baseline, y down. */
data class Ink(val left: Float, val top: Float, val right: Float, val bottom: Float) {
    val width: Float get() = right - left
    val height: Float get() = bottom - top
    val centerX: Float get() = (left + right) / 2f
    val centerY: Float get() = (top + bottom) / 2f
    val isEmpty: Boolean get() = width <= 0f || height <= 0f
}

/**
 * How the layout measures text: Qt's `QFontMetricsF` calls it uses. Kept apart
 * from android.graphics so the layout runs, and is tested, on the JVM.
 */
interface FontMeasure {
    fun ascent(font: MFont): Float
    /** Positive, below the baseline. */
    fun descent(font: MFont): Float
    fun xHeight(font: MFont): Float
    fun capHeight(font: MFont): Float
    fun advance(font: MFont, text: String): Float
    /** `tightBoundingRect`: the ink, rounded out to whole pixels as Qt gives it. */
    fun ink(font: MFont, text: String): Ink
}

enum class Cap { FLAT, SQUARE, ROUND }
enum class Join { MITER, BEVEL, ROUND }

/** A vector path in box coordinates. */
class MPath {
    sealed interface Seg {
        data class Move(val x: Float, val y: Float) : Seg
        data class Line(val x: Float, val y: Float) : Seg
        data class Quad(val cx: Float, val cy: Float, val x: Float, val y: Float) : Seg
        data class Cubic(val c1x: Float, val c1y: Float, val c2x: Float, val c2y: Float, val x: Float, val y: Float) : Seg
        data object Close : Seg
    }

    val segs = ArrayList<Seg>()
    fun moveTo(x: Float, y: Float) = apply { segs += Seg.Move(x, y) }
    fun lineTo(x: Float, y: Float) = apply { segs += Seg.Line(x, y) }
    fun quadTo(cx: Float, cy: Float, x: Float, y: Float) = apply { segs += Seg.Quad(cx, cy, x, y) }
    fun cubicTo(c1x: Float, c1y: Float, c2x: Float, c2y: Float, x: Float, y: Float) =
        apply { segs += Seg.Cubic(c1x, c1y, c2x, c2y, x, y) }
    fun close() = apply { segs += Seg.Close }

    companion object {
        fun line(x0: Float, y0: Float, x1: Float, y1: Float) = MPath().moveTo(x0, y0).lineTo(x1, y1)
        fun rect(x: Float, y: Float, w: Float, h: Float) =
            MPath().moveTo(x, y).lineTo(x + w, y).lineTo(x + w, y + h).lineTo(x, y + h).close()
    }
}

/** One mark a box draws itself, relative to its origin on the baseline. */
sealed interface Op {
    data class Text(val font: MFont, val text: String, val x: Float, val y: Float) : Op
    /** Text drawn at (0, [y]) after translating to ([tx], [ty]) and scaling. */
    data class ScaledText(val font: MFont, val text: String, val tx: Float, val ty: Float, val sx: Float, val sy: Float, val y: Float) : Op
    data class Stroke(
        val path: MPath,
        val width: Float,
        val cap: Cap = Cap.SQUARE,
        val join: Join = Join.BEVEL,
        val dotted: Boolean = false,
        val alpha: Float = 1f,
    ) : Op
    data class Disc(val cx: Float, val cy: Float, val r: Float) : Op
}

/**
 * A laid-out box (`math_layout.LBox`): metrics about the baseline, its own
 * marks ([ops], null where the desktop's `draw_self` is None) and its children
 * as (box, dx, dy), dy moving the child's baseline.
 */
class LBox(
    val width: Float,
    val ascent: Float,
    val descent: Float,
    val ops: List<Op>? = null,
    val kids: List<Placed> = emptyList(),
    /** The (font, text) an atom drew, so an accent over it can measure the ink. */
    val glyph: Pair<MFont, String>? = null,
) {
    data class Placed(val box: LBox, val dx: Float, val dy: Float)

    val height: Float get() = ascent + descent

    /** Every mark in the tree, with the absolute origin it is drawn from. */
    fun walk(x: Float, y: Float, visit: (Op, Float, Float) -> Unit) {
        ops?.forEach { visit(it, x, y) }
        for (k in kids) k.box.walk(x + k.dx, y + k.dy, visit)
    }
}
