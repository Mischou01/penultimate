package org.penultimate.format

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import org.penultimate.format.model.Capture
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
}
