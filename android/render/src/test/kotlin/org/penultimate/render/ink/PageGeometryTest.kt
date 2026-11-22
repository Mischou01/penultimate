package org.penultimate.render.ink

import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.double
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.jupiter.api.Test
import org.penultimate.format.io.Folder
import org.penultimate.format.json.PyJson
import org.penultimate.format.model.Page
import org.penultimate.format.model.PageGeometry
import java.io.File
import kotlin.math.abs
import kotlin.test.assertEquals

/** Sheets, column width and content axis match the desktop's (spec/render/strokes.json "pages"). */
class PageGeometryTest {
    @Test
    fun `page geometry matches the desktop`() {
        val golden = (PyJson.parse(File(System.getProperty("golden"), "strokes.json").readText()) as JsonObject)
            .getValue("pages").jsonArray.map { it.jsonObject }.associateBy { it.getValue("uid").jsonPrimitive.content }
        val book = File(System.getProperty("fixtures"), "notebook")
        val pages = Folder.children(book).filter { Folder.isSectionDir(it) }.flatMap { Folder.pageFiles(it) }
            .map { Page.read(PyJson.parse(it.readText()) as JsonObject) }
        assertEquals(golden.size, pages.size)
        for (page in pages) {
            val want = golden.getValue(page.uid)
            val rects = PageGeometry.sheetRects(page)
            val wantRects = want.getValue("sheet_rects").jsonArray
            assertEquals(wantRects.size, rects.size, page.title)
            wantRects.forEachIndexed { i, r ->
                val (x, y, w, h) = r.jsonArray.map { it.jsonPrimitive.double }
                listOf(x to rects[i].x, y to rects[i].y, w to rects[i].width, h to rects[i].height)
                    .forEach { (a, b) -> near(a, b, page.title) }
            }
            val template = PageGeometry.templateSize(page)
            if (want["template_size"] == JsonNull) assertEquals(null, template, page.title)
            else want.getValue("template_size").jsonArray.map { it.jsonPrimitive.double }.let { (w, h) ->
                near(w, template!!.first, page.title); near(h, template.second, page.title)
            }
            val (x, centred) = PageGeometry.contentAnchor(page)
            near(want.getValue("anchor_x").jsonPrimitive.double, x, page.title)
            assertEquals(want.getValue("anchor_centred").jsonPrimitive.boolean, centred, page.title)
        }
    }

    private fun near(want: Double, got: Double, what: String) {
        if (abs(want - got) > 1e-9 * maxOf(1.0, abs(want))) throw AssertionError("$what: expected $want, got $got")
    }
}
