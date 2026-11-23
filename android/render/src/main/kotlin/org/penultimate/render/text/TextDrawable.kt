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
import org.penultimate.format.html.Block
import org.penultimate.format.html.QtHtml
import org.penultimate.format.html.RichText
import org.penultimate.format.html.Run
import org.penultimate.format.html.Style
import org.penultimate.format.html.TableFormat
import org.penultimate.format.model.TextBox
import org.penultimate.render.Palette
import org.penultimate.render.math.InlineMath
import org.penultimate.render.math.MFont
import org.penultimate.render.math.MathText
import kotlin.math.ceil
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
    private val width = if (box.autoWidth) maxOf(box.width.toFloat(), AUTO_WIDTH_CAP) else box.width.toFloat() + TEXT_SLACK
    private var laidOut: List<Placed>? = null
    private var laidOutDark: Boolean? = null

    private sealed interface Placed {
        val top: Float
        val height: Float

        class Text(val layout: StaticLayout, val left: Float, override val top: Float, val marker: String?, val markerSize: Float) : Placed {
            override val height: Float get() = layout.height.toFloat()
        }

        class Table(val cells: List<Cell>, val qt: QtTable, val color: Int, override val top: Float, override val height: Float, val width: Float) : Placed

        /** [content] starts at ([x], [y]); [edge] is the cell's border box. */
        class Cell(val content: List<Placed>, val x: Float, val y: Float, val edge: RectF)
    }

    val bounds: RectF get() = RectF(box.x.toFloat(), box.y.toFloat(), (box.x + max(box.width, 1.0)).toFloat(), (box.y + max(box.height, 1.0)).toFloat())
        .apply { inset(-width * 0.25f, -height() * 0.5f) }

    fun draw(canvas: Canvas, palette: Palette) {
        val blocks = laidOut?.takeIf { laidOutDark == palette.dark } ?: layout(rich.blocks, width, palette, max(box.width, 1.0).toFloat()).also {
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
                canvas.save()
                canvas.translate(0f, b.top)
                gridPaint.color = b.color
                if (b.qt.drawsCells) {
                    // Html 4 borders: one round the table, one round each cell.
                    val frame = b.qt.cellBorder
                    gridPaint.strokeWidth = frame
                    canvas.drawRect(frame / 2, frame / 2, b.width - frame / 2, b.height - frame / 2, gridPaint)
                    for (cell in b.cells) canvas.drawRect(cell.edge.left + frame / 2, cell.edge.top + frame / 2,
                        cell.edge.right - frame / 2, cell.edge.bottom - frame / 2, gridPaint)
                } else if (b.qt.drawsGrid) {
                    gridPaint.strokeWidth = 1f
                    for (cell in b.cells) canvas.drawRect(cell.edge, gridPaint)
                }
                for (cell in b.cells) {
                    canvas.save()
                    canvas.translate(cell.x, cell.y)
                    drawPlaced(canvas, cell.content, palette)
                    canvas.restore()
                }
                canvas.restore()
            }
        }
    }

    /** [tableWidth] is the room a table may take, without the slack text gets. */
    private fun layout(blocks: List<Block>, width: Float, palette: Palette, tableWidth: Float = width): List<Placed> {
        val out = ArrayList<Placed>()
        var y = 0f
        // Qt collapses the margins between blocks into the larger one, and
        // drops the first block's top margin and the last one's bottom.
        var below: Float? = null
        for (block in blocks) {
            below?.let { y += max(it, block.marginTop.toFloat()) }
            if (block.kind == Block.Kind.TABLE) {
                val table = table(block, tableWidth, palette, y)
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
            below = block.marginBottom.toFloat()
        }
        return out
    }

    /** A table placed as Qt places it: columns from its cells' widest letters and longest lines. */
    private fun table(block: Block, available: Float, palette: Palette, top: Float): Placed.Table {
        val format = block.table ?: TableFormat()
        val rows = block.rows
        val columns = rows.maxOfOrNull { it.size } ?: 0
        val qt = QtTable(format, columns, rows.size)
        val (minContent, maxContent) = columnContent(rows, columns, palette)
        val widths = qt.widths(available, minContent, maxContent)
        val xs = qt.columnPositions(widths)
        val laid = rows.map { row ->
            row.mapIndexed { c, cell ->
                val inner = max(1f, widths[c] - qt.padLeft(c) - qt.padRight(c))
                layout(cell, inner + TEXT_SLACK, palette, inner)
            }
        }
        val heights = FloatArray(rows.size) { r ->
            val content = laid[r].maxOfOrNull { it.lastOrNull()?.let { p -> p.top + p.height } ?: 0f } ?: 0f
            qt.rowHeight(r, content)
        }
        val ys = qt.rowPositions(heights)
        val shift = qt.gridShift
        val border = qt.cellBorder
        val cells = laid.flatMapIndexed { r, row ->
            row.mapIndexed { c, content ->
                Placed.Cell(content, xs[c] + qt.padLeft(c), ys[r] + qt.padTop(r),
                    RectF(xs[c] - shift - border, ys[r] - shift - border, xs[c] + widths[c] - shift + border, ys[r] + heights[r] - shift + border))
            }
        }
        val width = qt.width(xs, widths)
        val color = format.borderColor?.let { Palette.parse(it) } ?: QT_DARK_GRAY
        return Placed.Table(cells, qt, color, top, qt.height(ys, heights), width)
    }

    /** Per column, the widest cell content: its widest letter and its longest line. */
    private fun columnContent(rows: List<List<List<Block>>>, columns: Int, palette: Palette): Pair<FloatArray, FloatArray> {
        val lo = FloatArray(columns)
        val hi = FloatArray(columns)
        for (row in rows) row.forEachIndexed { c, cell ->
            val (l, h) = intrinsic(cell, palette)
            lo[c] = max(lo[c], l)
            hi[c] = max(hi[c], h)
        }
        return lo to hi
    }

    /** The narrowest [blocks] can wrap to, and how wide they are unwrapped. */
    private fun intrinsic(blocks: List<Block>, palette: Palette): Pair<Float, Float> {
        var lo = 0f
        var hi = 0f
        for (block in blocks) {
            if (block.kind == Block.Kind.TABLE) {
                val format = block.table ?: TableFormat()
                val columns = block.rows.maxOfOrNull { it.size } ?: 0
                val qt = QtTable(format, columns, block.rows.size)
                val (l, h) = columnContent(block.rows, columns, palette)
                val pads = (0 until columns).sumOf { (qt.padLeft(it) + qt.padRight(it)).toDouble() }.toFloat()
                val frame = FloatArray(columns).let { qt.width(qt.columnPositions(it), it) }
                lo = max(lo, l.sum() + pads + frame)
                hi = max(hi, h.sum() + pads + frame)
                continue
            }
            val indent = INDENT * block.depth
            val text = spans(block.runs, palette)
            val paint = paint(palette)
            var start = 0
            while (start <= text.length) {
                val end = text.indexOf('\n', start).let { if (it < 0) text.length else it }
                hi = max(hi, indent + Layout.getDesiredWidth(text, start, end, paint))
                start = end + 1
            }
            // Qt breaks a word anywhere when it must, so the narrowest a cell
            // goes is its widest letter (or formula), not its longest word.
            var i = 0
            while (i < text.length) {
                val next = i + Character.charCount(Character.codePointAt(text, i))
                if (!text[i].isWhitespace()) lo = max(lo, indent + Layout.getDesiredWidth(text, i, next, paint))
                i = next
            }
        }
        return lo to hi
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
                val size = em(run.style.sizePt ?: rich.bodySizePt)
                val font = MFont(size, run.style.weight ?: 400, run.style.italic)
                sb.setSpan(EquationSpan(MathText(box.equations[run.id], font, fonts)), start, sb.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                style(sb, start, sb.length, run.style, palette)
            }
        }
        return sb
    }

    private fun style(sb: SpannableStringBuilder, start: Int, end: Int, s: Style, palette: Palette) {
        if (start == end) return
        val flags = Spanned.SPAN_EXCLUSIVE_EXCLUSIVE
        s.sizePt?.let { sb.setSpan(AbsoluteSizeSpan(pt(it).toInt().coerceAtLeast(1)), start, end, flags) }
        if (s.families?.firstOrNull()?.equals("monospace", ignoreCase = true) == true) {
            // Fontconfig's monospace (Noto Sans Mono) and Android's share the 0.6 em advance.
            val style = (if (s.bold) Typeface.BOLD else 0) or (if (s.italic) Typeface.ITALIC else 0)
            sb.setSpan(FaceSpan(Typeface.create(Typeface.MONOSPACE, style)), start, end, flags)
        } else if (s.bold || s.italic) sb.setSpan(FaceSpan(fonts.face(s.weight ?: 400, s.italic)), start, end, flags)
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

    /**
     * An inline formula: the line keeps the room the desktop reserves for it,
     * and the formula draws on the line's baseline, whatever its alignment.
     */
    private class EquationSpan(private val math: MathText) : ReplacementSpan() {
        override fun getSize(paint: Paint, text: CharSequence?, start: Int, end: Int, fm: Paint.FontMetricsInt?): Int {
            val room = math.room
            if (fm != null) {
                fm.ascent = minOf(fm.ascent, -ceil(room.ascent).toInt())
                fm.top = minOf(fm.top, fm.ascent)
                fm.descent = maxOf(fm.descent, ceil(room.descent).toInt())
                fm.bottom = maxOf(fm.bottom, fm.descent)
            }
            return room.width.toInt()
        }

        override fun draw(canvas: Canvas, text: CharSequence?, start: Int, end: Int, x: Float, top: Int, y: Int, bottom: Int, paint: Paint) {
            math.draw(canvas, x + InlineMath.PAD, y.toFloat(), paint.color)
        }
    }

    companion object {
        /** Qt's indent per list level and per block indent step. */
        const val INDENT = 40f
        private const val AUTO_WIDTH_CAP = 520f
        // Qt fits a line in 1/64 px steps; half a pixel spare so a word that just
        // fits on the desktop isn't wrapped by a rounding on the phone.
        private const val TEXT_SLACK = 0.5f
        private const val QT_DARK_GRAY = 0xFF808080.toInt()
        private val markerPaint = TextPaint(Paint.ANTI_ALIAS_FLAG)
        private val gridPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = 1f }

        /**
         * A font size in points as Qt draws it at the desktop's fixed 96 dpi:
         * rounded to whole pixels, so 10 pt is 13 px, not 13.33.
         */
        fun pt(points: Double): Float = Math.round(points * 96.0 / 72.0).toFloat()

        /** An equation's em: `math_layout._em` doesn't round (points × 96 / 72). */
        fun em(points: Double): Float = (points * 96.0 / 72.0).toFloat()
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
