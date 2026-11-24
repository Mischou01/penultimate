package org.penultimate.render.text

import kotlin.math.floor

/**
 * A face's vertical metrics as Qt's FreeType engine gives them: font units
 * scaled to the pixel size and truncated to 1/64 px (13 px Adwaita Sans:
 * ascent 12.59375, descent 3.125).
 */
enum class QtFace(private val ascentUnits: Int, private val descentUnits: Int, private val unitsPerEm: Int) {
    /** Adwaita Sans, every weight and the italic. */
    SANS(1984, 494, 2048),
    /** Noto Sans Mono, what fontconfig's "monospace" is on the desktop. */
    MONO(1069, 293, 1000);

    fun ascent(px: Float): Float = sixtyFourths(px * ascentUnits / unitsPerEm)
    fun descent(px: Float): Float = sixtyFourths(px * descentUnits / unitsPerEm)

    private fun sixtyFourths(v: Float) = floor(v * 64f + 1e-3f) / 64f
}
