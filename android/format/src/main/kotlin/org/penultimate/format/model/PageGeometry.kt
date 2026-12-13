package org.penultimate.format.model

import kotlinx.serialization.json.JsonArray
import org.penultimate.format.json.Py

/** x, y, width, height in scene units. */
data class Rect(val x: Double, val y: Double, val width: Double, val height: Double) {
    val right: Double get() = x + width
    val bottom: Double get() = y + height
}

/**
 * Where a page's paper lies (spec/format.md §5.2): the stacked sheets of a
 * fixed layout, the sheet width of an A4/A5 column, and the axis its title and
 * content are laid out on. Mirrors `Page.sheet_rects`, `layout_template_size_px`
 * and `content_anchor_x`.
 */
object PageGeometry {
    /** 96 dpi: scene px per millimetre. */
    const val MM_TO_PX = 3.7795275591
    const val SHEET_GAP_PX = 20.0

    private val SIZES_MM = mapOf(
        PageLayout.A4 to (210.0 to 297.0),
        PageLayout.A5 to (148.0 to 210.0),
        PageLayout.LETTER to (215.9 to 279.4),
        PageLayout.LEGAL to (215.9 to 355.6),
    )

    private fun sizePx(layout: PageLayout): Pair<Double, Double>? =
        SIZES_MM[layout]?.let { (w, h) -> w * MM_TO_PX to h * MM_TO_PX }

    fun sheetCount(page: Page): Int = (Py.toInt(page.header["sheet_count"]) ?: 1L).toInt()

    fun sheetLayouts(page: Page): List<PageLayout> =
        (page.header["sheet_layouts"] as? JsonArray).orEmpty().map { PageLayout.parse(it) }

    /** Every stacked sheet, narrower ones centred on the widest; empty unless the layout is fixed. */
    fun sheetRects(page: Page): List<Rect> {
        val own = sizePx(page.layout) ?: return emptyList()
        val overrides = sheetLayouts(page)
        val sizes = (0 until maxOf(1, sheetCount(page))).map { i ->
            val layout = if (i == 0) page.layout else overrides.getOrNull(i - 1) ?: page.layout
            sizePx(layout) ?: own
        }
        val widest = sizes.maxOf { it.first }
        var y = 0.0
        return sizes.map { (w, h) -> Rect((widest - w) * 0.5, y, w, h).also { y += h + SHEET_GAP_PX } }
    }

    /** [page] with one more sheet of its own format at the bottom (`Page.add_sheet()`). */
    fun addSheet(page: Page): Page {
        val count = sheetCount(page)
        val layouts = sheetLayouts(page).toMutableList()
        while (layouts.size < count - 1) layouts += page.layout
        layouts += page.layout
        return page.with("sheet_count" to Py.int(count + 1L), "sheet_layouts" to JsonArray(layouts.map { Py.str(it.value) }))
    }

    /** The sheet size an A4/A5 column, or a fixed layout, is cut to. */
    fun templateSize(page: Page): Pair<Double, Double>? = templateSize(page.layout)

    fun templateSize(layout: PageLayout): Pair<Double, Double>? = when (layout) {
        PageLayout.A4_INFINITE -> sizePx(PageLayout.A4)
        PageLayout.A5_INFINITE -> sizePx(PageLayout.A5)
        else -> sizePx(layout)
    }

    val PageLayout.isColumn: Boolean get() = this == PageLayout.A4_INFINITE || this == PageLayout.A5_INFINITE

    /** (x, centred): the axis the title and content line up on. */
    fun contentAnchor(page: Page): Pair<Double, Boolean> {
        if (page.layout == PageLayout.SEMI_INFINITE) return 0.0 to false
        if (page.layout == PageLayout.INFINITE) return 0.0 to true
        if (page.layout.isColumn) templateSize(page)?.let { return it.first * 0.5 to true }
        val rects = sheetRects(page)
        if (rects.isNotEmpty()) return rects.maxOf { it.right } * 0.5 to true
        return 0.0 to false
    }

    /**
     * True when ([x], [y]) is on the paper, at least [margin] in from any edge
     * it has (`page_bounds.contains`): every side of a fixed sheet, the left and
     * right of an A4/A5 column, the left and top of Semi-Infinite.
     */
    fun onPaper(page: Page, x: Double, y: Double, margin: Double = 0.0): Boolean {
        val sheets = sheetRects(page)
        if (sheets.isNotEmpty()) return sheets.any {
            it.width > 2 * margin && it.height > 2 * margin &&
                x >= it.x + margin && x <= it.right - margin && y >= it.y + margin && y <= it.bottom - margin
        }
        return when {
            page.layout == PageLayout.SEMI_INFINITE -> x >= margin && y >= margin
            page.layout.isColumn -> templateSize(page)?.let { x >= margin && x <= it.first - margin } ?: true
            else -> true
        }
    }

    /** Where content written from outside starts: below the title block (§5.2). */
    const val CONTENT_TOP_Y = 34.0 + 41.0 + 10.0 + 22.0 + 24.0
}
