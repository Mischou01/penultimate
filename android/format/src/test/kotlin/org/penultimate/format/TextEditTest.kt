package org.penultimate.format

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.DynamicTest
import org.junit.jupiter.api.TestFactory
import org.penultimate.format.html.QtHtml
import org.penultimate.format.html.QtHtmlWriter
import org.penultimate.format.html.TextEdit
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import java.io.File
import kotlin.random.Random

/**
 * Text boxes read, written and edited here come out as the desktop saves them
 * (spec/make_text_edit_golden.py). `-Dtext_edits=<file>` takes another golden,
 * made from a notebook of your own.
 */
class TextEditTest {
    private val golden = PyJson.parse(
        File(System.getProperty("text_edits") ?: "${System.getProperty("fixtures") ?: "../../spec/fixtures"}/text_edits.json").readText(),
    ) as JsonObject

    @TestFactory
    fun `html is written back as Qt writes it`() = (golden["written"] as JsonArray).map { raw ->
        val case = raw as JsonObject
        DynamicTest.dynamicTest(Py.string(case["name"])!!) {
            val html = Py.string(case["html"])!!
            val written = Py.string(case["written"])!!
            assertTrue(QtHtml.parse(html).complete, "has html the phone can't keep")
            assertEquals(level(written), level(QtHtmlWriter.write(QtHtml.parse(written))))
            // A table is written back as it was read, not as Qt would put it.
            if ("<table" !in html) assertEquals(level(written), level(QtHtmlWriter.write(QtHtml.parse(html))))
        }
    }

    @TestFactory
    fun `typing and formatting come out as on the desktop`() = (golden["edits"] as JsonArray).map { raw ->
        val case = raw as JsonObject
        DynamicTest.dynamicTest(Py.string(case["name"])!!) {
            val edit = TextEdit(QtHtml.parse(Py.string(case["html"])!!))
            for (step in case["steps"] as JsonArray) edit.run(step as JsonArray)
            assertEquals(Py.string(case["text"]), edit.text)
            // The golden is what the desktop saves after opening it again, which makes a heading's text bold.
            val reopened = QtHtml.parse(QtHtmlWriter.write(edit.rich))
            assertEquals(level(Py.string(case["written"])!!), level(QtHtmlWriter.write(reopened)))
            assertEquals(Py.toInt(case["caret"])!!.toInt(), edit.caret)
            // What was written reads back as the same text.
            assertEquals(edit.text, TextEdit(QtHtml.parse(QtHtmlWriter.write(edit.rich))).text)
        }
    }

    @TestFactory
    fun `whatever is done to a text reads back as it was left`() = (golden["written"] as JsonArray).map { raw ->
        val case = raw as JsonObject
        DynamicTest.dynamicTest(Py.string(case["name"])!!) {
            val source = QtHtml.parse(Py.string(case["written"])!!)
            if (source.complete) repeat(20) { seed ->
                val random = Random(seed)
                val edit = TextEdit(source)
                val done = ArrayList<String>()
                repeat(25) {
                    done += edit.anything(random)
                    val n = edit.text.length
                    assertTrue(edit.caret in 0..n && edit.anchor in 0..n, "caret off the text after $done")
                    val html = QtHtmlWriter.write(edit.rich)
                    val back = QtHtml.parse(html)
                    assertTrue(back.complete, "incomplete after $done")
                    assertEquals(edit.rich.let { TextEdit(it).text }, TextEdit(back).text, "seed $seed after $done")
                    val again = QtHtmlWriter.write(back)
                    assertEquals(again, QtHtmlWriter.write(QtHtml.parse(again)), "seed $seed after $done")
                }
            }
        }
    }

    /** One thing a person might do, named. */
    private fun TextEdit.anything(random: Random): String {
        val n = text.length
        fun place() = random.nextInt(n + 1)
        return when (random.nextInt(16)) {
            0, 1 -> place().let { select(it); "caret $it" }
            2 -> (place() to place()).let { (a, b) -> select(a, b); "select $a $b" }
            3, 4 -> listOf("a", "wort ", "- ", "\n", "1. ", "# ", "**x**", "[] ", "> ", "---", "\u2028", "ä😀", "a\nb", "`c`").random(random).let { p -> type(p); "type '$p'" }
            5, 6 -> { backspace(); "back" }
            7 -> { delete(); "delete" }
            8 -> { tab(random.nextBoolean()); "tab" }
            9 -> {
                val letters = !selecting || text.substring(start, end).any { it != '\n' && it != '￼' }
                val was = bold to shownStyle.strike
                if (random.nextBoolean()) { toggleBold(); if (letters) assertTrue(bold != was.first, "bold did not switch") }
                else { toggleStrike(); if (letters) assertTrue(shownStyle.strike != was.second, "strikethrough did not switch") }
                "style"
            }
            10 -> { toggleList(random.nextBoolean()); "list" }
            11 -> { toggleChecks(); "checks" }
            12 -> { toggleHeading(1 + random.nextInt(3)); "heading" }
            13 -> { if (random.nextBoolean()) highlight("#ffdd00") else colour("#c0392b"); "colour" }
            14 -> copied().let { c -> select(place()); paste(c); "copy and paste" }
            else -> { indent(if (random.nextBoolean()) 1 else -1); "indent" }
        }
    }

    private fun TextEdit.run(step: JsonArray) {
        fun int(i: Int) = Py.toInt(step[i])!!.toInt()
        when (val name = Py.string(step[0])) {
            "type" -> Py.string(step[1])!!.forEach { type(it.toString()) }
            "return" -> type("\n")
            "back" -> backspace()
            "tab" -> tab()
            "untab" -> tab(back = true)
            "caret" -> select(int(1))
            "select" -> select(int(1), int(2))
            "bold" -> toggleBold()
            "italic" -> toggleItalic()
            "underline" -> toggleUnderline()
            "strike" -> toggleStrike()
            "color" -> colour(Py.string(step[1])!!.takeIf { it != "auto" })
            "highlight" -> highlight(Py.string(step[1]))
            "list" -> when (Py.string(step[1])) {
                "check" -> toggleChecks()
                "bullet" -> toggleList(ordered = false)
                else -> toggleList(ordered = true)
            }
            "tick" -> tick(locate(int(1)).first)
            else -> error("no such step: $name")
        }
    }

    /** Qt cuts an opacity to 1/255 each time it reads one (0.352941 becomes 0.34902): the same colour to within that. */
    private fun level(html: String) = Regex("""(0\.\d+)\)""").replace(html) { "%.2f)".format(it.groupValues[1].toDouble()) }
}
