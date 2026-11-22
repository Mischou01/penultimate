package org.penultimate.format

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.junit.jupiter.api.DynamicTest
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.TestFactory
import org.penultimate.format.io.Folder
import org.penultimate.format.io.NotebookReader
import org.penultimate.format.io.PageHeader
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import org.penultimate.format.json.fields
import org.penultimate.format.model.Agenda
import org.penultimate.format.model.Page
import java.io.File
import java.time.LocalDate
import kotlin.test.assertEquals
import kotlin.test.assertNotNull

/**
 * The Android side of the format contract: the phone reads every fixture the
 * way the desktop does (`<fixture>.expected.json`, written by
 * spec/make_fixtures.py), and writes the desktop's files back byte for byte.
 */
class FixtureTest {
    private val fixtures = File(System.getProperty("fixtures") ?: "../../spec/fixtures")
    private val notebook = File(fixtures, "notebook")
    private val names = listOf("notebook", "edge_cases")

    @TestFactory
    fun `reads each fixture as the desktop does`() = names.map { name ->
        DynamicTest.dynamicTest(name) {
            val expected = PyJson.parse(File(fixtures, "$name.expected.json").readText())
            assertJsonEquals(expected, describe(File(fixtures, name), expected as JsonObject))
        }
    }

    @TestFactory
    fun `writes every page back byte for byte`() = pageFiles(notebook).map { file ->
        DynamicTest.dynamicTest("${file.parentFile.name}/${file.name}") {
            val raw = file.readText(Charsets.UTF_8)
            val page = Page.read(PyJson.parse(raw) as JsonObject)
            assertEquals(raw, PyJson.compact(page.toJson()))
        }
    }

    @TestFactory
    fun `reads a page header without its ink`() = pageFiles(notebook).map { file ->
        DynamicTest.dynamicTest(file.name) {
            val raw = file.readBytes()
            val header = assertNotNull(PageHeader.cut(raw))
            val keys = (PyJson.parse(String(raw, Charsets.UTF_8)) as JsonObject).keys.toList()
            assertEquals(keys.dropLast(Page.CONTENT_KEYS.size), header.keys.toList())
            assertEquals(Page.CONTENT_KEYS, keys.takeLast(Page.CONTENT_KEYS.size))
        }
    }

    @Test
    fun `writes the metadata files in the desktop's spelling`() {
        val metadata = listOf(File(notebook, Folder.WORKSPACE)) +
            Folder.children(notebook).filter { Folder.isSectionDir(it) }.map { File(it, Folder.SECTION) }
        for (file in metadata) {
            val text = file.readText()
            assertEquals(text, PyJson.indented(PyJson.parse(text), 2), file.path)
        }
        val agenda = File(notebook, Folder.AGENDA).readText()
        assertEquals(agenda, PyJson.indented(PyJson.parse(agenda), 1))
    }

    @Test
    fun `assets are named by their sha256`() {
        for (file in File(notebook, Folder.ASSETS).listFiles()!!) {
            assertEquals(file.nameWithoutExtension, Folder.sha256(file.readBytes()))
        }
    }

    /** Kotlin's twin of `make_fixtures.describe`. */
    private fun describe(dir: File, expected: JsonObject): JsonObject {
        val book = NotebookReader.read(dir)
        val today = LocalDate.parse((expected["today"] as JsonPrimitive).content)
        val agendaFile = File(dir, Folder.AGENDA)
        return fields {
            this["today"] = Py.str(today.toString())
            putAll(book.json)
            this["sections"] = JsonArray(
                book.sections.map { section ->
                    fields {
                        putAll(section.json)
                        this["pages"] = JsonArray(section.pages.map { ref -> pageAsDescribed(ref.file, ref.load()) })
                    }
                },
            )
            this["agenda"] = if (agendaFile.isFile) Agenda.read(Folder.readObject(agendaFile)).toJson(today) else JsonNull
            this["conflict_copies"] = JsonArray(
                dir.walkTopDown()
                    .filter { it.isFile && it.name.endsWith(".page") && Folder.isConflictName(it.name) }
                    .map { it.relativeTo(dir).invariantSeparatorsPath }
                    .sorted()
                    .map { Py.str(it) }
                    .toList(),
            )
        }
    }

    /** As the desktop writes it, less `source_path`, with made-up ids as "<new>". */
    private fun pageAsDescribed(file: File, page: Page): JsonObject {
        val onDisk = PyJson.parse(file.readText()) as JsonObject
        val json = page.toJson(withExtras = false)
        return fields {
            for ((key, value) in json) {
                this[key] = when (key) {
                    "media_items", "frames" -> {
                        val written = (onDisk[key] as? JsonArray).orEmpty()
                            .mapNotNull { (it as? JsonObject)?.get("uid")?.let(Py::string) }.toSet()
                        JsonArray(
                            (value as JsonArray).map { item ->
                                fields {
                                    for ((k, v) in item as JsonObject) {
                                        if (k == "source_path") continue
                                        this[k] = if (k == "uid" && Py.string(v) !in written) Py.str("<new>") else v
                                    }
                                }
                            },
                        )
                    }
                    else -> value
                }
            }
        }
    }

    private fun pageFiles(dir: File): List<File> =
        Folder.children(dir).filter { Folder.isSectionDir(it) }.flatMap { Folder.pageFiles(it) }

    /** Structural equality; numbers must match in spelling too (`1` is not `1.0`). */
    private fun assertJsonEquals(expected: JsonElement, actual: JsonElement, path: String = "$") {
        when (expected) {
            is JsonObject -> {
                val other = actual as? JsonObject ?: fail(path, expected, actual)
                assertEquals(expected.keys, other.keys, "keys at $path")
                for ((k, v) in expected) assertJsonEquals(v, other.getValue(k), "$path.$k")
            }
            is JsonArray -> {
                val other = actual as? JsonArray ?: fail(path, expected, actual)
                assertEquals(expected.size, other.size, "length at $path")
                expected.forEachIndexed { i, v -> assertJsonEquals(v, other[i], "$path[$i]") }
            }
            is JsonPrimitive -> {
                val other = actual as? JsonPrimitive ?: fail(path, expected, actual)
                if (expected.isString != other.isString || expected.content != other.content) fail(path, expected, actual)
            }
        }
    }

    private fun fail(path: String, expected: JsonElement, actual: JsonElement): Nothing =
        throw AssertionError("at $path: expected $expected, got $actual")
}
