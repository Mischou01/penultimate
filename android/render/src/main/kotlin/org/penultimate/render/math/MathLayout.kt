package org.penultimate.render.math

import org.penultimate.format.math.MathNode
import org.penultimate.format.math.MathNode.Accent
import org.penultimate.format.math.MathNode.Atom
import org.penultimate.format.math.MathNode.BigOp
import org.penultimate.format.math.MathNode.Brace
import org.penultimate.format.math.MathNode.ExtArrow
import org.penultimate.format.math.MathNode.Fraction
import org.penultimate.format.math.MathNode.Limit
import org.penultimate.format.math.MathNode.Matrix
import org.penultimate.format.math.MathNode.Root
import org.penultimate.format.math.MathNode.Row
import org.penultimate.format.math.MathNode.Script
import org.penultimate.format.math.MathNode.Stack
import org.penultimate.format.math.MathNode.Wrap
import org.penultimate.format.math.MathSymbols
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

/**
 * A port of the desktop's `src/core/math_layout.py`, number for number: TeX-like
 * style levels, spacing, fences that grow and nest, big operators sized by
 * their ink. Only what a finished formula shows (no editor slots or carets).
 *
 * [base] is the font of the text run the formula sits in; its [MFont.px] is
 * that font's em (points × 96 / 72).
 */
class MathLayout(private val fm: FontMeasure, private val base: MFont) {
    private val baseEm = base.px
    // The alphabet atoms are set in while a `\mathcal`-style wrap lays its body out.
    private var letterStyle: String? = null
    private val inkCache = HashMap<Pair<MFont, String>, Ink>()

    fun layout(root: MathNode, style: Int = TEXT): LBox = node(root, style)

    private class Metrics(val font: MFont, val em: Float, fm: FontMeasure) {
        val ascent = fm.ascent(font)
        val descent = fm.descent(font)
        val capHeight = fm.capHeight(font)
        val axis = fm.xHeight(font).let { if (it != 0f) it * 0.5f else em * 0.25f }
        val rule = max(1f, em / 18f)
    }

    private fun styled(style: Int): Metrics {
        val size = max(6f, baseEm * SHRINK[style])
        return Metrics(base.withPx(pyRound(size)), size, fm)
    }

    /** [glyph]'s ink in [font]'s face, set at [INK_PROBE_PX]. */
    private fun ink(font: MFont, glyph: String): Ink {
        val probe = font.withPx(INK_PROBE_PX)
        return inkCache.getOrPut(probe to glyph) { fm.ink(probe, glyph) }
    }

    private fun node(n: MathNode, style: Int): LBox = when (n) {
        is Atom -> atom(n, style)
        is Row -> row(n, style)
        is Fraction -> fraction(n, style)
        is Root -> root(n, style)
        is Script -> attachScripts(node(n.base, style), n.sup?.let { node(it, smaller(style)) }, n.sub?.let { node(it, smaller(style)) }, styled(style))
        is BigOp -> bigop(n, style)
        is Limit -> limit(n, style)
        is Stack -> stack(n, style)
        is Brace -> brace(n, style)
        is ExtArrow -> xarrow(n, style)
        is Wrap -> wrap(n, style)
        is Accent -> accent(n, style)
        is Matrix -> matrix(n, style)
    }

    private fun atom(n: Atom, style: Int): LBox {
        val m = styled(style)
        var text = SHOWN_AS[n.text] ?: n.text
        var font = m.font
        var width = fm.advance(font, text)
        val letters = letterStyle
        val table = MathSymbols.LETTER_STYLES[letters ?: ""]
        if (table != null) text = buildString { for (ch in text) append(table[ch] ?: ch.toString()) }
        val italic = isVariable(n) && (letters == null || letters == "boldsymbol")
        val bold = letters == "mathbf" || letters == "boldsymbol"
        if (italic || bold || table != null) {
            font = font.copy(italic = italic, weight = if (bold) 700 else 400)
            width = fm.advance(font, text)
        }
        return LBox(width, fm.ascent(font), fm.descent(font), listOf(Op.Text(font, text, 0f, 0f)), glyph = font to text)
    }

    private fun row(n: Row, style: Int): LBox {
        val m = styled(style)
        if (n.children.isEmpty()) {
            // Empty slot: a small dotted box so it is visible.
            val w = m.em * 0.55f
            val asc = m.ascent * 0.7f
            val desc = m.descent * 0.7f
            val box = Op.Stroke(MPath.rect(1f, -asc, w - 2f, asc + desc), max(1f, m.rule * 0.8f), dotted = true, alpha = 0.35f)
            return LBox(w, asc, desc, listOf(box))
        }
        val boxes = n.children.map { node(it, style) }.toMutableList()
        sizeFences(n.children, boxes, m, style)
        val placed = ArrayList<LBox.Placed>()
        var x = 0f
        var ascent = 0f
        var descent = 0f
        var prevBinary = false
        var prev: MathNode? = null
        n.children.forEachIndexed { i, child ->
            val box = boxes[i]
            var gap = 0f
            var binary = isBinary(child)
            if (binary && child is Atom && child.text in SIGNS &&
                (prev == null || prevBinary || (prev is Atom && "([{⟨,;".contains((prev as Atom).text)))
            ) {
                // A sign with nothing to its left is unary, and hugs its operand.
                binary = false
            }
            if (i > 0) {
                gap = when {
                    binary || prevBinary -> m.em * 0.16f
                    isFunction(child) || (isFunction(prev) && !(child is Atom && "([".contains(child.text))) -> m.em * 0.17f
                    isNumeric(prev) && !isNumeric(child) -> m.em * 0.06f
                    else -> 0f
                }
            }
            x += gap
            placed += LBox.Placed(box, x, 0f)
            x += box.width
            ascent = max(ascent, box.ascent)
            descent = max(descent, box.descent)
            prevBinary = binary
            prev = child
        }
        return LBox(x, ascent, descent, null, placed)
    }

    /**
     * Grow each matched pair of brackets in a row around what it holds, a step
     * taller than any pair it encloses. Pairs close innermost first.
     */
    private fun sizeFences(children: List<MathNode>, boxes: MutableList<LBox>, m: Metrics, style: Int) {
        val plain = max(m.ascent - m.axis, m.descent + m.axis)
        val stack = ArrayList<FloatArray>() // [index, tallest half-height inside]
        children.forEachIndexed { index, child ->
            if (child is Atom && child.text in FENCES) {
                stack += floatArrayOf(index.toFloat(), 0f)
                return@forEachIndexed
            }
            val shut = closer(child) ?: return@forEachIndexed
            val opener = OPENER_OF.getValue(shut)
            val depth = (stack.size - 1 downTo 0).firstOrNull { (children[stack[it][0].toInt()] as Atom).text == opener }
                ?: return@forEachIndexed
            val start = stack[depth][0].toInt()
            val inner = stack[depth][1]
            while (stack.size > depth) stack.removeAt(stack.size - 1)
            val reach = (start + 1 until index).maxOfOrNull { max(boxes[it].ascent - m.axis, boxes[it].descent + m.axis) } ?: 0f
            val glyphHalf = ink(m.font, opener).height * m.em / INK_PROBE_PX / 2f
            val half = maxOf(glyphHalf + reach - plain, inner * FENCE_STEP, glyphHalf)
            if (stack.isNotEmpty()) stack.last()[1] = max(stack.last()[1], half)
            if (half <= glyphHalf * 1.01f) return@forEachIndexed
            boxes[start] = fenceBox(opener, half, m)
            boxes[index] = if (child is Script) {
                val fence = fenceBox(shut, half, m)
                val slot = LBox(fence.width, fence.ascent, fence.descent, null, listOf(LBox.Placed(fence, 0f, 0f)))
                val s = smaller(style)
                attachScripts(slot, child.sup?.let { node(it, s) }, child.sub?.let { node(it, s) }, m)
            } else {
                fenceBox(shut, half, m)
            }
        }
    }

    /** [ch] stretched to reach [half] above and below the maths axis. */
    private fun fenceBox(ch: String, half: Float, m: Metrics): LBox {
        val ink = fm.ink(m.font, ch)
        val sy = 2f * half / max(ink.height, 1e-6f)
        val sx = 1f + (sy - 1f) * FENCE_WIDEN
        val width = fm.advance(m.font, ch) * sx
        val op = Op.ScaledText(m.font, ch, 0f, -m.axis, sx, sy, -ink.centerY)
        return LBox(width, max(m.axis + half, m.ascent), max(half - m.axis, m.descent), listOf(op))
    }

    private fun fraction(n: Fraction, style: Int): LBox {
        val childStyle = if (style >= TEXT) smaller(style) else style
        val m = styled(style)
        val num = node(n.num, childStyle)
        val den = node(n.den, childStyle)
        val pad = m.em * 0.18f
        val width = max(num.width, den.width) + 2 * pad
        val rule = m.rule
        val gap = m.em * 0.16f
        val barY = -m.axis
        val numBaseline = barY - gap - num.descent
        val denBaseline = barY + rule + gap + den.ascent
        val bar = Op.Stroke(MPath.line(pad * 0.5f, barY, width - pad * 0.5f, barY), rule)
        return LBox(
            width, -(numBaseline - num.ascent), denBaseline + den.descent, listOf(bar),
            listOf(LBox.Placed(num, (width - num.width) / 2f, numBaseline), LBox.Placed(den, (width - den.width) / 2f, denBaseline)),
        )
    }

    private fun root(n: Root, style: Int): LBox {
        val m = styled(style)
        val rad = node(n.radicand, style)
        val rule = m.rule
        val gap = m.em * 0.12f
        val kick = m.em * 0.5f
        val overhang = m.em * 0.08f
        val top = -(rad.ascent + gap + rule)
        val index = n.index?.let { node(it, SCRIPTSCRIPT) }
        val bodyX = if (index != null) max(0f, index.width - kick * 0.6f) else 0f
        val width = bodyX + kick + rad.width + overhang
        var ascent = -top
        val placed = arrayListOf(LBox.Placed(rad, bodyX + kick, 0f))
        if (index != null) {
            val dy = top - m.em * 0.05f
            ascent = max(ascent, -(dy - index.ascent))
            placed += LBox.Placed(index, max(0f, bodyX - index.width * 0.5f), dy)
        }
        val surd = MPath().moveTo(bodyX, top * 0.45f).lineTo(bodyX + kick * 0.35f, rad.descent * 0.6f)
            .lineTo(bodyX + kick * 0.7f, top).lineTo(width, top)
        return LBox(width, ascent, rad.descent, listOf(Op.Stroke(surd, rule, join = Join.MITER)), placed)
    }

    /** [base] with [sup] and [sub] set to its right, TeX-style. */
    private fun attachScripts(base: LBox, sup: LBox?, sub: LBox?, m: Metrics): LBox {
        val kern = m.em * 0.05f
        val supShift = base.ascent * 0.5f + m.em * 0.1f
        val subShift = base.descent * 0.3f + m.em * 0.15f
        val scriptW = max(sup?.width ?: 0f, sub?.width ?: 0f)
        var ascent = base.ascent
        var descent = base.descent
        val x = base.width + kern
        val placed = arrayListOf(LBox.Placed(base, 0f, 0f))
        if (sup != null) {
            ascent = max(ascent, supShift + sup.ascent)
            placed += LBox.Placed(sup, x, -supShift)
        }
        if (sub != null) {
            descent = max(descent, subShift + sub.descent)
            placed += LBox.Placed(sub, x, subShift)
        }
        return LBox(base.width + kern + scriptW, ascent, descent, null, placed)
    }

    /** A big operator centred on the maths axis by its ink, limits in its corners. */
    private fun bigop(n: BigOp, style: Int): LBox {
        val m = styled(style)
        val glyph = n.glyph
        val integral = glyph in INTEGRALS
        val inkHeight = m.em * (if (integral) INTEGRAL_INK else OP_INK)
        val big = base.withPx(max(8f, pyRound(INK_PROBE_PX * inkHeight / ink(base, glyph).height)))
        val ink = fm.ink(big, glyph)
        var ascent = m.axis + ink.height / 2f
        var descent = ink.height / 2f - m.axis
        val drop = -ascent - ink.top
        val op = LBox(ink.width, ascent, descent, listOf(Op.Text(big, glyph, -ink.left, drop)))
        val limitStyle = smaller(style)
        val upper = limitSlot(n.upper, limitStyle)
        val lower = limitSlot(n.lower, limitStyle)
        val halfCap = styled(limitStyle).capHeight / 2f
        val kern = m.em * 0.06f
        var width = op.width
        val placed = arrayListOf(LBox.Placed(op, 0f, 0f))
        if (upper != null) {
            val shift = ascent - halfCap
            placed += LBox.Placed(upper, op.width + kern, -shift)
            ascent = max(ascent, shift + upper.ascent)
            width = max(width, op.width + kern + upper.width)
        }
        if (lower != null) {
            val shift = descent + halfCap
            // An integral leans right, so its lower limit tucks in under the lean.
            val dx = op.width + if (integral) -m.em * 0.12f else kern
            placed += LBox.Placed(lower, dx, shift)
            descent = max(descent, shift + lower.descent)
            width = max(width, dx + lower.width)
        }
        return LBox(width + m.em * 0.08f, ascent, descent, null, placed)
    }

    // An empty limit only shows while the formula is being edited.
    private fun limitSlot(slot: Row?, style: Int): LBox? =
        slot?.takeIf { it.children.isNotEmpty() }?.let { node(it, style) }

    /** `lim` with var → to centred beneath it. */
    private fun limit(n: Limit, style: Int): LBox {
        val word = atom(Atom(n.name, n.op), style)
        val under = smaller(style)
        val parts = buildList {
            add(node(n.variable, under))
            if (n.to != null) {
                add(atom(Atom("→"), under))
                add(node(n.to!!, under))
            }
        }
        val gap = styled(under).em * 0.12f
        val row = ArrayList<LBox.Placed>()
        var x = 0f
        for (p in parts) {
            row += LBox.Placed(p, x, 0f)
            x += p.width + gap
        }
        val below = LBox(x - gap, parts.maxOf { it.ascent }, parts.maxOf { it.descent }, null, row)
        val width = max(word.width, below.width)
        val drop = word.descent * 0.5f + below.ascent
        return LBox(
            width, word.ascent, drop + below.descent, null,
            listOf(LBox.Placed(word, (width - word.width) / 2f, 0f), LBox.Placed(below, (width - below.width) / 2f, drop)),
        )
    }

    private fun stack(n: Stack, style: Int): LBox {
        val m = styled(style)
        val body = node(n.base, style)
        val small = smaller(style)
        val over = n.over?.let { node(it, small) }
        val under = n.under?.let { node(it, small) }
        val width = listOfNotNull(body, over, under).maxOf { it.width }
        val gap = m.em * 0.14f
        val (top, bottom) = inkExtent(n.base, body, m)
        val placed = arrayListOf(LBox.Placed(body, (width - body.width) / 2f, 0f))
        var ascent = body.ascent
        var descent = body.descent
        val sm = styled(small)
        if (over != null) {
            val dy = -(top + gap + inkExtent(n.over!!, over, sm).second)
            placed += LBox.Placed(over, (width - over.width) / 2f, dy)
            ascent = max(ascent, -dy + over.ascent)
        }
        if (under != null) {
            val dy = bottom + gap + inkExtent(n.under!!, under, sm).first
            placed += LBox.Placed(under, (width - under.width) / 2f, dy)
            descent = max(descent, dy + under.descent)
        }
        return LBox(width, ascent, descent, null, placed)
    }

    /** How far [row]'s ink reaches above and below the baseline. */
    private fun inkExtent(row: Row, box: LBox, m: Metrics): Pair<Float, Float> {
        if (row.children.isNotEmpty() && row.children.all { it is Atom }) {
            val text = row.children.joinToString("") { (it as Atom).text.let { t -> SHOWN_AS[t] ?: t } }
            val ink = fm.ink(m.font, text)
            if (!ink.isEmpty) return -ink.top to max(0f, ink.bottom)
        }
        return box.ascent to box.descent
    }

    private fun brace(n: Brace, style: Int): LBox {
        val m = styled(style)
        val body = node(n.body, style)
        val label = n.label?.let { node(it, smaller(style)) }
        val width = max(body.width, label?.width ?: 0f)
        val bodyDx = (width - body.width) / 2f
        val rise = m.em * 0.32f
        val gap = m.em * 0.08f
        val rule = m.rule
        val near: Float
        val far: Float
        if (n.over) {
            near = -(min(body.ascent, m.capHeight + gap) + gap)
            far = near - rise
        } else {
            near = max(body.descent, m.descent * 0.6f) + gap
            far = near + rise
        }
        val placed = arrayListOf(LBox.Placed(body, bodyDx, 0f))
        var ascent = max(body.ascent, -far + rule)
        var descent = max(body.descent, far + rule)
        if (label != null) {
            val dy: Float
            if (n.over) {
                dy = far - gap - label.descent
                ascent = max(ascent, -dy + label.ascent)
            } else {
                dy = far + gap + label.ascent
                descent = max(descent, dy + label.descent)
            }
            placed += LBox.Placed(label, (width - label.width) / 2f, dy)
        }
        val left = bodyDx + rule
        val path = hbrace(left, left + body.width - 2 * rule, near, far)
        return LBox(width, ascent, descent, listOf(Op.Stroke(path, rule, Cap.ROUND, Join.ROUND)), placed)
    }

    /** A horizontal curly brace from [x0] to [x1]: ends at [near], tip at [far]. */
    private fun hbrace(x0: Float, x1: Float, near: Float, far: Float): MPath {
        val mid = (near + far) / 2f
        val cx = (x0 + x1) / 2f
        val q = min((x1 - x0) / 4f, abs(far - near))
        return MPath().moveTo(x0, near).quadTo(x0, mid, x0 + q, mid).lineTo(cx - q, mid)
            .quadTo(cx, mid, cx, far).quadTo(cx, mid, cx + q, mid).lineTo(x1 - q, mid).quadTo(x1, mid, x1, near)
    }

    /** An arrow on the maths axis, long enough for the labels over and under. */
    private fun xarrow(n: ExtArrow, style: Int): LBox {
        val m = styled(style)
        val small = smaller(style)
        val above = node(n.above, small)
        val below = n.below?.let { node(it, small) }
        val pad = m.em * 0.3f
        val width = max(max(above.width, below?.width ?: 0f) + 2 * pad, m.em * 1.2f)
        val rule = m.rule
        val head = m.em * 0.2f
        val gap = m.em * 0.08f
        val axis = -m.axis
        val aboveY = axis - head * 0.55f - gap - above.descent
        val placed = arrayListOf(LBox.Placed(above, (width - above.width) / 2f, aboveY))
        val ascent = max(m.axis + head, -aboveY + above.ascent)
        var descent = max(0f, head * 0.55f - m.axis)
        if (below != null) {
            val belowY = axis + head * 0.55f + gap + below.ascent
            placed += LBox.Placed(below, (width - below.width) / 2f, belowY)
            descent = max(descent, belowY + below.descent)
        }
        val x0 = rule
        val x1 = width - rule
        val (tip, back) = if (n.left) x0 to x0 + head else x1 to x1 - head
        val ops = listOf(
            Op.Stroke(MPath.line(x0, axis, x1, axis), rule, Cap.ROUND, Join.ROUND),
            Op.Stroke(MPath().moveTo(back, axis - head * 0.55f).lineTo(tip, axis).lineTo(back, axis + head * 0.55f), rule, Cap.ROUND, Join.ROUND),
        )
        return LBox(width, ascent, descent, ops, placed)
    }

    private fun wrap(n: Wrap, style: Int): LBox {
        val m = styled(style)
        val kind = n.kind
        if (kind in MathSymbols.WRAP_LETTERS) {
            val outer = letterStyle
            letterStyle = kind
            val body = try { node(n.body, style) } finally { letterStyle = outer }
            return LBox(body.width, body.ascent, body.descent, null, listOf(LBox.Placed(body, 0f, 0f)))
        }
        val body = node(n.body, style)
        val rule = m.rule
        if (kind in MathSymbols.WRAP_WORDS) {
            // `\pmod{n}`: (mod n), set a little apart from what it qualifies.
            val parts = listOf(
                atom(Atom("("), style) to m.em * 0.3f,
                atom(Atom("mod", "\\bmod"), style) to 0f,
                body to m.em * 0.25f,
                atom(Atom(")"), style) to 0f,
            )
            val placed = ArrayList<LBox.Placed>()
            var x = 0f
            for ((box, before) in parts) {
                x += before
                placed += LBox.Placed(box, x, 0f)
                x += box.width
            }
            return LBox(x, parts.maxOf { it.first.ascent }, parts.maxOf { it.first.descent }, null, placed)
        }
        if (kind in MathSymbols.WRAP_FRAME) {
            val pad = m.em * 0.2f
            val width = body.width + 2 * pad
            val ascent = body.ascent + pad * 0.5f
            val descent = body.descent + pad * 0.5f
            val frame = MPath.rect(rule / 2, -ascent + rule / 2, width - rule, ascent + descent - rule)
            return LBox(width, ascent, descent, listOf(Op.Stroke(frame, rule, Cap.ROUND, Join.ROUND)), listOf(LBox.Placed(body, pad, 0f)))
        }
        // A strike through the body's ink, corner to corner.
        val top = min(body.ascent, m.capHeight + m.em * 0.1f)
        val bottom = min(body.descent, m.descent * 0.5f)
        val slopes = when (kind) { "bcancel" -> listOf(-1); "xcancel" -> listOf(1, -1); else -> listOf(1) }
        val w = body.width
        val ops = slopes.map { slope ->
            val (low, high) = if (slope > 0) 0f to w else w to 0f
            Op.Stroke(MPath.line(low, bottom, high, -top), rule, Cap.ROUND, Join.ROUND)
        }
        return LBox(w, body.ascent, body.descent, ops, listOf(LBox.Placed(body, 0f, 0f)))
    }

    /** The one atom [box] consists of, and its x offset, or null. */
    private fun loneGlyph(box: LBox): Pair<LBox, Float>? {
        var b = box
        var dx = 0f
        while (b.glyph == null) {
            if (b.ops != null || b.kids.size != 1) return null
            val k = b.kids[0]
            if (k.dy != 0f) return null
            b = k.box
            dx += k.dx
        }
        return b to dx
    }

    /** How far [font] leans: horizontal run per unit of height. */
    private fun slant(font: MFont): Float {
        if (!font.italic) return 0f
        val leaning = ink(font, "l")
        val straight = ink(font.copy(italic = false), "l")
        if (leaning.height <= 0f) return 0f
        return max(0f, (leaning.width - straight.width) / leaning.height)
    }

    private fun accent(n: Accent, style: Int): LBox {
        val m = styled(style)
        val inner = node(n.nucleus, style)
        val rule = m.rule
        var gap = m.em * 0.06f
        val markH = m.em * 0.16f
        val kind = n.kind
        val width = inner.width
        val full = kind == "overline"
        // Over a single letter the mark sits on the letter's ink and leans with an italic.
        var top = inner.ascent
        var shift = 0f
        val lone = if (full) null else loneGlyph(inner)
        if (lone != null) {
            val (glyphBox, dx) = lone
            val (font, text) = glyphBox.glyph!!
            val ink = ink(font, text)
            val scale = font.px / INK_PROBE_PX
            if (ink.height > 0f) {
                top = -ink.top * scale
                val centre = dx + (ink.centerX + slant(font) * ink.height / 2f) * scale
                shift = centre - width / 2f
                gap = m.em * 0.1f
            }
        }
        val ascent = max(inner.ascent, top + gap + markH)
        val inset = if (full) 0f else min(m.em * 0.1f, width * 0.2f)
        val left = inset + shift
        val right = width - inset + shift
        val cx = width / 2f + shift
        val markBot = -top - gap
        val markTop = markBot - markH
        val mid = (markTop + markBot) / 2f
        fun stroke(p: MPath) = Op.Stroke(p, rule, Cap.ROUND, Join.ROUND)
        val ops: List<Op> = when (kind) {
            // Raised off a letter's flat top, or bar-over-z reads as =.
            "bar", "overline" -> (if (lone != null) mid else markBot).let { listOf(stroke(MPath.line(left, it, right, it))) }
            "hat" -> listOf(stroke(MPath().moveTo(left, markBot).lineTo(cx, markTop).lineTo(right, markBot)))
            "vec" -> {
                val head = markH * 0.7f
                listOf(
                    stroke(MPath.line(left, mid, right, mid)),
                    stroke(MPath().moveTo(right - head, mid - head * 0.55f).lineTo(right, mid).lineTo(right - head, mid + head * 0.55f)),
                )
            }
            "dot", "ddot" -> {
                val r = max(rule, m.em * 0.045f)
                // Filled and outlined with the pen, so the pen's half width adds on.
                val offsets = if (kind == "dot") listOf(0f) else listOf(-r * 2.2f, r * 2.2f)
                offsets.map { Op.Disc(cx + it, mid, r + rule / 2f) }
            }
            "tilde" -> {
                val w = right - left
                listOf(stroke(MPath().moveTo(left, mid).cubicTo(left + w * 0.3f, markTop, left + w * 0.4f, mid, cx, mid)
                    .cubicTo(left + w * 0.6f, markBot, right - w * 0.1f, mid, right, mid)))
            }
            else -> emptyList()
        }
        return LBox(width, ascent, inner.descent, ops, listOf(LBox.Placed(inner, 0f, 0f)))
    }

    private fun matrix(n: Matrix, style: Int): LBox {
        val m = styled(style)
        val rows = n.nRows
        val cols = n.nCols
        val grid = n.rows.map { r -> r.map { node(it, style) } + List(cols - r.size) { node(Row(), style) } }
        val cases = n.delim == "cases"
        val colGap = m.em * (if (cases) 1.1f else 0.6f)
        val rowGap = m.em * 0.35f
        val colW = FloatArray(cols)
        val rowAsc = FloatArray(rows)
        val rowDesc = FloatArray(rows)
        grid.forEachIndexed { ri, boxes ->
            boxes.forEachIndexed { ci, b ->
                colW[ci] = max(colW[ci], b.width)
                rowAsc[ri] = max(rowAsc[ri], b.ascent)
                rowDesc[ri] = max(rowDesc[ri], b.descent)
            }
        }
        val contentH = (0 until rows).sumOf { (rowAsc[it] + rowDesc[it]).toDouble() }.toFloat() + max(0, rows - 1) * rowGap
        val contentW = colW.sum() + max(0, cols - 1) * colGap
        val (open, close) = MathSymbols.MATRIX_DELIMS[n.delim] ?: ("" to "")
        val delimPad = m.em * 0.4f
        val barePad = m.em * 0.08f
        val leftPad = if (open.isNotEmpty()) delimPad else barePad
        val rightPad = if (close.isNotEmpty()) delimPad else barePad
        val width = contentW + leftPad + rightPad
        val ascent = m.axis + contentH / 2f
        val descent = contentH / 2f - m.axis
        val placed = ArrayList<LBox.Placed>()
        var y = -ascent
        for (ri in 0 until rows) {
            y += rowAsc[ri]
            var cx = leftPad
            for (ci in 0 until cols) {
                val b = grid[ri][ci]
                placed += LBox.Placed(b, if (cases) cx else cx + (colW[ci] - b.width) / 2f, y)
                cx += colW[ci] + colGap
            }
            y += rowDesc[ri] + rowGap
        }
        val ops = ArrayList<Op>()
        val pen = max(1f, m.rule)
        delim(open, leftPad * 0.25f, leftPad * 0.85f, -ascent, descent, true)?.let { ops += Op.Stroke(it, pen, Cap.ROUND, Join.MITER) }
        delim(close, width - rightPad * 0.85f, width - rightPad * 0.25f, -ascent, descent, false)?.let { ops += Op.Stroke(it, pen, Cap.ROUND, Join.MITER) }
        return LBox(width, ascent, descent, ops, placed)
    }

    /** One matrix delimiter drawn into the band [x0]..[x1], [top]..[bot]. */
    private fun delim(ch: String, x0: Float, x1: Float, top: Float, bot: Float, left: Boolean): MPath? {
        val h = bot - top
        return when (ch) {
            "|" -> ((x0 + x1) / 2f).let { MPath.line(it, top, it, bot) }
            "[", "]" -> if (left) MPath().moveTo(x1, top).lineTo(x0, top).lineTo(x0, bot).lineTo(x1, bot)
                else MPath().moveTo(x0, top).lineTo(x1, top).lineTo(x1, bot).lineTo(x0, bot)
            "(", ")" -> if (left) MPath().moveTo(x1, top).cubicTo(x0, top + h * 0.18f, x0, bot - h * 0.18f, x1, bot)
                else MPath().moveTo(x0, top).cubicTo(x1, top + h * 0.18f, x1, bot - h * 0.18f, x0, bot)
            "{", "}" -> {
                val mid = (top + bot) / 2f
                val spine = (x0 + x1) / 2f
                val tip = if (left) x0 else x1
                val ear = if (left) x1 else x0
                val bend = h * 0.12f
                MPath().moveTo(ear, top).cubicTo(spine, top, spine, top + bend * 0.4f, spine, top + bend)
                    .lineTo(spine, mid - bend)
                    .cubicTo(spine, mid - bend * 0.35f, tip, mid - bend * 0.45f, tip, mid)
                    .cubicTo(tip, mid + bend * 0.45f, spine, mid + bend * 0.35f, spine, mid + bend)
                    .lineTo(spine, bot - bend)
                    .cubicTo(spine, bot - bend * 0.4f, spine, bot, ear, bot)
            }
            else -> null
        }
    }

    companion object {
        const val DISPLAY = 0
        const val TEXT = 1
        const val SCRIPT = 2
        const val SCRIPTSCRIPT = 3
        private val SHRINK = floatArrayOf(1f, 1f, 0.72f, 0.55f)

        private fun smaller(style: Int) = min(style + 1, SCRIPTSCRIPT)

        // Atom glyphs that get a little air around them.
        private val BINARY: Set<String> =
            "+-−=<>×÷±∓·∗⋆≈≠≤≥≡∼∝∪∩⊕⊗⊙".map { it.toString() }.toSet() +
                MathSymbols.RELATIONS.values.filter { it !in setOf("∣", "∥", "⊥") } +
                MathSymbols.ARROWS.values
        private val SIGNS = setOf("+", "-", "−", "±", "∓")
        // A typed hyphen is a minus sign in maths.
        private val SHOWN_AS = mapOf("-" to "−")
        private const val OP_INK = 1.2f
        private const val INTEGRAL_INK = 1.5f
        private val INTEGRALS = setOf("∫", "∬", "∭", "∮", "∯")
        private const val INK_PROBE_PX = 100f
        private val FENCES = mapOf("(" to ")", "[" to "]", "{" to "}", "⟨" to "⟩", "⌊" to "⌋", "⌈" to "⌉")
        private val OPENER_OF = FENCES.entries.associate { (o, c) -> c to o }
        private const val FENCE_STEP = 1.3f
        private const val FENCE_WIDEN = 0.4f
        private const val NUMERIC = "0123456789."

        private fun isNumeric(n: MathNode?) = n is Atom && n.text.isNotEmpty() && n.text.all { it in NUMERIC }

        /** An operator or relation, owed space on both sides. */
        private fun isBinary(n: MathNode): Boolean = when (n) {
            is Atom -> n.text in BINARY
            is ExtArrow -> true
            is Stack -> n.base.children.size == 1 && isBinary(n.base.children[0])
            else -> false
        }

        /** A lone Latin letter, set in italic as TeX sets a variable. */
        private fun isVariable(n: Atom) =
            n.latex == null && n.text.length == 1 && n.text[0].code < 128 && n.text[0].isLetter()

        private fun isFunction(n: MathNode?) = n is Limit || (n is Atom && n.latex in MathSymbols.FUNCTIONS)

        /** The closing bracket [n] is: an atom, or one carrying scripts. */
        private fun closer(n: MathNode): String? {
            val atom = if (n is Script && n.base.children.size == 1) n.base.children[0] else n
            return (atom as? Atom)?.text?.takeIf { it in OPENER_OF }
        }

        /** Python's round(): halves to even. */
        private fun pyRound(v: Float): Float = Math.rint(v.toDouble()).toFloat()
    }
}
