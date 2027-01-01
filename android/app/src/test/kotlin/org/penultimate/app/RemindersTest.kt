package org.penultimate.app

import android.Manifest
import android.app.AlarmManager
import android.app.Application
import android.app.Notification
import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import androidx.test.core.app.ApplicationProvider
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextReplacement
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.hasSetTextAction
import org.junit.runner.RunWith
import org.penultimate.app.data.NotebookStore
import org.penultimate.app.data.Reminders
import org.penultimate.app.data.Settings
import org.penultimate.app.data.TwoVersions
import org.penultimate.format.io.Folder
import org.penultimate.format.json.PyJson
import org.penultimate.format.model.Agenda
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowAlarmManager
import java.io.File
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneId

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class RemindersTest {
    @get:org.junit.Rule val compose = createAndroidComposeRule<androidx.activity.ComponentActivity>()
    private val berlin = ZoneId.of("Europe/Berlin")
    private val context = ApplicationProvider.getApplicationContext<Application>()
    private val manager = context.getSystemService(NotificationManager::class.java)
    private val alarms = shadowOf(context.getSystemService(AlarmManager::class.java))
    private val file = File(NotebookStore(context).folder, Folder.AGENDA)

    private fun event(uid: String, day: String, start: Int, end: Int, repeat: String = "", place: String = "") =
        """{"day": "$day", "start": $start, "end": $end, "title": "Lecture", "uid": "$uid", "edited": 1.0, "location": "$place",
            "notes": "", "repeat": "$repeat", "every": 1, "skip": []}"""

    private fun text(vararg events: String) = """{"version": 1, "todos": [], "events": [${events.joinToString()}]}"""
    private fun agenda(vararg events: String) = Agenda.read(PyJson.parse(text(*events)) as JsonObject)
    private fun at(time: String): Instant = LocalDateTime.parse(time).atZone(berlin).toInstant()
    private fun plan(a: Agenda, now: String, lead: Int = 10) = Reminders.plan(a, at(now), lead, null, berlin)

    @Before
    fun fresh() {
        ShadowAlarmManager.setCanScheduleExactAlarms(true)
        shadowOf(context).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        file.parentFile!!.mkdirs()
        file.delete()
        Settings.get(context).updateReminders(on = true, lead = 10)
        Settings.get(context).updateTodoReminders(on = false)
        Thread.sleep(300) // the update that sets off
    }

    @Test
    fun theNextReminderIsTheEarliestStillAhead() {
        val a = agenda(event("a", "2026-12-29", 600, 660), event("b", "2026-12-29", 840, 900))
        assertEquals(at("2026-12-29T09:50"), plan(a, "2026-12-29T08:00").second)
        assertEquals(at("2026-12-29T13:50"), plan(a, "2026-12-29T09:50").second)
        assertNull(plan(a, "2026-12-29T13:50").second)
    }

    @Test
    fun dueFromItsTimeUntilTheEventStarts() {
        val a = agenda(event("a", "2026-12-29", 600, 660, place = "Room 2"))
        assertTrue(plan(a, "2026-12-29T09:49").first.isEmpty())
        assertEquals("10:00 – 11:00 · Room 2", plan(a, "2026-12-29T09:50").first.single().text)
        assertEquals(1, plan(a, "2026-12-29T09:59").first.size)
        // A late alarm: still shown just after the start, not half an hour in.
        assertEquals(1, plan(a, "2026-12-29T10:04").first.size)
        assertTrue(plan(a, "2026-12-29T10:30").first.isEmpty())
        assertEquals(1, plan(a, "2026-12-29T10:00", lead = 0).first.size)
    }

    @Test
    fun repeatsMidnightAndSummerTime() {
        val yearly = agenda(event("y", "2025-03-01", 600, 660, "year"))
        assertEquals(at("2026-03-01T09:50"), plan(yearly, "2025-03-02T12:00").second)
        // Ten past midnight, half an hour before: the evening of the day before.
        val early = agenda(event("m", "2026-12-30", 10, 60))
        assertEquals(at("2026-12-29T23:40"), plan(early, "2026-12-29T20:00", lead = 30).second)
        assertEquals("m/2026-12-30/10", plan(early, "2026-12-29T23:45", lead = 30).first.single().key)
        // The clocks go forward at 2 on 29 March 2026: ten o'clock is still ten o'clock.
        val weekly = agenda(event("w", "2026-03-22", 600, 660, "week"))
        assertEquals(at("2026-03-29T09:50"), plan(weekly, "2026-03-28T12:00").second)
    }

    @Test
    fun daysBefore() {
        val a = agenda(event("a", "2026-12-31", 600, 660), event("b", "2027-01-02", 480, 540))
        // Two days before, with today's to-dos at 18:00: an event the day after tomorrow comes up this morning.
        val lead = 2 * 24 * 60
        fun plan(now: String) = Reminders.plan(a, at(now), lead, 18 * 60, berlin)
        assertEquals(at("2026-12-29T10:00"), plan("2026-12-29T08:00").second)
        assertEquals("Thu 31 Dec, 10:00 – 11:00", plan("2026-12-29T10:00").first.single().text)
        assertEquals(at("2026-12-31T08:00"), plan("2026-12-29T10:00").second)
        assertEquals(listOf("a", "b"), plan("2026-12-31T08:00").first.map { it.key.substringBefore('/') })

        val withTodos = Agenda.read(PyJson.parse("""{"todos": [{"text": "Call", "done_at": 0.0, "uid": "t", "edited": 1.0, "rank": 0.0}],
            "events": [${event("a", "2026-12-31", 600, 660)}]}""") as JsonObject)
        assertEquals(at("2026-12-29T10:00"), Reminders.plan(withTodos, at("2026-12-29T08:00"), lead, 18 * 60, berlin).second)
        assertEquals(listOf("a/2026-12-31/600"), Reminders.plan(withTodos, at("2026-12-29T11:00"), lead, 18 * 60, berlin).first.map { it.key })
        val yearly = agenda(event("y", "2026-01-20", 600, 660, "year"))
        assertEquals(at("2026-12-21T10:00"), plan(yearly, "2026-01-01T12:00", Reminders.MAX_LEAD).second)
    }

    @Test
    @OptIn(com.github.takahirom.roborazzi.ExperimentalRoborazziApi::class)
    fun anyLeadCanBeTypedInSettings() {
        val settings = Settings.get(context)
        settings.updateReminders(lead = 20) // a time no other setting shows
        val store = NotebookStore(context)
        compose.setContent {
            org.penultimate.app.ui.PenultimateTheme {
                org.penultimate.app.ui.SettingsScreen(org.penultimate.app.data.Sync.get(context, store), store, "Notes", {}, {}, {})
            }
        }
        fun type(number: String) = compose.onNode(hasSetTextAction()).performTextReplacement(number)
        fun ok() { compose.onNodeWithText("OK").performClick(); compose.waitForIdle() }
        compose.onNodeWithText("20 min").performScrollTo().performClick()
        compose.waitForIdle()
        compose.onNodeWithText("Minutes").assertExists()
        com.github.takahirom.roborazzi.captureScreenRoboImage(File(System.getProperty("shots"), "lead-dialog.png").path)
        type("")
        compose.onNodeWithText("OK").assertIsNotEnabled()
        type("45")
        ok()
        assertEquals(45, settings.remindLead)
        compose.onNodeWithText("45 min").performClick()
        type("31")
        compose.onNodeWithText("Days").performClick()
        compose.onNodeWithText("OK").assertIsNotEnabled()
        type("2")
        ok()
        assertEquals(2 * 24 * 60, settings.remindLead)
        compose.onNodeWithText("2 days").performClick()
        type("0")
        ok()
        assertEquals(0, settings.remindLead)
        compose.onNodeWithText("At the start").assertExists()
    }

    /** An event starting [ahead] minutes from now, whatever the clock says. */
    private fun soon(uid: String, ahead: Long): String {
        val start = LocalDateTime.now().plusMinutes(ahead)
        val minute = start.hour * 60 + start.minute
        return event(uid, start.toLocalDate().toString(), minute, minute + 60)
    }

    private fun showing() = manager.activeNotifications.map { it.tag.substringBefore('/') }

    @Test
    fun shownOnceAndTakenBackWithTheEvent() {
        file.writeText(text(soon("near", 5), soon("far", 120)))
        Reminders.update(context)
        assertEquals(listOf("near"), showing())
        assertNotNull(alarms.nextScheduledAlarm)

        val note = manager.activeNotifications.single().notification
        assertEquals("Lecture", note.extras.getString(Notification.EXTRA_TITLE))
        val opened = Launch.from(shadowOf(note.contentIntent).savedIntent)
        assertTrue(opened is Launch.OpenDay)

        // Swiped away: the next update doesn't bring it back.
        manager.cancelAll()
        Reminders.update(context)
        assertTrue(showing().isEmpty())

        file.writeText(text(soon("other", 5)))
        Reminders.update(context)
        assertEquals(listOf("other"), showing())
        file.writeText("not json")
        Reminders.update(context)
        assertEquals(listOf("other"), showing())
        file.writeText(text())
        Reminders.update(context)
        assertTrue(showing().isEmpty())
        assertNull(alarms.nextScheduledAlarm)
    }

    @Test
    fun offMeansNoneAndNoAlarm() {
        file.writeText(text(soon("near", 5), soon("far", 120)))
        Reminders.update(context)
        Settings.get(context).updateReminders(on = false)
        Reminders.update(context)
        assertTrue(showing().isEmpty())
        assertNull(alarms.nextScheduledAlarm)
    }

    private fun todos(vararg created: Pair<String, String>) = Agenda.read(PyJson.parse(
        """{"todos": [${created.withIndex().joinToString { (i, t) ->
            """{"text": "${t.first}", "done_at": 0.0, "uid": "t$i", "edited": 9e9, "rank": $i.0, "created": ${at(t.second).epochSecond}.0}"""
        }}], "events": []}""") as JsonObject)

    @Test
    fun oldTodosComeOnceADayAfterAWeek() {
        val a = todos("Return books" to "2026-12-20T12:00", "Call" to "2026-12-22T19:00")
        fun plan(now: String) = Reminders.plan(a, at(now), null, 18 * 60, berlin)
        assertEquals(at("2026-12-27T18:00"), plan("2026-12-21T09:00").second)
        assertEquals("Return books", plan("2026-12-29T18:00").first.single().text)
        assertEquals("1 to-do has been waiting for over a week", plan("2026-12-29T23:00").first.single().title)
        assertEquals("2 to-dos have been waiting for over a week", plan("2026-12-30T18:00").first.single().title)
        assertTrue(plan("2026-12-30T17:59").first.isEmpty())
        assertEquals(at("2026-12-29T18:45"), Reminders.plan(a, at("2026-12-29T09:00"), null, 18 * 60 + 45, berlin).second)
        val many = todos(*(1..5).map { "T$it" to "2026-12-01T12:00" }.toTypedArray())
        assertEquals("T1\nT2\nT3\nand 2 more", Reminders.plan(many, at("2026-12-29T18:00"), null, 18 * 60, berlin).first.single().text)
    }

    @Test
    fun oldTodosAreNotShownTwiceInADay() {
        fun write(done: Double) = file.writeText(
            """{"todos": [{"text": "Return books", "done_at": $done, "uid": "t", "edited": 1.0, "rank": 0.0}], "events": []}""")
        // Midnight, so it is due whatever the clock says; an old file has no created: edited stands in.
        Settings.get(context).updateTodoReminders(on = true, at = 0)
        Thread.sleep(300)
        write(0.0)
        Reminders.update(context)
        assertEquals(listOf("todos"), showing())
        assertEquals(Launch.Home, Launch.from(shadowOf(manager.activeNotifications.single().notification.contentIntent).savedIntent))
        write(System.currentTimeMillis() / 1000.0)
        Reminders.update(context)
        assertTrue(showing().isEmpty())
        write(0.0)
        Reminders.update(context)
        assertTrue(showing().isEmpty())
    }

    @Test
    fun aPageWithTwoVersionsIsToldOnceAndOnlyWithTheAppAway() {
        val folder = NotebookStore(context).folder
        folder.deleteRecursively()
        File(System.getProperty("fixtures"), "notebook").copyRecursively(folder)
        val page = Folder.children(folder).filter(Folder::isSectionDir).flatMap(Folder::pageFiles).first()
        val copy = File(page.parentFile, page.name.removeSuffix(".page") + ".penultimate-conflict-20261229-091500.page")
        fun shown() = manager.activeNotifications.singleOrNull { it.tag == "two_versions" }?.notification

        TwoVersions.update(context, away = true)
        assertNull(shown())
        page.copyTo(copy)
        TwoVersions.update(context, away = false)
        assertNull(shown())
        TwoVersions.update(context, away = true)
        assertTrue(shown()!!.extras.getString(Notification.EXTRA_TITLE)!!.endsWith("has two versions"))
        assertEquals(Launch.Home, Launch.from(shadowOf(shown()!!.contentIntent).savedIntent))
        // Swiped away, it stays away; decided, it goes by itself; another copy is new.
        manager.cancelAll()
        TwoVersions.update(context, away = true)
        assertNull(shown())
        copy.delete()
        TwoVersions.update(context, away = true)
        page.copyTo(copy)
        TwoVersions.update(context, away = true)
        assertNotNull(shown())
        copy.delete()
        TwoVersions.update(context, away = false)
        assertNull(shown())

        Settings.get(context).updateTellTwoVersions(false)
        page.copyTo(copy)
        TwoVersions.update(context, away = true)
        assertNull(shown())
        Settings.get(context).updateTellTwoVersions(true)
        folder.deleteRecursively()
    }

    @Test
    fun anyTimeCanBePickedInSettings() {
        val settings = Settings.get(context)
        settings.updateTodoReminders(on = true, at = 7 * 60 + 35)
        val store = NotebookStore(context)
        compose.setContent { org.penultimate.app.ui.SettingsScreen(org.penultimate.app.data.Sync.get(context, store), store, "Notes", {}, {}, {}) }
        compose.onNodeWithText("07:35").performScrollTo().performClick()
        compose.onNodeWithContentDescription("9 hours").performClick()
        compose.onNodeWithText("OK").performClick()
        compose.waitForIdle()
        assertEquals(9 * 60 + 35, settings.remindTodosAt)
        compose.onNodeWithText("09:35").assertExists()
        compose.onNodeWithText("OK").assertDoesNotExist()
    }

    @Test
    fun withoutTheAlarmPermissionItStillSetsOne() {
        ShadowAlarmManager.setCanScheduleExactAlarms(false)
        file.writeText(text(soon("far", 120)))
        Reminders.update(context)
        assertNotNull(alarms.nextScheduledAlarm)
    }
}
