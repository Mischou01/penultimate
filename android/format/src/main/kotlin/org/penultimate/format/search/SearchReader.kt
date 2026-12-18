package org.penultimate.format.search

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.io.Folder
import org.penultimate.format.io.PageHeader
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import java.io.File

/** Reads what search needs out of a notebook folder, and no more. */
object SearchReader {
    const val INDEX = ".index"

    /** A PDF card: its [uid], the file it shows and which page of it. */
    class PdfCard(val uid: String, val asset: String, val index: Int)

    class Content(val boxes: List<Words>, val pdfs: List<PdfCard>)

    /** The text boxes and PDF cards of a page [file], its ink left unread; null when it can't be read. */
    fun content(file: File): Content? {
        val page = afterInk(file) ?: return null
        fun items(key: String) = (page[key] as? JsonArray).orEmpty().filterIsInstance<JsonObject>()
        return Content(
            items("text_boxes").map { Words(Py.string(it["uid"]) ?: "", Search.plain(Py.string(it["html"]) ?: "")) }.filter { it.text.isNotEmpty() },
            items("media_items").filter { Py.string(it["kind"]) == "pdf" }.mapNotNull { m ->
                Py.string(m["asset_path"])?.let { PdfCard(Py.string(m["uid"]) ?: "", it, (Py.toInt(m["page_index"]) ?: 0L).toInt()) }
            },
        )
    }

    /** The text boxes of a page [file] as they are stored. */
    fun html(file: File): List<String> =
        (afterInk(file)?.get("text_boxes") as? JsonArray).orEmpty().mapNotNull { Py.string((it as? JsonObject)?.get("html")) }

    private fun afterInk(file: File): JsonObject? {
        val raw = try { file.readBytes() } catch (e: java.io.IOException) { return null }
        return PageHeader.afterInk(raw) ?: try { PyJson.parse(String(raw, Charsets.UTF_8)) as? JsonObject } catch (e: Exception) { null }
    }

    fun inkFile(notebook: File, page: String) = File(notebook, "$INDEX/$page.json")

    /** The handwriting the desktop read off page [page]; none when it hasn't, or not in a way known here. */
    fun ink(notebook: File, page: String): List<InkLine> {
        val entry = Folder.readObject(inkFile(notebook, page))?.takeIf { Py.toInt(it["version"]) == 1L } ?: return emptyList()
        return (entry["lines"] as? JsonArray).orEmpty().filterIsInstance<JsonObject>().map { line ->
            val rect = (line["rect"] as? JsonArray)?.map { Py.toFloat(it) }?.takeIf { it.size >= 4 && null !in it.take(4) }
            InkLine(Py.string(line["text"]) ?: "", rect?.take(4)?.map { it!! }?.toDoubleArray())
        }
    }
}
