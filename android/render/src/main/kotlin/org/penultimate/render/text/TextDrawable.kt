package org.penultimate.render.text

import android.content.res.AssetManager
import android.graphics.Canvas
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.Rect
import android.graphics.RectF
import android.graphics.Typeface
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.TextPaint
import android.text.style.AbsoluteSizeSpan
import android.text.style.BackgroundColorSpan
import android.text.style.CharacterStyle
import android.text.style.ForegroundColorSpan
import android.text.style.MetricAffectingSpan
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
import kotlin.math.floor
import kotlin.math.max

/**
 * A text box laid out the way the desktop lays it out: at 96 dpi whatever the
 * screen (1 pt = 4/3 scene units), in Adwaita Sans, at the box's own width.
 * Where lines break and how tall they are is decided by a port of Qt's own
 * line layout ([QtLineLayout], [QtBreaks]) from each letter's advance as
 * Android shapes it; Android only draws each piece where it is told.
 */
class TextDrawable(val box: TextBox, private val fonts: Fonts) {
    private val rich: RichText = QtHtml.parse(box.html)
    // The desktop wraps every box at its saved width, an auto-width one too
    // (it saves the width it measured, plus a pixel).
    private val width = max(box.width, 1.0).toFloat()
    private var laidOut: List<Placed>? = null
    private var laidOutDark: Boolean? = null

    /** A run of one style on one line, [x] from the line's left. */
    private class Piece(val start: Int, val end: Int, val x: Float, val width: Float, val paint: TextPaint?, val math: MathText?, val background: Int?)

    private class Line(val top: Float, val height: Float, val baseline: Float, val left: Float, val pieces: List<Piece>, val start: Int, val end: Int)

    private sealed interface Placed {
        val top: Float
        val height: Float

        class Text(val text: CharSequence, val lines: List<Line>, override val top: Float, override val height: Float, val marker: String?, val markerSize: Float, val indent: Float) : Placed

        class Table(val cells: List<Cell>, val qt: QtTable, val color: Int, override val top: Float, override val height: Float, val width: Float) : Placed

        /** [content] starts at ([x], [y]); [edge] is the cell's border box. */
        class Cell(val content: List<Placed>, val x: Float, val y: Float, val edge: RectF)
    }

    val bounds: RectF get() = RectF(box.x.toFloat(), box.y.toFloat(), (box.x + max(box.width, 1.0)).toFloat(), (box.y + max(box.height, 1.0)).toFloat())
        .apply { inset(-width * 0.25f, -height() * 0.5f) }

    private fun placed(palette: Palette): List<Placed> =
        laidOut?.takeIf { laidOutDark == palette.dark } ?: layout(rich.blocks, width, palette).also {
            laidOut = it
            laidOutDark = palette.dark
        }

    /** A paragraph as measured: its text, its letters' advances and overhangs in 1/64 px. */
    class Measured(val text: String, val advance: IntArray, val overhang: IntArray)

    /** Each paragraph as measured, for checking against Qt; only when [RECORD] is on. */
    fun measures(): List<Measured> {
        placed(Palette.LIGHT)
        return measured.toList()
    }

    private val measured = ArrayList<Measured>()

    /** One laid-out line, for checking against the desktop's; [y] is null inside tables. */
    class LineInfo(val y: Float?, val height: Float, val text: String)

    fun lines(): List<LineInfo> {
        val out = ArrayList<LineInfo>()
        fun walk(blocks: List<Placed>, inTable: Boolean) {
            for (b in blocks) when (b) {
                is Placed.Text -> for (l in b.lines) {
                    out += LineInfo(if (inTable) null else b.top + l.top, l.height, b.text.subSequence(l.start, l.end).toString())
                }
                is Placed.Table -> b.cells.forEach { walk(it.content, true) }
            }
        }
        walk(placed(Palette.LIGHT), false)
        return out
    }

    /** The link under scene point ([x], [y]), if the text there is one. */
    fun hrefAt(x: Float, y: Float): String? {
        val blocks = laidOut ?: return null
        val p = floatArrayOf(x - box.x.toFloat(), y - box.y.toFloat())
        Matrix().apply { setRotate(-box.rotation.toFloat()) }.mapPoints(p)
        return hrefIn(blocks, p[0], p[1])
    }

    private fun hrefIn(blocks: List<Placed>, x: Float, y: Float): String? {
        for (b in blocks) when (b) {
            is Placed.Text -> {
                if (y < b.top || y > b.top + b.height) continue
                val line = b.lines.firstOrNull { y - b.top < it.top + it.height } ?: return null
                val lx = x - line.left
                val piece = line.pieces.firstOrNull { lx >= it.x - TAP_SLACK && lx <= it.x + it.width + TAP_SLACK } ?: return null
                val text = b.text as? Spanned ?: return null
                return text.getSpans(piece.start, piece.end, Href::class.java).firstOrNull()?.url
            }
            is Placed.Table -> {
                if (y < b.top || y > b.top + b.height) continue
                for (cell in b.cells) if (cell.edge.contains(x, y - b.top)) return hrefIn(cell.content, x - cell.x, y - b.top - cell.y)
                return null
            }
        }
        return null
    }

    /** Marks a link's text with where it goes; draws nothing. */
    private class Href(val url: String)

    fun draw(canvas: Canvas, palette: Palette) {
        val blocks = placed(palette)
        canvas.save()
        canvas.translate(box.x.toFloat(), box.y.toFloat())
        canvas.rotate(box.rotation.toFloat())
        drawPlaced(canvas, blocks, palette)
        canvas.restore()
    }

    private fun drawPlaced(canvas: Canvas, blocks: List<Placed>, palette: Palette) {
        for (b in blocks) when (b) {
            is Placed.Text -> {
                for (line in b.lines) {
                    val top = b.top + line.top
                    val baseline = b.top + line.baseline
                    for (piece in line.pieces) {
                        val x = line.left + piece.x
                        piece.background?.let {
                            fillPaint.color = it
                            canvas.drawRect(x, top, x + piece.width, top + line.height, fillPaint)
                        }
                        when {
                            piece.math != null -> piece.math.draw(canvas, x + InlineMath.PAD, baseline, piece.paint?.color ?: palette.ink("#000000"))
                            piece.paint != null -> canvas.drawTextRun(b.text, piece.start, piece.end, piece.start, piece.end, x, baseline, false, piece.paint)
                        }
                    }
                }
                b.marker?.let { marker ->
                    markerPaint.color = palette.ink("#000000")
                    markerPaint.textSize = b.markerSize
                    markerPaint.typeface = fonts.regular
                    val baseline = b.top + (b.lines.firstOrNull()?.baseline ?: 0f)
                    val w = markerPaint.getRunAdvance(marker, 0, marker.length, 0, marker.length, false, marker.length)
                    canvas.drawText(marker, b.indent - w - b.markerSize * 0.4f, baseline, markerPaint)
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

    private fun layout(blocks: List<Block>, width: Float, palette: Palette): List<Placed> {
        val out = ArrayList<Placed>()
        var y = 0f
        // Qt collapses the margins between blocks into the larger one, and
        // drops the first block's top margin and the last one's bottom.
        var below: Float? = null
        for (block in blocks) {
            below?.let { y += max(it, block.marginTop.toFloat()) }
            if (block.kind == Block.Kind.TABLE) {
                val table = table(block, width, palette, y)
                out += table
                y += table.height
            } else {
                val text = paragraph(block, width, palette, y)
                out += text
                y += text.height
            }
            below = block.marginBottom.toFloat()
        }
        return out
    }

    /** A paragraph's text with its styles, measured letter by letter, then cut into lines as Qt cuts them. */
    private fun paragraph(block: Block, width: Float, palette: Palette, top: Float): Placed.Text {
        val indent = INDENT * block.depth
        val text = spans(block.runs, palette)
        val n = text.length
        val chars = CharArray(n).also { text.getChars(0, n, it, 0) }
        val advance = IntArray(n)
        val ascent = IntArray(n)
        val descent = IntArray(n)
        val isObject = BooleanArray(n)
        val widths = FloatArray(n)
        val paintAt = arrayOfNulls<TextPaint>(n)
        var i = 0
        while (i < n) {
            val next = text.nextSpanTransition(i, n, Any::class.java)
            val math = text.getSpans(i, next, EquationSpan::class.java).firstOrNull()?.math
            if (math != null) {
                for (k in i until next) {
                    isObject[k] = true
                    advance[k] = QtLineLayout.fixed(math.room.width)
                    ascent[k] = QtLineLayout.fixed(math.room.ascent)
                    descent[k] = QtLineLayout.fixed(math.room.descent)
                }
            } else {
                val p = paintFor(text, i, next, palette)
                p.getTextRunAdvances(chars, i, next - i, i, next - i, false, widths, i)
                val face = if (text.getSpans(i, next, FaceSpan::class.java).any { it.mono }) QtFace.MONO else QtFace.SANS
                val a = QtLineLayout.fixed(face.ascent(p.textSize))
                val d = QtLineLayout.fixed(face.descent(p.textSize))
                for (k in i until next) {
                    advance[k] = QtLineLayout.advance(widths[k])
                    ascent[k] = a
                    descent[k] = d
                    paintAt[k] = p
                }
            }
            i = next
        }
        // An empty line is as tall as the paragraph's own font makes it.
        val own = block.style ?: Style()
        val ownPx = pt(own.sizePt ?: rich.bodySizePt)
        val ownFace = if (own.families?.firstOrNull()?.equals("monospace", ignoreCase = true) == true) QtFace.MONO else QtFace.SANS
        // A ligature's width sits on its first letter and the rest measure nothing.
        val joined = BooleanArray(n) { k ->
            k > 0 && advance[k] == 0 && !isObject[k] && !Character.isLowSurrogate(chars[k]) && !QtBreaks.isSpace(chars[k].code) &&
                chars[k] != QtLineLayout.LINE_SEPARATOR && advance[k - 1] > 0
        }
        for (k in 1 until n) if (advance[k] == 0 && joined[k - 1] && !QtBreaks.isSpace(chars[k].code)) joined[k] = true
        val qt = QtParagraph(text.toString(), advance, ascent, descent, isObject,
            QtLineLayout.fixed(ownFace.ascent(ownPx)), QtLineLayout.fixed(ownFace.descent(ownPx)), joined) { k ->
            val p = paintAt.getOrNull(k) ?: return@QtParagraph 0
            overhang(p, chars, k, if (Character.isHighSurrogate(chars[k]) && k + 1 < n) 2 else 1)
        }
        if (RECORD) measured += Measured(text.toString(), advance, IntArray(n) { qt.overhang(it) })
        val avail = max(1f, width - indent)
        // Qt holds the width in 1/64 px, cut down rather than rounded: 406.775 is 406.765625.
        val qtLines = QtLineLayout.lines(qt, floor(avail * 64f).toInt(), QtLineLayout.fixed(block.textIndent.toFloat()), TAB_STOP)
        var y = 0f
        val lines = qtLines.mapIndexed { index, l ->
            val lineWidth = avail - if (index == 0) block.textIndent.toFloat() else 0f
            val used = l.width / 64f
            val shift = when (block.align) {
                "center" -> (lineWidth - used) / 2f
                "right" -> lineWidth - used
                else -> 0f
            }
            val left = indent + (if (index == 0) block.textIndent.toFloat() else 0f) + shift
            val height = l.height / 64f
            Line(y, height, y + l.ascent / 64f, left, pieces(text, l, advance, paintAt, palette), l.start, l.end).also { y += height }
        }
        val marker = if (block.kind == Block.Kind.LIST_ITEM) marker(block) else null
        return Placed.Text(text, lines, top, y, marker, pt(rich.bodySizePt), indent)
    }

    /** The line's runs of one style, placed by the advances the layout used; tabs and line breaks draw nothing. */
    private fun pieces(text: SpannableStringBuilder, line: QtLine, advance: IntArray, paintAt: Array<TextPaint?>, palette: Palette): List<Piece> {
        val out = ArrayList<Piece>()
        var x64 = 0
        var i = line.start
        while (i < line.end) {
            val c = text[i]
            if (c == '\t') {
                x64 += TAB_STOP - x64 % TAB_STOP
                i++
                continue
            }
            if (c == QtLineLayout.LINE_SEPARATOR) { i++; continue }
            var next = minOf(text.nextSpanTransition(i, line.end, Any::class.java), line.end)
            for (k in i until next) if (text[k] == '\t' || text[k] == QtLineLayout.LINE_SEPARATOR) { next = k; break }
            var w = 0
            for (k in i until next) w += advance[k]
            val math = text.getSpans(i, next, EquationSpan::class.java).firstOrNull()?.math
            val background = text.getSpans(i, next, BackgroundColorSpan::class.java).lastOrNull()?.backgroundColor
            val paint = if (math != null) paintFor(text, i, next, palette) else paintAt[i]
            out += Piece(i, next, x64 / 64f, w / 64f, paint, math, background)
            x64 += w
            i = next
        }
        return out
    }

    /**
     * How far the letter at [k] reaches past its own advance, in 1/64 px (Qt's
     * negative right bearing), from its exact outline: getTextBounds rounds out
     * to whole pixels, which would have almost every letter overhang a little.
     */
    private fun overhang(p: TextPaint, chars: CharArray, k: Int, count: Int): Int {
        val key = OverhangKey(p.typeface, p.textSize, String(chars, k, count))
        return overhangs.getOrPut(key) {
            p.getTextPath(chars, k, count, 0f, 0f, outline)
            outline.computeBounds(outlineBounds, true)
            val own = p.getRunAdvance(chars, k, k + count, k, k + count, false, k + count)
            if (outlineBounds.isEmpty) 0 else max(0, QtLineLayout.fixed(outlineBounds.right - own))
        }
    }

    private data class OverhangKey(val face: Typeface?, val size: Float, val text: String)
    private val outline = android.graphics.Path()
    private val outlineBounds = RectF()

    /** The body's paint with every style over [start]..[end] applied, colour and decoration included. */
    private fun paintFor(text: Spanned, start: Int, end: Int, palette: Palette): TextPaint {
        val p = paint(palette)
        for (span in text.getSpans(start, end, CharacterStyle::class.java)) span.updateDrawState(p)
        return p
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
                layout(cell, inner, palette)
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
            val n = text.length
            val chars = CharArray(n).also { text.getChars(0, n, it, 0) }
            val advance = IntArray(n)
            val widths = FloatArray(n)
            var i = 0
            while (i < n) {
                val next = text.nextSpanTransition(i, n, Any::class.java)
                val math = text.getSpans(i, next, EquationSpan::class.java).firstOrNull()?.math
                if (math != null) for (k in i until next) advance[k] = QtLineLayout.fixed(math.room.width)
                else {
                    paintFor(text, i, next, palette).getTextRunAdvances(chars, i, next - i, i, next - i, false, widths, i)
                    for (k in i until next) advance[k] = QtLineLayout.advance(widths[k])
                }
                i = next
            }
            // Qt breaks a word anywhere when it must, so the narrowest a cell
            // goes is its widest letter (or formula), not its longest word.
            val (l, h) = QtLineLayout.intrinsic(QtParagraph(text.toString(), advance, IntArray(n), IntArray(n), BooleanArray(n), 0, 0), TAB_STOP)
            lo = max(lo, indent + l / 64f)
            hi = max(hi, indent + h / 64f)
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
            is Run.Break -> sb.append(QtLineLayout.LINE_SEPARATOR)
            is Run.Equation -> {
                val start = sb.length
                sb.append("\uFFFC")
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
            sb.setSpan(FaceSpan(Typeface.create(Typeface.MONOSPACE, style), mono = true), start, end, flags)
        } else if (s.bold || s.italic) sb.setSpan(FaceSpan(fonts.face(s.weight ?: 400, s.italic)), start, end, flags)
        if (s.underline || s.href != null) sb.setSpan(UnderlineSpan(), start, end, flags)
        s.href?.let { sb.setSpan(Href(it), start, end, flags) }
        if (s.strike) sb.setSpan(StrikethroughSpan(), start, end, flags)
        val (color, background) = Readable.run(
            s.color?.let(Palette::parse), s.background?.let(Palette::parse),
            palette.dark, palette.pageFill, palette.ink("#000000"),
        )
        color?.let { sb.setSpan(ForegroundColorSpan(it), start, end, flags) }
            ?: s.href?.let { sb.setSpan(ForegroundColorSpan(if (palette.dark) 0xFFD97757.toInt() else 0xFFA34E2F.toInt()), start, end, flags) }
        background?.let { sb.setSpan(BackgroundColorSpan(it), start, end, flags) }
    }

    private fun paint(palette: Palette) = TextPaint(TEXT_FLAGS).apply {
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

    private class FaceSpan(private val face: Typeface, val mono: Boolean = false) : MetricAffectingSpan() {
        override fun updateDrawState(tp: TextPaint) { tp.typeface = face }
        override fun updateMeasureState(tp: TextPaint) { tp.typeface = face }
    }

    /** An inline formula: the line keeps the room the desktop reserves for it, and it draws on the line's baseline. */
    private class EquationSpan(val math: MathText)

    companion object {
        /**
         * Letters as wide as the font says, to the fraction, as Qt measures them.
         * Without LINEAR_TEXT_FLAG Android rounds each to whole pixels: a line of
         * 12 pt text came out 4 px short and fitted a word the desktop wrapped.
         */
        const val TEXT_FLAGS = Paint.ANTI_ALIAS_FLAG or Paint.SUBPIXEL_TEXT_FLAG or Paint.LINEAR_TEXT_FLAG

        /** Qt's indent per list level and per block indent step. */
        const val INDENT = 40f
        /** The desktop's tab stops (text_box_item `_TAB_STOP_PX`), in 1/64 px. */
        private val TAB_STOP = QtLineLayout.fixed(40f)
        private const val QT_DARK_GRAY = 0xFF808080.toInt()
        private const val TAP_SLACK = 6f

        /** Keep each paragraph's measures for [measures]: debug checks against the desktop only. */
        @Volatile var RECORD = false
        private val markerPaint = TextPaint(TEXT_FLAGS)
        private val overhangs = java.util.concurrent.ConcurrentHashMap<OverhangKey, Int>()
        private val fillPaint = Paint()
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
