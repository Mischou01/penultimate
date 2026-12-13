package org.penultimate.format

import org.penultimate.format.model.Calendars
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class CalendarsTest {
    private fun names(c: Calendars) = c.all().map { it.third.name }

    @Test fun aCalendarCanBeLimitedToNotebooks() {
        val list = Calendars.EMPTY.addIcal("Any", "a", 1.0).change("a", 2.0, notebooks = listOf("n2"))
        val back = Calendars.parse(list.text()).all().single().third
        assertEquals(listOf("n2"), back.notebooks)
        assertFalse(Calendars.showsIn(back, "n1"))
        assertTrue(Calendars.showsIn(back, "n2"))
        val all = Calendars.parse(list.text()).change("a", 3.0, notebooks = emptyList()).all().single().third
        assertTrue(Calendars.showsIn(all, "n1"))
    }

    @Test fun aRemovalSticksWhicheverCopyComesFirst() {
        val both = Calendars.EMPTY.addIcal("Gone", "a", 1.0).addIcal("Kept", "b", 1.0)
        val removed = both.removeAccount("a", 5.0)
        assertEquals(listOf("Kept"), names(Calendars.combine(removed, both)))
        assertEquals(listOf("Kept"), names(Calendars.combine(both, removed)))
    }

    @Test fun theLaterEditWinsAndNotebooksAreKnownByTitle() {
        val base = Calendars.EMPTY.addIcal("Old", "a", 1.0)
        val here = base.change("a", 5.0, name = "New").met("n1", "First", 5.0)
        val there = base.change("a", 3.0, name = "Middle").met("n2", "Second", 3.0)
        val merged = Calendars.combine(there, here)
        assertEquals(listOf("New"), names(merged))
        assertEquals(listOf("n1" to "First", "n2" to "Second"), merged.knownNotebooks())
        assertEquals(merged.met("n1", "First", 9.0).text(), merged.text(), "a notebook already known by that title changes nothing")
    }
}
