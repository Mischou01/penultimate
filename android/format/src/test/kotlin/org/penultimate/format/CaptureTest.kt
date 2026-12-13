package org.penultimate.format

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import org.penultimate.format.model.Capture
import org.penultimate.format.model.PageGeometry
import java.io.File
import java.nio.file.Files
import kotlin.test.Test
import kotlin.test.assertEquals

/** A captured page is written as the desktop writes it (spec/make_capture_golden.py). */
class CaptureTest {
    private val fixtures = File(System.getProperty("fixtures") ?: "../../spec/fixtures")
    private val golden = PyJson.parse(File(fixtures, "capture_pages.json").readText()) as JsonObject

    @Test
    fun matchesTheDesktop() {
        val now = Py.toFloat(golden["now"])!!
        val device = golden["device"] as JsonObject
        for (case in (golden["cases"] as JsonArray).map { it as JsonObject }) {
            val dir = Files.createTempDirectory("capture").toFile()
            val parts = (case["parts"] as JsonArray).map { it as JsonObject }.map { p ->
                val file = File(fixtures, "notebook/assets/${Py.string(p["file"])}")
                val ext = "." + file.extension
                val sha = Capture.store(dir, file.inputStream(), ext)
                val uids = (p["uids"] as JsonArray).map { Py.string(it)!! }
                if (ext == ".pdf") Capture.Pdf(sha, (p["sizes_pt"] as JsonArray).map { s ->
                    (s as JsonArray).let { Py.toFloat(it[0])!! to Py.toFloat(it[1])!! }
                }, Py.string(p["source"])!!, uids)
                else (p["size_px"] as JsonArray).let { Capture.Image(sha, ext, Py.toInt(it[0])!!.toInt(), Py.toInt(it[1])!!.toInt(), uids[0]) }
            }
            val page = Capture.page(Py.string(case["page"])!!, Py.string(case["title"])!!, now, device, parts)
            assertEquals(Py.string(case["written"]), PyJson.compact(page.toJson()), Py.string(case["title"]))
            assertEquals((case["assets"] as JsonArray).map { Py.string(it) }, File(dir, "assets").list()!!.sorted())
            dir.deleteRecursively()
        }
    }

    /** A fixture page by its uid (folder names are spelled differently on different file systems). */
    private fun page(uid: String) = org.penultimate.format.io.PageFile.load(
        File(fixtures, "notebook").walk().first { it.name == "$uid.page" }).page
    private val photo = Capture.Image("ab".repeat(32), ".jpg", 300, 400, "cafe0000aa01")
    private val sheet = Capture.Pdf("cd".repeat(32), listOf(595.0 to 842.0), "cafe0000aa02", listOf("cafe0000aa03"))

    @Test
    fun onFixedPaperEachCardGetsASheetOfItsOwn() {
        val before = page("9e04e9a6e223")
        val after = Capture.appendTo(before, listOf(photo, sheet), 1795100000.5)
        assertEquals(5, PageGeometry.sheetCount(after))
        assertEquals(listOf("a5", "a4", "a4", "a4"), PageGeometry.sheetLayouts(after).map { it.value })
        val rects = PageGeometry.sheetRects(after)
        for ((card, rect) in after.mediaItems.takeLast(2).zip(rects.takeLast(2))) {
            kotlin.test.assertTrue(card.x >= rect.x + Capture.GAP - 1e-9 && card.x + card.width <= rect.right - Capture.GAP + 1e-9)
            kotlin.test.assertTrue(card.y >= rect.y + Capture.GAP - 1e-9 && card.y + card.height <= rect.bottom - Capture.GAP + 1e-9)
        }
        assertEquals(before.textBoxes, after.textBoxes)
    }

    @Test
    fun inAColumnItGoesBelowWhatIsThere() {
        val before = page("36a954296732")
        val bottom = Capture.contentBottom(before)!!
        val after = Capture.appendTo(before, listOf(photo), 1795100000.5)
        val card = after.mediaItems.last()
        assertEquals(bottom + Capture.GAP, card.y, 1e-9)
        assertEquals(0.0, card.x)
        assertEquals(PageGeometry.templateSize(before)!!.first, card.width, 1e-9)
        assertEquals(before.mediaItems.size + 1, after.mediaItems.size)
    }

    @Test
    fun onAnEmptyEndlessPageItStartsUnderTheTitle() {
        val after = Capture.appendTo(page("b846a8f3f5b2"), listOf(sheet), 1795100000.5)
        val card = after.mediaItems.single()
        assertEquals(PageGeometry.CONTENT_TOP_Y, card.y)
        assertEquals(-card.width / 2, card.x, 1e-9)
    }
}
