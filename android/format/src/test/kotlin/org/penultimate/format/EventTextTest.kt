package org.penultimate.format

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Test
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import org.penultimate.format.model.EventText
import java.io.File

/** Typed events read as the desktop reads them (spec/make_agenda_golden.py). */
class EventTextTest {
    private val golden = PyJson.parse(
        File(System.getProperty("fixtures") ?: "../../spec/fixtures", "agenda_parse.json").readText(),
    ) as JsonObject

    private fun expected(value: kotlinx.serialization.json.JsonElement?): EventText.Parsed? =
        if (value == null || value is JsonNull) null
        else (value as JsonArray).let { EventText.Parsed(Py.toInt(it[0])!!.toInt(), Py.toInt(it[1])!!.toInt(), Py.string(it[2])!!) }

    @Test
    fun `events parse as on the desktop`() {
        for (case in golden["events"] as JsonArray) {
            case as JsonObject
            val text = Py.string(case["text"])!!
            assertEquals(expected(case["at_600"]), EventText.parse(text, 600), text)
            assertEquals(expected(case["at_none"]), EventText.parse(text, -1), text)
        }
    }

    @Test
    fun `clock times parse as on the desktop`() {
        for (case in golden["clocks"] as JsonArray) {
            case as JsonObject
            val text = Py.string(case["text"])!!
            assertEquals(Py.toInt(case["minutes"])?.toInt(), EventText.clock(text), text)
        }
    }
}
