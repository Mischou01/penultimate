package org.penultimate.render.text

import kotlin.math.ceil
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.Assertions.assertEquals

/** Values read from Qt on the desktop (QFontMetricsF and QTextLine on the 96-dpi layout device). */
class QtFaceTest {
    @Test
    fun sansMatchesQt() {
        val qt = mapOf(
            11f to Triple(10.65625f, 2.640625f, 14f), 13f to Triple(12.59375f, 3.125f, 16f),
            15f to Triple(14.53125f, 3.609375f, 19f), 16f to Triple(15.5f, 3.859375f, 20f),
            20f to Triple(19.375f, 4.8125f, 25f), 29f to Triple(28.09375f, 6.984375f, 36f),
            48f to Triple(46.5f, 11.578125f, 59f),
        )
        for ((px, want) in qt) {
            assertEquals(want.first, QtFace.SANS.ascent(px), "ascent at $px")
            assertEquals(want.second, QtFace.SANS.descent(px), "descent at $px")
            assertEquals(want.third, ceil(QtFace.SANS.ascent(px) + QtFace.SANS.descent(px)), "line at $px")
        }
    }

    @Test
    fun monoMatchesQt() {
        assertEquals(13.890625f, QtFace.MONO.ascent(13f))
        assertEquals(3.796875f, QtFace.MONO.descent(13f))
        assertEquals(21.375f, QtFace.MONO.ascent(20f))
        assertEquals(5.859375f, QtFace.MONO.descent(20f))
    }
}
