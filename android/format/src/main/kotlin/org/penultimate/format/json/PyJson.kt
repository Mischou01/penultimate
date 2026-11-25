package org.penultimate.format.json

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/**
 * Reads JSON keeping key order and each number's spelling, and writes it the
 * way Python's `json.dumps` does, so a file the phone writes back unchanged is
 * the same bytes the desktop wrote (spec/format.md §2).
 */
object PyJson {
    private val parser = Json { isLenient = false }

    fun parse(text: String): JsonElement = parser.parseToJsonElement(text)

    /** `json.dumps(value, separators=(",", ":"))`: pages, index, trash, templates. */
    fun compact(value: JsonElement): String = StringBuilder().also { write(it, value, null, 0, true) }.toString()

    /**
     * `json.dumps(value, indent=n)`: workspace.json and section.json (2), agenda.json (1).
     * [ascii] false is `ensure_ascii=False`, how the sync merge writes a merged file.
     */
    fun indented(value: JsonElement, indent: Int, ascii: Boolean = true): String =
        StringBuilder().also { write(it, value, indent, 0, ascii) }.toString()

    private fun write(out: StringBuilder, value: JsonElement, indent: Int?, depth: Int, ascii: Boolean) {
        when (value) {
            is JsonObject -> container(out, value.entries, '{', '}', indent, depth) { (key, item) ->
                string(out, key, ascii)
                out.append(if (indent == null) ":" else ": ")
                write(out, item, indent, depth + 1, ascii)
            }
            is JsonArray -> container(out, value, '[', ']', indent, depth) { write(out, it, indent, depth + 1, ascii) }
            is JsonPrimitive -> if (value.isString) string(out, value.content, ascii) else out.append(value.content)
        }
    }

    private inline fun <T> container(
        out: StringBuilder,
        items: Collection<T>,
        open: Char,
        close: Char,
        indent: Int?,
        depth: Int,
        item: (T) -> Unit,
    ) {
        out.append(open)
        if (items.isEmpty()) {
            out.append(close)
            return
        }
        var first = true
        for (entry in items) {
            if (!first) out.append(',')
            first = false
            if (indent != null) out.append('\n').append(" ".repeat(indent * (depth + 1)))
            item(entry)
        }
        if (indent != null) out.append('\n').append(" ".repeat(indent * depth))
        out.append(close)
    }

    /**
     * `ensure_ascii`: everything outside space..tilde is escaped, astral characters as surrogate pairs.
     * Without it only control characters are.
     */
    private fun string(out: StringBuilder, text: String, ascii: Boolean) {
        out.append('"')
        for (ch in text) {
            when (ch) {
                '"' -> out.append("\\\"")
                '\\' -> out.append("\\\\")
                '\n' -> out.append("\\n")
                '\r' -> out.append("\\r")
                '\t' -> out.append("\\t")
                '\b' -> out.append("\\b")
                '\u000c' -> out.append("\\f")
                else -> if (ch in ' '..'~' || (!ascii && ch >= ' ')) out.append(ch) else hex4(out.append("\\u"), ch.code)
            }
        }
        out.append('"')
    }

    private const val DIGITS = "0123456789abcdef"

    private fun hex4(out: StringBuilder, code: Int) {
        for (shift in intArrayOf(12, 8, 4, 0)) out.append(DIGITS[(code shr shift) and 0xf])
    }
}
