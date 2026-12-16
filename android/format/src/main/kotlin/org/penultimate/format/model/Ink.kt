package org.penultimate.format.model

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.penultimate.format.json.Py
import org.penultimate.format.json.fields

/** A file the format says is invalid in a way the desktop cannot read either. */
class FormatException(message: String) : Exception(message)

internal fun JsonObject.required(key: String, what: String): JsonElement =
    this[key] ?: throw FormatException("$what without \"$key\"")

/** The keys of [source] that [known] does not name, in file order. */
internal fun extrasOf(source: JsonObject, known: Set<String>): Map<String, JsonElement> =
    source.filterKeys { it !in known }

/** `float(d.get(key, default))`, falling back where Python would raise. */
internal fun JsonObject.float(key: String, default: Double): JsonPrimitive =
    Py.float(Py.toFloat(this[key] ?: Py.float(default)) ?: default)

/** `d.get(key, default)`: present-but-null stays null. */
internal fun JsonObject.raw(key: String, default: JsonElement = JsonNull): JsonElement = this[key] ?: default

/**
 * One pen stroke (spec/format.md §6). [json] is what the desktop would write
 * for it, [extras] the keys only a newer writer knows.
 */
class Stroke private constructor(val json: JsonObject, val extras: Map<String, JsonElement>) {
    val uid: String get() = Py.string(json["uid"]) ?: ""
    val color: String get() = Py.string(json["color"]) ?: "#000000"
    val baseWidth: Double get() = Py.toFloat(json["base_width"]) ?: 2.5
    val tool: String get() = Py.string(json["tool"]) ?: "pen"
    val lineStyle: String get() = Py.string(json["line_style"]) ?: "solid"
    val shape: String? get() = Py.string(json["shape"])
    val filled: Boolean get() = json.containsKey("filled")
    val fillColor: String? get() = Py.string(json["fill_color"])

    /** The media card this was drawn onto; its points are then in the card's coordinates. */
    val parentUid: String? get() = Py.string(json["parent_uid"])

    /** `[x, y, pressure, t]` per point, always four values. */
    val points: JsonArray get() = json["points"] as JsonArray

    /** The same stroke spelled as [json]; unknown keys stay. */
    internal fun withJson(json: JsonObject): Stroke = Stroke(json, extras)

    fun toJson(withExtras: Boolean = true): JsonObject = if (!withExtras || extras.isEmpty()) json else fields {
        // Before the points, so the bulk of the object stays at its end.
        for ((key, value) in json) {
            if (key == "points") putAll(extras)
            this[key] = value
        }
    }

    companion object {
        private val KNOWN = setOf(
            "uid", "color", "base_width", "tool", "line_style", "shape", "rotation",
            "parent_uid", "created_at", "filled", "fill_color", "points",
        )

        /**
         * A stroke drawn here, spelled as the desktop's `Stroke.to_dict` spells
         * one. [points] are x, y, pressure and seconds since the first, in the
         * coordinates of [parentUid]'s card when there is one.
         */
        fun create(
            color: String,
            baseWidth: Double,
            tool: String,
            points: List<DoubleArray>,
            createdAt: Double,
            parentUid: String? = null,
            uid: String = newUid(),
        ): Stroke = Stroke(
            fields {
                this["uid"] = Py.str(uid)
                this["color"] = Py.str(color)
                this["base_width"] = Py.float(baseWidth)
                this["tool"] = Py.str(tool)
                this["line_style"] = Py.str("solid")
                this["shape"] = JsonNull
                this["rotation"] = Py.float(0.0)
                this["parent_uid"] = parentUid?.let(Py::str) ?: JsonNull
                this["created_at"] = Py.float(createdAt)
                this["points"] = JsonArray(points.map { p -> JsonArray(p.map(Py::float)) })
            },
            emptyMap(),
        )

        fun read(d: JsonObject): Stroke {
            val points = d.required("points", "stroke") as? JsonArray
                ?: throw FormatException("stroke points are not a list")
            val json = fields {
                this["uid"] = d.required("uid", "stroke")
                this["color"] = d.required("color", "stroke")
                this["base_width"] = d.required("base_width", "stroke")
                this["tool"] = d.raw("tool", Py.str("pen"))
                this["line_style"] = d.raw("line_style", Py.str("solid"))
                this["shape"] = d.raw("shape")
                this["rotation"] = d.float("rotation", 0.0)
                this["parent_uid"] = d.raw("parent_uid")
                this["created_at"] = d.raw("created_at", Py.float(0.0))
                if (Py.truthy(d["filled"])) this["filled"] = Py.bool(true)
                d["fill_color"]?.takeIf { Py.truthy(it) }?.let { this["fill_color"] = it }
                this["points"] = JsonArray(points.map { point(it) })
            }
            return Stroke(json, extrasOf(d, KNOWN))
        }

        private fun point(raw: JsonElement): JsonArray {
            val t = raw as? JsonArray ?: throw FormatException("stroke point is not a list")
            if (t.size < 2) throw FormatException("stroke point with fewer than two values")
            if (t.size == 4) return t
            return JsonArray(
                listOf(
                    t[0],
                    t[1],
                    if (t.size >= 3) t[2] else Py.float(1.0),
                    if (t.size >= 4) t[3] else Py.float(0.0),
                ),
            )
        }
    }
}

/** A text box (§7). Its html is Qt rich text and is kept exactly as read. */
class TextBox private constructor(val json: JsonObject, val extras: Map<String, JsonElement>) {
    val uid: String get() = Py.string(json["uid"]) ?: ""
    val x: Double get() = Py.toFloat(json["x"])!!
    val y: Double get() = Py.toFloat(json["y"])!!
    val width: Double get() = Py.toFloat(json["width"])!!
    val height: Double get() = Py.toFloat(json["height"])!!
    val rotation: Double get() = Py.toFloat(json["rotation"])!!
    val html: String get() = Py.string(json["html"]) ?: ""
    val autoWidth: Boolean get() = Py.truthy(json["auto_width"])
    val equations: JsonObject get() = json["equations"] as? JsonObject ?: JsonObject(emptyMap())

    /** The media card this sits on; x and y are then in the card's coordinates. */
    val parentUid: String? get() = Py.string(json["parent_uid"])

    internal fun withJson(json: JsonObject): TextBox = TextBox(json, extras)

    /** This box at another size, as its text takes it. */
    fun sized(width: Double, height: Double, autoWidth: Boolean = this.autoWidth): TextBox = withJson(JsonObject(json + mapOf(
        "width" to Py.float(width), "height" to Py.float(height), "auto_width" to Py.bool(autoWidth),
    )))

    /** This box holding [html] and [equations], as typed at [now] (seconds). */
    fun written(html: String, equations: JsonObject, now: Double): TextBox = withJson(fields {
        putAll(json.filterKeys { it != "equations" })
        this["html"] = Py.str(html)
        this["modified_at"] = Py.float(now)
        if (equations.isNotEmpty()) this["equations"] = equations
    })

    fun toJson(withExtras: Boolean = true): JsonObject = appendExtras(json, extras, withExtras)

    companion object {
        /** An empty box as the desktop makes one: it takes the width of its text. On card [parentUid] x and y are the card's. */
        fun create(x: Double, y: Double, parentUid: String?, now: Double, uid: String = newUid()): TextBox = read(fields {
            this["uid"] = Py.str(uid)
            this["x"] = Py.float(x)
            this["y"] = Py.float(y)
            this["parent_uid"] = parentUid?.let(Py::str) ?: JsonNull
            this["auto_width"] = Py.bool(true)
            this["created_at"] = Py.float(now)
            this["modified_at"] = Py.float(now)
        })

        private val KNOWN = setOf(
            "uid", "x", "y", "width", "height", "rotation", "html", "parent_uid", "auto_width",
            "created_at", "modified_at", "equations",
        )

        fun read(d: JsonObject): TextBox {
            val json = fields {
                this["uid"] = d.required("uid", "text box")
                this["x"] = d.float("x", 0.0)
                this["y"] = d.float("y", 0.0)
                this["width"] = d.float("width", 220.0)
                this["height"] = d.float("height", 80.0)
                this["rotation"] = d.float("rotation", 0.0)
                this["html"] = d.raw("html", Py.str(""))
                this["parent_uid"] = d.raw("parent_uid")
                // Missing means false: boxes from before the field already have their width.
                this["auto_width"] = Py.bool(Py.truthy(d["auto_width"]))
                this["created_at"] = d.float("created_at", 0.0)
                this["modified_at"] = d.float("modified_at", 0.0)
                (d["equations"] as? JsonObject)?.takeIf { it.isNotEmpty() }?.let { this["equations"] = it }
            }
            return TextBox(json, extrasOf(d, KNOWN))
        }
    }
}

internal fun appendExtras(json: JsonObject, extras: Map<String, JsonElement>, withExtras: Boolean): JsonObject =
    if (!withExtras || extras.isEmpty()) json else fields {
        putAll(json)
        putAll(extras)
    }
