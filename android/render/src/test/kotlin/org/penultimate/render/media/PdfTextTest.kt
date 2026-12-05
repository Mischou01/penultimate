package org.penultimate.render.media

import org.junit.jupiter.api.Assertions.assertArrayEquals
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Test

/**
 * The highlighter's reading of a PDF page, on the start of a real one (Q13's
 * astronomy sheet, boxes as the Pixel gave them): "Himmel 11", a generated
 * line break, then "1.4 Plan".
 */
class PdfTextTest {
    private val text = PdfText(
        "Himmel 11\r\n1.4 Plan",
        floatArrayOf(
            449f, 58f, 456f, 66f, 457f, 58f, 459f, 66f, 460f, 60f, 468f, 66f, 469f, 60f, 477f, 66f,
            478f, 60f, 483f, 66f, 484f, 58f, 486f, 66f, 486f, 58f, 489f, 66f, 529f, 58f, 532f, 66f,
            534f, 58f, 537f, 66f, 0f, 0f, 0f, 0f, 0f, 0f, 0f, 0f,
            57f, 87f, 63f, 98f, 65f, 95f, 68f, 98f, 70f, 87f, 77f, 98f, 78f, 87f, 80f, 98f,
            84f, 87f, 92f, 98f, 93f, 87f, 96f, 98f, 97f, 90f, 103f, 98f, 104f, 90f, 110f, 98f,
        ),
        595f, 842f,
    )

    @Test
    fun `a press finds the character under it, or near it, and nothing on bare paper`() {
        assertEquals(0, text.charAt(452f, 62f))
        assertEquals(2, text.charAt(461f, 70f)) // a little below the line
        assertEquals(-1, text.charAt(300f, 300f))
        assertEquals(-1, text.charAt(2f, 2f)) // the line break has no box to find
    }

    @Test
    fun `a tap's word is its run of letters and digits`() {
        assertEquals(0..5, text.word(3))
        assertEquals(7..8, text.word(8))
        assertEquals(0..8, text.word(6)) // on a space, as on the desktop: the words either side
        assertEquals(13..13, text.word(13)) // "1.4": the dot ends a word
    }

    @Test
    fun `a run over the line break is one box per line`() {
        val lines = text.lineBoxes(4, 15)
        assertEquals(2, lines.size)
        assertArrayEquals(floatArrayOf(478f, 58f, 537f, 66f), lines[0])
        assertArrayEquals(floatArrayOf(57f, 87f, 92f, 98f), lines[1])
    }

    @Test
    fun `highlight rects are fractions of the page, rounded as the desktop rounds them`() {
        val r = text.highlightRects(0, 5).single()
        assertArrayEquals(doubleArrayOf(0.75462, 0.06888, 0.06218, 0.0095), r, 0.0)
        assertEquals(emptyList<DoubleArray>(), text.highlightRects(9, 10))
    }
}
