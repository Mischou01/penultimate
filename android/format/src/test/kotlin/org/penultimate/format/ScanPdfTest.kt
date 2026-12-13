package org.penultimate.format

import org.penultimate.format.io.ScanPdf
import java.awt.image.BufferedImage
import java.io.ByteArrayOutputStream
import java.io.File
import javax.imageio.ImageIO
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class ScanPdfTest {
    private fun jpeg(w: Int, h: Int): ScanPdf.Sheet {
        val image = BufferedImage(w, h, BufferedImage.TYPE_INT_RGB).apply { createGraphics().apply { color = java.awt.Color.ORANGE; fillRect(0, 0, w / 2, h) } }
        val bytes = ByteArrayOutputStream().also { ImageIO.write(image, "jpg", it) }.toByteArray()
        return ScanPdf.Sheet(bytes, w, h)
    }

    @Test
    fun everyObjectIsWhereTheIndexSays() {
        val pdf = ScanPdf.write(listOf(jpeg(210, 297), jpeg(300, 200)))
        val text = String(pdf, Charsets.ISO_8859_1)
        val xref = text.substringAfterLast("startxref\n").substringBefore("\n").toInt()
        assertTrue(text.startsWith("xref", xref))
        val offsets = text.substring(xref).lines().drop(3).takeWhile { it.endsWith(" n ") }.map { it.take(10).toInt() }
        assertEquals(8, offsets.size)
        offsets.forEachIndexed { i, o -> assertTrue(text.startsWith("${i + 1} 0 obj", o), "object ${i + 1}") }
        assertTrue("/MediaBox [0 0 595 841.5]" in text)
        assertTrue("/MediaBox [0 0 595 396.67]" in text)
        // For a look in a real reader.
        File("build/scan-test.pdf").writeBytes(pdf)
    }
}
