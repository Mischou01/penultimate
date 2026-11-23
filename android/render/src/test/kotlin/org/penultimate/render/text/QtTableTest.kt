package org.penultimate.render.text

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.double
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.jupiter.api.DynamicTest
import org.junit.jupiter.api.TestFactory
import org.penultimate.format.html.Block
import org.penultimate.format.html.QtHtml
import org.penultimate.format.json.PyJson
import java.io.File
import kotlin.math.abs
import kotlin.test.assertTrue

/**
 * Cells sit where Qt puts them (spec/render/tables.json, written by
 * spec/make_table_golden.py), given Qt's own measure of the text: this checks
 * the column and row logic, not the font.
 */
class QtTableTest {
    private val golden = PyJson.parse(File(System.getProperty("golden"), "tables.json").readText()) as JsonObject

    private fun JsonObject.num(key: String) = this[key]!!.jsonPrimitive.double.toFloat()

    @TestFactory
    fun `cells sit where Qt puts them`() = golden["cases"]!!.jsonArray.map { it.jsonObject }.map { case ->
        DynamicTest.dynamicTest(case["name"]!!.jsonPrimitive.content) {
            val block = QtHtml.parse(case["html"]!!.jsonPrimitive.content).blocks.single { it.kind == Block.Kind.TABLE }
            val columns = block.rows.maxOf { it.size }
            val qt = QtTable(block.table!!, columns, block.rows.size)
            val cells = case["cells"]!!.jsonArray.map { it.jsonObject }
            val min = FloatArray(columns)
            val max = FloatArray(columns)
            val content = FloatArray(block.rows.size)
            for (cell in cells) {
                val r = cell["row"]!!.jsonPrimitive.int
                val c = cell["column"]!!.jsonPrimitive.int
                min[c] = maxOf(min[c], cell.num("min"))
                max[c] = maxOf(max[c], cell.num("max"))
                content[r] = maxOf(content[r], cell.num("height"))
            }
            val widths = qt.widths(case.num("width"), min, max)
            val xs = qt.columnPositions(widths)
            val ys = qt.rowPositions(FloatArray(block.rows.size) { qt.rowHeight(it, content[it]) })
            for (cell in cells) {
                val r = cell["row"]!!.jsonPrimitive.int
                val c = cell["column"]!!.jsonPrimitive.int
                val x = xs[c] + qt.padLeft(c)
                val y = ys[r] + qt.padTop(r)
                val w = widths[c] - qt.padLeft(c) - qt.padRight(c)
                assertTrue(
                    abs(x - cell.num("x")) <= 0.5 && abs(y - cell.num("y")) <= 0.5 && abs(w - cell.num("width")) <= 0.5,
                    "cell $r,$c: x $x y $y width $w; Qt x ${cell["x"]} y ${cell["y"]} width ${cell["width"]}",
                )
            }
        }
    }
}
