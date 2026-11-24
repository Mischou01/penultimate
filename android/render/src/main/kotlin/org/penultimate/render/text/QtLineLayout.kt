package org.penultimate.render.text

/**
 * One paragraph's text measured the way Qt measures it, ready to be cut into
 * lines. Widths and heights are in Qt's fixed point, 1/64 px (`QFixed`).
 *
 * [text] holds U+2028 for a `<br>`, U+FFFC for an inline formula and tabs as
 * themselves. [advance] is per UTF-16 unit (0 on a pair's second half; a
 * formula's room on its U+FFFC); [ascent] and [descent] are the font's (or
 * the formula's room) at each unit. [overhang] is how far the glyph at an
 * index reaches past its advance (Qt's negative right bearing), or 0.
 */
class QtParagraph(
    val text: String,
    val advance: IntArray,
    val ascent: IntArray,
    val descent: IntArray,
    val isObject: BooleanArray,
    /** The paragraph's own font: the height of an empty line. */
    val emptyAscent: Int,
    val emptyDescent: Int,
    /**
     * Units that belong to the glyph before them (the `>` of an `->` arrow
     * ligature): Qt's layout steps a whole glyph cluster at a time, so a line
     * never breaks inside one.
     */
    joined: BooleanArray? = null,
    val overhang: (Int) -> Int = { 0 },
) {
    val attributes: QtBreaks.Attributes = QtBreaks.analyse(text).also { a ->
        if (joined != null) for (i in joined.indices) if (joined[i]) {
            a.lineBreak[i] = false
            a.grapheme[i] = false
        }
    }
}

/**
 * A laid-out line: [length] units of text, then [trailing] spaces that hang
 * past the edge. [width] leaves those spaces out.
 */
class QtLine(val start: Int, val length: Int, val trailing: Int, val width: Int, val ascent: Int, val descent: Int) {
    val end: Int get() = start + length + trailing
    /** `QTextLine::height`: the sum rounded up to whole pixels. */
    val height: Int get() = (ascent + descent + 63) / 64 * 64
}

/**
 * Lines cut as Qt's `QTextLine::layout_helper` cuts them (Qt 6.11), with
 * `WrapAtWordBoundaryOrAnywhere`, as text boxes on the desktop use: words
 * wrap at the line break opportunities of [QtBreaks], spaces hang past the
 * edge, and a line that still overflows is filled letter by letter.
 */
object QtLineLayout {
    /** Fixed point from px: `QFixed::fromReal`. */
    fun fixed(px: Float): Int = Math.round(px * 64f)

    /**
     * A glyph advance in fixed point as FreeType hands it to Qt: cut down to
     * 1/64 px, not rounded ('f' at 13 px is 4.796875, not 4.8125). Over a line
     * the difference reached half a pixel and moved a word.
     */
    fun advance(px: Float): Int = kotlin.math.floor(px * 64f + 1e-3f).toInt()

    /** [width] for every line; the first is [firstIndent] narrower. Tab stops every [tabStop]. */
    fun lines(p: QtParagraph, width: Int, firstIndent: Int = 0, tabStop: Int = fixed(40f)): List<QtLine> {
        val out = ArrayList<QtLine>()
        val n = p.text.length
        var from = 0
        while (true) {
            val lineWidth = width - if (out.isEmpty()) firstIndent else 0
            if (from >= n) {
                // A paragraph without text, or one ending in a line break, still has a (last) line.
                if (out.isEmpty() || (n > 0 && p.text[n - 1] == LINE_SEPARATOR)) out += QtLine(n, 0, 0, 0, p.emptyAscent, p.emptyDescent)
                break
            }
            var line = layoutLine(p, from, lineWidth, tabStop, breakAny = false)
            // A word wider than the line: Qt lays the line out again, breaking anywhere.
            if (line.width + line.overhang > lineWidth) line = layoutLine(p, from, lineWidth, tabStop, breakAny = true)
            val laid = line.line
            out += laid
            from = laid.end.coerceAtLeast(from + 1)
        }
        return out
    }

    /** The narrowest the paragraph can wrap to (its widest letter or formula) and its widest unwrapped line. */
    fun intrinsic(p: QtParagraph, tabStop: Int = fixed(40f)): Pair<Int, Int> {
        var lo = 0
        var hi = 0
        var run = 0
        var cluster = 0
        val a = p.attributes
        for (i in 0 until p.text.length) {
            val c = p.text[i]
            if (c == LINE_SEPARATOR) { hi = maxOf(hi, run); run = 0; continue }
            val w = if (c == '\t') tabStop - run % tabStop else p.advance[i]
            run += w
            if (a.grapheme[i]) cluster = 0
            cluster += w
            if (!a.whiteSpace[i]) lo = maxOf(lo, cluster)
        }
        return lo to maxOf(hi, run)
    }

    private class Laid(val line: QtLine, val width: Int, val overhang: Int)

    private fun layoutLine(p: QtParagraph, from: Int, width: Int, tabStop: Int, breakAny: Boolean): Laid {
        val s = p.text
        val n = s.length
        val a = p.attributes
        var lineLength = 0
        var lineWidth = 0
        var lineAscent = 0
        var lineDescent = 0
        // Qt's tmpData (the word or formula being placed) and spaceData (the spaces before it).
        var tmpLength = 0
        var tmpWidth = 0
        var spaceLength = 0
        var spaceWidth = 0
        // tmpData's ascent and descent: every unit seen so far, committed with the next piece that fits.
        var seenAscent = 0
        var seenDescent = 0
        // The pending word's overhang past its last advance; then, once the line
        // is cut, the overhang of the last letter that made it onto the line.
        var overhang = 0
        var lastGlyph = -1
        var committedGlyph = -1
        var pos = from

        fun see(i: Int) {
            seenAscent = maxOf(seenAscent, p.ascent[i])
            seenDescent = maxOf(seenDescent, p.descent[i])
        }

        // checkFullOtherwiseExtend: true when the pending piece doesn't fit; else it joins the line.
        fun full(): Boolean {
            val newWidth = lineWidth + tmpWidth + spaceWidth + overhang
            if (lineLength > 0 && newWidth > width) return true
            lineLength += tmpLength + spaceLength
            lineWidth += tmpWidth + spaceWidth
            lineAscent = maxOf(lineAscent, seenAscent)
            lineDescent = maxOf(lineDescent, seenDescent)
            committedGlyph = if (tmpLength > 0) lastGlyph else committedGlyph
            tmpLength = 0; tmpWidth = 0; spaceLength = 0; spaceWidth = 0
            return false
        }

        fun breakableSpace(i: Int) = i < n && a.whiteSpace[i] && !QtBreaks.isNoBreakSpace(s[i]) && s[i] != '\t' && s[i] != LINE_SEPARATOR

        found@ while (true) {
            if (pos >= n) {
                full()
                break
            }
            val c = s[pos]
            when {
                c == '\t' -> {
                    see(pos)
                    overhang = 0
                    lastGlyph = -1
                    if (full()) break@found
                    spaceWidth += tabStop - (lineWidth + tmpWidth + spaceWidth) % tabStop
                    spaceLength++
                    pos++
                    if (full()) break@found
                }
                c == LINE_SEPARATOR -> {
                    see(pos)
                    if (lineLength == 0 && tmpLength == 0) {
                        lineAscent = maxOf(lineAscent, p.emptyAscent)
                        lineDescent = maxOf(lineDescent, p.emptyDescent)
                    }
                    tmpLength++
                    pos++
                    lineLength += tmpLength
                    lineWidth += tmpWidth
                    lineAscent = maxOf(lineAscent, seenAscent)
                    lineDescent = maxOf(lineDescent, seenDescent)
                    tmpLength = 0; tmpWidth = 0
                    break@found
                }
                p.isObject[pos] -> {
                    see(pos)
                    tmpLength++
                    tmpWidth += p.advance[pos]
                    pos++
                    overhang = 0
                    lastGlyph = -1
                    if (full()) break@found
                }
                breakableSpace(pos) -> {
                    while (breakableSpace(pos)) {
                        see(pos)
                        spaceLength++
                        spaceWidth += p.advance[pos]
                        pos++
                    }
                }
                else -> {
                    if (spaceWidth > width) break@found
                    var ends = false
                    do {
                        // One letter, with whatever combines with it.
                        do {
                            see(pos)
                            tmpLength++
                            tmpWidth += p.advance[pos]
                            lastGlyph = pos
                            pos++
                        } while (pos < n && !a.grapheme[pos])
                        // Any space ends a word here, tabs and line breaks included, as in Qt.
                        if (pos >= n || (a.whiteSpace[pos] && !QtBreaks.isNoBreakSpace(s[pos])) || a.lineBreak[pos]) { ends = true; break }
                        if (breakAny) break
                    } while (pos < n && s[pos] != '\t' && s[pos] != LINE_SEPARATOR && !p.isObject[pos])
                    if (ends || breakAny) {
                        overhang = p.overhang(lastGlyph)
                        if (full()) {
                            overhang = if (committedGlyph >= 0) p.overhang(committedGlyph) else 0
                            break@found
                        }
                    }
                }
            }
        }
        if (lineLength == 0) {
            // Nothing fitted: the piece goes on the line anyway.
            lineLength += tmpLength
            lineWidth += tmpWidth
            lineAscent = maxOf(lineAscent, seenAscent)
            lineDescent = maxOf(lineDescent, seenDescent)
        }
        return Laid(QtLine(from, lineLength, spaceLength, lineWidth, lineAscent, lineDescent), lineWidth, overhang)
    }

    const val LINE_SEPARATOR = ' '
}
