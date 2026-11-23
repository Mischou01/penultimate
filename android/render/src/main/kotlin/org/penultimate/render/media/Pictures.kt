package org.penultimate.render.media

/**
 * Where a PDF page's photographs show, so dark mode leaves them in their own
 * colours (desktop: `pdf_render._pictures`). Input is the page drawn with its
 * images alone onto nothing. The desktop tests each image by its own bounds;
 * Android doesn't hand those out, so each patch the images cover stands in for
 * one. A patch that is mostly paper (a scan, a figure) or paper and ink (line
 * art) is the page's own content and turns dark with it. Plain Kotlin, so it
 * runs on the JVM.
 */
object Pictures {
    private const val PAPER_SHARE = 0.75
    private const val LINE_ART_SHARE = 0.9

    /** Alpha per pixel where photographs show, or null without any. [argb] is unpremultiplied. */
    fun plane(argb: IntArray, width: Int, height: Int): ByteArray? {
        val cell = maxOf(4, maxOf(width, height) / 128)
        val gw = (width + cell - 1) / cell
        val gh = (height + cell - 1) / cell
        val covered = BooleanArray(gw * gh)
        for (y in 0 until height) for (x in 0 until width) {
            if (argb[y * width + x] ushr 24 != 0) covered[(y / cell) * gw + x / cell] = true
        }
        if (covered.none { it }) return null

        val alpha = ByteArray(width * height) { (argb[it] ushr 24).toByte() }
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
            if (isPageContent(argb, width, height, cells, gw, cell)) {
                for (c in cells) clear(alpha, width, height, c % gw * cell, c / gw * cell, cell)
            }
        }
        return alpha.takeIf { a -> a.any { it != 0.toByte() } }
    }

    private fun isPageContent(argb: IntArray, width: Int, height: Int, cells: List<Int>, gw: Int, cell: Int): Boolean {
        var x0 = Int.MAX_VALUE; var y0 = Int.MAX_VALUE; var x1 = 0; var y1 = 0
        for (c in cells) {
            x0 = minOf(x0, c % gw * cell); y0 = minOf(y0, c / gw * cell)
            x1 = maxOf(x1, minOf(width, (c % gw + 1) * cell)); y1 = maxOf(y1, minOf(height, (c / gw + 1) * cell))
        }
        val step = 1 + maxOf(x1 - x0, y1 - y0) / 512
        var sampled = 0; var shown = 0; var light = 0; var ink = 0
        for (y in y0 until y1 step step) for (x in x0 until x1 step step) {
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

    private fun clear(alpha: ByteArray, width: Int, height: Int, x0: Int, y0: Int, cell: Int) {
        for (y in y0 until minOf(height, y0 + cell)) java.util.Arrays.fill(alpha, y * width + x0, y * width + minOf(width, x0 + cell), 0)
    }
}
