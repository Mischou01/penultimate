package org.penultimate.render.ink

import android.graphics.Canvas
import android.graphics.DashPathEffect
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import org.penultimate.format.json.Py
import org.penultimate.format.model.Stroke
import org.penultimate.render.Palette

/**
 * One stroke, ready to draw: its outline built once (see [StrokeOutline]),
 * drawn the way `StrokeItem.paint` draws it.
 */
class InkDrawable(val stroke: Stroke) {
    private val outline = StrokeOutline.of(stroke)
    private val chunks: List<Pair<Path, Float>> = outline.chunks.map { (ops, w) -> ops.toPath() to w.toFloat() }
    private val center: Path = outline.center.toPath()
    private val head: Path = outline.head.toPath()
    private val fill: Path by lazy { Path(center).apply { close() } }
    private val lineStyle = stroke.lineStyle.takeIf { it == "dashed" || it == "dotted" } ?: "solid"

    /** Scene-space box the stroke can paint in, for culling. */
    val bounds: RectF = RectF().also { box ->
        val pad = (maxOf(stroke.baseWidth, outline.shapeWidth, outline.dotRadius * 2) + 2.0).toFloat()
        if (outline.kind == StrokeOutline.Kind.DOT) {
            val r = outline.dotRadius.toFloat()
            box.set(outline.dotX.toFloat() - r, outline.dotY.toFloat() - r, outline.dotX.toFloat() + r, outline.dotY.toFloat() + r)
        } else {
            center.computeBounds(box, true)
            chunks.forEach { (p, _) -> RectF().also { p.computeBounds(it, true) }.let(box::union) }
        }
        box.inset(-pad, -pad)
    }

    /** True when the stroke passes within [radius] of ([x], [y]), in its own coordinates. */
    fun hit(x: Float, y: Float, radius: Float): Boolean {
        if (x < bounds.left - radius || x > bounds.right + radius || y < bounds.top - radius || y > bounds.bottom + radius) return false
        val reach = radius + stroke.baseWidth.toFloat() / 2
        val pts = stroke.points
        var px = Float.NaN
        var py = Float.NaN
        for (raw in pts) {
            val p = raw as kotlinx.serialization.json.JsonArray
            val qx = Py.toFloat(p[0])!!.toFloat()
            val qy = Py.toFloat(p[1])!!.toFloat()
            if (segmentDistance(x, y, if (px.isNaN()) qx else px, if (py.isNaN()) qy else py, qx, qy) <= reach) return true
            px = qx; py = qy
        }
        return false
    }

    fun draw(canvas: Canvas, palette: Palette, paint: Paint) {
        if (outline.kind == StrokeOutline.Kind.EMPTY) return
        val color = palette.ink(stroke.color)
        paint.reset()
        paint.isAntiAlias = true

        if (stroke.filled && outline.kind != StrokeOutline.Kind.DOT) {
            paint.style = Paint.Style.FILL
            paint.color = stroke.fillColor?.let { palette.ink(it) } ?: color
            paint.alpha = FILL_ALPHA
            canvas.drawPath(fill, paint)
        }

        // Highlighter ink is drawn opaque into a layer and laid down at its
        // alpha once, so overlapping chunks don't darken where they meet.
        val translucent = stroke.tool == "highlighter"
        if (translucent) canvas.saveLayerAlpha(bounds, HIGHLIGHTER_ALPHA)
        paint.color = color
        when {
            outline.kind == StrokeOutline.Kind.DOT -> {
                paint.style = Paint.Style.FILL
                canvas.drawCircle(outline.dotX.toFloat(), outline.dotY.toFloat(), outline.dotRadius.toFloat(), paint)
            }
            lineStyle != "solid" -> {
                val w = outline.styledWidth.toFloat()
                round(paint, w)
                paint.pathEffect = if (lineStyle == "dashed") DashPathEffect(floatArrayOf(6f * w, 4f * w), 0f)
                else DashPathEffect(floatArrayOf(1.2f * w, 3.2f * w), 0f)
                canvas.drawPath(center, paint)
                paint.pathEffect = null
            }
            outline.kind == StrokeOutline.Kind.SHAPE -> {
                round(paint, outline.shapeWidth.toFloat())
                canvas.drawPath(center, paint)
            }
            else -> {
                for ((path, w) in chunks) {
                    round(paint, w)
                    canvas.drawPath(path, paint)
                }
                if (!head.isEmpty) {
                    round(paint, outline.shapeWidth.toFloat())
                    canvas.drawPath(head, paint)
                }
            }
        }
        if (translucent) canvas.restore()
    }

    private fun round(paint: Paint, width: Float) {
        paint.style = Paint.Style.STROKE
        paint.strokeWidth = width
        paint.strokeCap = Paint.Cap.ROUND
        paint.strokeJoin = Paint.Join.ROUND
    }

    companion object {
        const val HIGHLIGHTER_ALPHA = 90
        const val FILL_ALPHA = 70
    }
}

private fun segmentDistance(x: Float, y: Float, ax: Float, ay: Float, bx: Float, by: Float): Float {
    val dx = bx - ax
    val dy = by - ay
    val len = dx * dx + dy * dy
    val t = if (len == 0f) 0f else (((x - ax) * dx + (y - ay) * dy) / len).coerceIn(0f, 1f)
    return kotlin.math.hypot(x - (ax + t * dx), y - (ay + t * dy))
}

fun List<PathOp>.toPath(): Path = Path().also { path ->
    for (op in this) when (op) {
        is PathOp.Move -> path.moveTo(op.x.toFloat(), op.y.toFloat())
        is PathOp.Line -> path.lineTo(op.x.toFloat(), op.y.toFloat())
        is PathOp.Cubic -> path.cubicTo(
            op.x1.toFloat(), op.y1.toFloat(), op.x2.toFloat(), op.y2.toFloat(), op.x.toFloat(), op.y.toFloat(),
        )
        PathOp.Close -> path.close()
    }
}
