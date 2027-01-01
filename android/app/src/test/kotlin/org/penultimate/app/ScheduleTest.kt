package org.penultimate.app

import androidx.activity.ComponentActivity
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsSelected
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performImeAction
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.swipeLeft
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.penultimate.app.ui.DayScreen
import org.penultimate.app.ui.PenultimateTheme
import org.penultimate.app.ui.dayTitle
import org.penultimate.app.ui.weekDates
import org.penultimate.app.ui.weekTitle
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import org.penultimate.format.model.Agenda
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.time.LocalDate

/** The week view of the schedule under a finger. Next week's days, so that none has gone by. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], qualifiers = "w411dp-h891dp-xxhdpi")
class ScheduleTest {
    @get:Rule val compose = createAndroidComposeRule<ComponentActivity>()

    private val today = LocalDate.now()
    private val monday = today.minusDays(today.dayOfWeek.value - 1L).plusWeeks(1)
    private val wednesday = monday.plusDays(2)
    private var agenda by mutableStateOf(Agenda.read(PyJson.parse(
        """{"todos": [], "events": [{"day": "$wednesday", "start": 660, "end": 780, "title": "Chemistry", "uid": "e1", "edited": 1.0}]}""",
    ) as JsonObject))
    private val chosen = mutableListOf<Boolean>()
    private var left = 0

    private fun open(first: LocalDate = monday, week: Boolean = true) {
        compose.setContent {
            PenultimateTheme { DayScreen(agenda, first, { agenda = agenda.it() }, { left++ }, week, { chosen += it }) }
        }
        compose.waitForIdle()
    }

    private fun bounds(text: String) = compose.onNodeWithText(text).fetchSemanticsNode().boundsInRoot
    private fun event(uid: String) = agenda.events.first { Py.string(it["uid"]) == uid }

    @Test
    fun aFreeHalfHourTakesAnEventOnItsDay() {
        open()
        val at = Offset(bounds("Fri").center.x, bounds("09").center.y + 20)
        compose.onRoot().performTouchInput { down(at); up() }
        compose.onNodeWithText("Fri 09:00–10:00").assertIsDisplayed()
        compose.onNode(hasSetTextAction()).performTextInput("Dentist")
        compose.onNode(hasSetTextAction()).performImeAction()
        compose.waitForIdle()
        val made = agenda.events.single { Py.string(it["title"]) == "Dentist" }
        assertEquals(monday.plusDays(4).toString(), Py.string(made["day"]))
        assertEquals(540L, Py.toInt(made["start"]))
    }

    @Test
    fun aHeldEventMovesInTimeAndKeepsItsDay() {
        open()
        val from = bounds("Chemistry").topLeft + Offset(20f, 20f)
        val hour = bounds("09").top - bounds("08").top
        compose.onRoot().performTouchInput {
            down(from)
            advanceEventTime(viewConfiguration.longPressTimeoutMillis + 50)
            moveBy(Offset(0f, 1f))
            moveBy(Offset(0f, hour))
            up()
        }
        compose.waitForIdle()
        assertEquals(720L, Py.toInt(event("e1")["start"]))
        assertEquals(840L, Py.toInt(event("e1")["end"]))
        assertEquals(wednesday.toString(), Py.string(event("e1")["day"]))
    }

    @Test
    fun aDaysNameOpensItAndBackReturnsToTheWeek() {
        open()
        compose.onNodeWithText("Wed").performClick()
        compose.waitForIdle()
        compose.onNodeWithText(dayTitle(wednesday, today)).assertIsDisplayed()
        compose.onNodeWithText("11:00–13:00").assertIsDisplayed()
        compose.runOnUiThread { compose.activity.onBackPressedDispatcher.onBackPressed() }
        compose.waitForIdle()
        compose.onNodeWithText("Next week").assertIsDisplayed()
        assertEquals(0, left)
        assertTrue("a look at a day is no choice of view", chosen.isEmpty())
    }

    @Test
    fun theViewsKeepToTheSameDays() {
        open(first = wednesday, week = false)
        compose.onNodeWithText("Week").performClick()
        compose.waitForIdle()
        compose.onNodeWithText("Week").assertIsSelected()
        compose.onNodeWithText("Next week").assertIsDisplayed()
        compose.onNodeWithText("Day").performClick()
        compose.waitForIdle()
        compose.onNodeWithText(dayTitle(wednesday, today)).assertIsDisplayed()
        assertEquals(listOf(true, false), chosen)
    }

    @Test
    fun aSwipeGoesAWeekOn() {
        open(first = today)
        compose.onNodeWithText("This week").assertIsDisplayed()
        compose.onRoot().performTouchInput { swipeLeft() }
        compose.waitForIdle()
        compose.onNodeWithText("Next week").assertIsDisplayed()
        assertFalse(agenda.events.isEmpty())
    }

    @Test
    fun weeksAreNamedAsOnTheDesktop() {
        val day = LocalDate.of(2026, 12, 31)
        assertEquals("This week", weekTitle(LocalDate.of(2026, 12, 28), day))
        assertEquals("28 December – 3 January 2027", weekDates(LocalDate.of(2026, 12, 28), day))
        assertEquals("Next week", weekTitle(LocalDate.of(2027, 1, 4), day))
        assertEquals("Week 2", weekTitle(LocalDate.of(2027, 1, 11), day))
        assertEquals("11 – 17 January", weekDates(LocalDate.of(2027, 1, 11), LocalDate.of(2027, 1, 2)))
    }
}
