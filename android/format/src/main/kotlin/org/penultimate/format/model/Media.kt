package org.penultimate.format.model

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.json.Py
import org.penultimate.format.json.fields
import java.util.UUID

/** A fresh 12-hex id, as the desktop makes them. */
fun newUid(): String = UUID.randomUUID().toString().replace("-", "").take(12)

/** An image or one page of a PDF placed on a page (§9). */
class MediaItem private constructor(val json: JsonObject, val extras: Map<String, JsonElement>) {
    val uid: String get() = Py.string(json["uid"]) ?: ""
    val kind: String get() = Py.string(json["kind"]) ?: "image"
    val x: Double get() = Py.toFloat(json["x"])!!
    val y: Double get() = Py.toFloat(json["y"])!!
    val width: Double get() = Py.toFloat(json["width"])!!
    val height: Double get() = Py.toFloat(json["height"])!!
    val rotation: Double get() = Py.toFloat(json["rotation"])!!

    /** `assets/<sha256>.<ext>`, relative to the notebook folder. */
    val assetPath: String? get() = Py.string(json["asset_path"])
    /** Shared by the cards of one inserted PDF. */
    val pdfSourceUid: String? get() = Py.string(json["pdf_source_uid"])
    val pageIndex: Int get() = Py.toInt(json["page_index"])!!.toInt()
    val pdfPageCount: Int get() = Py.toInt(json["pdf_page_count"])!!.toInt()
    val highlights: List<JsonObject>
        get() = (json["highlights"] as? JsonArray)?.filterIsInstance<JsonObject>() ?: emptyList()

    /** This card wearing [highlights] instead; the key is written only when there are some. */
    fun withHighlights(highlights: List<JsonObject>): MediaItem =
        MediaItem(JsonObject(if (highlights.isEmpty()) json - "highlights" else json + ("highlights" to JsonArray(highlights))), extras)

    internal fun withJson(json: JsonObject): MediaItem = MediaItem(json, extras)

    fun toJson(withExtras: Boolean = true): JsonObject = appendExtras(json, extras, withExtras)

    companion object {
        private val KNOWN = setOf(
            "uid", "kind", "x", "y", "width", "height", "rotation", "source_path", "asset_path",
            "asset_sha256", "pdf_source_uid", "pdf_page_count", "page_index", "tikz_source",
            "created_at", "modified_at", "highlights",
        )

        fun read(d: JsonObject): MediaItem {
            val kind = Py.string(d["kind"] ?: Py.str("image"))
            val json = fields {
                this["uid"] = d["uid"]?.takeIf { Py.truthy(it) } ?: Py.str(newUid())
                this["kind"] = Py.str(if (kind == "pdf") "pdf" else "image")
                this["x"] = d.float("x", 0.0)
                this["y"] = d.float("y", 0.0)
                this["width"] = Py.float(maxOf(1.0, Py.toFloat(d["width"] ?: Py.float(320.0)) ?: 320.0))
                this["height"] = Py.float(maxOf(1.0, Py.toFloat(d["height"] ?: Py.float(220.0)) ?: 220.0))
                this["rotation"] = d.float("rotation", 0.0)
                this["source_path"] = d.raw("source_path")
                this["asset_path"] = d.raw("asset_path")
                this["asset_sha256"] = d.raw("asset_sha256")
                this["pdf_source_uid"] = d.raw("pdf_source_uid")
                this["pdf_page_count"] = Py.int(maxOf(1L, Py.toInt(d["pdf_page_count"] ?: Py.int(1)) ?: 1L))
                this["page_index"] = Py.int(maxOf(0L, Py.toInt(d["page_index"] ?: Py.int(0)) ?: 0L))
                this["tikz_source"] = d["tikz_source"]?.takeIf { Py.truthy(it) } ?: JsonNull
                this["created_at"] = d.float("created_at", 0.0)
                this["modified_at"] = d.float("modified_at", 0.0)
                val highlights = (d["highlights"] as? JsonArray)?.filterIsInstance<JsonObject>().orEmpty()
                if (highlights.isNotEmpty()) this["highlights"] = JsonArray(highlights)
            }
            return MediaItem(json, extrasOf(d, KNOWN))
        }
    }
}

/** A presentation stop (§10). The phone keeps these and does not present. */
class Frame private constructor(val json: JsonObject, val extras: Map<String, JsonElement>) {
    fun toJson(withExtras: Boolean = true): JsonObject = appendExtras(json, extras, withExtras)

    companion object {
        private val KNOWN = setOf("uid", "title", "x", "y", "width", "height", "reveal", "notes", "duration")

        fun read(d: JsonObject): Frame {
            fun number(key: String) = Py.float(Py.toFloat(d[key]) ?: 0.0)
            val reveal = Py.string(d["reveal"])
            val json = fields {
                this["uid"] = d["uid"]?.takeIf { Py.truthy(it) } ?: Py.str(newUid())
                this["title"] = d.raw("title", Py.str(""))
                this["x"] = number("x")
                this["y"] = number("y")
                this["width"] = number("width")
                this["height"] = number("height")
                this["reveal"] = Py.str(if (reveal == "replay") "replay" else "instant")
                this["notes"] = d.raw("notes", Py.str(""))
                this["duration"] = Py.float(maxOf(0.0, Py.toFloat(d["duration"]) ?: 0.0))
            }
            return Frame(json, extrasOf(d, KNOWN))
        }
    }
}
