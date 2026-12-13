package org.penultimate.format.model

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.calendar.CalendarRef
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import org.penultimate.format.json.fields

/**
 * The list of other calendars, as the desktop's `io.calendars` writes it: the
 * app's, kept on each device, and carried by every notebook as
 * `calendars.json` so it reaches the other devices. Never a link: each device
 * keeps those itself. A calendar shows in every notebook unless limited to
 * some (`notebooks`). Kept as the objects the file holds, so a field a newer
 * app wrote survives an edit here.
 */
class Calendars private constructor(private val json: JsonObject) {
    val accounts: List<JsonObject> get() = (json["accounts"] as? JsonArray).orEmpty().filterIsInstance<JsonObject>()
    /** Account uid → when it was removed, so an older copy can't bring it back. */
    val removed: JsonObject get() = json["removed"] as? JsonObject ?: JsonObject(emptyMap())
    /** The notebooks the list has been in: uid → {"title", "edited"}. */
    val notebooks: JsonObject get() = json["notebooks"] as? JsonObject ?: JsonObject(emptyMap())

    private fun with(accounts: List<JsonObject> = this.accounts, removed: JsonObject = this.removed, notebooks: JsonObject = this.notebooks) =
        Calendars(JsonObject(LinkedHashMap(json).apply {
            put("accounts", JsonArray(accounts))
            put("removed", removed)
            put("notebooks", notebooks)
        }))

    /** (account uid, its kind, the calendar) for every calendar in the list. */
    fun all(): List<Triple<String, String, CalendarRef>> = accounts.flatMap { a ->
        val uid = Py.string(a["uid"]) ?: return@flatMap emptyList()
        val kind = Py.string(a["kind"]) ?: "ical"
        (a["calendars"] as? JsonArray).orEmpty().mapNotNull { c ->
            c as? JsonObject ?: return@mapNotNull null
            Triple(uid, kind, CalendarRef(Py.string(c["uid"]) ?: return@mapNotNull null, Py.string(c["name"]) ?: "", Py.string(c["colour"]) ?: PALETTE[0],
                (c["notebooks"] as? JsonArray).orEmpty().mapNotNull { Py.string(it) }))
        }
    }

    /** The notebooks the list knows, as (uid, title), by title. */
    fun knownNotebooks(): List<Pair<String, String>> = notebooks.mapNotNull { (uid, n) ->
        uid to (Py.string((n as? JsonObject)?.get("title")) ?: return@mapNotNull null)
    }.sortedBy { it.second.lowercase() }

    /** The list is in this notebook: know it by its title. */
    fun met(notebook: String, title: String, now: Double): Calendars {
        val known = notebooks[notebook] as? JsonObject
        if (notebook.isEmpty() || (known != null && Py.string(known["title"]) == title)) return this
        return with(notebooks = JsonObject(LinkedHashMap(notebooks).apply {
            put(notebook, fields { this["title"] = Py.str(title); this["edited"] = Py.float(now) })
        }.toSortedMap()))
    }

    /** A new iCal calendar: one account holding one calendar, both called [uid]. */
    fun addIcal(name: String, uid: String, now: Double): Calendars {
        val used = all().map { it.third.colour }.toSet()
        val colour = PALETTE.firstOrNull { it !in used } ?: PALETTE[used.size % PALETTE.size]
        val account = fields {
            this["uid"] = Py.str(uid)
            this["kind"] = Py.str("ical")
            this["edited"] = Py.float(now)
            this["calendars"] = JsonArray(listOf(fields {
                this["uid"] = Py.str(uid)
                this["name"] = Py.str(name)
                this["colour"] = Py.str(colour)
            }))
        }
        return with(accounts = accounts + account)
    }

    /** Renames or recolours a calendar, or limits it to [notebooks] (empty: all of them). */
    fun change(calendarUid: String, now: Double, name: String? = null, colour: String? = null, notebooks: List<String>? = null) = with(accounts = accounts.map { a ->
        val cals = (a["calendars"] as? JsonArray).orEmpty()
        if (cals.none { (it as? JsonObject)?.let { c -> Py.string(c["uid"]) } == calendarUid }) a
        else fields {
            putAll(a)
            this["edited"] = Py.float(now)
            this["calendars"] = JsonArray(cals.map { c ->
                c as JsonObject
                if (Py.string(c["uid"]) != calendarUid) c
                else fields {
                    putAll(if (notebooks == null) c else JsonObject(c - "notebooks"))
                    name?.let { this["name"] = Py.str(it) }
                    colour?.let { this["colour"] = Py.str(it) }
                    if (!notebooks.isNullOrEmpty()) this["notebooks"] = JsonArray(notebooks.map { Py.str(it) })
                }
            })
        }
    })

    fun removeAccount(uid: String, now: Double) = with(
        accounts = accounts.filter { Py.string(it["uid"]) != uid },
        removed = JsonObject(LinkedHashMap(removed).apply { put(uid, Py.float(now)) }.toSortedMap()),
    )

    /** As the desktop writes it: `Calendars.to_dict`, indent 1. */
    fun toJson(): JsonObject = fields {
        this["version"] = Py.int(1)
        this["accounts"] = JsonArray(accounts.map { a ->
            fields {
                // Unknown fields first, as `_account_dict` puts them.
                for ((k, v) in a) if (k !in KNOWN) this[k] = v
                for (k in KNOWN) a[k]?.let { this[k] = it }
            }
        })
        this["removed"] = JsonObject(removed.toSortedMap())
        this["notebooks"] = JsonObject(notebooks.toSortedMap())
    }

    fun text(): String = PyJson.indented(toJson(), 1)

    companion object {
        const val FILE_NAME = "calendars.json"

        /** `io.calendars.COLOURS`: a calendar's colour unless one is chosen. */
        val COLOURS = linkedMapOf(
            "#d9774b" to "Terracotta", "#5f9e6e" to "Sage", "#a066b0" to "Plum", "#c9a227" to "Ochre",
            "#3f9c9c" to "Teal", "#d0627f" to "Rose", "#7489c4" to "Periwinkle", "#8c7a5b" to "Taupe",
        )
        val PALETTE = COLOURS.keys.toList()

        private val KNOWN = listOf("uid", "kind", "edited", "calendars")

        val EMPTY = Calendars(JsonObject(emptyMap()))

        /** The list in [text]; empty when it can't be read. */
        fun parse(text: String?): Calendars = runCatching {
            Calendars(PyJson.parse(text ?: return EMPTY) as JsonObject)
        }.getOrDefault(EMPTY)

        /** Whether [calendar] shows in [notebook]: it isn't limited, or limited to it among others. */
        fun showsIn(calendar: CalendarRef, notebook: String) = calendar.notebooks.isEmpty() || notebook in calendar.notebooks

        /**
         * Two copies of the list as one, as `io.calendars.combine`: what either
         * has, the later edit of what both have, and nothing either removed. No
         * common base is needed, so copies may meet in any order.
         */
        fun combine(ours: JsonObject, theirs: JsonObject): JsonObject {
            fun edited(o: JsonElement?) = Py.toFloat((o as? JsonObject)?.get("edited")) ?: 0.0
            fun later(a: Map<String, JsonElement>, b: Map<String, JsonElement>): LinkedHashMap<String, JsonElement> {
                val out = LinkedHashMap(a)
                for ((k, v) in b) out[k] = a[k]?.takeIf { edited(it) >= edited(v) } ?: v
                return out
            }
            val removed = LinkedHashMap<String, JsonElement>((ours["removed"] as? JsonObject).orEmpty())
            for ((uid, w) in (theirs["removed"] as? JsonObject).orEmpty())
                removed[uid] = Py.float(maxOf(Py.toFloat(w) ?: 0.0, Py.toFloat(removed[uid]) ?: 0.0))
            fun byUid(o: JsonObject) = (o["accounts"] as? JsonArray).orEmpty().filterIsInstance<JsonObject>()
                .associateByTo(LinkedHashMap<String, JsonElement>()) { Py.string(it["uid"]) ?: "" }
            val accounts = later(byUid(ours), byUid(theirs))
            val out = LinkedHashMap<String, JsonElement>(ours)
            for ((k, v) in theirs) if (k !in ours) out[k] = v
            out["accounts"] = JsonArray(accounts.filterKeys { it !in removed }.values.toList())
            out["removed"] = JsonObject(removed.toSortedMap())
            out["notebooks"] = JsonObject(later((ours["notebooks"] as? JsonObject).orEmpty(), (theirs["notebooks"] as? JsonObject).orEmpty()).toSortedMap())
            return JsonObject(out)
        }

        fun combine(ours: Calendars, theirs: Calendars) = Calendars(combine(ours.json, theirs.json))
    }
}
