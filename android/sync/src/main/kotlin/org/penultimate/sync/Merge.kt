package org.penultimate.sync

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.doubleOrNull

/**
 * The two merges of a file changed on both sides, as the desktop does them:
 * `src/io/sync.py:merge_metadata` for workspace.json and section.json, and
 * `src/io/agenda.py:merge` for agenda.json (spec/format.md §13).
 */
object Merge {
    /**
     * A field still as in [base] takes [theirs]; a field we changed is ours.
     * Lists are woven: what the other side added lands after its nearest
     * neighbour, and what we deleted stays deleted. Unknown keys are kept.
     */
    fun metadata(base: JsonObject?, ours: JsonObject, theirs: JsonElement?): JsonObject {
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

    /**
     * Per list, by uid. Gone from one side but in the base means removed there,
     * and stays removed; on both sides, the later edit wins (ours on a tie); new
     * on either side, it is kept. The order is ours, with theirs' new items after.
     */
    fun agenda(base: JsonObject?, ours: JsonObject, theirs: JsonObject): JsonObject {
        val out = LinkedHashMap<String, JsonElement>(ours)
        for (key in listOf("todos", "events")) {
            val baseIds = items(base, key).mapTo(HashSet()) { it["uid"] }
            val mine = items(ours, key).associateByTo(LinkedHashMap()) { it["uid"] }
            val other = items(theirs, key).associateByTo(LinkedHashMap()) { it["uid"] }
            val merged = mutableListOf<JsonElement>()
            for ((uid, item) in mine) {
                val alt = other[uid]
                if (alt != null) merged += if (edited(alt) > edited(item)) alt else item
                else if (uid !in baseIds) merged += item
            }
            for ((uid, item) in other) if (uid !in mine && uid !in baseIds) merged += item
            out[key] = JsonArray(merged)
        }
        return JsonObject(out)
    }

    private fun items(obj: JsonObject?, key: String) = (obj?.get(key) as? JsonArray).orEmpty().filterIsInstance<JsonObject>()

    private fun edited(item: JsonObject) = (item["edited"] as? JsonPrimitive)?.let(::number) ?: 0.0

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
