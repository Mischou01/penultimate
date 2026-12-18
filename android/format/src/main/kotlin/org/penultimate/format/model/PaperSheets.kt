package org.penultimate.format.model

import org.penultimate.format.model.PageGeometry.isColumn
import kotlin.math.ceil
import kotlin.math.max
import kotlin.math.min

/**
 * The pieces of paper a page is printed on, in scene units: `export_rect` and
 * `print_sheet_rects` of the desktop's `core/page_export.py`, held to them by
 * `spec/fixtures/paper_sheets.json`.
 */
object PaperSheets {
    private const val PADDING = 48.0
    private const val OVERLAP_TOLERANCE = 0.25 // page_deck.PDF_CARD_OVERLAP_TOLERANCE
    private val A4 = PageGeometry.templateSize(PageLayout.A4)!!

    /** [content] is the box round the title and everything on [page]. */
    fun of(page: Page, content: Rect): List<Rect> {
        PageGeometry.sheetRects(page).ifEmpty { null }?.let { return it }
        val area = area(page, content)
        val band = PageGeometry.templateSize(page)?.second ?: A4.second
        pdfSheets(page, area, band)?.let { return it }
        val banded = page.layout.isColumn || page.layout == PageLayout.SEMI_INFINITE
        // A stroke a few pixels past the fold is not worth a second sheet.
        if (!banded || area.height <= band * 1.02) return listOf(area)
        return bands(area, area.y, area.bottom, band)
    }

    private fun area(page: Page, content: Rect): Rect {
        val (w, h) = A4
        val top = min(0.0, content.y)
        PageGeometry.templateSize(page)?.let { (width, height) -> return Rect(0.0, top, width, max(height, content.bottom - top)) }
        val x = content.x - PADDING
        val y = content.y - PADDING
        val right = content.right + PADDING
        val bottom = content.bottom + PADDING
        if (page.layout == PageLayout.SEMI_INFINITE) return Rect(0.0, top, max(w, right), max(h, max(h, bottom) - top))
        if (right - x >= w && bottom - y >= h) return Rect(x, y, right - x, bottom - y)
        return Rect(min(0.0, x), min(0.0, y), max(w, right) - min(0.0, x), max(h, bottom) - min(0.0, y))
    }

    /** [top]..[bottom] in full-height bands; with [clip], the last one stops at [bottom]. */
    private fun bands(area: Rect, top: Double, bottom: Double, band: Double, clip: Boolean = false): List<Rect> {
        val count = max(1, ceil((bottom - top) / band - 0.02).toInt())
        return List(count) { i ->
            val y = top + i * band
            Rect(area.x, y, area.width, if (clip && i == count - 1) bottom - y else band)
        }
    }

    /** The cards of an inserted PDF, top to bottom, when they lie one under another. */
    private fun pdfColumn(page: Page): List<MediaItem>? {
        val cards = page.mediaItems.filter { it.kind == "pdf" && !it.pdfSourceUid.isNullOrEmpty() }.sortedBy { it.y }
        if (cards.size < 2 || cards.distinctBy { it.pdfSourceUid }.size != 1 || cards.any { it.rotation != 0.0 }) return null
        return cards.takeIf {
            it.zipWithNext().none { (above, below) -> above.y + above.height - below.y > OVERLAP_TOLERANCE * min(above.height, below.height) }
        }
    }

    /** An inserted PDF is cut between its pages, what is written above and below it on sheets of its own. */
    private fun pdfSheets(page: Page, area: Rect, band: Double): List<Rect>? {
        val cards = pdfColumn(page) ?: return null
        val folds = cards.zipWithNext { above, below -> (above.y + above.height + below.y) / 2.0 }
        if (folds.zipWithNext().any { (earlier, later) -> later <= earlier }) return null
        val first = cards.first()
        val last = cards.last()
        val halfGap = max(0.0, cards[1].y - first.y - first.height) / 2.0
        val fits = band * 1.02
        val headCut = first.y - halfGap
        val tailCut = last.y + last.height + halfGap
        val head = if (first.height + 2 * halfGap + headCut - area.y > fits) bands(area, area.y, headCut, band, clip = true) else emptyList()
        val tail = if (last.height + 2 * halfGap + area.bottom - tailCut > fits) bands(area, tailCut, area.bottom, band) else emptyList()
        val edges = listOf(if (head.isNotEmpty()) headCut else min(area.y, first.y)) + folds +
            (if (tail.isNotEmpty()) tailCut else max(area.bottom, last.y + last.height))
        return head + cards.mapIndexed { i, card ->
            val top = min(edges[i], card.y)
            Rect(area.x, top, area.width, max(edges[i + 1], card.y + card.height) - top)
        } + tail
    }
}
