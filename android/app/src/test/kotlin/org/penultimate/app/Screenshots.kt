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
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.longClick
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
import org.penultimate.app.ui.ToolOptions
import org.penultimate.app.ui.PageHistorySheet
import org.penultimate.render.PageThumbnail
import org.penultimate.app.ui.refOf
import org.penultimate.format.io.History
import org.penultimate.app.ui.SelectionActions
import org.penultimate.format.io.PageFile
import org.penultimate.format.model.Lasso
import org.penultimate.render.PageScene
import org.penultimate.render.media.MediaLoader
import org.penultimate.render.text.Fonts
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.graphics.toArgb
import org.penultimate.app.ui.UndoPill
import org.penultimate.render.Palette
import org.penultimate.app.data.json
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
 * `./gradlew :app:testDebugUnitTest --tests '*Screenshots*'`, then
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

    private fun shoot(name: String, night: Boolean, before: (() -> Unit)? = null, content: @Composable () -> Unit) {
        if (night) RuntimeEnvironment.setQualifiers("+night")
        compose.setContent {
            PenultimateTheme {
                Surface(color = MaterialTheme.colorScheme.background, modifier = Modifier.fillMaxSize()) { content() }
            }
        }
        before?.let {
            compose.waitForIdle()
            captureScreenRoboImage(File(shots, "$name-before.png").path) // draws once, so touches land
            compose.runOnUiThread(it)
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
        val store = NotebookStore(context)
        val sync = Sync.get(context, store)
        shoot("settings", night) { SettingsScreen(sync, store, "Q13", {}, {}, {}) }
    }

    private fun day(night: Boolean) = shoot("day", night) { DayScreen(agenda, today, {}, {}) }

    /** This week and next, filled as a school week is, with another calendar's days on top. */
    private fun week(name: String, night: Boolean, ahead: Long) {
        val monday = today.minusDays(today.dayOfWeek.value - 1L)
        fun e(uid: String, day: Long, start: Int, end: Int, title: String) =
            """{"day": "${monday.plusDays(day)}", "start": $start, "end": $end, "title": "$title", "uid": "$uid", "edited": 1.0, "repeat": "week"}"""
        val full = Agenda.read(PyJson.parse("""{"todos": [], "events": [${listOf(
            e("a", 0, 480, 570, "Maths"), e("b", 0, 615, 705, "Physics"), e("c", 1, 480, 570, "English literature"), e("d", 1, 1020, 1110, "Training"),
            e("e", 2, 585, 675, "Maths"), e("f", 2, 630, 720, "Tutoring"), e("g", 3, 480, 570, "Chemistry"), e("h", 3, 840, 870, "Dentist"),
            e("i", 4, 615, 705, "History"), e("j", 6, 660, 780, "Brunch"),
        ).joinToString()}]}""") as JsonObject)
        val outside = { d: LocalDate ->
            (if (d.dayOfWeek.value >= 5) listOf("Festival") else if (d.dayOfWeek.value == 2) listOf("Holiday", "Ada's birthday", "Bins") else emptyList()).map {
                PyJson.parse("""{"uid": "o-$it", "title": "$it", "all_day": true, "read_only": true, "colour": "#7489c4", "start": 0, "end": 1440}""") as JsonObject
            }
        }
        shoot(name, night) {
            androidx.compose.runtime.CompositionLocalProvider(org.penultimate.app.ui.LocalOutside provides outside) {
                DayScreen(full, today.plusWeeks(ahead), {}, {}, startWithWeek = true)
            }
        }
    }

    /** Other calendars' events beside the agenda's own, one of them all day. */
    private fun dayWithCalendars(night: Boolean) {
        val ical = org.penultimate.format.calendar.Ical.parse(
            "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:a\r\nDTSTART:${today.toString().replace("-", "")}T090000\r\n" +
                "DTEND:${today.toString().replace("-", "")}T103000\r\nSUMMARY:Lecture: Analysis\r\nLOCATION:Hörsaal 3\r\nEND:VEVENT\r\n" +
                "BEGIN:VEVENT\r\nUID:b\r\nDTSTART;VALUE=DATE:${today.toString().replace("-", "")}\r\nSUMMARY:Grandma's birthday\r\nEND:VEVENT\r\n" +
                "BEGIN:VEVENT\r\nUID:c\r\nDTSTART:${today.toString().replace("-", "")}T120000\r\nDTEND:${today.toString().replace("-", "")}T130000\r\n" +
                "SUMMARY:Lunch with Sam\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n",
        )
        val uni = org.penultimate.format.calendar.CalendarRef("u", "Uni", "#7489c4")
        val events = ical.expand(today, today.plusDays(1), java.time.ZoneId.systemDefault(), uni)
        shoot("day-calendars", night) {
            androidx.compose.runtime.CompositionLocalProvider(org.penultimate.app.ui.LocalOutside provides { d ->
                events[d].orEmpty().map { it.json() }
            }) { DayScreen(agenda, today, {}, {}) }
        }
    }

    private fun tools(night: Boolean) = shoot("tools", night) {
        val palette = if (night) Palette.DARK else Palette.LIGHT
        val dots = listOf("#000000", "#c0392b", "#1f5fa8")
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
            UndoPill(canUndo = true, canRedo = true, onUndo = {}, onRedo = {})
            MarkUpButton({})
            ToolIsland(PageView.Tool.PEN, {}, dots, "#c0392b", {}, showColours = true, palette = palette, onDone = {})
            ToolIsland(PageView.Tool.ERASER, {}, dots, "#000000", {}, showColours = false, palette = palette, onDone = {})
            SelectionActions(canDuplicate = true, onDuplicate = {}, onDelete = {})
            ToolIsland(PageView.Tool.LASSO, {}, dots, "#000000", {}, showColours = true, palette = palette, onDone = {})
        }
    }

    /** The fixture page with three saved versions: two earlier ones and what it holds now. */
    private fun history(night: Boolean) {
        val folder = conflicted()
        val page = Folder.children(folder).filter(Folder::isSectionDir).flatMap(Folder::pageFiles)
            .maxBy { (Folder.readObject(it)?.get("strokes") as? JsonArray)?.size ?: 0 }
        val now = System.currentTimeMillis() / 1000.0
        val body = Folder.readObject(page)!!
        val strokes = body["strokes"] as JsonArray
        page.writeText(PyJson.compact(JsonObject(body + ("strokes" to JsonArray(strokes.take(strokes.size / 3))))))
        History.snapshot(folder, History.OPEN, now - 26 * 3600)
        page.writeText(PyJson.compact(JsonObject(body + ("strokes" to JsonArray(strokes.take(2 * strokes.size / 3))))))
        History.snapshot(folder, History.BEFORE_SYNC, now - 3 * 3600)
        page.writeText(PyJson.compact(body))
        History.snapshot(folder, History.AUTOSAVE, now - 600)
        val ref = refOf(page)!!
        // Robolectric's native graphics look their JNI classes up on first use, and only find them from the
        // test thread: draw once here, or the sheet's first picture (drawn off-thread) aborts the JVM.
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        PageThumbnail.render(ref.load(), folder, Fonts(context.assets), 64, Palette.LIGHT)
            .compress(android.graphics.Bitmap.CompressFormat.WEBP_LOSSY, 85, java.io.ByteArrayOutputStream())
        shoot("page-history", night) { PageHistorySheet(ref, folder, keeping = true, onRestore = {}, onDismiss = {}) }
    }

    /** The fixture notebook with a page picked, and a bigger notebook as it opens. */
    private fun graph(night: Boolean, big: Boolean) {
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        val folder = conflicted()
        if (big) {
            val tidy = org.penultimate.format.io.Tidy(folder, 1764150000.0, JsonObject(emptyMap()))
            for (name in listOf("Physik", "Deutsch", "Englisch", "Geschichte", "Chemie", "Biologie", "Kunst", "Informatik")) {
                val section = tidy.newSection(null)
                tidy.renameSection(section, name)
                repeat(12) { tidy.newPage(section, today) }
            }
        }
        val book = org.penultimate.format.io.NotebookReader.read(folder)
        val graphing = org.penultimate.app.ui.Graphing()
        kotlinx.coroutines.runBlocking { graphing.load(book) }
        if (!big) {
            val page = book.sections.flatMap { it.pages }.first { it.uid == "36a954296732" }
            PageThumbnail.render(page.load(), folder, Fonts(context.assets), 64, Palette.LIGHT) // once on this thread, as for history
            graphing.picked = graphing.graph!!.nodes.indexOfFirst { it.uid == page.uid }
        }
        shoot(if (big) "graph-big" else "graph", night) { org.penultimate.app.ui.GraphScreen(book, graphing, Thumbnails(context, folder), {}, {}, {}) }
    }

    private fun toolOptions(night: Boolean) = shoot("tool-options", night) {
        ToolOptions(false, 2.5, {}, listOf("#000000", "#c0392b", "#1f5fa8"), "#c0392b", {},
            if (night) Palette.DARK else Palette.LIGHT, zoom = 1.4f, onDismiss = {})
    }

    /** A fixture page with a loop's worth of it selected, the way the lasso shows it. */
    private fun lasso(night: Boolean) {
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        val file = File(System.getProperty("fixtures"), "notebook/Mathe/59d7882b7cec.page")
        val page = PageFile.load(file).page
        val scene = PageScene(page, file.parentFile!!.parentFile!!, Fonts(context.assets), MediaLoader()) {}
        val b = scene.contentBounds
        // A loop round the left half of what is written.
        val loop = doubleArrayOf(b.left - 10.0, b.top - 10.0, b.centerX().toDouble(), b.top - 10.0, b.centerX().toDouble(), b.bottom + 10.0, b.left - 10.0, b.bottom + 10.0)
        val sel = Lasso.pick(page, loop)
        shoot("lasso", night) {
            val accent = MaterialTheme.colorScheme.primary.toArgb()
            AndroidView(factory = { PageView(it).apply {
                palette = if (night) Palette.DARK else Palette.LIGHT
                show(scene, 0f)
                tool = PageView.Tool.LASSO
                selection = sel
                this.accent = accent
            } }, modifier = Modifier.fillMaxSize())
        }
    }

    /** A new text box on a fixture page being typed in, with the row that sits on the keyboard. */
    private fun typing(night: Boolean, selecting: Boolean) {
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        val file = File(System.getProperty("fixtures"), "notebook/Papier/36a954296732.page").takeIf { it.isFile }
            ?: File(System.getProperty("fixtures"), "notebook/Papier").listFiles()!!.first { it.name.endsWith(".page") }
        var page = PageFile.load(file).page
        val scene = PageScene(page, file.parentFile!!.parentFile!!, Fonts(context.assets), MediaLoader()) {}
        val look = androidx.compose.runtime.mutableStateOf<org.penultimate.app.page.TextLook?>(null)
        lateinit var view: PageView
        shoot(if (selecting) "typing-selected" else "typing", night, before = {
            val at = android.os.SystemClock.uptimeMillis()
            for (action in listOf(android.view.MotionEvent.ACTION_DOWN, android.view.MotionEvent.ACTION_UP)) {
                view.dispatchTouchEvent(android.view.MotionEvent.obtain(at, at + 20, action, 260f, 1500f, 0))
            }
            val text = "# Ableitungen\nDie Regel gilt **immer**, auch *rückwärts* und in `code`.\n- Produktregel\n- Kettenregel\n\n[] Blatt 7 rechnen\n[x] Formelsammlung"
            for (c in text) view.onCreateInputConnection(android.view.inputmethod.EditorInfo())!!.commitText(c.toString(), 1)
            if (selecting) view.onCreateInputConnection(android.view.inputmethod.EditorInfo())!!.setSelection(18, 45)
        }) {
            val accent = MaterialTheme.colorScheme.primary.toArgb()
            AndroidView(factory = { PageView(it).apply {
                view = this
                palette = if (night) Palette.DARK else Palette.LIGHT
                show(scene, 300f)
                tool = PageView.Tool.TEXT
                footInset = 400f
                onText = { box -> page = page.withTextBox(box); scene.update(page); pageChanged() }
                onTextLook = { look.value = it }
                this.accent = accent
            } }, modifier = Modifier.fillMaxSize())
            androidx.compose.foundation.layout.Box(Modifier.fillMaxSize()) {
                look.value?.let { org.penultimate.app.ui.TextTools(it, if (night) Palette.DARK else Palette.LIGHT, {}, {}, Modifier.align(androidx.compose.ui.Alignment.BottomCenter)) }
            }
        }
    }

    /** A sheet whose paper is a picture from the notebook's assets. */
    private fun customPaper(night: Boolean) {
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        val folder = conflicted()
        val file = File(folder, "Papier").listFiles()!!.first { it.name.endsWith(".page") }
        val png = File(folder, "assets").list()!!.first { it.endsWith(".png") }
        val body = Folder.readObject(file)!!
        file.writeText(PyJson.compact(JsonObject(body + mapOf(
            "background" to kotlinx.serialization.json.JsonPrimitive("custom"),
            "background_image_path" to kotlinx.serialization.json.JsonPrimitive("assets/$png"),
        ))))
        val scene = PageScene(PageFile.load(file).page, folder, Fonts(context.assets), MediaLoader()) {}
        shoot("custom-paper", night) {
            AndroidView(factory = { PageView(it).apply {
                palette = if (night) Palette.DARK else Palette.LIGHT
                show(scene, 0f)
            } }, modifier = Modifier.fillMaxSize())
        }
    }

    /** A section of the fixture notebook, with what it offers for tidying up. */
    private fun section(night: Boolean) {
        val folder = conflicted()
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        val thumbs = Thumbnails(context, folder)
        val book = org.penultimate.format.io.NotebookReader.read(folder)
        val papier = book.sections.first { it.title == "Papier" }
        PageThumbnail.render(papier.pages[0].load(), folder, Fonts(context.assets), 64, Palette.LIGHT)
        shoot("section", night) {
            org.penultimate.app.ui.SectionScreen(book, papier, thumbs, androidx.compose.foundation.lazy.LazyListState(), {}, {}, {}, organise = {})
        }
    }

    /** Recently deleted, after a page and a section went. */
    private fun deleted(night: Boolean) {
        val folder = conflicted()
        org.penultimate.format.io.Tidy(folder, System.currentTimeMillis() / 1000.0 - 7200, null).deleteSection("c809705f1c94")
        org.penultimate.format.io.Tidy(folder, System.currentTimeMillis() / 1000.0 - 60, null).deletePage("36a954296732")
        shoot("recently-deleted", night) { org.penultimate.app.ui.RecentlyDeleted(folder, 0, {}, {}, {}) }
    }

    private fun captureSheet(night: Boolean) {
        val book = org.penultimate.format.io.NotebookReader.read(conflicted())
        val request = org.penultimate.app.ui.CaptureRequest(page = "36a954296732" to "Vektoren", onPage = true)
        shoot("capture-sheet", night) { org.penultimate.app.ui.CaptureSheet(book, "c809705f1c94", request, { _, _, _, _ -> }, {}) }
    }

    private fun scanCorners(night: Boolean) {
        val photo = File(ApplicationProvider.getApplicationContext<android.content.Context>().cacheDir, "corners.jpg")
        val bmp = android.graphics.Bitmap.createBitmap(900, 1200, android.graphics.Bitmap.Config.ARGB_8888)
        android.graphics.Canvas(bmp).apply {
            drawColor(0xFF6B5B4B.toInt())
            val sheet = android.graphics.Path().apply { moveTo(140f, 160f); lineTo(780f, 120f); lineTo(820f, 1080f); lineTo(100f, 1040f); close() }
            drawPath(sheet, android.graphics.Paint().apply { color = 0xFFF4F1EA.toInt() })
        }
        photo.outputStream().use { bmp.compress(android.graphics.Bitmap.CompressFormat.JPEG, 90, it) }
        shoot("scan-corners", night) { org.penultimate.app.ui.ScanCorners(photo, 2, false, {}, { _, _ -> }, {}) }
    }

    /** Results for [query], the handwriting cut out of its page. */
    private fun search(name: String, query: String, night: Boolean) {
        val folder = conflicted()
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        val book = org.penultimate.format.io.NotebookReader.read(folder)
        warmUp(context, folder)
        val index = org.penultimate.app.data.SearchIndex(context, folder) { List(3) { "Arbeitsblatt zur Ableitung: Bestimme die Steigung der Tangente im Punkt P und zeichne sie ein." } }
        val searching = org.penultimate.app.ui.Searching(index).apply { this.query = query }
        shoot(name, night) { org.penultimate.app.ui.SearchScreen(book, searching, Thumbnails(context, folder), {}, {}) }
    }

    /** A page opened on a match, while it is still lit. */
    private fun searchMatch(night: Boolean) {
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        val folder = conflicted()
        val file = folder.walk().first { it.name == "36a954296732.page" }
        val page = PageFile.load(file).page
        val scene = PageScene(page, folder, Fonts(context.assets), MediaLoader()) {}
        val box = page.textBoxes.first { "Ableitung" in it.html }
        lateinit var view: PageView
        if (night) RuntimeEnvironment.setQualifiers("+night")
        compose.setContent { PenultimateTheme(dark = night) {
            val accent = MaterialTheme.colorScheme.primary.toArgb()
            AndroidView(factory = { PageView(it).apply { view = this; palette = if (night) Palette.DARK else Palette.LIGHT; this.accent = accent; show(scene, 300f) } }, modifier = Modifier.fillMaxSize())
        } }
        compose.waitForIdle()
        captureScreenRoboImage(File(shots, "search-match-before.png").path)
        compose.runOnUiThread { view.seek(scene.textMatch(box.uid, "ableitung")!!) }
        org.robolectric.shadows.ShadowLooper.idleMainLooper(1200, java.util.concurrent.TimeUnit.MILLISECONDS)
        captureScreenRoboImage(File(shots, "search-match${if (night) "-dark" else ""}.png").path)
    }

    /** Home, with search and settings in its header. */
    private fun wholeHome(night: Boolean) {
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        val store = NotebookStore(context)
        store.folder.deleteRecursively()
        conflicted().copyRecursively(store.folder)
        warmUp(context, store.folder)
        shoot("home", night) { org.penultimate.app.ui.App(store) }
    }

    @Test fun searchLight() = search("search", "ableitung", false)
    @Test fun searchDark() = search("search", "ableitung", true)
    @Test fun searchInkLight() = search("search-ink", "v(t) = 5t", false)
    @Test fun searchMatchLight() = searchMatch(false)
    @Test fun searchMatchDark() = searchMatch(true)
    @Test fun homeWholeLight() = wholeHome(false)
    @Test fun homeWholeDark() = wholeHome(true)

    @Test fun scanCornersDark() = scanCorners(true)

    @Test fun captureFromSectionLight() {
        val book = org.penultimate.format.io.NotebookReader.read(conflicted())
        val request = org.penultimate.app.ui.CaptureRequest(section = "c809705f1c94" to "Papier")
        shoot("capture-from-section", false) { org.penultimate.app.ui.CaptureSheet(book, "", request, { _, _, _, _ -> }, {}) }
    }

    @Test fun captureSheetLight() = captureSheet(false)
    @Test fun sectionLight() = section(false)
    @Test fun sectionDark() = section(true)
    @Test fun pickingLight() {
        section(false)
        fun node(text: String) = compose.onNode(androidx.compose.ui.test.hasText(text))
        node("A5 · Squares").performTouchInput { longClick() }
        compose.waitForIdle()
        captureScreenRoboImage(File(shots, "page-options.png").path)
        node("Select").performClick()
        node("Letter · Music").performClick()
        compose.waitForIdle()
        captureScreenRoboImage(File(shots, "picking.png").path)
    }
    @Test fun deletedLight() = deleted(false)
    @Test fun customPaperLight() = customPaper(false)
    @Test fun lassoLight() = lasso(false)
    @Test fun lassoDark() = lasso(true)
    @Test fun typingLight() = typing(false, selecting = false)
    @Test fun typingDark() = typing(true, selecting = true)

    @Test fun toolsLight() = tools(false)
    @Test fun toolsDark() = tools(true)
    @Test fun graphLight() = graph(false, big = false)
    @Test fun graphDark() = graph(true, big = false)
    @Test fun graphBigLight() = graph(false, big = true)
    @Test fun toolOptionsLight() = toolOptions(false)
    @Test fun historyLight() = history(false)
    @Test fun historyDark() = history(true)
    @Test fun toolOptionsDark() = toolOptions(true)
    @Test fun dayLight() = day(false)
    @Test fun dayDark() = day(true)
    @Test fun weekLight() = week("week", false, 0)
    @Test fun weekDark() = week("week", true, 0)
    @Test fun nextWeekLight() = week("week-next", false, 1)
    @Test @Config(qualifiers = "w360dp-h740dp-xxhdpi") fun weekSmall() = week("week-small", false, 2)
    @Test fun dayCalendarsLight() = dayWithCalendars(false)
    @Test fun dayCalendarsDark() = dayWithCalendars(true)
    @Test fun homeLight() = home(false)
    @Test fun homeDark() = home(true)
    @Test fun sheetLight() = sheet(false)
    @Test fun sheetDark() = sheet(true)
    /** All of Settings on one tall screen, with reminders on. */
    @Test @Config(qualifiers = "w411dp-h2600dp-xhdpi")
    fun settingsWhole() {
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        org.penultimate.app.data.Settings.get(context).updateReminders(on = true, lead = 45)
        org.penultimate.app.data.Settings.get(context).updateTodoReminders(on = true)
        val store = NotebookStore(context)
        shoot("settings-whole", night = false) { SettingsScreen(Sync.get(context, store), store, "Notes", {}, {}, {}) }
    }

    @Test fun settingsLight() = settings(false)
    @Test fun settingsDark() = settings(true)
}
