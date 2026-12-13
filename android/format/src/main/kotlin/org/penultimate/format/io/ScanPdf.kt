package org.penultimate.format.io

import java.io.ByteArrayOutputStream

/**
 * A scanned document as a PDF: one page per photo, each a JPEG shown edge to
 * edge on a page as wide as A4. The JPEG goes in as it is (DCTDecode), so a
 * page costs what its photo does.
 */
object ScanPdf {
    class Sheet(val jpeg: ByteArray, val widthPx: Int, val heightPx: Int)

    /** A4's width in points; a page is as tall as its picture makes it. */
    const val WIDTH_PT = 595.0

    fun heightPt(sheet: Sheet): Double = Math.round(WIDTH_PT * sheet.heightPx / sheet.widthPx * 100) / 100.0

    fun write(sheets: List<Sheet>): ByteArray {
        require(sheets.isNotEmpty())
        val out = ByteArrayOutputStream()
        val offsets = mutableListOf<Int>()
        fun ascii(text: String) = out.write(text.toByteArray(Charsets.US_ASCII))
        fun obj(body: () -> Unit) {
            offsets += out.size()
            ascii("${offsets.size} 0 obj\n")
            body()
            ascii("\nendobj\n")
        }
        ascii("%PDF-1.4\n")
        out.write(byteArrayOf('%'.code.toByte(), 0xE2.toByte(), 0xE3.toByte(), 0xCF.toByte(), 0xD3.toByte(), '\n'.code.toByte()))
        // 1 catalog, 2 page tree, then page, content and picture for each sheet.
        val kids = sheets.indices.joinToString(" ") { "${3 + 3 * it} 0 R" }
        obj { ascii("<< /Type /Catalog /Pages 2 0 R >>") }
        obj { ascii("<< /Type /Pages /Kids [$kids] /Count ${sheets.size} >>") }
        for ((i, sheet) in sheets.withIndex()) {
            val page = 3 + 3 * i
            val w = num(WIDTH_PT)
            val h = num(heightPt(sheet))
            obj { ascii("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 $w $h] /Resources << /XObject << /Im0 ${page + 2} 0 R >> >> /Contents ${page + 1} 0 R >>") }
            val content = "q $w 0 0 $h 0 0 cm /Im0 Do Q"
            obj { ascii("<< /Length ${content.length} >>\nstream\n$content\nendstream") }
            obj {
                ascii("<< /Type /XObject /Subtype /Image /Width ${sheet.widthPx} /Height ${sheet.heightPx} /ColorSpace /DeviceRGB " +
                    "/BitsPerComponent 8 /Filter /DCTDecode /Length ${sheet.jpeg.size} >>\nstream\n")
                out.write(sheet.jpeg)
                ascii("\nendstream")
            }
        }
        val xref = out.size()
        ascii("xref\n0 ${offsets.size + 1}\n0000000000 65535 f \n")
        for (o in offsets) ascii("%010d 00000 n \n".format(o))
        ascii("trailer\n<< /Size ${offsets.size + 1} /Root 1 0 R >>\nstartxref\n$xref\n%%EOF\n")
        return out.toByteArray()
    }

    private fun num(v: Double): String = java.math.BigDecimal.valueOf(v).stripTrailingZeros().toPlainString()
}
