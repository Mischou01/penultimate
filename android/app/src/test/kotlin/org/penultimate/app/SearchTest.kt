package org.penultimate.app

import android.graphics.RectF
import android.view.View
import androidx.activity.ComponentActivity
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextInput
import androidx.test.core.app.ApplicationProvider
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.penultimate.app.data.SearchIndex
import org.penultimate.app.data.Thumbnails
import org.penultimate.app.page.PageView
import org.penultimate.app.ui.Find
import org.penultimate.app.ui.PenultimateTheme
import org.penultimate.app.ui.SearchScreen
import org.penultimate.app.ui.Searching
import org.penultimate.format.io.Folder
import org.penultimate.format.io.NotebookReader
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import org.penultimate.format.search.SearchHit
import org.penultimate.format.search.SearchHit.Source
import org.penultimate.render.PageScene
import org.penultimate.render.PageThumbnail
import org.penultimate.render.Palette
import org.penultimate.render.media.MediaLoader
import org.penultimate.render.text.Fonts
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowLooper
import java.io.File

/** Searching the notebook on the phone, from what is read to the match on its page. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], qualifiers = "w411dp-h891dp-xxhdpi")
class SearchTest {
    @get:Rule val compose = createAndroidComposeRule<ComponentActivity>()

    private val context = ApplicationProvider.getApplicationContext<android.content.Context>()
    private val folder = File(context.filesDir, "search").apply {
        deleteRecursively()
        File(System.getProperty("fixtures"), "notebook").copyRecursively(this)
    }
    private val everywhere = Source.entries.toSet()
    private var pdfsRead = 0

    /** Robolectric has no PDF text: every page of every PDF says this, with its number. */
    private fun index() = SearchIndex(context, folder) { _ -> pdfsRead++; List(5) { "Arbeits￾\r\nblatt ${it + 1}" } }

    private fun SearchIndex.find(query: String, sources: Set<Source> = everywhere): List<SearchHit> =
        runBlocking { NotebookReader.read(folder).let { load(it); search(it, query, sources) } }

    private fun pageFile(uid: String) = folder.walk().first { it.name == "$uid.page" }

    @Test
    fun findsTypedTextHandwritingAndPdfs() {
        val index = index()
        assertEquals(Source.TYPED, index.find("Ableitung").single().source)
        assertEquals(Source.INK, index.find("v(t)=5t").single().let { assertNotNull(it.rect); it.source })
        assertEquals(Source.INK, index.find("ableitung", setOf(Source.INK)).single().source)
        val pdf = index.find("arbeitsblatt 1")
        assertEquals(setOf(Source.PDF), pdf.map { it.source }.toSet())
        assertTrue(index.hasInk)
        assertNull(index.progress)
    }

    @Test
    fun oneSectionIsSearchedWithThoseInsideIt() {
        val index = index()
        val book = NotebookReader.read(folder)
        index.find("a")
        fun within(section: String?) = runBlocking { index.search(book, "a", everywhere, section) }.map { it.sectionUid }.toSet()
        val (inner, outer) = book.sections.filter { !it.hidden }.firstNotNullOf { s -> book.sections.firstOrNull { it.uid == s.parentUid }?.let { s.uid to it.uid } }
        assertTrue(within(null).size > within(outer).size)
        assertTrue(within(outer).contains(inner))
        assertEquals(setOf(inner), within(inner))
    }

    @Test
    fun everyPlaceOnAPageIsFoundFromTheTopDown() {
        val scene = scene("36a954296732")
        fun places(query: String, ink: List<org.penultimate.format.search.InkLine> = emptyList()): List<PageScene.Match> {
            var found: List<PageScene.Match>? = null
            scene.matches(query, ink) { found = it }
            val until = System.currentTimeMillis() + 10_000
            while (found == null && System.currentTimeMillis() < until) Thread.sleep(5)
            return found!!
        }
        val e = places("e")
        assertTrue("${e.size}", e.size > 3)
        assertEquals(e.map { it.y }.sorted(), e.map { it.y })
        assertEquals(e.size, e.distinctBy { m -> m.rects.toString() }.size)
        assertEquals(0, places("not in there").size)
        // Handwriting counts too, and a near miss only where nothing matches as it is.
        val ink = org.penultimate.format.search.SearchReader.ink(folder, "36a954296732")
        assertTrue(places("ableitung", ink).size > places("ableitung").size)
        assertEquals(places("ableitung", ink).size, places("ABLEITUNG ", ink).size)
    }

    @Test
    fun findInPageGoesFromMatchToMatch() {
        val store = org.penultimate.app.data.NotebookStore(context)
        store.folder.deleteRecursively()
        folder.copyRecursively(store.folder)
        warmUp(context, folder)
        compose.setContent { PenultimateTheme { org.penultimate.app.ui.App(store) } }
        fun click(matcher: androidx.compose.ui.test.SemanticsMatcher) {
            compose.waitUntil(15_000) { compose.onAllNodes(matcher).fetchSemanticsNodes().isNotEmpty() }
            compose.onAllNodes(matcher)[0].performClick()
        }
        fun named(text: String) = androidx.compose.ui.test.hasContentDescription(text)
        fun text(text: String) = androidx.compose.ui.test.hasText(text)
        click(named("Search"))
        compose.waitUntil(15_000) { compose.onAllNodes(hasSetTextAction()).fetchSemanticsNodes().isNotEmpty() }
        compose.onNode(hasSetTextAction()).performTextInput("v(t)=5t")
        click(text("Mathe · handwriting"))
        click(named("Page options"))
        click(text("Find in page"))
        compose.waitUntil(15_000) { compose.onAllNodes(named("Find in page")).fetchSemanticsNodes().isNotEmpty() }
        compose.onNode(named("Find in page")).performTextInput("e")
        fun counted(at: Int) = compose.waitUntil(15_000) { compose.onAllNodes(androidx.compose.ui.test.hasText("$at of ", substring = true)).fetchSemanticsNodes().isNotEmpty() }
        counted(1)
        click(named("Next"))
        counted(2)
        captureFind()
        click(named("Previous"))
        counted(1)
        click(named("Close"))
        compose.waitUntil(15_000) { compose.onAllNodes(named("Page options")).fetchSemanticsNodes().isNotEmpty() }
    }

    private fun captureFind() {
        val v = compose.activity.window.decorView
        val b = android.graphics.Bitmap.createBitmap(v.width, v.height, android.graphics.Bitmap.Config.ARGB_8888)
        ShadowLooper.idleMainLooper(1000, java.util.concurrent.TimeUnit.MILLISECONDS)
        v.draw(android.graphics.Canvas(b))
        File("build/find-in-page.png").outputStream().use { b.compress(android.graphics.Bitmap.CompressFormat.PNG, 100, it) }
    }

    @Test
    fun aPdfIsReadOnceForGood() {
        index().find("x")
        val first = pdfsRead
        assertTrue(first > 0)
        assertTrue(index().find("arbeitsblatt").isNotEmpty())
        assertEquals(first, pdfsRead)
    }

    @Test
    fun aChangedPageIsReadAgainAndAHiddenSectionLeftOut() {
        val index = index()
        assertEquals(emptyList<SearchHit>(), index.find("quokka"))
        val file = pageFile("36a954296732")
        file.writeText(file.readText().replace("Ableitung", "Quokka"))
        assertEquals(1, index.find("quokka").size)
        File(folder, ".index/36a954296732.json").delete()
        assertEquals(0, index.find("v(t)=5t", setOf(Source.INK)).size)

        val section = File(file.parentFile, "section.json")
        section.writeText(PyJson.compact(JsonObject(Folder.readObject(section)!! + ("hidden" to Py.bool(true)))))
        assertEquals(0, index.find("quokka").size)
    }

    private fun scene(uid: String) = PageScene(NotebookReader.read(folder).sections.flatMap { it.pages }.first { it.uid == uid }.load(), folder, Fonts(context.assets), MediaLoader()) {}

    @Test
    fun aMatchIsBroughtIntoView() {
        val hits = listOf(index().find("Ableitung").single() to "Ableitung", index().find("v(t)=5t").single() to "v(t)=5t")
        for ((hit, query) in hits) {
            val scene = scene(hit.pageUid)
            val rects = runBlocking { Find(hit, query).on(scene) }!!
            val box = RectF(rects[0]).apply { rects.forEach(::union) }
            // A word, not the box it is in.
            assertTrue("$query at $box", box.width() in 20f..200f && box.height() in 8f..40f)
            val view = PageView(context)
            view.seek(rects) // before there is a page: kept until there is
            view.measure(View.MeasureSpec.makeMeasureSpec(1233, View.MeasureSpec.EXACTLY), View.MeasureSpec.makeMeasureSpec(2673, View.MeasureSpec.EXACTLY))
            view.layout(0, 0, 1233, 2673)
            view.show(scene, 200f)
            ShadowLooper.idleMainLooper(5000, java.util.concurrent.TimeUnit.MILLISECONDS)
            // Drawing works out where the page is on screen.
            val bitmap = android.graphics.Bitmap.createBitmap(1233, 2673, android.graphics.Bitmap.Config.ARGB_8888)
            view.draw(android.graphics.Canvas(bitmap))
            val shown = RectF(box).also(view.toScreen::mapRect)
            assertTrue("$query shown at $shown", RectF(0f, 200f, 1233f, 2000f).contains(shown))
            assertTrue(view.zoom >= 1.0f)
            // Lit for a moment after it was asked for, then left as it was.
            val (x, y) = shown.left.toInt() - 4 to shown.centerY().toInt()
            val plain = bitmap.getPixel(x, y)
            view.seek(rects)
            ShadowLooper.idleMainLooper(1000, java.util.concurrent.TimeUnit.MILLISECONDS)
            view.draw(android.graphics.Canvas(bitmap))
            org.junit.Assert.assertNotEquals(plain, bitmap.getPixel(x, y))
            ShadowLooper.idleMainLooper(3000, java.util.concurrent.TimeUnit.MILLISECONDS)
            view.draw(android.graphics.Canvas(bitmap))
            assertEquals(plain, bitmap.getPixel(x, y))
        }
    }

    @Test
    fun aTapAfterScrollingAwayFromAMatchLeavesThePageThere() {
        val scene = scene("36a954296732")
        val view = PageView(context)
        compose.activity.setContentView(view)
        view.measure(View.MeasureSpec.makeMeasureSpec(1233, View.MeasureSpec.EXACTLY), View.MeasureSpec.makeMeasureSpec(2673, View.MeasureSpec.EXACTLY))
        view.layout(0, 0, 1233, 2673)
        view.show(scene, 200f)
        fun settle() = ShadowLooper.idleMainLooper(5000, java.util.concurrent.TimeUnit.MILLISECONDS)
        fun place(): List<Float> {
            view.draw(android.graphics.Canvas(android.graphics.Bitmap.createBitmap(1233, 2673, android.graphics.Bitmap.Config.ARGB_8888)))
            return floatArrayOf(0f, 0f).also(view.toScreen::mapPoints).toList()
        }
        fun touch(action: Int, x: Float, y: Float, t: Long) = view.dispatchTouchEvent(android.view.MotionEvent.obtain(1000, 1000 + t, action, x, y, 0))
        view.seek(scene.textMatch(NotebookReader.read(folder).sections.flatMap { it.pages }.first { it.uid == "36a954296732" }.load().textBoxes.first { "Ableitung" in it.html }.uid, "ableitung")!!)
        settle()
        val found = place()
        touch(android.view.MotionEvent.ACTION_DOWN, 900f, 1500f, 0)
        // Slow at the end, so that nothing flies on.
        for (i in 1..20) touch(android.view.MotionEvent.ACTION_MOVE, 900f - 30f * minOf(i, 10), 1500f, i * 50L)
        touch(android.view.MotionEvent.ACTION_UP, 600f, 1500f, 1100)
        settle()
        val scrolled = place()
        assertTrue("$found to $scrolled", scrolled[0] < found[0] - 100)
        touch(android.view.MotionEvent.ACTION_DOWN, 600f, 2200f, 5000)
        touch(android.view.MotionEvent.ACTION_UP, 600f, 2200f, 5050)
        settle()
        assertEquals(scrolled, place())

        // Zoomed out (a double tap goes back to the page's width), it stays out.
        val close = view.zoom
        for (t in listOf(9000L, 9150L)) {
            touch(android.view.MotionEvent.ACTION_DOWN, 1100f, 2400f, t)
            touch(android.view.MotionEvent.ACTION_UP, 1100f, 2400f, t + 40)
        }
        settle()
        val out = view.zoom
        assertTrue("$close to $out", out < close * 0.7f)
        touch(android.view.MotionEvent.ACTION_DOWN, 600f, 2200f, 15000)
        touch(android.view.MotionEvent.ACTION_UP, 600f, 2200f, 15050)
        settle()
        assertEquals(out, view.zoom)
    }

    @Test
    fun wordsInATableOrGoneFallBackToTheTableOrTheBox() {
        val ref = NotebookReader.read(folder).sections.flatMap { it.pages }.first { it.uid == "36a954296732" }
        val scene = scene(ref.uid)
        val box = ref.load().textBoxes.first { it.parentUid == null }
        val whole = scene.textMatch(box.uid, "not in there")!!.single()
        assertEquals(box.width.toFloat(), whole.width(), 0.01f)
        assertNull(scene.textMatch("gone", "x"))
    }

    @Test
    fun typingShowsResultsAndATapOpensOne() {
        val book = NotebookReader.read(folder)
        warmUp(context, folder)
        val searching = Searching(index())
        var opened: SearchHit? = null
        compose.setContent { PenultimateTheme { SearchScreen(book, searching, Thumbnails(context, folder), {}, { opened = it }) } }
        compose.onNode(hasSetTextAction()).performTextInput("v(t)=5t")
        compose.waitUntil(10_000) { searching.hits?.isNotEmpty() == true }
        compose.onNodeWithText("Integralrechnung").assertIsDisplayed().performClick()
        compose.waitForIdle()
        assertEquals("36a954296732", opened?.pageUid)
    }

    @Test
    fun resultsThatArriveLaterShowAtTheTop() {
        val book = NotebookReader.read(folder)
        warmUp(context, folder)
        // Only the PDFs say it, and they are read after everything else.
        val searching = Searching(index()).apply { query = "a" }
        compose.setContent { PenultimateTheme { SearchScreen(book, searching, Thumbnails(context, folder), {}, {}) } }
        compose.waitUntil(10_000) { (searching.hits?.size ?: 0) > 1 }
        val hits = searching.hits!!
        compose.runOnIdle { searching.hits = hits.drop(1) }
        compose.waitForIdle()
        compose.runOnIdle { searching.query = "a " }
        compose.waitForIdle() // passes the change on, which waitUntil alone does not
        compose.waitUntil(10_000) { searching.hits == hits }
        compose.waitForIdle()
        assertEquals(0, searching.list.firstVisibleItemIndex)
    }

    /** The page view on screen, if a page is open. */
    private fun pageView(root: View = compose.activity.window.decorView): PageView? = when (root) {
        is PageView -> root
        is android.view.ViewGroup -> (0 until root.childCount).firstNotNullOfOrNull { pageView(root.getChildAt(it)) }
        else -> null
    }

    @Test
    fun fromHomeToTheMatchAndBack() {
        val store = org.penultimate.app.data.NotebookStore(context)
        store.folder.deleteRecursively()
        folder.copyRecursively(store.folder)
        warmUp(context, folder)
        compose.setContent { PenultimateTheme { org.penultimate.app.ui.App(store) } }
        fun shown(text: String) = compose.waitUntil(15_000) { compose.onAllNodes(androidx.compose.ui.test.hasText(text)).fetchSemanticsNodes().isNotEmpty() }
        val button = androidx.compose.ui.test.hasContentDescription("Search")
        compose.waitUntil(15_000) { compose.onAllNodes(button).fetchSemanticsNodes().isNotEmpty() }
        compose.onNode(button).performClick()
        compose.waitUntil(15_000) { compose.onAllNodes(hasSetTextAction()).fetchSemanticsNodes().isNotEmpty() }
        compose.onNode(hasSetTextAction()).performTextInput("v(t)=5t")
        shown("Mathe · handwriting")
        compose.onNodeWithText("Mathe · handwriting").performClick()
        // The page opens fitted to its width, then goes closer to the match.
        var fitted = 0f
        compose.waitUntil(15_000) {
            ShadowLooper.idleMainLooper(50, java.util.concurrent.TimeUnit.MILLISECONDS)
            val zoom = pageView()?.zoom ?: 1f
            if (fitted == 0f && zoom != 1f) fitted = zoom
            fitted > 0f && zoom > fitted * 1.3f
        }
        compose.activity.runOnUiThread { compose.activity.onBackPressedDispatcher.onBackPressed() }
        shown("Mathe · handwriting")
    }
}

/** Robolectric's graphics abort the JVM when first used off the test thread, as page pictures are: each kind is drawn here once. */
internal fun warmUp(context: android.content.Context, notebook: File) {
    val fonts = Fonts(context.assets)
    for (ref in NotebookReader.read(notebook).sections.flatMap { it.pages }) for (palette in listOf(Palette.LIGHT, Palette.DARK))
        PageThumbnail.render(ref.load(), notebook, fonts, 64, palette).compress(android.graphics.Bitmap.CompressFormat.WEBP_LOSSY, 85, java.io.ByteArrayOutputStream())
}
