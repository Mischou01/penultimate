package org.penultimate.render.text

import android.content.res.AssetManager
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Typeface
import android.text.Layout
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.StaticLayout
import android.text.TextPaint
import android.text.style.AbsoluteSizeSpan
import android.text.style.BackgroundColorSpan
import android.text.style.ForegroundColorSpan
import android.text.style.MetricAffectingSpan
import android.text.style.ReplacementSpan
import android.text.style.StrikethroughSpan
import android.text.style.UnderlineSpan
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.html.Block
import org.penultimate.format.html.QtHtml
import org.penultimate.format.html.RichText
import org.penultimate.format.html.Run
import org.penultimate.format.html.Style
import org.penultimate.format.model.TextBox
import org.penultimate.render.Palette
import org.penultimate.render.math.MathText
import kotlin.math.max

/**
 * A text box laid out the way the desktop lays it out: at 96 dpi whatever the
 * screen (1 pt = 4/3 scene units), wrapping at the box's width, in Adwaita Sans.
 * Each block is its own layout so margins, indents, list markers and tables
 * can be placed between them.
 */
class TextDrawable(private val box: TextBox, private val fonts: Fonts) {
    private val rich: RichText = QtHtml.parse(box.html)
    // An auto-width box is as wide as its text on the desktop; Android measures
    // a hair differently, so it gets the desktop's cap rather than the saved
    // width, and a fixed box a little slack, so neither wraps a word Qt didn't.
    private val width = if (box.autoWidth) maxOf(box.width.toFloat(), AUTO_WIDTH_CAP) else box.width.toFloat() * 1.02f
    private var laidOut: List<Placed>? = null
    private var laidOutDark: Boolean? = null

    private sealed interface Placed {
        val top: Float
        val height: Float

        class Text(val layout: StaticLayout, val left: Float, override val top: Float, val marker: String?, val markerSize: Float) : Placed {
            override val height: Float get() = layout.height.toFloat()
        }

        class Table(val cells: List<List<Pair<List<Placed>, Float>>>, val colWidths: FloatArray, val rowHeights: FloatArray, override val top: Float) : Placed {
            override val height: Float get() = rowHeights.sum()
        }
    }

    val bounds: RectF get() = RectF(box.x.toFloat(), box.y.toFloat(), (box.x + max(box.width, 1.0)).toFloat(), (box.y + max(box.height, 1.0)).toFloat())
        .apply { inset(-width * 0.25f, -height() * 0.5f) }

    fun draw(canvas: Canvas, palette: Palette) {
        val blocks = laidOut?.takeIf { laidOutDark == palette.dark } ?: layout(rich.blocks, width, palette).also {
            laidOut = it
            laidOutDark = palette.dark
        }
        canvas.save()
        canvas.translate(box.x.toFloat(), box.y.toFloat())
        canvas.rotate(box.rotation.toFloat())
        drawPlaced(canvas, blocks, palette)
        canvas.restore()
    }

    private fun drawPlaced(canvas: Canvas, blocks: List<Placed>, palette: Palette) {
        for (b in blocks) when (b) {
            is Placed.Text -> {
                canvas.save()
                canvas.translate(b.left, b.top)
                b.layout.draw(canvas)
                canvas.restore()
                b.marker?.let { marker ->
                    markerPaint.color = palette.ink("#000000")
                    markerPaint.textSize = b.markerSize
                    markerPaint.typeface = fonts.regular
                    val baseline = b.top + b.layout.getLineBaseline(0)
                    canvas.drawText(marker, b.left - markerPaint.measureText(marker) - b.markerSize * 0.4f, baseline, markerPaint)
                }
            }
            is Placed.Table -> {
                gridPaint.color = palette.ink("#000000")
                gridPaint.alpha = 110
                var y = b.top
                b.cells.forEachIndexed { r, row ->
                    var x = 0f
                    row.forEachIndexed { c, (content, _) ->
                        val w = b.colWidths[c]
                        canvas.drawRect(x, y, x + w, y + b.rowHeights[r], gridPaint)
                        canvas.save()
                        canvas.translate(x + CELL_PAD, y + CELL_PAD)
                        drawPlaced(canvas, content, palette)
                        canvas.restore()
                        x += w
                    }
                    y += b.rowHeights[r]
                }
            }
        }
    }

    private fun layout(blocks: List<Block>, width: Float, palette: Palette): List<Placed> {
        val out = ArrayList<Placed>()
        var y = 0f
        for (block in blocks) {
            y += block.marginTop.toFloat()
            if (block.kind == Block.Kind.TABLE) {
                val table = table(block, width, palette, y)
                out += table
                y += table.height
            } else {
                val indent = INDENT * (if (block.kind == Block.Kind.LIST_ITEM) block.depth else block.depth)
                val text = spans(block.runs, palette)
                if (text.isEmpty()) text.append(" ")
                val layoutWidth = max(1f, width - indent)
                val layout = StaticLayout.Builder.obtain(text, 0, text.length, paint(palette), layoutWidth.toInt().coerceAtLeast(1))
                    .setAlignment(alignment(block.align))
                    .setIncludePad(false)
                    .setIndents(intArrayOf(block.textIndent.toInt()), null)
                    .build()
                val marker = if (block.kind == Block.Kind.LIST_ITEM) marker(block) else null
                out += Placed.Text(layout, indent, y, marker, pt(rich.bodySizePt))
                y += layout.height
            }
            y += block.marginBottom.toFloat()
        }
        return out
    }

    private fun table(block: Block, width: Float, palette: Palette, top: Float): Placed.Table {
        val columns = block.rows.maxOfOrNull { it.size } ?: 0
        val colWidth = if (columns == 0) width else width / columns
        val cells = block.rows.map { row ->
            row.map { cell -> layout(cell, colWidth - 2 * CELL_PAD, palette) to colWidth }
        }
        val rowHeights = FloatArray(cells.size) { r ->
            (cells[r].maxOfOrNull { (content, _) -> content.lastOrNull()?.let { it.top + it.height } ?: 0f } ?: 0f) + 2 * CELL_PAD
        }
        return Placed.Table(cells, FloatArray(columns) { colWidth }, rowHeights, top)
    }

    private fun spans(runs: List<Run>, palette: Palette): SpannableStringBuilder {
        val sb = SpannableStringBuilder()
        for (run in runs) when (run) {
            is Run.Text -> {
                val start = sb.length
                sb.append(run.text)
                style(sb, start, sb.length, run.style, palette)
            }
            is Run.Break -> sb.append('\n')
            is Run.Equation -> {
                val start = sb.length
                sb.append("￼")
                val tree = box.equations[run.id] as? JsonObject
                val size = run.style.sizePt?.let { pt(it) } ?: pt(rich.bodySizePt)
                sb.setSpan(EquationSpan(tree, size, run.middle, fonts, palette), start, sb.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                style(sb, start, sb.length, run.style, palette)
            }
        }
        return sb
    }

    private fun style(sb: SpannableStringBuilder, start: Int, end: Int, s: Style, palette: Palette) {
        if (start == end) return
        val flags = Spanned.SPAN_EXCLUSIVE_EXCLUSIVE
        s.sizePt?.let { sb.setSpan(AbsoluteSizeSpan(pt(it).toInt().coerceAtLeast(1)), start, end, flags) }
        if (s.bold || s.italic) sb.setSpan(FaceSpan(fonts.face(s.weight ?: 400, s.italic)), start, end, flags)
        if (s.underline || s.href != null) sb.setSpan(UnderlineSpan(), start, end, flags)
        if (s.strike) sb.setSpan(StrikethroughSpan(), start, end, flags)
        s.color?.let { sb.setSpan(ForegroundColorSpan(Palette.parse(it)), start, end, flags) }
            ?: s.href?.let { sb.setSpan(ForegroundColorSpan(if (palette.dark) 0xFFD97757.toInt() else 0xFFA34E2F.toInt()), start, end, flags) }
        s.background?.let { sb.setSpan(BackgroundColorSpan(Palette.parse(it)), start, end, flags) }
    }

    private fun paint(palette: Palette) = TextPaint(Paint.ANTI_ALIAS_FLAG or Paint.SUBPIXEL_TEXT_FLAG).apply {
        textSize = pt(rich.bodySizePt)
        typeface = fonts.regular
        color = palette.ink("#000000")
    }

    private fun marker(block: Block): String = when {
        block.checked == true -> "☒"
        block.checked == false -> "☐"
        block.ordered -> "${block.number}."
        else -> when ((block.depth - 1) % 3) { 0 -> "•"; 1 -> "◦"; else -> "▪" }
    }

    private fun alignment(align: String?) = when (align) {
        "center" -> Layout.Alignment.ALIGN_CENTER
        "right" -> Layout.Alignment.ALIGN_OPPOSITE
        else -> Layout.Alignment.ALIGN_NORMAL
    }

    private class FaceSpan(private val face: Typeface) : MetricAffectingSpan() {
        override fun updateDrawState(tp: TextPaint) { tp.typeface = face }
        override fun updateMeasureState(tp: TextPaint) { tp.typeface = face }
    }

    /** An inline formula, laid out by [MathText] in the run's size. */
    private class EquationSpan(
        tree: JsonObject?,
        private val size: Float,
        private val middle: Boolean,
        fonts: Fonts,
        palette: Palette,
    ) : ReplacementSpan() {
        private val math = MathText(tree, size, fonts, palette)

        override fun getSize(paint: Paint, text: CharSequence?, start: Int, end: Int, fm: Paint.FontMetricsInt?): Int {
            if (fm != null) {
                val shift = if (middle) (math.height / 2f - math.ascent + paint.fontMetrics.ascent / 2f) else 0f
                fm.ascent = minOf(fm.ascent, (-math.ascent - shift).toInt())
                fm.top = minOf(fm.top, fm.ascent)
                fm.descent = maxOf(fm.descent, (math.height - math.ascent - shift).toInt())
                fm.bottom = maxOf(fm.bottom, fm.descent)
            }
            return math.width.toInt() + 2
        }

        override fun draw(canvas: Canvas, text: CharSequence?, start: Int, end: Int, x: Float, top: Int, y: Int, bottom: Int, paint: Paint) {
            val shift = if (middle) (math.height / 2f - math.ascent + paint.fontMetrics.ascent / 2f) else 0f
            math.draw(canvas, x + 1f, y - shift, paint.color)
        }
    }

    companion object {
        /** Qt's indent per list level and per block indent step. */
        const val INDENT = 40f
        private const val AUTO_WIDTH_CAP = 520f
        private const val CELL_PAD = 4f
        private val markerPaint = TextPaint(Paint.ANTI_ALIAS_FLAG)
        private val gridPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = 1f }

        /** Points to scene units at the desktop's fixed 96 dpi. */
        fun pt(points: Double): Float = (points * 96.0 / 72.0).toFloat()
    }
}

/** Adwaita Sans at any weight (it is a variable font), upright and italic. */
class Fonts(private val assets: AssetManager) {
    private val cache = HashMap<Pair<Int, Boolean>, Typeface>()
    val regular: Typeface = face(400, false)

    fun face(weight: Int, italic: Boolean): Typeface = cache.getOrPut(weight to italic) {
        val file = if (italic) "fonts/AdwaitaSans-Italic.ttf" else "fonts/AdwaitaSans-Regular.ttf"
        Typeface.Builder(assets, file).setFontVariationSettings("'wght' $weight").build() ?: Typeface.DEFAULT
    }
}
