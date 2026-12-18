package org.penultimate.app

import androidx.activity.ComponentActivity
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTouchInput
import androidx.test.core.app.ApplicationProvider
import com.github.takahirom.roborazzi.captureScreenRoboImage
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.penultimate.app.data.Thumbnails
import org.penultimate.app.ui.GraphScreen
import org.penultimate.app.ui.Graphing
import org.penultimate.app.ui.PenultimateTheme
import org.penultimate.format.graph.NodeKind
import org.penultimate.format.graph.Relation
import org.penultimate.format.io.NotebookReader
import org.penultimate.render.PageThumbnail
import org.penultimate.render.Palette
import org.penultimate.render.text.Fonts
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File
import kotlinx.coroutines.runBlocking

/** The graph under a finger: what a tap, a drag and the chips do. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], qualifiers = "w411dp-h891dp-xxhdpi")
class GraphScreenTest {
    @get:Rule val compose = createAndroidComposeRule<ComponentActivity>()

    private val context = ApplicationProvider.getApplicationContext<android.content.Context>()
    private val folder = File(System.getProperty("fixtures"), "notebook")
    private val book = NotebookReader.read(folder)
    private val graphing = Graphing()
    private val opened = mutableListOf<String>()

    private fun open() {
        // Robolectric's graphics must be used on the test thread before any other: every page is drawn once here.
        val fonts = Fonts(context.assets)
        for (ref in book.sections.flatMap { it.pages }) PageThumbnail.render(ref.load(), folder, fonts, 64, Palette.LIGHT)
        compose.setContent {
            PenultimateTheme { GraphScreen(book, graphing, Thumbnails(context, folder), {}, { opened += it.uid }, { opened += it }) }
        }
        compose.waitUntil(20_000) { graphing.graph != null && !graphing.awake }
    }

    private fun dot(kind: NodeKind) = graphing.graph!!.nodes.indexOfFirst { it.kind == kind }
    private fun at(node: Int): Offset = graphing.toView(graphing.layout.x[node], graphing.layout.y[node])
    private fun canvas() = compose.onNodeWithContentDescription("Graph of the notebook")

    @Test
    fun aTappedPageShowsItsCardAndOpens() {
        open()
        val page = dot(NodeKind.PAGE)
        canvas().performTouchInput { down(at(page)); up() }
        compose.onNodeWithText("Open").assertIsDisplayed()
        captureScreenRoboImage(File(System.getProperty("shots") ?: "build/shots", "graph-picked.png").path)
        compose.onNodeWithText("Open").performClick()
        assertEquals(listOf(graphing.graph!!.nodes[page].uid), opened)
        canvas().performTouchInput { down(at(page)); up() }
        compose.waitForIdle()
        assertEquals(-1, graphing.picked)
    }

    @Test
    fun aSectionOpensToo() {
        open()
        val section = dot(NodeKind.SECTION)
        canvas().performTouchInput { down(at(section)); up() }
        compose.onNodeWithText("Open").performClick()
        assertEquals(listOf(graphing.graph!!.nodes[section].uid), opened)
    }

    @Test
    fun aDotFollowsTheFingerAndIsLetGo() {
        open()
        val page = dot(NodeKind.PAGE)
        val from = at(page)
        val to = from + Offset(150f, 180f)
        compose.mainClock.autoAdvance = false // a held dot keeps the rest moving: it is never idle
        canvas().performTouchInput { down(from); moveTo(from + Offset(75f, 90f)); moveTo(to) }
        compose.mainClock.advanceTimeBy(500)
        assertEquals(page, graphing.layout.held)
        assertTrue((at(page) - to).getDistance() < 2f)
        canvas().performTouchInput { up() }
        compose.mainClock.autoAdvance = true
        compose.waitUntil(20_000) { !graphing.awake }
        assertEquals(-1, graphing.layout.held)
        assertEquals(-1, graphing.picked)
    }

    @Test
    fun anEmptySpotMovesTheViewAndTwoFingersZoom() {
        open()
        val empty = Offset(8f, graphing.view.height - 8f)
        assertEquals(-1, graphing.nodeAt(empty, 72f))
        val centre = graphing.centre
        canvas().performTouchInput { down(empty); moveTo(empty + Offset(60f, -60f)); moveTo(empty + Offset(120f, -120f)); up() }
        assertTrue(graphing.centre.x < centre.x && graphing.centre.y > centre.y)
        val scale = graphing.scale
        canvas().performTouchInput {
            down(0, center - Offset(100f, 0f)); down(1, center + Offset(100f, 0f))
            for (i in 1..5) { updatePointerTo(0, center - Offset(100f + 30f * i, 0f)); updatePointerTo(1, center + Offset(100f + 30f * i, 0f)); move() }
            up(0); up(1)
        }
        assertTrue(graphing.scale > scale * 1.5f)
        assertEquals(-1, graphing.layout.held)
        assertEquals(-1, graphing.picked)
    }

    @Test
    fun aChipHidesItsDots() {
        open()
        val tag = dot(NodeKind.TAG)
        assertTrue(graphing.visible(tag))
        canvas().performTouchInput { down(at(tag)); up() }
        compose.waitForIdle()
        assertEquals(tag, graphing.picked)
        compose.onNodeWithText("Tags").performClick()
        assertFalse(graphing.visible(tag))
        assertEquals(-1, graphing.picked)
        assertFalse(Relation.TAG in graphing.shown)
    }

    @Test
    fun readAgainUnchangedItStaysAsItWas() {
        open()
        val before = graphing.graph
        runBlocking { graphing.load(NotebookReader.read(folder)) }
        assertSame(before, graphing.graph)
    }
}
