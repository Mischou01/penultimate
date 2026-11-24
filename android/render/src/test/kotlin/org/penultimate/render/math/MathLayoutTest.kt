package org.penultimate.render.math

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.double
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.jupiter.api.DynamicTest
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.TestFactory
import org.penultimate.format.io.Folder
import org.penultimate.format.json.PyJson
import org.penultimate.format.math.MathNode
import org.penultimate.format.model.Page
import java.awt.Font
import java.awt.font.FontRenderContext
import java.io.File
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * The phone lays every sample equation out as the desktop does
 * (spec/render/math.json, written by spec/make_math_golden.py).
 *
 * Measured through java.awt from the same font files the app bundles. Qt hints
 * its ink boxes at small sizes and AWT does not, so sizes may differ by about
 * a pixel; a wrong constant or a missed rule shows as far more.
 */
class MathLayoutTest {
    private val golden = PyJson.parse(File(System.getProperty("golden"), "math.json").readText()) as JsonObject
    private val measure = AwtMeasure(File("src/main/assets/fonts"))

    private val equations: Map<Pair<String, String>, JsonObject> =
        File(System.getProperty("fixtures"), "notebook").let { book ->
            Folder.children(book).filter { Folder.isSectionDir(it) }.flatMap { Folder.pageFiles(it) }
                .flatMap { Page.read(PyJson.parse(it.readText()) as JsonObject).textBoxes }
                .flatMap { box -> box.equations.map { (id, tree) -> (box.uid to id) to tree.jsonObject } }
                .toMap()
        }

    @Test
    fun `fonts measure as Qt measures them`() {
        for (f in golden.getValue("fonts").jsonArray.map { it.jsonObject }) {
            val font = MFont(f.num("px").toFloat())
            assertEquals(f.num("ascent"), measure.ascent(font).toDouble(), 0.05, "ascent at ${font.px}")
            assertEquals(f.num("descent"), measure.descent(font).toDouble(), 0.05, "descent at ${font.px}")
            assertEquals(f.num("x_height"), measure.xHeight(font).toDouble(), 0.05, "x-height at ${font.px}")
            assertEquals(f.num("cap_height"), measure.capHeight(font).toDouble(), 0.05, "cap height at ${font.px}")
            assertEquals(f.num("advance_x"), measure.advance(font, "x").toDouble(), 0.05, "advance at ${font.px}")
        }
    }

    @TestFactory
    fun `equations lay out as on the desktop`() = golden.getValue("equations").jsonArray.map { it.jsonObject }.map { e ->
        val box = e.getValue("box").jsonPrimitive.content
        val id = e.getValue("id").jsonPrimitive.content
        DynamicTest.dynamicTest("$box/$id") {
            val tree = assertNotNull(MathNode.read(equations.getValue(box to id)))
            val em = (golden.num("point_size") * 96.0 / 72.0).toFloat()
            val got = MathLayout(measure, MFont(em)).layout(tree)
            val errors = ArrayList<String>()
            compare(e.getValue("tree").jsonObject, got, "root", errors)
            assertTrue(errors.isEmpty(), errors.joinToString("\n"))
        }
    }

    @Test
    fun `a tree the desktop cannot read draws nothing`() {
        assertNull(MathNode.read(PyJson.parse("""{"type":"row","children":[{"type":"wobble"}]}""")))
        assertNull(MathNode.read(PyJson.parse("""{"type":"frac","num":{"type":"row","children":[]}}""")))
        assertNotNull(MathNode.read(PyJson.parse("""{"type":"limit","op":"\\lim"}""")))
    }

    private fun compare(want: JsonObject, got: LBox, path: String, errors: MutableList<String>) {
        fun check(name: String, w: Double, g: Float) {
            if (abs(w - g) > TOLERANCE) errors += "$path.$name: desktop %.3f, phone %.3f".format(w, g)
        }
        check("w", want.num("w"), got.width)
        check("a", want.num("a"), got.ascent)
        check("d", want.num("d"), got.descent)
        val kids = (want["kids"] as? JsonArray).orEmpty()
        if (kids.size != got.kids.size) {
            errors += "$path: desktop ${kids.size} children, phone ${got.kids.size}"
            return
        }
        kids.forEachIndexed { i, k ->
            val (dx, dy, child) = k.jsonArray.let { Triple(it[0].jsonPrimitive.double, it[1].jsonPrimitive.double, it[2].jsonObject) }
            check("[$i].dx", dx, got.kids[i].dx)
            check("[$i].dy", dy, got.kids[i].dy)
            compare(child, got.kids[i].box, "$path[$i]", errors)
        }
    }

    private fun JsonObject.num(key: String) = getValue(key).jsonPrimitive.double

    private companion object {
        // One whole pixel of hinting, and float noise on top.
        const val TOLERANCE = 1.01
    }
}

/** [FontMeasure] through java.awt, unhinted, ink rounded out to whole pixels as Qt's is. */
private class AwtMeasure(dir: File) : FontMeasure {
    private val regular = Font.createFont(Font.TRUETYPE_FONT, File(dir, "AdwaitaSans-Regular.ttf"))
    private val italic = Font.createFont(Font.TRUETYPE_FONT, File(dir, "AdwaitaSans-Italic.ttf"))
    private val frc = FontRenderContext(null, true, true)

    private fun awt(f: MFont): Font = (if (f.italic) italic else regular)
        .deriveFont(if (f.weight >= 600) Font.BOLD else Font.PLAIN, Math.round(f.px).toFloat())

    override fun ascent(font: MFont) = awt(font).getLineMetrics("x", frc).ascent
    override fun descent(font: MFont) = awt(font).getLineMetrics("x", frc).descent
    override fun xHeight(font: MFont) = -outline(font, "x").y.toFloat()
    override fun capHeight(font: MFont) = -outline(font, "H").y.toFloat()
    override fun advance(font: MFont, text: String) = awt(font).createGlyphVector(frc, text).advance()

    override fun ink(font: MFont, text: String): Ink {
        val r = outline(font, text)
        if (r.isEmpty) return Ink(0f, 0f, 0f, 0f)
        return Ink(floor(r.minX).toFloat(), floor(r.minY).toFloat(), ceil(r.maxX).toFloat(), ceil(r.maxY).toFloat())
    }

    private fun outline(font: MFont, text: String) = awt(font).createGlyphVector(frc, text).visualBounds

    private fun java.awt.font.GlyphVector.advance(): Float =
        if (numGlyphs == 0) 0f else getGlyphPosition(numGlyphs).x.toFloat()
}
