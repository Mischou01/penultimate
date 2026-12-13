package org.penultimate.format.model

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.json.Py
import org.penultimate.format.json.fields
import org.penultimate.format.io.Folder
import java.io.File
import java.io.InputStream
import java.security.MessageDigest

/**
 * Something caught on the phone (a photo, a PDF, pictures shared from another
 * app) as a new page: the A4 column on blank paper, each PDF page a card at
 * its true size and each picture the column's width, stacked below the title
 * as the desktop's `pdf_import.read_pdf_note` stacks a PDF. Pinned by
 * `spec/fixtures/capture_pages.json`.
 */
object Capture {
    sealed interface Part

    /** A PDF stored as `assets/<sha256>.pdf`, its pages' sizes in points, one card uid per page. */
    class Pdf(val sha256: String, val sizesPt: List<Pair<Double, Double>>, val sourceUid: String, val uids: List<String>) : Part

    /** A picture stored as `assets/<sha256><ext>` ([ext] with its dot), [widthPx] × [heightPx]. */
    class Image(val sha256: String, val ext: String, val widthPx: Int, val heightPx: Int, val uid: String) : Part

    private const val PT_TO_PX = 96.0 / 72.0

    /** One card to come: what it shows and how big it is, before it has a place. */
    private class Card(val uid: String, val kind: String, val w: Double, val h: Double, val asset: String, val sha: String,
                       val source: String?, val count: Int, val index: Int)

    /** Every card [parts] make, a picture [column] wide, a PDF page at its true size. */
    private fun cards(parts: List<Part>, column: Double): List<Card> = parts.flatMap { part ->
        when (part) {
            is Pdf -> part.sizesPt.mapIndexed { i, (w, h) ->
                Card(part.uids[i], "pdf", w * PT_TO_PX, h * PT_TO_PX, "${part.sha256}.pdf", part.sha256, part.sourceUid, part.sizesPt.size, i)
            }
            is Image -> listOf(Card(part.uid, "image", column, column * part.heightPx / part.widthPx,
                "${part.sha256}${part.ext}", part.sha256, null, 1, 0))
        }
    }

    private fun json(c: Card, x: Double, y: Double, w: Double, h: Double, now: Double) = fields {
        this["uid"] = Py.str(c.uid)
        this["kind"] = Py.str(c.kind)
        this["x"] = Py.float(x)
        this["y"] = Py.float(y)
        this["width"] = Py.float(w)
        this["height"] = Py.float(h)
        this["rotation"] = Py.float(0.0)
        this["source_path"] = JsonNull
        this["asset_path"] = Py.str("assets/${c.asset}")
        this["asset_sha256"] = Py.str(c.sha)
        this["pdf_source_uid"] = c.source?.let(Py::str) ?: JsonNull
        this["pdf_page_count"] = Py.int(c.count.toLong())
        this["page_index"] = Py.int(c.index.toLong())
        this["tikz_source"] = JsonNull
        this["created_at"] = Py.float(now)
        this["modified_at"] = Py.float(now)
    }

    private val COLUMN: Double get() = PageGeometry.templateSize(PageLayout.A4_INFINITE)!!.first

    fun page(uid: String, title: String, now: Double, device: JsonObject?, parts: List<Part>): Page {
        var y = PageGeometry.CONTENT_TOP_Y
        val media = cards(parts, COLUMN).map { c -> json(c, 0.0, y, c.w, c.h, now).also { y += c.h + PageGeometry.SHEET_GAP_PX } }
        return Page.read(fields {
            this["uid"] = Py.str(uid)
            this["title"] = Py.str(title)
            this["layout"] = Py.str(PageLayout.A4_INFINITE.value)
            this["background"] = Py.str(Background.BLANK.value)
            this["created_at"] = Py.float(now)
            this["modified_at"] = Py.float(now)
            this["media_items"] = JsonArray(media)
        }).stamped(now, device)
    }

    /** Room left between what a page holds and what is added below it. */
    const val GAP = 24.0

    /**
     * [page] with what was captured added to it: on paper with edges (A4,
     * Letter…), each card on a sheet of its own added at the end, fitted inside
     * it; otherwise stacked below what the page holds, a picture the width of
     * the column (or of A4, centred on the axis, on a page without edges).
     */
    fun appendTo(page: Page, parts: List<Part>, now: Double): Page {
        val sheets = PageGeometry.sheetRects(page)
        if (sheets.isNotEmpty()) {
            var next = page
            val media = mutableListOf<JsonObject>()
            for (c in cards(parts, COLUMN)) {
                next = PageGeometry.addSheet(next)
                val sheet = PageGeometry.sheetRects(next).last()
                val scale = minOf((sheet.width - 2 * GAP) / c.w, (sheet.height - 2 * GAP) / c.h)
                val w = c.w * scale
                val h = c.h * scale
                media += json(c, sheet.x + (sheet.width - w) / 2, sheet.y + (sheet.height - h) / 2, w, h, now)
            }
            return next.withMedia(next.mediaItems + media.map(MediaItem::read))
        }
        val (anchor, centred) = PageGeometry.contentAnchor(page)
        val column = PageGeometry.templateSize(page)?.first
        var y = contentBottom(page)?.let { it + GAP } ?: PageGeometry.CONTENT_TOP_Y
        val media = cards(parts, column ?: COLUMN).map { c ->
            val scale = if (column != null) minOf(1.0, column / c.w) else 1.0
            val w = c.w * scale
            val h = c.h * scale
            val x = if (column != null) 0.0 else if (centred) anchor - w / 2 else anchor
            json(c, x, y, w, h, now).also { y += h + PageGeometry.SHEET_GAP_PX }
        }
        return page.withMedia(page.mediaItems + media.map(MediaItem::read))
    }

    /** The lowest point of what the page holds, in page units; null for an empty page. */
    fun contentBottom(page: Page): Double? {
        val cards = page.mediaItems.associateBy { it.uid }
        val bottoms = mutableListOf<Double>()
        for (m in page.mediaItems) bottoms += m.y + m.height
        for (t in page.textBoxes) if (t.parentUid !in cards) bottoms += t.y + t.height
        for (s in page.strokes) if (s.parentUid !in cards) {
            val ys = s.points.mapNotNull { (it as? JsonArray)?.getOrNull(1)?.let(Py::toFloat) }
            ys.maxOrNull()?.let { bottoms += it + s.baseWidth / 2 }
        }
        return bottoms.maxOrNull()
    }

    /**
     * Copies [input] into the notebook as `assets/<sha256><ext>`, as the
     * desktop stores media: one file per content, kept if already there.
     * Returns the digest.
     */
    fun store(notebook: File, input: InputStream, ext: String): String {
        val assets = File(notebook, Folder.ASSETS).apply { mkdirs() }
        val temp = File.createTempFile(".capture", ".part", assets)
        try {
            val digest = MessageDigest.getInstance("SHA-256")
            input.use { src -> temp.outputStream().use { out ->
                val buf = ByteArray(1 shl 16)
                while (true) {
                    val n = src.read(buf)
                    if (n < 0) break
                    digest.update(buf, 0, n)
                    out.write(buf, 0, n)
                }
            } }
            val sha = digest.digest().joinToString("") { "%02x".format(it) }
            val target = File(assets, sha + ext)
            if (!target.exists()) temp.renameTo(target)
            return sha
        } finally {
            temp.delete()
        }
    }
}
