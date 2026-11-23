package org.penultimate.render.media

/**
 * Where a PDF page's photographs show, so dark mode leaves them in their own
 * colours (desktop: `pdf_render._pictures`). Input is the page drawn with its
 * images alone onto nothing. Like the desktop, each image is tested within its
 * own bounds, where the PDF renderer hands them out ([boxes]); image pixels no
 * box covers are tested by the patch they form with their neighbours. An image
 * that is mostly paper (a scan, a figure) or paper and ink (line art) is the
 * page's own content and turns dark with it. Plain Kotlin, so it runs on the JVM.
 */
object Pictures {
    private const val PAPER_SHARE = 0.75
    private const val LINE_ART_SHARE = 0.9

    /** Pixel bounds of one image on the page, end-exclusive. */
    data class Box(val left: Int, val top: Int, val right: Int, val bottom: Int)

    /** Alpha per pixel where photographs show, or null without any. [argb] is unpremultiplied. */
    fun plane(argb: IntArray, width: Int, height: Int, boxes: List<Box> = emptyList()): ByteArray? {
        val alpha = ByteArray(width * height)
        val rest = argb.copyOf()
        for (raw in boxes) {
            val b = Box(raw.left.coerceIn(0, width), raw.top.coerceIn(0, height), raw.right.coerceIn(0, width), raw.bottom.coerceIn(0, height))
            if (b.left >= b.right || b.top >= b.bottom) continue
            val keep = !isPageContent(argb, width, b)
            for (y in b.top until b.bottom) for (x in b.left until b.right) {
                val i = y * width + x
                rest[i] = 0
                // Where a photograph and page content overlap, the photograph wins.
                if (keep) alpha[i] = maxOf(alpha[i].toInt() and 0xFF, argb[i] ushr 24).toByte()
            }
        }
        patches(rest, width, height, alpha)
        return alpha.takeIf { a -> a.any { it != 0.toByte() } }
    }

    /** Adds to [alpha] the photographs among the patches [argb]'s visible pixels form. */
    private fun patches(argb: IntArray, width: Int, height: Int, alpha: ByteArray) {
        val cell = maxOf(4, maxOf(width, height) / 128)
        val gw = (width + cell - 1) / cell
        val gh = (height + cell - 1) / cell
        val covered = BooleanArray(gw * gh)
        for (y in 0 until height) for (x in 0 until width) {
            if (argb[y * width + x] ushr 24 != 0) covered[(y / cell) * gw + x / cell] = true
        }
        val seen = BooleanArray(gw * gh)
        val stack = ArrayDeque<Int>()
        for (start in covered.indices) {
            if (!covered[start] || seen[start]) continue
            // One patch: the covered cells that touch, corners included.
            val cells = mutableListOf<Int>()
            seen[start] = true
            stack.addLast(start)
            while (stack.isNotEmpty()) {
                val c = stack.removeLast()
                cells += c
                val cx = c % gw
                val cy = c / gw
                for (dy in -1..1) for (dx in -1..1) {
                    val nx = cx + dx
                    val ny = cy + dy
                    if (nx !in 0 until gw || ny !in 0 until gh) continue
                    val n = ny * gw + nx
                    if (covered[n] && !seen[n]) { seen[n] = true; stack.addLast(n) }
                }
            }
            var x0 = Int.MAX_VALUE; var y0 = Int.MAX_VALUE; var x1 = 0; var y1 = 0
            for (c in cells) {
                x0 = minOf(x0, c % gw * cell); y0 = minOf(y0, c / gw * cell)
                x1 = maxOf(x1, minOf(width, (c % gw + 1) * cell)); y1 = maxOf(y1, minOf(height, (c / gw + 1) * cell))
            }
            if (isPageContent(argb, width, Box(x0, y0, x1, y1))) continue
            for (c in cells) {
                val cx0 = c % gw * cell
                val cy0 = c / gw * cell
                for (y in cy0 until minOf(height, cy0 + cell)) for (x in cx0 until minOf(width, cx0 + cell)) {
                    val i = y * width + x
                    alpha[i] = maxOf(alpha[i].toInt() and 0xFF, argb[i] ushr 24).toByte()
                }
            }
        }
    }

    /** The desktop's `page_content` test over [box] of the images-alone drawing. */
    private fun isPageContent(argb: IntArray, width: Int, box: Box): Boolean {
        val step = 1 + maxOf(box.right - box.left, box.bottom - box.top) / 512
        var sampled = 0; var shown = 0; var light = 0; var ink = 0
        for (y in box.top until box.bottom step step) for (x in box.left until box.right step step) {
            sampled++
            val p = argb[y * width + x]
            if (p ushr 24 < 250) continue
            shown++
            val r = (p shr 16) and 0xFF; val g = (p shr 8) and 0xFF; val b = p and 0xFF
            if (minOf(r, g, b) >= 200) light++
            if (maxOf(r, g, b) <= 64) ink++
        }
        if (shown == 0) return true // nothing of it shows
        val lightShare = light.toDouble() / shown
        if (shown >= 0.95 * sampled) return lightShare >= PAPER_SHARE
        return lightShare + ink.toDouble() / shown >= LINE_ART_SHARE
    }
}
