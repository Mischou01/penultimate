package org.penultimate.format.model

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.json.Fields
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import org.penultimate.format.json.fields
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId

/**
 * `agenda.json` (§11): to-dos and events, each kept as the object the desktop
 * would write. Written as of a day: what is past by then is left out.
 */
class Agenda private constructor(val todos: List<JsonObject>, val events: List<JsonObject>) {

    /** To-dos shown on [today]: open ones and those ticked today, by rank. */
    fun visibleTodos(today: LocalDate, zone: ZoneId = ZoneId.systemDefault()): List<JsonObject> = visible(todos, today, zone)

    /** The open to-dos written down at [since] (seconds) or before, by rank. */
    fun waitingTodos(since: Double): List<JsonObject> = todos
        .filter { (Py.toFloat(it["done_at"]) ?: 0.0) == 0.0 && (Py.toFloat(it["created"]) ?: 0.0) <= since }
        .sortedBy { Py.toFloat(it["rank"]) ?: 0.0 }

    /** Events on [day], by start time (`Event.occurs_on`). */
    fun eventsOn(day: LocalDate): List<JsonObject> = events.filter { occursOn(it, day) }
        .sortedBy { Py.toInt(it["start"]) ?: 0L }

    private fun occursOn(e: JsonObject, day: LocalDate): Boolean {
        val first = Py.string(e["day"])?.let { runCatching { LocalDate.parse(it) }.getOrNull() } ?: return false
        val repeat = Py.string(e["repeat"])
        if (repeat !in REPEATS) return day == first
        if ((e["skip"] as? JsonArray).orEmpty().any { Py.string(it) == day.toString() }) return false
        if (day < first) return false
        val every = maxOf(1L, Py.toInt(e["every"]) ?: 1L)
        return when (repeat) {
            "day", "week" -> java.time.temporal.ChronoUnit.DAYS.between(first, day) % (every * if (repeat == "week") 7 else 1) == 0L
            "month" -> {
                val months = (day.year - first.year) * 12L + day.monthValue - first.monthValue
                day.dayOfMonth == first.dayOfMonth && months % every == 0L
            }
            else -> day.monthValue == first.monthValue && day.dayOfMonth == first.dayOfMonth && (day.year - first.year) % every == 0L
        }
    }

    // ── Editing, as the desktop's `Agenda` does it: each edit stamps `edited`,
    // which is what lets the later of two edits win a merge. [now] is seconds.

    /** A new open to-do at the top of the list. */
    fun addTodo(text: String, uid: String, now: Double): Agenda {
        val rank = (todos.minOfOrNull { Py.toFloat(it["rank"]) ?: 0.0 } ?: 0.0) - 1.0
        val todo = fields {
            this["text"] = Py.str(text)
            this["done_at"] = Py.float(0.0)
            this["uid"] = Py.str(uid)
            this["edited"] = Py.float(now)
            this["rank"] = Py.float(rank)
            this["created"] = Py.float(now)
        }
        return Agenda(todos + todo, events)
    }

    fun setDone(uid: String, done: Boolean, now: Double) = swap(uid, now, "done_at" to Py.float(if (done) now else 0.0))

    fun renameTodo(uid: String, text: String, now: Double) = swap(uid, now, "text" to Py.str(text))

    fun removeTodo(uid: String) = Agenda(todos.filter { Py.string(it["uid"]) != uid }, events)

    /**
     * [uid] just above [before], or at the end with null (`Agenda.move_todo`):
     * only the moved one's rank changes, as the middle of its new neighbours'.
     * Ranks that tie (older files have none) are spread out first, without
     * stamping them, so only the moved one wins a merge.
     */
    fun moveTodo(uid: String, before: String?, today: LocalDate, now: Double, zone: ZoneId = ZoneId.systemDefault()): Agenda {
        fun rank(t: JsonObject) = Py.toFloat(t["rank"]) ?: 0.0
        fun uidOf(t: JsonObject) = Py.string(t["uid"])
        var all = todos
        if (all.map(::rank).toSet().size < all.size) {
            val spread = visible(all, today, zone).withIndex().associate { (i, t) -> uidOf(t) to i.toDouble() }
            all = all.map { t -> spread[uidOf(t)]?.let { r -> fields { putAll(t); this["rank"] = Py.float(r) } } ?: t }
        }
        val order = visible(all, today, zone).filter { uidOf(it) != uid }
        val at = order.indexOfFirst { uidOf(it) == before }.let { if (it < 0) order.size else it }
        val above = order.getOrNull(at - 1)?.let(::rank)
        val below = order.getOrNull(at)?.let(::rank)
        val moved = Agenda(all, events)
        val rank = when {
            above == null && below == null -> return moved
            above == null -> below!! - 1.0
            below == null -> above + 1.0
            else -> (above + below) / 2
        }
        return moved.swap(uid, now, "rank" to Py.float(rank))
    }

    /** A one-off event on [day] (`Agenda.add_event`). */
    fun addEvent(start: Int, end: Int, title: String, day: LocalDate, uid: String, now: Double): Agenda {
        val event = fields {
            this["day"] = Py.str(day.toString())
            this["start"] = Py.int(start.toLong())
            this["end"] = Py.int(end.toLong())
            this["title"] = Py.str(title)
            this["uid"] = Py.str(uid)
            this["edited"] = Py.float(now)
            this["location"] = Py.str("")
            this["notes"] = Py.str("")
            this["repeat"] = Py.str("")
            this["every"] = Py.int(1)
            this["skip"] = JsonArray(emptyList())
        }
        return Agenda(todos, events + event)
    }

    /** Changes some of an event's fields and stamps it (`Agenda.update_event`). */
    fun updateEvent(uid: String, now: Double, changes: Map<String, JsonElement>) = Agenda(
        todos,
        events.map { e ->
            if (Py.string(e["uid"]) != uid) e
            else fields { putAll(e); putAll(changes); this["edited"] = Py.float(now) }
        },
    )

    fun removeEvent(uid: String) = Agenda(todos, events.filter { Py.string(it["uid"]) != uid })

    /** Leaves [day] out of a repeating event; a one-off goes altogether (`Agenda.skip_day`). */
    fun skipDay(uid: String, day: LocalDate, now: Double): Agenda {
        val event = events.firstOrNull { Py.string(it["uid"]) == uid } ?: return this
        if (Py.string(event["repeat"]) !in REPEATS) return removeEvent(uid)
        val skip = (event["skip"] as? JsonArray).orEmpty() + Py.str(day.toString())
        return updateEvent(uid, now, mapOf("skip" to JsonArray(skip)))
    }

    private fun swap(uid: String, now: Double, change: Pair<String, JsonElement>) = Agenda(
        todos.map { t ->
            if (Py.string(t["uid"]) != uid) t
            else fields { putAll(t); this[change.first] = change.second; this["edited"] = Py.float(now) }
        },
        events,
    )

    /** The file the desktop would write for this agenda on [today]: indent 1, no newline at the end. */
    fun text(today: LocalDate, zone: ZoneId = ZoneId.systemDefault()): String = PyJson.indented(toJson(today, zone), 1)

    private fun visible(list: List<JsonObject>, today: LocalDate, zone: ZoneId) = list.filter { todo ->
        val done = Py.toFloat(todo["done_at"]) ?: 0.0
        done == 0.0 || dayOf(done, zone) >= today
    }.sortedBy { Py.toFloat(it["rank"]) ?: 0.0 } // stable: unranked keep the file's order

    /** What the desktop writes for this agenda on [today]. */
    fun toJson(today: LocalDate, zone: ZoneId = ZoneId.systemDefault()): JsonObject {
        val iso = today.toString()
        val visible = visible(todos, today, zone)
        val kept = events.filter { e ->
            (Py.string(e["day"]) ?: "") >= iso || Py.string(e["repeat"]) in REPEATS
        }.map { e ->
            fields {
                putAll(e)
                this["skip"] = JsonArray((e["skip"] as? JsonArray).orEmpty().filter { (Py.string(it) ?: "") >= iso })
            }
        }
        return fields {
            this["version"] = Py.int(1)
            this["todos"] = JsonArray(visible)
            this["events"] = JsonArray(kept)
        }
    }

    companion object {
        val REPEATS = setOf("day", "week", "month", "year")
        private val EMPTY = Agenda(emptyList(), emptyList())

        private val TODO_DEFAULTS: List<Pair<String, (Fields) -> JsonElement?>> = listOf(
            "text" to { null },
            "done_at" to { Py.float(0.0) },
            "uid" to { Py.str(java.util.UUID.randomUUID().toString().replace("-", "")) },
            "edited" to { Py.float(System.currentTimeMillis() / 1000.0) },
            "rank" to { Py.float(0.0) },
            "created" to { it["edited"] }, // from before it was kept
        )
        private val EVENT_DEFAULTS: List<Pair<String, (Fields) -> JsonElement?>> = listOf(
            "day" to { null },
            "start" to { null },
            "end" to { null },
            "title" to { null },
            "uid" to { Py.str(java.util.UUID.randomUUID().toString().replace("-", "")) },
            "edited" to { Py.float(System.currentTimeMillis() / 1000.0) },
            "location" to { Py.str("") },
            "notes" to { Py.str("") },
            "repeat" to { Py.str("") },
            "every" to { Py.int(1) },
            "skip" to { JsonArray(emptyList()) },
        )

        /** Like the desktop, a malformed file reads as an empty agenda. */
        fun read(d: JsonObject?): Agenda = d?.let(::parse) ?: EMPTY

        /** Null for a malformed agenda: a writer must not save an empty list over it. */
        fun parse(d: JsonObject): Agenda? = try {
            Agenda(items(d["todos"], TODO_DEFAULTS), items(d["events"], EVENT_DEFAULTS))
        } catch (e: FormatException) {
            null
        }

        /** Known fields only, in dataclass order; a missing required one fails the file. */
        private fun items(value: JsonElement?, shape: List<Pair<String, (Fields) -> JsonElement?>>): List<JsonObject> {
            if (!Py.truthy(value)) return emptyList()
            val list = value as? JsonArray ?: throw FormatException("agenda list is not a list")
            return list.map { item ->
                val o = item as? JsonObject ?: throw FormatException("agenda item is not an object")
                fields {
                    for ((key, default) in shape) {
                        this[key] = o[key] ?: default(this) ?: throw FormatException("agenda item without $key")
                    }
                }
            }
        }

        private fun dayOf(seconds: Double, zone: ZoneId): LocalDate =
            Instant.ofEpochMilli((seconds * 1000).toLong()).atZone(zone).toLocalDate()
    }
}
