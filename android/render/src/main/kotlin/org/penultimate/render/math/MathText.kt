package org.penultimate.render.math

import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.text.TextPaint
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.json.Py
import org.penultimate.render.Palette
import org.penultimate.render.text.Fonts
import kotlin.math.max

/**
 * A formula from a text box's `equations` (spec/format.md §8), laid out as
 * boxes: fractions stacked, scripts raised and shrunk, radicals, big operators
 * with limits, matrices as grids.
 *
 * A compact stand-in for the desktop's `math_layout.py`: every node type reads
 * correctly, but spacing is not yet the desktop's to the pixel.
 */
class MathText(tree: JsonObject?, private val size: Float, private val fonts: Fonts, palette: Palette) {
    private val italic = fonts.face(400, true)
    private val root: MBox = tree?.let { node(it, size) } ?: MBox.empty()
    val width: Float get() = root.width
    val ascent: Float get() = root.ascent
    val height: Float get() = root.ascent + root.descent

    fun draw(canvas: Canvas, x: Float, baseline: Float, color: Int) {
        root.draw(canvas, x, baseline, color)
    }

    private fun paint(size: Float, slanted: Boolean) = TextPaint(Paint.ANTI_ALIAS_FLAG).apply {
        textSize = size
        typeface = if (slanted) italic else fonts.regular
    }

    private fun node(n: JsonObject, size: Float): MBox = when (Py.string(n["type"])) {
        "row" -> row((n["children"] as? JsonArray).orEmpty().mapNotNull { (it as? JsonObject)?.let { c -> node(c, size) } }, size)
        "atom" -> atom(Py.string(n["text"]) ?: "", size)
        "frac" -> frac(sub(n, "num", size * 0.9f), sub(n, "den", size * 0.9f), size)
        "root" -> root(sub(n, "radicand", size), (n["index"] as? JsonObject)?.let { node(it, size * 0.55f) }, size)
        "script" -> script(sub(n, "base", size), opt(n, "sup", size * 0.7f), opt(n, "sub", size * 0.7f), size)
        "bigop" -> bigop(Py.string(n["op"]) ?: "\\sum", opt(n, "lower", size * 0.65f), opt(n, "upper", size * 0.65f), size)
        "limit" -> {
            val label = text((Py.string(n["op"]) ?: "\\lim").removePrefix("\\"), size, false)
            val under = row(listOfNotNull(opt(n, "var", size * 0.65f), text("→", size * 0.65f, false), opt(n, "to", size * 0.65f)), size)
            stack(label, null, under, size)
        }
        "stack" -> stack(sub(n, "base", size), opt(n, "over", size * 0.65f), opt(n, "under", size * 0.65f), size)
        "brace" -> {
            val over = n["over"]?.let { Py.truthy(it) } ?: true
            val body = sub(n, "body", size)
            val label = opt(n, "label", size * 0.65f)
            val brace = text(if (over) "⏞" else "⏟", size, false).stretch(body.width)
            if (over) stack(stack(body, brace, null, size), label, null, size) else stack(stack(body, null, brace, size), null, label, size)
        }
        "xarrow" -> {
            val left = Py.truthy(n["left"])
            val above = opt(n, "above", size * 0.65f)
            val below = opt(n, "below", size * 0.65f)
            val w = max(above?.width ?: 0f, below?.width ?: 0f) + size
            stack(text(if (left) "←" else "→", size, false).stretch(w), above, below, size)
        }
        "wrap" -> wrap(Py.string(n["kind"]) ?: "boxed", sub(n, "body", size), size)
        "accent" -> {
            val mark = when (Py.string(n["kind"])) { "bar", "overline" -> "‾"; "vec" -> "→"; "dot" -> "˙"; "tilde" -> "~"; else -> "^" }
            stack(sub(n, "nucleus", size), text(mark, size * 0.7f, false), null, size)
        }
        "matrix" -> matrix(n, size)
        else -> MBox.empty()
    }

    private fun sub(n: JsonObject, key: String, size: Float): MBox = opt(n, key, size) ?: MBox.empty()

    private fun opt(n: JsonObject, key: String, size: Float): MBox? =
        (n[key] as? JsonObject)?.let { node(it, size) }?.takeIf { it.width > 0f }

    private fun atom(s: String, size: Float): MBox {
        val slanted = s.length == 1 && s[0].isLetter() && s[0].code < 0x370
        return text(s, size, slanted)
    }

    private fun text(s: String, size: Float, slanted: Boolean): MBox {
        val p = paint(size, slanted)
        val fm = p.fontMetrics
        val w = p.measureText(s) + if (slanted) size * 0.04f else 0f
        return MBox(w, -fm.ascent * 0.8f, fm.descent * 0.8f) { c, x, y, color ->
            p.color = color
            c.drawText(s, x, y, p)
        }
    }

    private fun row(items: List<MBox>, size: Float): MBox {
        if (items.isEmpty()) return MBox.empty()
        val gap = size * 0.06f
        val w = items.sumOf { it.width.toDouble() }.toFloat() + gap * (items.size - 1)
        return MBox(w, items.maxOf { it.ascent }, items.maxOf { it.descent }) { c, x, y, color ->
            var cx = x
            for (it in items) { it.draw(c, cx, y, color); cx += it.width + gap }
        }
    }

    private fun frac(num: MBox, den: MBox, size: Float): MBox {
        val w = max(num.width, den.width) + size * 0.3f
        val axis = size * 0.28f
        val gap = size * 0.12f
        val rule = max(1f, size * 0.06f)
        return MBox(w, axis + gap + num.descent + num.ascent, -axis + gap + den.ascent + den.descent) { c, x, y, color ->
            val line = Paint(Paint.ANTI_ALIAS_FLAG).apply { this.color = color; strokeWidth = rule }
            c.drawLine(x, y - axis, x + w, y - axis, line)
            num.draw(c, x + (w - num.width) / 2, y - axis - gap - num.descent, color)
            den.draw(c, x + (w - den.width) / 2, y - axis + gap + den.ascent, color)
        }
    }

    private fun root(body: MBox, index: MBox?, size: Float): MBox {
        val sign = size * 0.6f
        val lead = max(sign, (index?.width ?: 0f) + size * 0.2f)
        val top = body.ascent + size * 0.15f
        return MBox(lead + body.width + size * 0.1f, top + size * 0.05f, body.descent) { c, x, y, color ->
            val p = Paint(Paint.ANTI_ALIAS_FLAG).apply { this.color = color; style = Paint.Style.STROKE; strokeWidth = max(1f, size * 0.06f); strokeJoin = Paint.Join.ROUND }
            val path = Path().apply {
                moveTo(x + lead - sign, y - body.ascent * 0.35f)
                lineTo(x + lead - sign * 0.65f, y - body.ascent * 0.45f)
                lineTo(x + lead - sign * 0.35f, y + body.descent)
                lineTo(x + lead, y - top)
                lineTo(x + lead + body.width + size * 0.1f, y - top)
            }
            c.drawPath(path, p)
            index?.draw(c, x, y - body.ascent * 0.45f - size * 0.1f, color)
            body.draw(c, x + lead + size * 0.05f, y, color)
        }
    }

    private fun script(base: MBox, sup: MBox?, sub: MBox?, size: Float): MBox {
        val supShift = max(base.ascent * 0.55f, size * 0.38f)
        val subShift = size * 0.22f
        val w = base.width + max(sup?.width ?: 0f, sub?.width ?: 0f) + size * 0.05f
        val asc = max(base.ascent, (sup?.ascent ?: 0f) + supShift)
        val desc = max(base.descent, (sub?.descent ?: 0f) + subShift)
        return MBox(w, asc, desc) { c, x, y, color ->
            base.draw(c, x, y, color)
            sup?.draw(c, x + base.width + size * 0.05f, y - supShift, color)
            sub?.draw(c, x + base.width + size * 0.05f, y + subShift, color)
        }
    }

    private fun bigop(op: String, lower: MBox?, upper: MBox?, size: Float): MBox {
        val glyph = when (op) { "\\int" -> "∫"; "\\iint" -> "∬"; "\\oint" -> "∮"; "\\prod" -> "∏"; "\\coprod" -> "∐"; "\\bigcup" -> "⋃"; "\\bigcap" -> "⋂"; else -> "∑" }
        val symbol = text(glyph, size * 1.5f, false)
        if (glyph == "∫" || glyph == "∬" || glyph == "∮") return script(symbol, upper, lower, size)
        return stack(symbol, upper, lower, size)
    }

    private fun stack(base: MBox, over: MBox?, under: MBox?, size: Float): MBox {
        val gap = size * 0.08f
        val w = max(base.width, max(over?.width ?: 0f, under?.width ?: 0f))
        val asc = base.ascent + (over?.let { it.ascent + it.descent + gap } ?: 0f)
        val desc = base.descent + (under?.let { it.ascent + it.descent + gap } ?: 0f)
        return MBox(w, asc, desc) { c, x, y, color ->
            base.draw(c, x + (w - base.width) / 2, y, color)
            over?.draw(c, x + (w - over.width) / 2, y - base.ascent - gap - over.descent, color)
            under?.draw(c, x + (w - under.width) / 2, y + base.descent + gap + under.ascent, color)
        }
    }

    private fun wrap(kind: String, body: MBox, size: Float): MBox {
        val pad = size * 0.15f
        return when (kind) {
            "boxed" -> MBox(body.width + 2 * pad, body.ascent + pad, body.descent + pad) { c, x, y, color ->
                val p = Paint(Paint.ANTI_ALIAS_FLAG).apply { this.color = color; style = Paint.Style.STROKE; strokeWidth = max(1f, size * 0.05f) }
                c.drawRect(x, y - body.ascent - pad, x + body.width + 2 * pad, y + body.descent + pad, p)
                body.draw(c, x + pad, y, color)
            }
            "cancel" -> MBox(body.width, body.ascent, body.descent) { c, x, y, color ->
                body.draw(c, x, y, color)
                val p = Paint(Paint.ANTI_ALIAS_FLAG).apply { this.color = color; strokeWidth = max(1f, size * 0.05f) }
                c.drawLine(x, y + body.descent, x + body.width, y - body.ascent, p)
            }
            "pmod" -> row(listOf(text("(mod ", size, false), body, text(")", size, false)), size)
            else -> body
        }
    }

    private fun matrix(n: JsonObject, size: Float): MBox {
        val rows = (n["rows"] as? JsonArray).orEmpty().map { r ->
            (r as? JsonArray).orEmpty().map { cell -> (cell as? JsonObject)?.let { node(it, size) } ?: MBox.empty() }
        }
        if (rows.isEmpty()) return MBox.empty()
        val cols = rows.maxOf { it.size }
        val colW = FloatArray(cols) { c -> rows.maxOf { it.getOrNull(c)?.width ?: 0f } }
        val gapX = size * 0.6f
        val gapY = size * 0.25f
        val rowA = rows.map { r -> r.maxOfOrNull { it.ascent } ?: size * 0.7f }
        val rowD = rows.map { r -> r.maxOfOrNull { it.descent } ?: size * 0.2f }
        val total = rowA.sum() + rowD.sum() + gapY * (rows.size - 1)
        val axis = size * 0.28f
        val cases = Py.string(n["delim"]) == "cases"
        val inner = colW.sum() + gapX * (cols - 1)
        val grid = MBox(inner, total / 2 + axis, total / 2 - axis) { c, x, y, color ->
            var ty = y - (total / 2 + axis)
            rows.forEachIndexed { r, cells ->
                val baseline = ty + rowA[r]
                var cx = x
                cells.forEachIndexed { k, cell ->
                    val dx = if (cases) 0f else (colW[k] - cell.width) / 2
                    cell.draw(c, cx + dx, baseline, color)
                    cx += colW[k] + gapX
                }
                ty += rowA[r] + rowD[r] + gapY
            }
        }
        val (open, close) = when (Py.string(n["delim"])) {
            "pmatrix" -> "(" to ")"; "bmatrix" -> "[" to "]"; "vmatrix" -> "|" to "|"; "cases" -> "{" to ""; else -> "" to ""
        }
        return fence(grid, open, close, size)
    }

    /** Brackets drawn as paths, as tall as what they hold. */
    private fun fence(body: MBox, open: String, close: String, size: Float): MBox {
        val fw = if (open.isEmpty() && close.isEmpty()) 0f else size * 0.35f
        val lw = if (open.isEmpty()) 0f else fw
        val rw = if (close.isEmpty()) 0f else fw
        return MBox(lw + body.width + rw, body.ascent + size * 0.05f, body.descent + size * 0.05f) { c, x, y, color ->
            val p = Paint(Paint.ANTI_ALIAS_FLAG).apply { this.color = color; style = Paint.Style.STROKE; strokeWidth = max(1f, size * 0.06f); strokeCap = Paint.Cap.ROUND }
            val top = y - body.ascent
            val bottom = y + body.descent
            bracket(c, open, x + fw * 0.2f, x + fw * 0.8f, top, bottom, p, left = true)
            body.draw(c, x + lw, y, color)
            bracket(c, close, x + lw + body.width + fw * 0.8f, x + lw + body.width + fw * 0.2f, top, bottom, p, left = false)
        }
    }

    private fun bracket(c: Canvas, kind: String, outer: Float, inner: Float, top: Float, bottom: Float, p: Paint, left: Boolean) {
        val mid = (top + bottom) / 2
        val path = Path()
        when (kind) {
            "(", ")" -> { path.moveTo(inner, top); path.quadTo(outer, mid, inner, bottom) }
            "[", "]" -> { path.moveTo(inner, top); path.lineTo(outer, top); path.lineTo(outer, bottom); path.lineTo(inner, bottom) }
            "|" -> { path.moveTo((inner + outer) / 2, top); path.lineTo((inner + outer) / 2, bottom) }
            "{" -> {
                path.moveTo(inner, top); path.quadTo(outer + (inner - outer) * 0.5f, top, outer + (inner - outer) * 0.5f, mid - (bottom - top) * 0.15f)
                path.quadTo(outer + (inner - outer) * 0.5f, mid, outer, mid)
                path.quadTo(outer + (inner - outer) * 0.5f, mid, outer + (inner - outer) * 0.5f, mid + (bottom - top) * 0.15f)
                path.quadTo(outer + (inner - outer) * 0.5f, bottom, inner, bottom)
            }
            else -> return
        }
        c.drawPath(path, p)
    }
}

/** A laid-out piece: its size about a baseline, and how to draw it there. */
internal class MBox(
    val width: Float,
    val ascent: Float,
    val descent: Float,
    private val painter: (Canvas, Float, Float, Int) -> Unit,
) {
    fun draw(c: Canvas, x: Float, y: Float, color: Int) = painter(c, x, y, color)

    /** Drawn scaled horizontally to [target] width (arrows, braces). */
    fun stretch(target: Float): MBox {
        if (width <= 0f || target <= width) return this
        val sx = target / width
        return MBox(target, ascent, descent) { c, x, y, color ->
            c.save(); c.translate(x, y); c.scale(sx, 1f); painter(c, 0f, 0f, color); c.restore()
        }
    }

    companion object {
        fun empty() = MBox(0f, 0f, 0f) { _, _, _, _ -> }
    }
}
