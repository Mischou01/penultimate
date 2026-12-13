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

    fun page(uid: String, title: String, now: Double, device: JsonObject?, parts: List<Part>): Page {
        val column = PageGeometry.templateSize(PageLayout.A4_INFINITE)!!.first
        var y = PageGeometry.CONTENT_TOP_Y
        val media = mutableListOf<JsonObject>()
        fun card(uid: String, kind: String, w: Double, h: Double, asset: String, sha: String, source: String?, count: Int, index: Int) {
            media += fields {
                this["uid"] = Py.str(uid)
                this["kind"] = Py.str(kind)
                this["x"] = Py.float(0.0)
                this["y"] = Py.float(y)
                this["width"] = Py.float(w)
                this["height"] = Py.float(h)
                this["rotation"] = Py.float(0.0)
                this["source_path"] = JsonNull
                this["asset_path"] = Py.str("assets/$asset")
                this["asset_sha256"] = Py.str(sha)
                this["pdf_source_uid"] = source?.let(Py::str) ?: JsonNull
                this["pdf_page_count"] = Py.int(count.toLong())
                this["page_index"] = Py.int(index.toLong())
                this["tikz_source"] = JsonNull
                this["created_at"] = Py.float(now)
                this["modified_at"] = Py.float(now)
            }
            y += h + PageGeometry.SHEET_GAP_PX
        }
        for (part in parts) when (part) {
            is Pdf -> part.sizesPt.forEachIndexed { i, (w, h) ->
                card(part.uids[i], "pdf", w * PT_TO_PX, h * PT_TO_PX, "${part.sha256}.pdf", part.sha256, part.sourceUid, part.sizesPt.size, i)
            }
            is Image -> card(part.uid, "image", column, column * part.heightPx / part.widthPx,
                "${part.sha256}${part.ext}", part.sha256, null, 1, 0)
        }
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
