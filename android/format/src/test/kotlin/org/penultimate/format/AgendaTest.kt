package org.penultimate.format

import kotlinx.serialization.json.JsonObject
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.io.TempDir
import org.penultimate.format.io.Folder
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import org.penultimate.format.model.Agenda
import java.io.File
import java.time.LocalDate
import java.time.ZoneOffset

class AgendaTest {
    private val today = LocalDate.parse("2026-11-23")
    private val utc = ZoneOffset.UTC
    private val noon = today.atTime(12, 0).toEpochSecond(utc).toDouble()
    private val base = Agenda.read(PyJson.parse(
        """{"version": 1, "todos": [
            {"text": "Referat", "done_at": 0.0, "uid": "t1", "edited": 10.0, "rank": -2.5},
            {"text": "Physik", "done_at": 0.0, "uid": "t2", "edited": 10.0, "rank": 1.0}], "events": []}""",
    ) as JsonObject)

    private fun Agenda.todo(uid: String) = visibleTodos(today, utc).first { Py.string(it["uid"]) == uid }

    @Test
    fun `a new to-do goes on top, under the lowest rank, open and stamped`() {
        val added = base.addTodo("Ölwechsel", "t3", noon)
        val t = added.todo("t3")
        assertEquals(-3.5, Py.toFloat(t["rank"]))
        assertEquals(0.0, Py.toFloat(t["done_at"]))
        assertEquals(noon, Py.toFloat(t["edited"]))
        assertEquals(listOf("text", "done_at", "uid", "edited", "rank", "created"), t.keys.toList())
        assertEquals("t3", Py.string(added.visibleTodos(today, utc).first()["uid"]))
    }

    @Test
    fun `ticking stamps both when and edited, unticking clears it`() {
        val ticked = base.setDone("t1", true, noon)
        assertEquals(noon, Py.toFloat(ticked.todo("t1")["done_at"]))
        assertEquals(noon, Py.toFloat(ticked.todo("t1")["edited"]))
        assertEquals(10.0, Py.toFloat(ticked.todo("t2")["edited"]))
        val back = ticked.setDone("t1", false, noon + 5)
        assertEquals(0.0, Py.toFloat(back.todo("t1")["done_at"]))
        assertEquals(noon + 5, Py.toFloat(back.todo("t1")["edited"]))
        // Written down once, whatever happens after; an older file's starts at its last change.
        assertEquals(10.0, Py.toFloat(back.todo("t1")["created"]))
        assertEquals(listOf("t1", "t2"), back.waitingTodos(10.0).map { Py.string(it["uid"]) })
        assertTrue(ticked.waitingTodos(9.0).isEmpty())
    }

    @Test
    fun `a to-do ticked yesterday is left out of the file written today`() {
        val ticked = base.setDone("t1", true, noon - 86_400)
        assertFalse(ticked.text(today, utc).contains("Referat"))
    }

    @Test
    fun `rename and remove`() {
        val renamed = base.renameTodo("t2", "Physik-Blatt", noon)
        assertEquals("Physik-Blatt", Py.string(renamed.todo("t2")["text"]))
        assertEquals(listOf("t1"), renamed.removeTodo("t2").visibleTodos(today, utc).map { Py.string(it["uid"]) })
    }

    @Test
    fun `the file is written as the desktop writes it`(@TempDir tmp: File) {
        val file = File(tmp, Folder.AGENDA)
        Folder.writeAtomic(file, base.addTodo("Ölwechsel", "t3", 1795000000.5).text(today, utc))
        val text = file.readText()
        assertEquals(
            "{\n \"version\": 1,\n \"todos\": [\n  {\n   \"text\": \"\\u00d6lwechsel\",\n   \"done_at\": 0.0,\n   \"uid\": \"t3\",\n" +
                "   \"edited\": 1795000000.5,\n   \"rank\": -3.5,\n   \"created\": 1795000000.5\n  },\n  {\n   \"text\": \"Referat\",\n   \"done_at\": 0.0,\n   \"uid\": \"t1\",\n" +
                "   \"edited\": 10.0,\n   \"rank\": -2.5,\n   \"created\": 10.0\n  },\n  {\n   \"text\": \"Physik\",\n   \"done_at\": 0.0,\n   \"uid\": \"t2\",\n" +
                "   \"edited\": 10.0,\n   \"rank\": 1.0,\n   \"created\": 10.0\n  }\n ],\n \"events\": []\n}",
            text,
        )
        assertEquals(listOf(Folder.AGENDA), tmp.list()!!.toList())
    }

    /** Expected ranks from the desktop's `Agenda.move_todo` on the same lists. */
    @Test
    fun `moving a to-do gives it the middle of its new neighbours, as the desktop does`() {
        fun three(vararg ranks: Double) = Agenda.read(PyJson.parse(
            """{"todos": [""" + ranks.withIndex().joinToString(",") { (i, r) ->
                """{"text": "${'a' + i}", "done_at": 0.0, "uid": "t${i + 1}", "edited": 10.0, "rank": $r}"""
            } + "]}",
        ) as JsonObject)
        fun Agenda.ranks() = todos.map { Py.string(it["uid"]) to Py.toFloat(it["rank"]) }
        fun Agenda.stamped() = todos.filter { Py.toFloat(it["edited"]) != 10.0 }.map { Py.string(it["uid"]) }
        val cases = listOf(
            Triple(three(-2.5, 1.0, 2.0), "t3" to "t1", listOf(-2.5, 1.0, -3.5)),
            Triple(three(-2.5, 1.0, 2.0), "t1" to null, listOf(3.0, 1.0, 2.0)),
            Triple(three(-2.5, 1.0, 2.0), "t3" to "t2", listOf(-2.5, 1.0, -0.75)),
            Triple(three(0.0, 0.0, 0.0), "t3" to "t2", listOf(0.0, 1.0, 0.5)),
            Triple(three(0.0, 0.0, 0.0), "t1" to null, listOf(3.0, 1.0, 2.0)),
        )
        for ((agenda, move, ranks) in cases) {
            val moved = agenda.moveTodo(move.first, move.second, today, noon, utc)
            assertEquals(ranks, moved.ranks().map { it.second }, "$move")
            assertEquals(listOf(move.first), moved.stamped(), "$move")
        }
    }

    private val weekly = Agenda.read(PyJson.parse(
        """{"todos": [], "events": [
            {"day": "2026-11-16", "start": 600, "end": 660, "title": "Mathe", "uid": "e1", "edited": 10.0,
             "location": "", "notes": "", "repeat": "week", "every": 1, "skip": ["2026-11-01"]},
            {"day": "2026-11-23", "start": 540, "end": 600, "title": "Arzt", "uid": "e2", "edited": 10.0,
             "location": "", "notes": "", "repeat": "", "every": 1, "skip": []}]}""",
    ) as JsonObject)

    private fun Agenda.event(uid: String) = events.first { Py.string(it["uid"]) == uid }

    @Test
    fun `a new event is a one-off on its day, with every field the desktop writes`() {
        val added = base.addEvent(870, 930, "Physik", today, "e9", noon)
        val e = added.event("e9")
        assertEquals(
            listOf("day", "start", "end", "title", "uid", "edited", "location", "notes", "repeat", "every", "skip"),
            e.keys.toList(),
        )
        assertEquals("""{"day":"2026-11-23","start":870,"end":930,"title":"Physik","uid":"e9","edited":1795435200.0,""" +
            """"location":"","notes":"","repeat":"","every":1,"skip":[]}""", PyJson.compact(e))
        assertEquals(listOf("e9"), added.eventsOn(today).map { Py.string(it["uid"]) })
    }

    @Test
    fun `changing an event stamps it and keeps its other fields`() {
        val changed = weekly.updateEvent("e2", noon, mapOf("title" to Py.str("Zahnarzt"), "start" to Py.int(480)))
        val e = changed.event("e2")
        assertEquals("Zahnarzt", Py.string(e["title"]))
        assertEquals(480L, Py.toInt(e["start"]))
        assertEquals(600L, Py.toInt(e["end"]))
        assertEquals(noon, Py.toFloat(e["edited"]))
        assertEquals(10.0, Py.toFloat(changed.event("e1")["edited"]))
        assertEquals(listOf("e2", "e1"), changed.eventsOn(today).map { Py.string(it["uid"]) })
    }

    @Test
    fun `skipping a day leaves a repeating event out of it only, and takes a one-off away`() {
        val skipped = weekly.skipDay("e1", today, noon)
        assertEquals(listOf("e2"), skipped.eventsOn(today).map { Py.string(it["uid"]) })
        assertEquals(listOf("e1"), skipped.eventsOn(today.plusWeeks(1)).map { Py.string(it["uid"]) })
        assertEquals(noon, Py.toFloat(skipped.event("e1")["edited"]))
        // The file keeps today's skip but not the past one.
        assertTrue(skipped.text(today, utc).contains("\"skip\": [\n    \"2026-11-23\"\n   ]"))
        val gone = weekly.skipDay("e2", today, noon)
        assertEquals(listOf("e1"), gone.events.map { Py.string(it["uid"]) })
        assertEquals(weekly.events, weekly.skipDay("nobody", today, noon).events)
    }

    @Test
    fun `removing an event takes every repeat of it`() {
        assertEquals(listOf("e2"), weekly.removeEvent("e1").events.map { Py.string(it["uid"]) })
    }

    @Test
    fun `a malformed agenda parses as nothing, so nobody writes over it`() {
        assertNull(Agenda.parse(PyJson.parse("""{"todos": [{"done_at": 0.0}]}""") as JsonObject))
    }
}
