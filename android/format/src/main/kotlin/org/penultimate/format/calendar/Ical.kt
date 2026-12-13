package org.penultimate.format.calendar

import org.dmfs.rfc5545.DateTime
import org.dmfs.rfc5545.recur.RecurrenceRule
import java.time.Duration
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.ZoneOffset
import java.util.TimeZone

/** Another calendar's event on one day: shown, never saved (`io.calendars.OutsideEvent`). */
data class OutsideEvent(
    val uid: String,
    val day: LocalDate,
    val start: Int,
    val end: Int,
    val title: String,
    val location: String,
    val notes: String,
    val allDay: Boolean,
    val calendar: String = "",
    val calendarName: String = "",
    val colour: String = "",
)

/** An event's share of one day: minutes from midnight, or the whole day. */
data class Piece(val day: LocalDate, val start: Int, val end: Int, val allDay: Boolean)

/** Which calendar an event comes from, as `calendars.json` names it. */
data class CalendarRef(val uid: String, val name: String, val colour: String, val notebooks: List<String> = emptyList())

/**
 * An iCal feed read as the desktop reads it (`io.calendars.parse` + `expand`,
 * pinned by spec/fixtures/calendar_expand.json): repeats, their exceptions and
 * moved occurrences worked out, times turned into the phone's zone.
 */
class Ical private constructor(val name: String, private val events: List<VEvent>) {

    private sealed interface When
    private data class AllDay(val date: LocalDate) : When
    /** [zone] null: floating, the same wall time anywhere. */
    private data class Timed(val local: LocalDateTime, val zone: ZoneId?) : When

    private class VEvent(
        val uid: String, val start: When, val end: When?, val duration: Duration?, val durationDays: Long?,
        val rrule: String?, val exdates: List<When>, val rdates: List<When>, val recurrenceId: When?,
        val title: String, val location: String, val notes: String, val cancelled: Boolean,
    )

    /** Every occurrence from [first] up to [last] (not included), by day in [zone]. */
    fun expand(first: LocalDate, last: LocalDate, zone: ZoneId, calendar: CalendarRef = CalendarRef("", "", "")): Map<LocalDate, List<OutsideEvent>> {
        val from = first.minusDays(1)
        val until = last.plusDays(1)
        val moved = events.filter { it.recurrenceId != null }
        val days = HashMap<LocalDate, MutableList<OutsideEvent>>()
        fun add(e: VEvent, start: When) {
            if (e.cancelled) return
            val end: When = when {
                start is AllDay -> AllDay(start.date.plusDays(e.durationDays ?: span(e.start, e.end)))
                e.duration != null -> plus(start as Timed, e.duration)
                else -> plus(start as Timed, between(e.start, e.end ?: e.start))
            }
            val key = "${calendar.uid}/${e.uid}/${iso(start)}"
            for ((day, s, en, allDay) in pieces(start, end, zone)) {
                if (day < first || day >= last) continue
                days.getOrPut(day) { mutableListOf() } += OutsideEvent(
                    "$key/$day", day, s, en, e.title, e.location, e.notes, allDay, calendar.uid, calendar.name, calendar.colour,
                )
            }
        }
        for (e in events) {
            if (e.recurrenceId != null) {
                if (near(e.start, from, until)) add(e, e.start)
                continue
            }
            val replaced = moved.filter { it.uid == e.uid }.map { it.recurrenceId!! }
            for (start in occurrences(e, from, until)) {
                if (replaced.any { same(it, start) } || e.exdates.any { same(it, start) }) continue
                add(e, start)
            }
        }
        for (list in days.values) list.sortWith(compareBy<OutsideEvent>({ !it.allDay }, { it.start }, { it.end }, { it.title }))
        return days
    }

    private fun near(w: When, from: LocalDate, until: LocalDate): Boolean {
        val day = when (w) { is AllDay -> w.date; is Timed -> w.local.toLocalDate() }
        // A long event that began before the window still shows in it.
        return day <= until && day >= from.minusDays(366)
    }

    private fun occurrences(e: VEvent, from: LocalDate, until: LocalDate): List<When> {
        val rule = e.rrule ?: return (listOf(e.start) + e.rdates).filter { near(it, from, until) }
        val start = e.start
        val dt = when (start) {
            is AllDay -> DateTime(start.date.year, start.date.monthValue - 1, start.date.dayOfMonth)
            is Timed -> start.local.let {
                DateTime(start.zone?.let(TimeZone::getTimeZone), it.year, it.monthValue - 1, it.dayOfMonth, it.hour, it.minute, it.second)
            }
        }
        val iterator = runCatching { RecurrenceRule(until(rule, start), RecurrenceRule.RfcMode.RFC5545_LAX).iterator(dt) }.getOrNull()
            ?: return listOf(start)
        val out = ArrayList<When>()
        var guard = 0
        // A repeat that began long ago skips ahead to the window, less its own length.
        val length = if (start is AllDay) e.durationDays ?: span(start, e.end) else (e.duration ?: between(start, e.end ?: start)).toDays() + 1
        val earliest = from.minusDays(length + 1)
        runCatching { iterator.fastForward(earliest.atStartOfDay(ZoneOffset.UTC).toInstant().toEpochMilli()) }
        while (iterator.hasNext() && guard++ < 50_000) {
            val next = iterator.nextDateTime()
            val w: When = if (next.isAllDay) AllDay(LocalDate.of(next.year, next.month + 1, next.dayOfMonth))
            else Timed(LocalDateTime.of(next.year, next.month + 1, next.dayOfMonth, next.hours, next.minutes, next.seconds), (start as Timed).zone)
            val day = when (w) { is AllDay -> w.date; is Timed -> w.local.toLocalDate() }
            if (day > until) break
            if (day >= earliest) out += w
        }
        return out + e.rdates.filter { near(it, from, until) }
    }

    companion object {
        /** The feed in [text]. Throws [IllegalArgumentException] when it isn't an iCal file. */
        fun parse(text: String): Ical {
            val lines = unfold(text)
            require(lines.firstOrNull { it.isNotBlank() }?.uppercase() == "BEGIN:VCALENDAR") { "not an iCal file" }
            var name = ""
            var feedZone: ZoneId? = null
            val raw = ArrayList<List<Prop>>()
            var current: MutableList<Prop>? = null
            var depth = 0 // components inside an event (alarms) whose lines aren't the event's
            for (line in lines) {
                val p = prop(line) ?: continue
                when {
                    p.name == "BEGIN" && p.value.uppercase() == "VEVENT" -> { current = ArrayList(); depth = 0 }
                    p.name == "BEGIN" && current != null -> depth++
                    p.name == "END" && p.value.uppercase() == "VEVENT" -> { current?.let(raw::add); current = null }
                    p.name == "END" && current != null -> depth--
                    current != null && depth == 0 -> current += p
                    current == null && p.name == "X-WR-CALNAME" -> name = unescape(p.value).trim()
                    current == null && p.name == "X-WR-TIMEZONE" -> feedZone = zone(p.value.trim())
                }
            }
            return Ical(name, raw.mapNotNull { event(it, feedZone) })
        }

        private class Prop(val name: String, val params: Map<String, String>, val value: String)

        private fun unfold(text: String): List<String> {
            val out = ArrayList<String>()
            for (line in text.replace("\r\n", "\n").replace('\r', '\n').split('\n')) {
                if ((line.startsWith(" ") || line.startsWith("\t")) && out.isNotEmpty()) out[out.size - 1] += line.substring(1)
                else out += line
            }
            return out
        }

        private fun prop(line: String): Prop? {
            var quoted = false
            var colon = -1
            for ((i, c) in line.withIndex()) {
                if (c == '"') quoted = !quoted
                else if (c == ':' && !quoted) { colon = i; break }
            }
            if (colon <= 0) return null
            val head = line.substring(0, colon).split(';')
            val params = head.drop(1).mapNotNull { part ->
                val eq = part.indexOf('=')
                if (eq < 0) null else part.substring(0, eq).uppercase() to part.substring(eq + 1).trim('"')
            }.toMap()
            return Prop(head[0].uppercase(), params, line.substring(colon + 1))
        }

        private fun unescape(text: String): String {
            val out = StringBuilder()
            var i = 0
            while (i < text.length) {
                val c = text[i]
                if (c == '\\' && i + 1 < text.length) {
                    val n = text[i + 1]
                    out.append(if (n == 'n' || n == 'N') '\n' else n)
                    i += 2
                } else { out.append(c); i++ }
            }
            return out.toString()
        }

        private fun zone(id: String): ZoneId? = runCatching { ZoneId.of(id) }.getOrNull()

        /** One DATE or DATE-TIME value; floating ones take the feed's own zone when it names one. */
        private fun value(text: String, params: Map<String, String>, feedZone: ZoneId?): When? {
            val v = text.trim()
            return runCatching {
                if (params["VALUE"]?.uppercase() == "DATE" || v.length == 8) {
                    AllDay(LocalDate.of(v.substring(0, 4).toInt(), v.substring(4, 6).toInt(), v.substring(6, 8).toInt()))
                } else {
                    val local = LocalDateTime.of(
                        v.substring(0, 4).toInt(), v.substring(4, 6).toInt(), v.substring(6, 8).toInt(),
                        v.substring(9, 11).toInt(), v.substring(11, 13).toInt(), v.substring(13, 15).toInt(),
                    )
                    when {
                        v.endsWith("Z") -> Timed(local, ZoneOffset.UTC)
                        params["TZID"] != null -> Timed(local, zone(params["TZID"]!!) ?: feedZone)
                        else -> Timed(local, feedZone)
                    }
                }
            }.getOrNull()
        }

        private fun event(props: List<Prop>, feedZone: ZoneId?): VEvent? {
            fun first(name: String) = props.firstOrNull { it.name == name }
            fun text(name: String) = first(name)?.let { unescape(it.value).trim() } ?: ""
            fun values(name: String) = props.filter { it.name == name }.flatMap { p ->
                p.value.split(',').mapNotNull { value(it, p.params, feedZone) }
            }
            val start = first("DTSTART")?.let { value(it.value, it.params, feedZone) } ?: return null
            val end = first("DTEND")?.let { value(it.value, it.params, feedZone) }
            val dur = first("DURATION")?.value?.trim()
            return VEvent(
                uid = text("UID"),
                start = start,
                end = end,
                duration = dur?.let(::duration),
                durationDays = dur?.let(::duration)?.let { if (start is AllDay) maxOf(1, it.toDays()) else null },
                rrule = first("RRULE")?.value?.trim(),
                exdates = values("EXDATE"),
                rdates = values("RDATE"),
                recurrenceId = first("RECURRENCE-ID")?.let { value(it.value, it.params, feedZone) },
                title = text("SUMMARY").ifEmpty { "(No title)" },
                location = text("LOCATION"),
                notes = text("DESCRIPTION").take(4000),
                cancelled = text("STATUS").uppercase() == "CANCELLED",
            )
        }

        /**
         * [rule] with its UNTIL the kind of value its start is, as RFC 5545 asks
         * and feeds often don't do: a date for an all-day start, UTC for a zoned one.
         */
        private fun until(rule: String, start: When): String = Regex("""UNTIL=([0-9TZ]+)""", RegexOption.IGNORE_CASE).replace(rule) { m ->
            val v = m.groupValues[1].uppercase()
            val fixed = when {
                start is AllDay -> v.take(8)
                start is Timed && start.zone == null -> v.take(8) + (if (v.length >= 15) v.substring(8, 15) else "T235959")
                start is Timed && v.endsWith("Z") -> v
                start is Timed -> {
                    val local = if (v.length >= 15) LocalDateTime.of(v.substring(0, 4).toInt(), v.substring(4, 6).toInt(), v.substring(6, 8).toInt(),
                        v.substring(9, 11).toInt(), v.substring(11, 13).toInt(), v.substring(13, 15).toInt())
                    else LocalDate.of(v.substring(0, 4).toInt(), v.substring(4, 6).toInt(), v.substring(6, 8).toInt()).atTime(23, 59, 59)
                    local.atZone(start.zone).withZoneSameInstant(ZoneOffset.UTC).toLocalDateTime().let {
                        "%04d%02d%02dT%02d%02d%02dZ".format(it.year, it.monthValue, it.dayOfMonth, it.hour, it.minute, it.second)
                    }
                }
                else -> v
            }
            "UNTIL=$fixed"
        }

        /** An RFC 5545 duration: "PT1H30M", "P1D", "P2W". */
        private fun duration(text: String): Duration? {
            val m = Regex("""([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?""").matchEntire(text) ?: return null
            fun n(i: Int) = m.groupValues[i].toLongOrNull() ?: 0L
            val d = Duration.ofDays(n(2) * 7 + n(3)).plusHours(n(4)).plusMinutes(n(5)).plusSeconds(n(6))
            return if (m.groupValues[1] == "-") d.negated() else d
        }

        private fun span(start: When, end: When?): Long =
            if (start is AllDay && end is AllDay) maxOf(1L, java.time.temporal.ChronoUnit.DAYS.between(start.date, end.date)) else 1L

        private fun between(a: When, b: When): Duration = if (a is Timed && b is Timed) {
            if (a.zone != null && b.zone != null) Duration.between(a.local.atZone(a.zone), b.local.atZone(b.zone))
            else Duration.between(a.local, b.local)
        } else Duration.ZERO

        private fun plus(start: Timed, d: Duration): Timed = Timed(start.local.plus(d), start.zone)

        private fun same(a: When, b: When): Boolean = when {
            a is AllDay && b is AllDay -> a.date == b.date
            a is Timed && b is Timed && a.zone != null && b.zone != null -> a.local.atZone(a.zone).toInstant() == b.local.atZone(b.zone).toInstant()
            a is Timed && b is Timed -> a.local == b.local
            a is AllDay && b is Timed -> a.date == b.local.toLocalDate()
            else -> false
        }

        private fun iso(w: When) = when (w) { is AllDay -> w.date.toString(); is Timed -> "${w.local}${w.zone ?: ""}" }

        private fun local(w: Timed, zone: ZoneId): LocalDateTime =
            if (w.zone == null) w.local else w.local.atZone(w.zone).withZoneSameInstant(zone).toLocalDateTime()

        /** Each day the event is on, as `io.calendars._pieces` cuts it. */
        private fun pieces(start: When, end: When, zone: ZoneId): List<Piece> =
            if (start is AllDay) allDay(start.date, (end as? AllDay)?.date ?: start.date.plusDays(1))
            else timed(local(start as Timed, zone), local(end as Timed, zone))

        /** An all-day event from [first] to [last] (not included), a piece a day. */
        fun allDay(first: LocalDate, last: LocalDate): List<Piece> {
            val count = maxOf(1L, java.time.temporal.ChronoUnit.DAYS.between(first, last))
            return (0 until count).map { Piece(first.plusDays(it), 0, 1440, true) }
        }

        /**
         * A timed event between two local times, a piece a day: a day or more
         * goes in the all-day strip, past midnight it is split in two.
         */
        fun timed(start: LocalDateTime, end: LocalDateTime): List<Piece> {
            val s = start
            val e = maxOf(end, s)
            if (Duration.between(s, e) >= Duration.ofDays(1)) {
                val last = e.minusNanos(1000).toLocalDate()
                val count = java.time.temporal.ChronoUnit.DAYS.between(s.toLocalDate(), last) + 1
                return (0 until count).map { Piece(s.toLocalDate().plusDays(it), 0, 1440, true) }
            }
            fun minutes(t: LocalDateTime) = t.hour * 60 + t.minute
            return when {
                e.toLocalDate() == s.toLocalDate() -> listOf(Piece(s.toLocalDate(), minutes(s), minutes(e), false))
                minutes(e) == 0 -> listOf(Piece(s.toLocalDate(), minutes(s), 1440, false))
                else -> listOf(Piece(s.toLocalDate(), minutes(s), 1440, false), Piece(e.toLocalDate(), 0, minutes(e), false))
            }
        }
    }
}
