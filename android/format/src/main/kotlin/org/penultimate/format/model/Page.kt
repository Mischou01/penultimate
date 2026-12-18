package org.penultimate.format.model

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.penultimate.format.json.Py
import org.penultimate.format.json.fields

enum class PageLayout(val value: String) {
    INFINITE("infinite"),
    SEMI_INFINITE("semi_infinite"),
    A4_INFINITE("a4_infinite"),
    A5_INFINITE("a5_infinite"),
    A4("a4"),
    A5("a5"),
    LETTER("letter"),
    LEGAL("legal"),
    ;

    companion object {
        /** `PageLayout(value)`, with anything unknown read as infinite. */
        fun parse(value: JsonElement?): PageLayout =
            Py.string(value)?.let { v -> entries.firstOrNull { it.value == v } } ?: INFINITE
    }
}

enum class Background(val value: String) {
    BLANK("blank"),
    GRID("grid"),
    DOT_GRID("dot_grid"),
    LINED("lined"),
    CORNELL("cornell"),
    SQUARES("squares"),
    MUSIC_LINES("music_lines"),
    CUSTOM("custom"),
    ;

    companion object {
        fun parse(value: JsonElement?): Background =
            Py.string(value)?.let { v -> entries.firstOrNull { it.value == v } } ?: BLANK
    }
}

private val RULER_STYLES = setOf("off", "flat", "protractor", "triangle")

/**
 * A page (§5): its header, and its content once [hasContent].
 *
 * A page listed from its header alone (a stub) has no content lists; writing
 * one back needs the full page, so [toJson] refuses.
 */
class Page private constructor(
    val header: JsonObject,
    val extras: Map<String, JsonElement>,
    private val content: Content?,
) {
    class Content(
        val strokes: List<Stroke>,
        val textBoxes: List<TextBox>,
        val mediaItems: List<MediaItem>,
        val frames: List<Frame>,
        val presentationMinutes: JsonPrimitive,
    )

    val hasContent: Boolean get() = content != null
    val uid: String get() = Py.string(header["uid"]) ?: ""
    val title: String get() = Py.string(header["title"]) ?: "Untitled"
    val layout: PageLayout get() = PageLayout.parse(header["layout"])
    val background: Background get() = Background.parse(header["background"])
    val modifiedAt: Double get() = Py.toFloat(header["modified_at"]) ?: 0.0
    val tags: List<String> get() = (header["tags"] as JsonArray).mapNotNull { Py.string(it) }
    /** What the page is connected to: `page` or `section`, and its uid. */
    val links: List<Pair<String, String>> get() = (header["links"] as JsonArray).map { it as JsonObject }
        .map { Py.string(it["kind"])!! to Py.string(it["uid"])!! }

    val strokes: List<Stroke> get() = requireContent().strokes
    val textBoxes: List<TextBox> get() = requireContent().textBoxes
    val mediaItems: List<MediaItem> get() = requireContent().mediaItems

    private fun requireContent(): Content = content ?: error("page $uid was read from its header only")

    /** This page holding [strokes] instead, in drawing order. */
    fun withStrokes(strokes: List<Stroke>): Page = requireContent().let { c ->
        Page(header, extras, Content(strokes, c.textBoxes, c.mediaItems, c.frames, c.presentationMinutes))
    }

    /** This page holding [media] instead, in stacking order. */
    fun withMedia(media: List<MediaItem>): Page = requireContent().let { c ->
        Page(header, extras, Content(c.strokes, c.textBoxes, media, c.frames, c.presentationMinutes))
    }

    /** This page with [box] in place of the box of its uid, or on top when there is none. */
    fun withTextBox(box: TextBox): Page = withItems(
        strokes, if (textBoxes.any { it.uid == box.uid }) textBoxes.map { if (it.uid == box.uid) box else it } else textBoxes + box, mediaItems,
    )

    /** This page without text box [uid]. */
    fun withoutTextBox(uid: String): Page = withItems(strokes, textBoxes.filter { it.uid != uid }, mediaItems)

    /** This page holding these items instead. */
    fun withItems(strokes: List<Stroke>, textBoxes: List<TextBox>, media: List<MediaItem>): Page = requireContent().let { c ->
        Page(header, extras, Content(strokes, textBoxes, media, c.frames, c.presentationMinutes))
    }

    /** This page with these header fields replaced (`uid`, `title`, `created_at`, …). */
    fun with(vararg changes: Pair<String, JsonElement>): Page = Page(JsonObject(header + changes), extras, content)

    /**
     * Stamped as edited at [now] (seconds), on [device] when given (`edited_on`):
     * only a real edit does this, never a save.
     */
    fun stamped(now: Double, device: JsonObject? = null): Page = Page(
        JsonObject(header + ("modified_at" to Py.float(now))),
        if (device != null) JsonObject(extras + ("edited_on" to device)) else extras,
        content,
    )

    /**
     * The page as written, content keys last. Unknown keys of the page itself
     * are always kept (the desktop keeps them too); [itemExtras] says whether
     * those inside strokes, boxes, media and frames are, which the desktop drops.
     */
    fun toJson(itemExtras: Boolean = true): JsonObject {
        val body = requireContent()
        return fields {
            putAll(header)
            // Before the content, so the header still ends at ,"strokes":
            putAll(extras)
            this["strokes"] = JsonArray(body.strokes.map { it.toJson(itemExtras) })
            this["text_boxes"] = JsonArray(body.textBoxes.map { it.toJson(itemExtras) })
            this["media_items"] = JsonArray(body.mediaItems.map { it.toJson(itemExtras) })
            this["frames"] = JsonArray(body.frames.map { it.toJson(itemExtras) })
            this["presentation_minutes"] = body.presentationMinutes
        }
    }

    companion object {
        val CONTENT_KEYS = listOf("strokes", "text_boxes", "media_items", "frames", "presentation_minutes")
        private val HEADER_KEYS = listOf(
            "uid", "title", "layout", "background", "background_image_path", "ruler_style",
            "ruler_angle_deg", "ruler_center_x", "ruler_center_y", "sheet_count", "sheet_layouts",
            "created_at", "modified_at", "tags", "links",
        )
        private val KNOWN = (HEADER_KEYS + CONTENT_KEYS).toSet()

        /** Read a page as the desktop does (`apply_stub_fields` + `load_content`). */
        fun read(d: JsonObject, withContent: Boolean = true): Page {
            val header = fields {
                this["uid"] = d.raw("uid", Py.str(""))
                this["title"] = d.raw("title", Py.str("Untitled"))
                this["layout"] = Py.str(PageLayout.parse(d["layout"] ?: Py.str("infinite")).value)
                this["background"] = Py.str(Background.parse(d["background"] ?: Py.str("blank")).value)
                this["background_image_path"] = d.raw("background_image_path")
                this["ruler_style"] = Py.str(Py.string(d["ruler_style"]).takeIf { it in RULER_STYLES } ?: "off")
                this["ruler_angle_deg"] = d.float("ruler_angle_deg", 0.0)
                this["ruler_center_x"] = Py.float(Py.toFloat(d["ruler_center_x"] ?: Py.float(120.0)) ?: 120.0)
                this["ruler_center_y"] = Py.float(Py.toFloat(d["ruler_center_y"] ?: Py.float(110.0)) ?: 110.0)
                this["sheet_count"] = d.raw("sheet_count", Py.int(1))
                this["sheet_layouts"] = JsonArray(
                    (d["sheet_layouts"] as? JsonArray).orEmpty()
                        .filter { Py.string(it) != null }
                        .map { Py.str(PageLayout.parse(it).value) },
                )
                this["created_at"] = timestamp(d["created_at"])
                this["modified_at"] = timestamp(d["modified_at"])
                this["tags"] = tags(d["tags"])
                this["links"] = links(d["links"])
            }
            val content = if (!withContent) null else Content(
                strokes = list(d["strokes"]).map { Stroke.read(it.asObject("stroke")) },
                textBoxes = list(d["text_boxes"]).map { TextBox.read(it.asObject("text box")) },
                mediaItems = list(d["media_items"]).map { MediaItem.read(it.asObject("media item")) },
                frames = list(d["frames"]).map { Frame.read(it.asObject("frame")) },
                presentationMinutes = Py.float(maxOf(0.0, Py.toFloat(d["presentation_minutes"]) ?: 0.0)),
            )
            return Page(header, extrasOf(d, KNOWN), content)
        }

        /** Absent or unparseable reads as 0.0, "unknown"; never "now". */
        private fun timestamp(value: JsonElement?) = Py.float(maxOf(0.0, Py.toFloat(value) ?: 0.0))

        /** `list(d.get("tags", []) or [])`: a string becomes its characters, as in Python. */
        private fun tags(value: JsonElement?): JsonArray = when {
            !Py.truthy(value) -> JsonArray(emptyList())
            value is JsonArray -> value
            value is JsonObject -> JsonArray(value.keys.map { Py.str(it) })
            Py.string(value) != null -> JsonArray(Py.string(value)!!.map { Py.str(it.toString()) })
            else -> throw FormatException("page tags are neither a list nor text")
        }

        private fun links(value: JsonElement?): JsonArray = JsonArray(
            (value as? JsonArray).orEmpty().mapNotNull { link ->
                val o = link as? JsonObject ?: return@mapNotNull null
                val kind = Py.string(o["kind"])
                val uid = Py.string(o["uid"])
                if (kind !in setOf("page", "section") || uid.isNullOrEmpty()) null
                else fields { this["kind"] = Py.str(kind!!); this["uid"] = Py.str(uid) }
            },
        )

        private fun list(value: JsonElement?): List<JsonElement> = when (value) {
            null -> emptyList()
            is JsonArray -> value
            else -> throw FormatException("page content is not a list")
        }

        private fun JsonElement.asObject(what: String): JsonObject =
            this as? JsonObject ?: throw FormatException("$what is not an object")
    }
}
