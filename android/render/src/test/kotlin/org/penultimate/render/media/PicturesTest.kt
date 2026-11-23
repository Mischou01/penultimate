package org.penultimate.render.media

import org.junit.jupiter.api.Test
import kotlin.random.Random
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** The desktop's photo test (`pdf_render._pictures`), patch by patch. */
class PicturesTest {
    private val w = 400
    private val h = 300

    private fun page(fill: (x: Int, y: Int) -> Int?) = IntArray(w * h) { fill(it % w, it / w) ?: 0 }

    private fun alphaAt(plane: ByteArray?, x: Int, y: Int) = plane?.get(y * w + x)?.toInt()?.and(0xFF) ?: 0

    private val random = Random(1)
    private fun photo() = (0xFF shl 24) or random.nextInt(0x1000000)
    private fun scan(x: Int, y: Int) = if (y % 12 == 0 && x % 7 != 0) 0xFF101010.toInt() else 0xFFF4F4F0.toInt()

    @Test
    fun `a photograph keeps its colours`() {
        val plane = Pictures.plane(page { x, y -> if (x in 20..140 && y in 20..120) photo() else null }, w, h)
        assertEquals(255, alphaAt(plane, 80, 70))
        assertEquals(0, alphaAt(plane, 300, 200))
    }

    @Test
    fun `a scanned page turns dark with the page`() {
        assertNull(Pictures.plane(page { x, y -> scan(x, y) }, w, h))
    }

    @Test
    fun `line art with holes in it is page content`() {
        // Ink strokes on a transparent background, a little paper behind the lines.
        val plane = Pictures.plane(page { x, y -> if (x in 50..250 && y in 50..200 && (x + y) % 5 == 0) 0xFF000000.toInt() else null }, w, h)
        assertNull(plane)
    }

    @Test
    fun `of a scan and a photograph apart, only the photograph stays`() {
        val plane = Pictures.plane(page { x, y ->
            when {
                x < 180 -> scan(x, y)
                x in 260..380 && y in 40..160 -> photo()
                else -> null
            }
        }, w, h)
        assertEquals(0, alphaAt(plane, 90, 150))
        assertEquals(255, alphaAt(plane, 320, 100))
    }

    @Test
    fun `images that touch are each judged in their own bounds`() {
        // Two scans and a photograph edge to edge: as one patch they would pass for a photograph.
        val argb = page { x, y -> if (y < 100) scan(x, y) else if (y < 200) photo() else scan(x, y) }
        val boxes = listOf(Pictures.Box(0, 0, w, 100), Pictures.Box(0, 100, w, 200), Pictures.Box(0, 200, w, h))
        val plane = Pictures.plane(argb, w, h, boxes)
        assertEquals(0, alphaAt(plane, 200, 50))
        assertEquals(255, alphaAt(plane, 200, 150))
        assertEquals(0, alphaAt(plane, 200, 250))
    }
}
