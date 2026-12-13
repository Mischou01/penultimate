package org.penultimate.format.io

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.doubleOrNull

/**
 * `src/io/sync.py:merge_metadata`, for workspace.json and section.json: used
 * by a sync round, and by every write the phone makes to those files.
 */
object MetadataMerge {
    /**
     * A field still as in [base] takes [theirs]; a field we changed is ours.
     * Lists are woven: what the other side added lands after its nearest
     * neighbour, and what we deleted stays deleted. Unknown keys are kept.
     */
    fun merge(base: JsonObject?, ours: JsonObject, theirs: JsonElement?): JsonObject {
        if (theirs !is JsonObject) return ours
        val was = base ?: JsonObject(emptyMap())
        val merged = LinkedHashMap<String, JsonElement>(theirs)
        for ((key, mine) in ours) {
            val alternative = theirs[key]
            val untouched = key in theirs && key in was && pyEq(mine, was.getValue(key))
            if (mine is JsonArray && alternative is JsonArray) {
                merged[key] = if (untouched) {
                    order(alternative, mine, mine.filter { !alternative.has(it) })
                } else {
                    val known = was[key] as? JsonArray ?: mine
                    order(mine, alternative, alternative.filter { !known.has(it) })
                }
            } else if (!untouched) {
                merged[key] = mine
            }
        }
        return JsonObject(merged)
    }

    /** [winner]'s arrangement with [weave] folded in, each after the nearest thing [loser] had before it. */
    private fun order(winner: List<JsonElement>, loser: List<JsonElement>, weave: List<JsonElement>): JsonArray {
        val merged = winner.filterTo(mutableListOf()) { !weave.has(it) }
        for (entry in weave) {
            var at = 0
            for (other in loser.subList(0, loser.indexOfFirst { pyEq(it, entry) })) {
                val i = merged.indexOfFirst { pyEq(it, other) }
                if (i >= 0) at = i + 1
            }
            merged.add(at, entry)
        }
        return JsonArray(merged)
    }

    private fun List<JsonElement>.has(element: JsonElement) = any { pyEq(it, element) }

    /** Python's `==` on parsed JSON: 1 == 1.0 == true, and containers compare item by item. */
    fun pyEq(a: JsonElement, b: JsonElement): Boolean = when {
        a is JsonObject && b is JsonObject -> a.keys == b.keys && a.all { (k, v) -> pyEq(v, b.getValue(k)) }
        a is JsonArray && b is JsonArray -> a.size == b.size && a.indices.all { pyEq(a[it], b[it]) }
        a is JsonNull || b is JsonNull -> a is JsonNull && b is JsonNull
        a is JsonPrimitive && b is JsonPrimitive ->
            if (a.isString || b.isString) a.isString && b.isString && a.content == b.content
            else number(a) == number(b)
        else -> false
    }

    private fun number(p: JsonPrimitive): Double? =
        if (p.isString) null else p.booleanOrNull?.let { if (it) 1.0 else 0.0 } ?: p.doubleOrNull
}
