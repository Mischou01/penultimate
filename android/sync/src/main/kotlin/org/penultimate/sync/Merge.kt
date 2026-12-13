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
 * `src/io/agenda.py:merge` for agenda.json (spec/format.md §13), and
 * `src/io/page_merge.py` for a page ([page]).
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
    fun agenda(base: JsonObject?, ours: JsonObject, theirs: JsonObject) = listsByUid(base, ours, theirs, listOf("todos", "events"))

    /** calendars.json, as `src/io/calendars.py:merge` does it: no base needed (removals are recorded). */
    fun calendars(@Suppress("UNUSED_PARAMETER") base: JsonObject?, ours: JsonObject, theirs: JsonObject) =
        org.penultimate.format.model.Calendars.combine(ours, theirs)

    private fun listsByUid(base: JsonObject?, ours: JsonObject, theirs: JsonObject, keys: List<String>): JsonObject {
        val out = LinkedHashMap<String, JsonElement>(ours)
        for (key in keys) {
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

    private class Clash : Exception()

    private val ITEM_LISTS = setOf("strokes", "text_boxes", "media_items", "frames")
    private val SET_LISTS = setOf("tags", "links")
    private val CONTENT = listOf("strokes", "text_boxes", "media_items", "frames", "presentation_minutes")

    /** A merged page, and whose edits lost a clash in it: "ours" and/or "theirs". */
    data class Merged(val page: JsonObject, val overruled: Set<String>)

    /**
     * A page changed on both sides folded together over [base], item by item
     * by uid, as `src/io/page_merge.py:merge_page` does it. A clash is settled:
     * an edit beats an erase, and two edits go to the newer one (the item's own
     * `modified_at`, else the page edited last, a tie to ours). Null only when
     * the items can't be lined up (a missing or repeated uid).
     */
    fun page(base: JsonObject, ours: JsonObject, theirs: JsonObject): Merged? = try {
        val pick = Picker(ours, theirs)
        val merged = LinkedHashMap<String, JsonElement>()
        for (key in ours.keys + theirs.keys.filter { it !in ours }) {
            val b = base[key]
            val o = ours[key]
            val t = theirs[key]
            val value = when {
                key == "modified_at" && plainNumber(o) && plainNumber(t) ->
                    if (number(t as JsonPrimitive)!! > number(o as JsonPrimitive)!!) t else o
                // Who edited it last: the page edited last says.
                key == "edited_on" && o != null && t != null -> if (pick.newer == THEIRS) t else o
                key in ITEM_LISTS && o is JsonArray && t is JsonArray -> mergeItems(b as? JsonArray ?: JsonArray(emptyList()), o, t, pick)
                key in SET_LISTS && o is JsonArray && t is JsonArray -> mergeSet(b as? JsonArray ?: JsonArray(emptyList()), o, t)
                else -> pick(b, o, t)
            }
            if (value != null) merged[key] = value
        }
        // Content last, so a header-only read still works.
        val tail = CONTENT.filter { it in merged }.associateWith { merged.remove(it)!! }
        Merged(JsonObject(merged + tail), pick.overruled.toSet())
    } catch (e: Clash) {
        null
    }

    private const val OURS = "ours"
    private const val THEIRS = "theirs"

    private fun plainNumber(e: JsonElement?) = e is JsonPrimitive && !e.isString && e.booleanOrNull == null && e.doubleOrNull != null

    private fun stamp(page: JsonObject): Double = page["modified_at"].takeIf(::plainNumber)?.let { number(it as JsonPrimitive) } ?: 0.0

    private fun same(a: JsonElement?, b: JsonElement?) = if (a == null || b == null) a == null && b == null else pyEq(a, b)

    /** Decides each value; null is "not there". */
    private class Picker(ours: JsonObject, theirs: JsonObject) {
        val newer = if (stamp(theirs) > stamp(ours)) THEIRS else OURS
        val overruled = mutableSetOf<String>()

        operator fun invoke(base: JsonElement?, ours: JsonElement?, theirs: JsonElement?): JsonElement? {
            if (same(ours, theirs) || same(theirs, base)) return ours
            if (same(ours, base)) return theirs
            val winner = when {
                ours == null -> THEIRS // an edit beats an erase
                theirs == null -> OURS
                else -> newerItem(ours, theirs) ?: newer
            }
            overruled += if (winner == THEIRS) OURS else THEIRS
            return if (winner == THEIRS) theirs else ours
        }

        private fun newerItem(ours: JsonElement, theirs: JsonElement): String? {
            if (ours !is JsonObject || theirs !is JsonObject) return null
            val o = ours["modified_at"]
            val t = theirs["modified_at"]
            if (!plainNumber(o) || !plainNumber(t)) return null
            val on = number(o as JsonPrimitive)!!
            val tn = number(t as JsonPrimitive)!!
            return if (on == tn) null else if (tn > on) THEIRS else OURS
        }
    }

    private fun mergeSet(base: JsonArray, ours: JsonArray, theirs: JsonArray): JsonArray {
        val gone = base.filter { !theirs.has(it) }
        val merged = ours.filterTo(mutableListOf()) { !gone.has(it) }
        for (value in theirs) if (!merged.has(value) && !base.has(value) && !ours.has(value)) merged += value
        return JsonArray(merged)
    }

    private fun byUid(items: JsonArray): LinkedHashMap<String, JsonObject> {
        val found = LinkedHashMap<String, JsonObject>()
        for (item in items) {
            val uid = ((item as? JsonObject)?.get("uid") as? JsonPrimitive)?.takeIf { it.isString }?.content
            if (uid == null || uid in found) throw Clash() // not ours to line up
            found[uid] = item
        }
        return found
    }

    private fun mergeItems(base: JsonArray, ours: JsonArray, theirs: JsonArray, pick: Picker): JsonArray {
        val was = byUid(base)
        val mine = byUid(ours)
        val other = byUid(theirs)
        val kept = HashMap<String, JsonElement>()
        for (uid in (was.keys + mine.keys + other.keys).distinct()) pick(was[uid], mine[uid], other[uid])?.let { kept[uid] = it }
        val baseOrder = was.keys.filter { it in kept }
        val ourOrder = mine.keys.filter { it in kept }
        val theirOrder = other.keys.filter { it in kept }
        // Whoever rearranged what both held sets the order; the other side's
        // new items go in after what they followed there.
        val common = baseOrder.filter { it in mine && it in other }
        val (winner, loser) = if (ourOrder.filter { it in common } == common) theirOrder to ourOrder else ourOrder to theirOrder
        val merged = winner.toMutableList()
        for (uid in loser.filter { it !in winner }) {
            var at = 0
            for (before in loser.subList(0, loser.indexOf(uid))) {
                val i = merged.indexOf(before)
                if (i >= 0) at = i + 1
            }
            merged.add(at, uid)
        }
        return JsonArray(merged.map { kept.getValue(it) })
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
