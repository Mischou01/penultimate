package org.penultimate.format.json

import kotlinx.serialization.ExperimentalSerializationApi
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.JsonUnquotedLiteral

/**
 * The desktop reads its files with Python's `float()`, `int()`, `bool()` and
 * `str()`, and passes some fields through untouched. Reading a field the way
 * the desktop does is what makes both apps agree on a file nobody wrote by the
 * book; these are those conversions, on JSON values.
 */
object Py {
    /** A float as the desktop writes one: `0.0`, `1e-05`. */
    @OptIn(ExperimentalSerializationApi::class)
    fun float(value: Double): JsonPrimitive = JsonUnquotedLiteral(pyRepr(value))

    fun int(value: Long): JsonPrimitive = JsonPrimitive(value)

    fun str(value: String): JsonPrimitive = JsonPrimitive(value)

    fun bool(value: Boolean): JsonPrimitive = JsonPrimitive(value)

    /** Python truthiness: false, null, 0, "", [] and {} are false. */
    fun truthy(value: JsonElement?): Boolean = when (value) {
        null, JsonNull -> false
        is JsonArray -> value.isNotEmpty()
        is JsonObject -> value.isNotEmpty()
        is JsonPrimitive -> when {
            value.isString -> value.content.isNotEmpty()
            value.content == "true" -> true
            value.content == "false" -> false
            else -> value.content.toDoubleOrNull()?.let { it != 0.0 } ?: true
        }
    }

    /** `float(value)`, or null where Python would raise. */
    fun toFloat(value: JsonElement?): Double? {
        if (value !is JsonPrimitive || value is JsonNull) return null
        if (value.isString) return parseFloatString(value.content)
        return when (value.content) {
            "true" -> 1.0
            "false" -> 0.0
            else -> value.content.toDoubleOrNull()
        }
    }

    /** `int(value)`, or null where Python would raise. Floats truncate towards zero. */
    fun toInt(value: JsonElement?): Long? {
        if (value !is JsonPrimitive || value is JsonNull) return null
        if (value.isString) {
            val text = value.content.trim()
            if (!INT_STRING.matches(text)) return null
            return text.replace("_", "").toLongOrNull()
        }
        return when (value.content) {
            "true" -> 1
            "false" -> 0
            else -> value.content.toLongOrNull() ?: value.content.toDoubleOrNull()
                ?.takeIf { it.isFinite() }?.toLong()
        }
    }

    /** `str(value)` for the scalars a file holds. */
    fun toStr(value: JsonElement): String = when {
        value is JsonNull -> "None"
        value is JsonPrimitive && value.isString -> value.content
        value is JsonPrimitive && value.content == "true" -> "True"
        value is JsonPrimitive && value.content == "false" -> "False"
        value is JsonPrimitive -> value.content
        else -> PyJson.compact(value)
    }

    /** The string inside [value], or null when it is anything else. */
    fun string(value: JsonElement?): String? =
        (value as? JsonPrimitive)?.takeIf { it.isString }?.content

    private val INT_STRING = Regex("[+-]?\\d+(_\\d+)*")
    private val FLOAT_STRING = Regex("[+-]?(\\d+(_\\d+)*(\\.(\\d+(_\\d+)*)?)?|\\.\\d+(_\\d+)*)([eE][+-]?\\d+(_\\d+)*)?")
    private val SPECIAL = Regex("[+-]?(inf|infinity|nan)", RegexOption.IGNORE_CASE)

    private fun parseFloatString(raw: String): Double? {
        val text = raw.trim()
        if (SPECIAL.matches(text)) {
            val negative = text.startsWith("-")
            return when {
                text.contains("nan", ignoreCase = true) -> Double.NaN
                negative -> Double.NEGATIVE_INFINITY
                else -> Double.POSITIVE_INFINITY
            }
        }
        if (!FLOAT_STRING.matches(text)) return null
        return text.replace("_", "").toDoubleOrNull()
    }
}

/** A JSON object built key by key, in the order the desktop writes them. */
class Fields {
    private val map = LinkedHashMap<String, JsonElement>()

    operator fun set(key: String, value: JsonElement) {
        map[key] = value
    }

    operator fun get(key: String): JsonElement? = map[key]

    fun putAll(other: Map<String, JsonElement>) = map.putAll(other)

    fun build(): JsonObject = JsonObject(map)
}

inline fun fields(block: Fields.() -> Unit): JsonObject = Fields().apply(block).build()
