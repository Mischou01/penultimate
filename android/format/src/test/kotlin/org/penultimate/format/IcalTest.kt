package org.penultimate.format

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertThrows
import org.junit.jupiter.api.Test
import org.penultimate.format.calendar.Ical
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import java.io.File
import java.time.LocalDate
import java.time.ZoneId

/** Other calendars' feeds read as the desktop reads them (spec/make_calendar_golden.py). */
class IcalTest {
    private val golden = PyJson.parse(
        File(System.getProperty("fixtures") ?: "../../spec/fixtures", "calendar_expand.json").readText(),
    ) as JsonArray

    @Test
    fun `feeds expand as on the desktop`() {
        for (case in golden) {
            case as JsonObject
            val name = Py.string(case["name"])!!
            val ical = Ical.parse(Py.string(case["ics"])!!)
            val days = ical.expand(
                LocalDate.parse(Py.string(case["first"])), LocalDate.parse(Py.string(case["last"])), ZoneId.of(Py.string(case["zone"])),
            )
            val got = days.toSortedMap().mapKeys { it.key.toString() }.mapValues { (_, events) ->
                events.map { listOf(it.title, it.start.toLong(), it.end.toLong(), it.allDay) }
            }
            val expected = (case["days"] as JsonObject).mapValues { (_, events) ->
                (events as JsonArray).map { e ->
                    e as JsonArray
                    listOf(Py.string(e[0]), Py.toInt(e[1]), Py.toInt(e[2]), (e[3] as kotlinx.serialization.json.JsonPrimitive).content == "true")
                }
            }
            assertEquals(expected, got, name)
        }
    }

    @Test
    fun `the feed's name and what isn't a feed`() {
        assertEquals("Work", Ical.parse("BEGIN:VCALENDAR\r\nX-WR-CALNAME:Work\r\nEND:VCALENDAR\r\n").name)
        assertThrows(IllegalArgumentException::class.java) { Ical.parse("<html>Sign in</html>") }
    }
}
