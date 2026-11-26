package org.penultimate.format.model

/**
 * What a typed event means, as the desktop reads it (`io/agenda.py`
 * `parse_event`, `parse_clock`): "14:30 Mathe", "Gym 9-10:15", "Call at 3pm".
 * Pinned to the desktop by `spec/fixtures/agenda_parse.json`.
 */
object EventText {
    data class Parsed(val start: Int, val end: Int, val title: String)

    private const val DAY = 24 * 60
    // Python's \d and \s on a str pattern are Unicode-wide. Spelled out,
    // since Android's ICU regex rejects Java's (?U) flag.
    private val flags = setOf(RegexOption.IGNORE_CASE)
    private const val S = """[\t\n\x0B\f\r\x1C-\x1F \x85\xA0\u1680\u2000-\u200A\u2028\u2029\u202F\u205F\u3000]"""
    private const val TIME = """(\p{Nd}{1,2})(?:[:.h](\p{Nd}{2}))?$S*(am|pm)?"""
    private val RANGE = Regex("""$TIME$S*(?:-|–|—|to)$S*$TIME""", flags)
    private val SINGLE = Regex(TIME, flags)
    private val SPACE = Regex("""$S+""")

    private fun minutes(hour: String, minute: String?, meridiem: String?): Int? {
        var h = hour.toInt()
        val m = minute?.takeIf { it.isNotEmpty() }?.toInt() ?: 0
        if (!meridiem.isNullOrEmpty()) {
            if (h !in 1..12) return null
            h = h % 12 + if (meridiem.lowercase() == "pm") 12 else 0
        }
        if (h > 24 || m > 59 || (h == 24 && m != 0)) return null
        return h * 60 + m
    }

    private fun MatchResult.minutesAt(first: Int) =
        minutes(groupValues[first], groups[first + 1]?.value, groups[first + 2]?.value)

    /** Minutes after midnight for one time of day ("14:30", "9", "2:30pm"), or null. */
    fun clock(text: String): Int? = SINGLE.matchEntire(text.trim())?.minutesAt(1)

    /** [text] as a whole is a time or a range of them: "14:30", "9-10:15", "3pm". */
    private fun span(text: String): Pair<Int, Int>? {
        val t = text.trim()
        RANGE.matchEntire(t)?.let { m ->
            val start = m.minutesAt(1) ?: return null
            val end = m.minutesAt(4) ?: return null
            return start to if (end > start) end else minOf(start + 60, DAY)
        }
        val m = SINGLE.matchEntire(t) ?: return null
        // A bare number is too likely to be part of the title ("3 chapters").
        if (m.groups[2] == null && m.groups[3] == null) return null
        val start = m.minutesAt(1) ?: return null
        return start to minOf(start + 60, DAY)
    }

    /**
     * (start, end, title) from what was typed, or null when there is no title.
     * A time or range may lead or trail the title; without one the event
     * starts at [defaultStart] and lasts an hour.
     */
    fun parse(text: String, defaultStart: Int): Parsed? {
        val words = text.split(SPACE).filter { it.isNotEmpty() }
        for (cut in minOf(4, words.size) downTo 1) {
            var span = span(words.take(cut).joinToString(" "))
            var rest = words.drop(cut)
            if (span == null) {
                span = span(words.takeLast(cut).joinToString(" "))
                rest = words.dropLast(cut)
                // "Call at 3pm": the "at" went with the time.
                if (rest.isNotEmpty() && rest.last().lowercase() in setOf("at", "@")) rest = rest.dropLast(1)
            }
            if (span != null && rest.isNotEmpty()) return Parsed(span.first, span.second, rest.joinToString(" "))
        }
        val title = text.trim()
        if (title.isEmpty()) return null
        return Parsed(defaultStart, minOf(defaultStart + 60, DAY), title)
    }

    /** Whether [text] carries a time of its own (the desktop's `parse_event(text, -1)[0] >= 0`). */
    fun hasTime(text: String): Boolean = (parse(text, -1)?.start ?: -1) >= 0
}
