package org.penultimate.render.text

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.jupiter.api.DynamicTest
import org.junit.jupiter.api.TestFactory
import org.penultimate.format.json.PyJson
import java.io.File
import kotlin.test.fail

/**
 * Lines fall where Qt puts them (spec/render/text.json, written by
 * spec/make_text_golden.py), given Qt's own measure of each letter: this
 * checks the line breaking rules and the line filling, not the font.
 * With PENULTIMATE_TEXT_GOLDEN set, a notebook of your own is checked too.
 */
class QtLineLayoutTest {
    private fun goldens(): List<File> = listOfNotNull(
        File(System.getProperty("golden"), "text.json"),
        System.getProperty("textGolden")?.let { File(it) },
    )

    private fun JsonArray.ints() = IntArray(size) { this[it].jsonPrimitive.int }

    @TestFactory
    fun `lines fall where Qt puts them`() = goldens().flatMap { file ->
        val golden = PyJson.parse(file.readText()) as JsonObject
        val tabStop = golden["tab_stop"]!!.jsonPrimitive.int
        golden["cases"]!!.jsonArray.map { it.jsonObject }.map { case ->
            DynamicTest.dynamicTest("${file.name}: ${case["name"]!!.jsonPrimitive.content}") {
                val problems = ArrayList<String>()
                for ((b, block) in case["blocks"]!!.jsonArray.map { it.jsonObject }.withIndex()) {
                    val text = block["text"]!!.jsonPrimitive.content
                    val objects = block["obj"]!!.jsonArray.ints().toSet()
                    val empty = block["empty"]!!.jsonArray.ints()
                    val overhang = block["rb"]!!.jsonArray.ints()
                    val p = QtParagraph(
                        text, block["adv"]!!.jsonArray.ints(), block["asc"]!!.jsonArray.ints(), block["desc"]!!.jsonArray.ints(),
                        BooleanArray(text.length) { it in objects }, empty[0], empty[1],
                    ) { overhang.getOrElse(it) { 0 } }
                    val indent = block["indent"]!!.jsonPrimitive.int
                    for (run in block["runs"]!!.jsonArray.map { it.jsonObject }) {
                        val width = run["width"]!!.jsonPrimitive.int
                        // Narrower than two letters (a squeezed table cell), QTextDocumentLayout
                        // lays lines out a second time in ways not ported.
                        if (width < 16 * 64) continue
                        val want = run["lines"]!!.jsonArray.map { it.jsonArray.ints() }
                        val got = QtLineLayout.lines(p, width, indent, tabStop)
                        val shown = { i: Int, l: Int -> text.substring(i.coerceAtMost(text.length), (i + l).coerceAtMost(text.length)).replace(' ', '⏎') }
                        for (i in 0 until maxOf(want.size, got.size)) {
                            val w = want.getOrNull(i)
                            val g = got.getOrNull(i)
                            val wantText = w?.let { shown(it[0], it[1]) }
                            val gotText = g?.let { shown(it.start, it.length + it.trailing) }
                            if (w == null || g == null || w[0] != g.start || w[1] != g.length + g.trailing) {
                                problems += "block $b at ${width / 64.0} px, line ${i + 1}: Qt «$wantText» · port «$gotText»"
                                break
                            }
                            if (w[2] != g.ascent || w[3] != g.descent || w[4] != g.height) {
                                problems += "block $b at ${width / 64.0} px, line ${i + 1} «$wantText»: Qt asc/desc/h ${w[2]}/${w[3]}/${w[4]} · port ${g.ascent}/${g.descent}/${g.height}"
                                break
                            }
                        }
                    }
                }
                if (problems.isNotEmpty()) fail("${problems.size} differences:\n" + problems.take(12).joinToString("\n"))
            }
        }
    }
}
