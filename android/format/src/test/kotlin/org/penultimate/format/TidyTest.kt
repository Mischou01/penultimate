package org.penultimate.format

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.penultimate.format.io.Tidy
import org.penultimate.format.io.Trash
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import java.io.File
import java.nio.file.Files
import java.time.LocalDate
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** Every tidy-up the phone makes writes what the desktop writes (spec/make_tidy_golden.py). */
class TidyTest {
    private val fixtures = File(System.getProperty("fixtures") ?: "../../spec/fixtures")
    private val golden = PyJson.parse(File(fixtures, "tidy_edits.json").readText()) as JsonObject
    private val device = PyJson.parse("""{"kind":"laptop","name":"Spec laptop"}""") as JsonObject

    private fun tree(root: File): Map<String, String> = root.walkTopDown()
        .filter { it.isFile && ".history" !in it.path && "/.index/" !in it.path }
        .associate { it.relativeTo(root).invariantSeparatorsPath to it.readText() }

    @Test
    fun matchesTheDesktop() {
        val now = Py.toFloat(golden["now"])!!
        val today = LocalDate.parse(Py.string(golden["today"]))
        for (case in (golden["cases"] as JsonArray).map { it as JsonObject }) {
            val op = Py.string(case["op"])!!
            val dir = Files.createTempDirectory("tidy").toFile()
            File(fixtures, "notebook").copyRecursively(dir)
            val before = tree(dir)
            val uids = (golden["uids"] as JsonArray).map { Py.string(it)!! }.iterator()
            fun tidy() = Tidy(dir, now, device) { uids.next() }
            fun s(key: String) = Py.string(case[key])!!
            when (op) {
                "rename_page" -> tidy().renamePage(s("page"), s("title"))
                "rename_section" -> tidy().renameSection(s("section"), s("title"))
                "new_page" -> tidy().newPage(s("section"), today)
                "duplicate_page" -> tidy().duplicatePage(s("page"))
                "move_page" -> tidy().movePage(s("page"), s("section"), Py.toInt(case["index"])!!.toInt())
                "delete_page" -> tidy().deletePage(s("page"))
                "new_section" -> tidy().newSection((case["parent"] as? JsonPrimitive)?.let { Py.string(it) })
                "move_section" -> tidy().moveSection(s("section"), (case["parent"] as? JsonPrimitive)?.let { Py.string(it) }, (case["before"] as? JsonPrimitive)?.let { Py.string(it) })
                "delete_section" -> tidy().deleteSection(s("section"))
                "restore" -> assertTrue(tidy().restore(s("entry")))
                "delete_then_restore" -> { tidy().deletePage(s("page")); assertTrue(tidy().restore(s("page"))) }
                "delete_section_then_restore" -> { tidy().deleteSection(s("section")); assertTrue(tidy().restore(s("section"))) }
                else -> error("unknown case $op")
            }
            val after = tree(dir)
            val written = (case["written"] as JsonObject).mapValues { Py.string(it.value)!! }
            val removed = (case["removed"] as JsonArray).map { Py.string(it)!! }
            val label = "$op ${case["page"] ?: case["section"] ?: ""}"
            assertEquals(written.keys.sorted(), after.filter { (k, v) -> before[k] != v }.keys.sorted(), "$label: files written")
            for ((path, text) in written) {
                val got = after[path] ?: ""
                val at = text.indices.firstOrNull { it >= got.length || text[it] != got[it] } ?: got.length.takeIf { it != text.length }
                if (at != null) assertEquals(text.substring(maxOf(0, at - 80), minOf(text.length, at + 80)),
                    got.substring(maxOf(0, at - 80), minOf(got.length, at + 80)), "$label: $path differs at $at")
            }
            assertEquals(removed.sorted(), before.keys.filter { it !in after }.sorted(), "$label: files removed")
            dir.deleteRecursively()
        }
    }

    @Test
    fun severalPagesMoveAndGoInOneGo() {
        val dir = Files.createTempDirectory("several").toFile()
        File(fixtures, "notebook").copyRecursively(dir)
        fun pages(uid: String) = org.penultimate.format.io.NotebookReader.read(dir).sections.first { it.uid == uid }.pages.map { it.uid }
        val (mathe, papier) = "ead4ba21caf4" to "c809705f1c94"
        val (there, moving) = pages(papier) to pages(mathe)
        assertEquals(2, moving.size)
        Tidy(dir, 1795100000.0, device).apply { for (p in moving) movePage(p, papier, -1) }
        assertEquals(emptyList(), pages(mathe))
        assertEquals(there + moving, pages(papier))
        Tidy(dir, 1795100001.0, device).apply { for (p in moving) deletePage(p) }
        assertEquals(there, pages(papier))
        assertTrue(Trash.list(dir).map { it.uid }.containsAll(moving))
        dir.deleteRecursively()
    }

    @Test
    fun listsTheTrashNewestFirst() {
        val dir = Files.createTempDirectory("trash").toFile()
        File(fixtures, "notebook").copyRecursively(dir)
        Tidy(dir, 1795100000.0, device).deleteSection("c809705f1c94")
        val entries = Trash.list(dir)
        assertEquals(listOf("c809705f1c94", "6bea882351f5"), entries.map { it.uid })
        assertEquals(listOf(true, false), entries.map { it.isSection })
        assertEquals(listOf(4, 1), entries.map { it.pageCount })
        dir.deleteRecursively()
    }
}
