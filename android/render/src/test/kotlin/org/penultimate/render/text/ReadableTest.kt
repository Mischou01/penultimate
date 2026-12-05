package org.penultimate.render.text

import org.junit.jupiter.api.Test
import org.penultimate.render.parseCssRgb
import kotlin.math.abs
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ReadableTest {
    private val darkPaper = 0xFF2A2A27.toInt()
    private val lightPaper = 0xFFFBFAF4.toInt()
    private val white = 0xFFFFFFFF.toInt()
    private val black = 0xFF000000.toInt()

    private fun argb(hex: String) = (0xFF shl 24) or hex.removePrefix("#").toInt(16)

    private fun assertClose(want: String, got: Int) {
        val w = argb(want)
        for (shift in listOf(16, 8, 0)) {
            assertTrue(abs((w shr shift and 0xFF) - (got shr shift and 0xFF)) <= 2, "want $want, got ${Integer.toHexString(got)}")
        }
    }

    @Test
    fun `a highlight's rgba reads as Qt reads it`() {
        // Qt: 0.352941 comes back as 89, not 90; 1 is a fraction too.
        assertEquals((89 shl 24) or 0xFF8800, parseCssRgb("rgba(255,136,0,0.352941)"))
        assertEquals(0xFF0A141E.toInt(), parseCssRgb("rgb(10,20,30)"))
        assertEquals(0xFFFF8800.toInt(), parseCssRgb("rgba(255, 136, 0, 1)"))
        assertEquals((90 shl 24) or 0xFF8800, parseCssRgb("rgba(255,136,0,90)"))
        assertEquals((127 shl 24) or 0x0A141E, parseCssRgb("rgba(10,20,30,50%)"))
        assertNull(parseCssRgb("rgba(oops)"))
    }

    @Test
    fun `pure black and white are theme ink`() {
        assertEquals(white, Readable.text(black, true, darkPaper, white))
        assertEquals(black, Readable.text(white, false, lightPaper, black))
    }

    @Test
    fun `faint colours turn over as on the desktop`() {
        // Expected values from core/readable_ink.py.
        assertClose("#e25a6a", Readable.text(argb("#a51d2d"), true, darkPaper, white))
        assertClose("#a954d4", Readable.text(argb("#9933cc"), true, darkPaper, white))
        assertClose("#6666ff", Readable.text(argb("#0000ff"), true, darkPaper, white))
        assertClose("#998500", Readable.text(argb("#ffdd00"), false, lightPaper, black))
        assertClose("#d67200", Readable.text(argb("#ff8800"), false, lightPaper, black))
        assertEquals(argb("#ff0000"), Readable.text(argb("#ff0000"), true, darkPaper, white))
    }

    @Test
    fun `an opaque background under unreadable text becomes a tint`() {
        val (text, back) = Readable.run(null, argb("#ecf0f1"), true, darkPaper, white)
        assertNull(text)
        assertEquals(Readable.TINT_ALPHA, back!! ushr 24)
        val tint = (90 shl 24) or 0xFF8800
        assertEquals(null to tint, Readable.run(null, tint, true, darkPaper, white))
        // Black on yellow reads on itself, whatever the paper.
        assertEquals(black to argb("#fff176"), Readable.run(black, argb("#fff176"), true, darkPaper, white))
    }
}
