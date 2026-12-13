package org.penultimate.app

import androidx.activity.ComponentActivity
import androidx.compose.foundation.lazy.LazyListState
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
