package org.penultimate.app

import androidx.activity.ComponentActivity
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.unit.dp
import androidx.test.core.app.ApplicationProvider
import com.github.takahirom.roborazzi.captureScreenRoboImage
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.penultimate.app.data.NotebookStore
import org.penultimate.app.data.Sync
import org.penultimate.app.data.Thumbnails
import org.penultimate.app.page.PageView
import org.penultimate.app.ui.ConflictCard
import org.penultimate.app.ui.MarkUpButton
import org.penultimate.app.ui.ToolIsland
import org.penultimate.app.ui.UndoPill
import org.penultimate.render.Palette
import org.penultimate.app.ui.DayScreen
import org.penultimate.app.ui.EventSheet
import org.penultimate.app.ui.PenultimateTheme
import org.penultimate.app.ui.SettingsScreen
import org.penultimate.app.ui.Today
import org.penultimate.app.ui.waiting
import org.penultimate.format.io.Folder
import org.penultimate.format.json.PyJson
import org.penultimate.format.model.Agenda
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import java.io.File
import java.time.LocalDate

/**
 * Pictures of screens with made-up data, for looking at without a phone:
 * `./gradlew :app:testFossDebugUnitTest --tests '*Screenshots*'`, then
 * android/app/build/shots/. Not a check: nothing is compared.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], qualifiers = "w411dp-h891dp-xxhdpi")
class Screenshots {
    @get:Rule val compose = createAndroidComposeRule<ComponentActivity>()
    private val shots = File(System.getProperty("shots") ?: "build/shots")
    private val today = LocalDate.now()

    private val agenda = Agenda.read(PyJson.parse(
        """{"todos": [
            {"text": "Referat Gliederung an Frau Weber schicken", "done_at": 0.0, "uid": "t1", "edited": 1.0, "rank": 1.0},
            {"text": "Physik Blatt 7", "done_at": 0.0, "uid": "t2", "edited": 1.0, "rank": 2.0},
            {"text": "Bücher zurückgeben", "done_at": ${System.currentTimeMillis() / 1000.0}, "uid": "t3", "edited": 1.0, "rank": 3.0}],
           "events": [
            {"day": "$today", "start": 480, "end": 570, "title": "Mathe LK", "uid": "e1", "edited": 1.0, "location": "Raum 204",
             "notes": "Klausur zurück", "repeat": "week", "every": 1, "skip": []},
            {"day": "$today", "start": 615, "end": 705, "title": "Physik", "uid": "e2", "edited": 1.0, "location": "",
             "notes": "", "repeat": "", "every": 1, "skip": []},
            {"day": "$today", "start": 1020, "end": 1110, "title": "Training", "uid": "e3", "edited": 1.0, "location": "Sporthalle Nord",
             "notes": "", "repeat": "week", "every": 2, "skip": []},
            {"day": "$today", "start": 1050, "end": 1140, "title": "Nachhilfe", "uid": "e4", "edited": 1.0, "location": "",
             "notes": "", "repeat": "", "every": 1, "skip": []}]}""",
    ) as JsonObject)

    private fun shoot(name: String, night: Boolean, content: @Composable () -> Unit) {
        if (night) RuntimeEnvironment.setQualifiers("+night")
        compose.setContent {
            PenultimateTheme {
                Surface(color = MaterialTheme.colorScheme.background, modifier = Modifier.fillMaxSize()) { content() }
            }
        }
        // Page pictures are drawn off the main thread: give them a moment.
        repeat(15) {
            Thread.sleep(200)
            compose.mainClock.advanceTimeBy(200)
            compose.waitForIdle()
        }
        captureScreenRoboImage(File(shots, "$name${if (night) "-dark" else ""}.png").path)
    }

    /** The fixture notebook, one page of which also waits as a copy with half its ink. */
    private fun conflicted(): File {
        val folder = File(ApplicationProvider.getApplicationContext<android.content.Context>().filesDir, "shots-notebook")
        folder.deleteRecursively()
        File(System.getProperty("fixtures"), "notebook").copyRecursively(folder)
        val page = Folder.children(folder).filter(Folder::isSectionDir).flatMap(Folder::pageFiles)
            .maxBy { (Folder.readObject(it)?.get("strokes") as? JsonArray)?.size ?: 0 }
        val body = Folder.readObject(page)!!
        val strokes = body["strokes"] as JsonArray
        val half = JsonObject(body + ("strokes" to JsonArray(strokes.take(strokes.size / 2))))
        File(page.parentFile, page.name.removeSuffix(".page") + ".penultimate-conflict-20261126-091500.page").writeText(PyJson.compact(half))
        return folder
    }

    private fun home(night: Boolean) {
        val folder = conflicted()
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        val thumbs = Thumbnails(context, folder)
        val list = waiting(folder)
        shoot("home-today", night) {
            Column(Modifier.verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Today(agenda, today, {}, {})
                ConflictCard(list, thumbs) { _, _ -> }
            }
        }
    }

    private fun sheet(night: Boolean) = shoot("event-sheet", night) {
        Column(Modifier.padding(16.dp)) { Today(agenda, today, {}, {}) }
        EventSheet(agenda.events.first(), today, {}, {})
    }

    private fun settings(night: Boolean) {
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        val sync = Sync.get(context, NotebookStore(context))
        shoot("settings", night) { SettingsScreen(sync, "Q13", {}, {}) }
    }

    private fun day(night: Boolean) = shoot("day", night) { DayScreen(agenda, today, {}, {}) }

    private fun tools(night: Boolean) = shoot("tools", night) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
            UndoPill(canUndo = true, canRedo = true, onUndo = {}, onRedo = {})
            MarkUpButton({})
            ToolIsland(PageView.Tool.PEN, {}, listOf("#000000", "#c0392b", "#1f5fa8"), "#c0392b", {},
                if (night) Palette.DARK else Palette.LIGHT, {})
            ToolIsland(PageView.Tool.ERASER, {}, listOf("#000000", "#c0392b", "#1f5fa8"), "#000000", {},
                if (night) Palette.DARK else Palette.LIGHT, {})
        }
    }

    @Test fun toolsLight() = tools(false)
    @Test fun toolsDark() = tools(true)
    @Test fun dayLight() = day(false)
    @Test fun dayDark() = day(true)
    @Test fun homeLight() = home(false)
    @Test fun homeDark() = home(true)
    @Test fun sheetLight() = sheet(false)
    @Test fun sheetDark() = sheet(true)
    @Test fun settingsLight() = settings(false)
    @Test fun settingsDark() = settings(true)
}
