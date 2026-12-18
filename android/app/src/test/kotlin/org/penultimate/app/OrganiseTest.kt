package org.penultimate.app

import androidx.activity.ComponentActivity
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.longClick
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTouchInput
import androidx.test.core.app.ApplicationProvider
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.penultimate.app.data.Thumbnails
import org.penultimate.app.ui.PenultimateTheme
import org.penultimate.app.ui.Screen
import org.penultimate.app.ui.SectionScreen
import org.penultimate.app.ui.sectionGrid
import org.penultimate.format.io.NotebookReader
import org.penultimate.format.io.Tidy
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull

/** A section's page cards: a tap opens one, a hold offers its menu, a hold and drag puts it elsewhere. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], qualifiers = "w411dp-h891dp-xxhdpi")
class OrganiseTest {
    @get:Rule val compose = createAndroidComposeRule<ComponentActivity>()

    private val context = ApplicationProvider.getApplicationContext<android.content.Context>()
    private val folder = File(context.filesDir, "organise").apply {
        deleteRecursively()
        File(System.getProperty("fixtures"), "notebook").copyRecursively(this)
    }
    private val book = NotebookReader.read(folder)
    private val papier = book.sections.first { it.title == "Papier" }
    private var opened: String? = null
    private val asked = mutableListOf<Tidy.() -> Screen?>()

    private fun show() = compose.setContent {
        PenultimateTheme {
            SectionScreen(book, papier, Thumbnails(context, folder), LazyListState(), {}, {}, { opened = it.uid }, organise = { asked += it })
        }
    }

    @Test
    fun tapOpens() {
        show()
        compose.onNodeWithText("A5 · Squares").performClick()
        compose.waitForIdle()
        assertEquals("c0d99a70cf43", opened)
    }

    @Test
    fun holdOffersTheMenu() {
        show()
        compose.onNodeWithText("A5 · Squares").performTouchInput { longClick() }
        compose.waitForIdle()
        compose.onNodeWithText("Move to…").assertIsDisplayed()
        assertNull(opened)
    }

    private fun hold(text: String) {
        compose.onNodeWithText(text).performTouchInput { longClick() }
        compose.waitForIdle()
    }

    private fun tap(text: String) {
        compose.onNodeWithText(text).performClick()
        compose.waitForIdle()
    }

    @Test
    fun severalPagesArePickedAndMoved() {
        show()
        hold("A5 · Squares")
        tap("Select")
        compose.onNodeWithText("1 selected").assertIsDisplayed()
        tap("Letter · Music")
        compose.onNodeWithText("2 selected").assertIsDisplayed()
        // A hold picks as well, rather than offering the menu.
        hold("A5 Infinite · Cornell")
        compose.onNodeWithText("3 selected").assertIsDisplayed()
        tap("A5 Infinite · Cornell")
        tap("Move to…")
        tap("Mathe")
        assertNull(opened)
        Tidy(folder, 1795100000.0, null).apply { asked.single()() }
        val after = NotebookReader.read(folder).sections.associate { s -> s.title to s.pages.map { it.uid } }
        assertEquals(listOf("b82d2b24364e", "3fb97adfd831"), after["Papier"])
        assertEquals(setOf("c0d99a70cf43", "cb499372aed3"), after.getValue("Mathe").toSet() - book.sections.first { it.title == "Mathe" }.pages.map { it.uid }.toSet())
        // Nothing is picked any more: a tap opens again.
        tap("Letter · Music")
        assertEquals("cb499372aed3", opened)
    }

    @Test
    fun theLastOneLetGoEndsPicking() {
        show()
        hold("A5 · Squares")
        tap("Select")
        tap("A5 · Squares")
        compose.onNodeWithText("1 selected").assertDoesNotExist()
        tap("A5 · Squares")
        assertEquals("c0d99a70cf43", opened)
    }

    /** The notebook's top sections, as Home lays them out. */
    private fun showSections() {
        val top = book.sections.filter { it.parentUid == null && !it.hidden }
        compose.setContent {
            PenultimateTheme {
                var held by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf<org.penultimate.format.io.Section?>(null) }
                val drag = androidx.compose.runtime.remember { org.penultimate.app.ui.CardDrag() }
                org.penultimate.app.ui.SectionMenu(book, held, { asked += it }) { held = null }
                androidx.compose.foundation.lazy.LazyColumn { sectionGrid(top, book, 2, drag, { opened = it }, { held = it }) { asked += it } }
            }
        }
    }

    private fun order() = NotebookReader.read(folder).sections.filter { it.parentUid == null && !it.hidden }.map { it.title }

    @Test
    fun aSectionIsDraggedToAnotherPlace() {
        showSections()
        val before = order()
        assertEquals(2, before.take(2).size)
        val (first, second) = before
        val from = compose.onNodeWithText(first).fetchSemanticsNode().boundsInRoot
        val onto = compose.onNodeWithText(second).fetchSemanticsNode().boundsInRoot
        compose.onNodeWithText(first).performTouchInput {
            down(center)
            advanceEventTime(1000)
            for (i in 1..10) moveBy(Offset(onto.center.x - from.center.x, onto.center.y - from.center.y) / 10f)
            up()
        }
        compose.waitForIdle()
        assertNull(opened)
        Tidy(folder, 1795100000.0, null).apply { asked.single()() }
        assertEquals(listOf(second, first) + before.drop(2), order())
    }

    @Test
    fun aHeldSectionMovesIntoAnother() {
        showSections()
        tap("Papier")
        assertEquals(papier.uid, opened)
        hold("Papier")
        tap("Move to…")
        compose.onNodeWithText("Top level").assertDoesNotExist()
        compose.onAllNodes(androidx.compose.ui.test.hasText("Mathe"))[1].performClick()
        compose.waitForIdle()
        Tidy(folder, 1795100000.0, null).apply { asked.single()() }
        val sections = NotebookReader.read(folder).sections
        assertEquals(sections.first { it.title == "Mathe" }.uid, sections.first { it.title == "Papier" }.parentUid)
    }

    @Test
    fun holdAndDragPutsItThere() {
        show()
        val from = compose.onNodeWithText("A5 Infinite · Cornell").fetchSemanticsNode().boundsInRoot
        val onto = compose.onNodeWithText("Letter · Music").fetchSemanticsNode().boundsInRoot
        compose.onNodeWithText("A5 Infinite · Cornell").performTouchInput {
            down(center)
            advanceEventTime(1000)
            val by = Offset(onto.center.x - from.center.x, onto.center.y - from.center.y - 200f)
            for (i in 1..10) moveBy(by / 10f)
            up()
        }
        compose.waitForIdle()
        assertNull(opened)
        assertEquals(1, asked.size)
        Tidy(folder, 1795100000.0, null).apply { asked[0]() }
        assertEquals(listOf("c0d99a70cf43", "cb499372aed3", "b82d2b24364e", "3fb97adfd831"),
            NotebookReader.read(folder).sections.first { it.title == "Papier" }.pages.map { it.uid })
    }
}
