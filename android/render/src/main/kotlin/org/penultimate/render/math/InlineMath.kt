package org.penultimate.render.math

import kotlin.math.ceil
import kotlin.math.max
import kotlin.math.round

/**
 * The room a line of text leaves for an inline formula, as the desktop's
 * `math_object.py` reserves it (`alignment_for`, `spacer_size`). The formula
 * itself is then drawn on the line's baseline, [PAD] in from the room's left.
 */
object InlineMath {
    /** Breathing room so a formula never touches the text beside it. */
    const val PAD = 1f

    class Room(val width: Float, val ascent: Float, val descent: Float, val middle: Boolean)

    /**
     * Room for [box] in a run set in [font]. [textAscent] and [textDescent] are the
     * run font's as Qt gives them on the layout device (`text_dpi.metrics`).
     */
    fun room(box: LBox, fm: FontMeasure, font: MFont, textAscent: Float = fm.ascent(font), textDescent: Float = fm.descent(font)): Room {
        val fontDescent = textDescent
        // A formula may dip into the band above the next line's capitals before it counts as deep.
        val slack = max(0f, textAscent - fm.capHeight(font)) / 2f
        val width = max(1f, ceil(box.width + 2 * PAD))
        if (box.descent <= fontDescent + slack) {
            // Baseline-aligned: the font's own descent, the rest above the baseline.
            val height = max(1f, ceil(box.ascent + fontDescent))
            return Room(width, height - fontDescent, fontDescent, false)
        }
        // Qt centres an AlignMiddle object a quarter of the whole-pixel x-height above the baseline.
        val offset = round(fm.xHeight(font)) / 4f
        val height = max(1f, ceil(2f * maxOf(box.ascent - offset, box.descent + offset, 0f)))
        return Room(width, height / 2f + offset, height / 2f - offset, true)
    }
}
