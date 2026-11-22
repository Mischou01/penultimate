package org.penultimate.render.ink

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.double
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.jupiter.api.DynamicTest
import org.junit.jupiter.api.TestFactory
import org.penultimate.format.io.Folder
import org.penultimate.format.json.PyJson
import org.penultimate.format.model.Page
import java.io.File
import kotlin.math.abs
import kotlin.test.assertEquals

/**
 * Every stroke of the sample notebook gets the geometry the desktop computes
 * (spec/render/strokes.json, written by spec/make_render_golden.py).
 */
class StrokeGeometryTest {
    private val golden = (PyJson.parse(File(System.getProperty("golden"), "strokes.json").readText()) as JsonObject)
        .getValue("strokes").jsonArray.map { it.jsonObject }.associateBy { it.getValue("uid").jsonPrimitive.content }

    private val strokes = File(System.getProperty("fixtures"), "notebook").let { book ->
        Folder.children(book).filter { Folder.isSectionDir(it) }.flatMap { Folder.pageFiles(it) }
            .flatMap { Page.read(PyJson.parse(it.readText()) as JsonObject).strokes }
    }

    @TestFactory
    fun `stroke geometry matches the desktop`() = strokes.map { stroke ->
        DynamicTest.dynamicTest("${stroke.uid} ${stroke.shape ?: "freehand"}") {
            val want = golden.getValue(stroke.uid)
            val got = StrokeOutline.of(stroke)
            when (want.getValue("kind").jsonPrimitive.content) {
                "dot" -> {
                    assertEquals(StrokeOutline.Kind.DOT, got.kind)
                    near(want.num("radius"), got.dotRadius, "radius")
                }
                "freehand", "curve" -> {
                    assertEquals(want.getValue("chunks").jsonArray.size, got.chunks.size, "chunk count")
                    val cubics = got.center.filterIsInstance<PathOp.Cubic>()
                    val spans = want.getValue("spans").jsonArray
                    assertEquals(spans.size, cubics.size, "span count")
                    spans.forEachIndexed { i, s ->
                        val c = cubics[i]
                        listOf(c.x1, c.y1, c.x2, c.y2, c.x, c.y).zip(s.jsonArray).forEach { (g, w) ->
                            near(w.jsonPrimitive.double, g, "span $i")
                        }
                    }
                    want.getValue("chunks").jsonArray.forEachIndexed { i, ch ->
                        val (first, end, width) = ch.jsonArray
                        val (ops, gotWidth) = got.chunks[i]
                        assertEquals(end.jsonPrimitive.int - first.jsonPrimitive.int, ops.count { it is PathOp.Cubic }, "chunk $i spans")
                        near(width.jsonPrimitive.double, gotWidth, "chunk $i width")
                    }
                    want["styled_width"]?.let { near(it.jsonPrimitive.double, got.styledWidth, "styled width") }
                    want["head"]?.let { assertOps(it.jsonArray, got.head) }
                    want["shape_width"]?.let { near(it.jsonPrimitive.double, got.shapeWidth, "shape width") }
                }
                "shape" -> {
                    near(want.num("shape_width"), got.shapeWidth, "shape width")
                    assertOps(want.getValue("center").jsonArray, got.center)
                }
            }
        }
    }

    /** Qt's closeSubpath() adds a line back to the start unless the path is already there. */
    private fun assertOps(want: JsonArray, got: List<PathOp>) {
        val flat = mutableListOf<List<Any>>()
        var startX = 0.0
        var startY = 0.0
        var lastX = 0.0
        var lastY = 0.0
        for (op in got) when (op) {
            is PathOp.Move -> { flat += listOf("M", op.x, op.y); startX = op.x; startY = op.y; lastX = op.x; lastY = op.y }
            is PathOp.Line -> { flat += listOf("L", op.x, op.y); lastX = op.x; lastY = op.y }
            is PathOp.Cubic -> { flat += listOf("C", op.x1, op.y1, op.x2, op.y2, op.x, op.y); lastX = op.x; lastY = op.y }
            PathOp.Close -> if (lastX != startX || lastY != startY) flat += listOf("L", startX, startY)
        }
        assertEquals(want.size, flat.size, "path length")
        want.forEachIndexed { i, w ->
            val parts = w.jsonArray
            assertEquals(parts[0].jsonPrimitive.content, flat[i][0], "element $i")
            for (k in 1 until parts.size) near(parts[k].jsonPrimitive.double, flat[i][k] as Double, "element $i")
        }
    }

    private fun JsonObject.num(key: String) = (getValue(key) as JsonPrimitive).double

    private fun near(want: Double, got: Double, what: String) {
        if (abs(want - got) > 1e-9 * maxOf(1.0, abs(want))) throw AssertionError("$what: expected $want, got $got")
    }
}
