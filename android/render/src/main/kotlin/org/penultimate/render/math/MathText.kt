package org.penultimate.render.math

import android.graphics.Canvas
import android.graphics.Color
import android.graphics.DashPathEffect
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Rect
import android.graphics.RectF
import android.text.TextPaint
import kotlinx.serialization.json.JsonElement
import org.penultimate.format.math.MathNode
import org.penultimate.render.text.Fonts
import org.penultimate.render.text.QtFace
import org.penultimate.render.text.TextDrawable

/**
 * A formula from a text box's `equations` (spec/format.md §8), laid out by
 * [MathLayout] in the font of the run it sits in. A tree the desktop could not
 * read draws as nothing, as it does there.
 */
class MathText(tree: JsonElement?, base: MFont, fonts: Fonts) {
    private val measure = AndroidMeasure(fonts)
    /** The laid-out formula, for checking against the desktop's. */
    val root: LBox = MathNode.read(tree)?.let { MathLayout(measure, base).layout(it) } ?: LBox(0f, 0f, 0f)
    /** The room the formula's line keeps for it. */
    val room: InlineMath.Room = Math.round(base.px).toFloat().let { px ->
        InlineMath.room(root, measure, base, QtFace.SANS.ascent(px), QtFace.SANS.descent(px))
    }

    fun draw(canvas: Canvas, x: Float, baseline: Float, color: Int) {
        root.walk(x, baseline) { op, ox, oy -> measure.draw(canvas, op, ox, oy, color) }
    }
}

/** [FontMeasure] over Adwaita Sans through android.graphics, and the painter for [Op]s. */
internal class AndroidMeasure(private val fonts: Fonts) : FontMeasure {
    private val paints = HashMap<MFont, TextPaint>()
    private val stroke = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeMiter = 2f }
    private val fill = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }
    private val rect = Rect()
    private val rectF = RectF()
    private val path = Path()

    private fun paint(f: MFont): TextPaint = paints.getOrPut(f) {
        TextPaint(TextDrawable.TEXT_FLAGS).apply {
            // Qt sets glyphs at whole pixel sizes: a 13.33 px em is measured and drawn at 13.
            textSize = Math.round(f.px).toFloat()
            typeface = fonts.face(f.weight, f.italic)
        }
    }

    override fun ascent(font: MFont) = -paint(font).fontMetrics.ascent
    override fun descent(font: MFont) = paint(font).fontMetrics.descent
    override fun xHeight(font: MFont) = -outlineTop(font, "x")
    override fun capHeight(font: MFont) = -outlineTop(font, "H")
    // Not measureText: Android rounds that up to a whole pixel.
    override fun advance(font: MFont, text: String) = paint(font).getRunAdvance(text, 0, text.length, 0, text.length, false, text.length)

    override fun ink(font: MFont, text: String): Ink {
        if (text.isEmpty()) return Ink(0f, 0f, 0f, 0f)
        paint(font).getTextBounds(text, 0, text.length, rect)
        return Ink(rect.left.toFloat(), rect.top.toFloat(), rect.right.toFloat(), rect.bottom.toFloat())
    }

    // Qt reads x-height and cap height from the font's OS/2 table; the flat
    // tops of x and H sit at exactly those heights.
    private fun outlineTop(font: MFont, glyph: String): Float {
        paint(font).getTextPath(glyph, 0, glyph.length, 0f, 0f, path)
        path.computeBounds(rectF, true)
        return rectF.top
    }

    fun draw(canvas: Canvas, op: Op, x: Float, y: Float, color: Int) {
        when (op) {
            is Op.Text -> {
                val p = paint(op.font)
                p.color = color
                canvas.drawText(op.text, x + op.x, y + op.y, p)
            }
            is Op.ScaledText -> {
                val p = paint(op.font)
                p.color = color
                canvas.save()
                canvas.translate(x + op.tx, y + op.ty)
                canvas.scale(op.sx, op.sy)
                canvas.drawText(op.text, 0f, op.y, p)
                canvas.restore()
            }
            is Op.Stroke -> {
                stroke.color = color
                stroke.alpha = (Color.alpha(color) * op.alpha).toInt()
                stroke.strokeWidth = op.width
                stroke.strokeCap = when (op.cap) { Cap.FLAT -> Paint.Cap.BUTT; Cap.SQUARE -> Paint.Cap.SQUARE; Cap.ROUND -> Paint.Cap.ROUND }
                stroke.strokeJoin = when (op.join) { Join.MITER -> Paint.Join.MITER; Join.BEVEL -> Paint.Join.BEVEL; Join.ROUND -> Paint.Join.ROUND }
                // Qt's dot line: one pen width on, two off.
                stroke.pathEffect = if (op.dotted) DashPathEffect(floatArrayOf(op.width, op.width * 2), 0f) else null
                canvas.drawPath(op.path.toAndroid(x, y), stroke)
            }
            is Op.Disc -> {
                fill.color = color
                canvas.drawCircle(x + op.cx, y + op.cy, op.r, fill)
            }
        }
    }

    private fun MPath.toAndroid(x: Float, y: Float): Path {
        path.rewind()
        for (s in segs) when (s) {
            is MPath.Seg.Move -> path.moveTo(x + s.x, y + s.y)
            is MPath.Seg.Line -> path.lineTo(x + s.x, y + s.y)
            is MPath.Seg.Quad -> path.quadTo(x + s.cx, y + s.cy, x + s.x, y + s.y)
            is MPath.Seg.Cubic -> path.cubicTo(x + s.c1x, y + s.c1y, x + s.c2x, y + s.c2y, x + s.x, y + s.y)
            MPath.Seg.Close -> path.close()
        }
        return path
    }
}
