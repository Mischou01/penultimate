package org.penultimate.format

import kotlinx.serialization.json.JsonObject
import org.junit.jupiter.api.Test
import org.penultimate.format.html.Block
import org.penultimate.format.html.QtHtml
import org.penultimate.format.html.RichText
import org.penultimate.format.html.Run
import org.penultimate.format.io.Folder
import org.penultimate.format.json.PyJson
import org.penultimate.format.model.Page
import org.penultimate.format.model.TextBox
import java.io.File
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** The sample notebook's text boxes, read from Qt's html. */
class QtHtmlTest {
    private val boxes: Map<String, TextBox> = File(System.getProperty("fixtures") ?: "../../spec/fixtures", "notebook").let { book ->
        Folder.children(book).filter { Folder.isSectionDir(it) }.flatMap { Folder.pageFiles(it) }
            .flatMap { Page.read(PyJson.parse(it.readText()) as JsonObject).textBoxes }
    }.associateBy { box -> QtHtml.parse(box.html).plain().take(12) }

    private fun RichText.plain(): String = blocks.joinToString("\n") { it.plain() }

    private fun Block.plain(): String = if (kind == Block.Kind.TABLE) rows.joinToString("\n") { row ->
        row.joinToString("\t") { cell -> cell.joinToString(" ") { it.plain() } }
    } else runs.joinToString("") { (it as? Run.Text)?.text ?: if (it is Run.Equation) "[${it.id}]" else "\n" }

    private fun box(prefix: String): RichText = QtHtml.parse(boxes.entries.first { it.key.startsWith(prefix) }.value.html)

    @Test
    fun `body font is the written font`() {
        val text = box("Die Geschwin")
        assertEquals(10.0, text.bodySizePt)
        assertEquals(listOf("Adwaita Sans", "Penultimate Emoji"), text.bodyFamilies)
    }

    @Test
    fun `equations sit in the text where their markers are`() {
        val box = boxes.values.first { it.equations.containsKey("e1a2b3c4") }
        val text = QtHtml.parse(box.html)
        val ids = text.blocks.flatMap { b -> b.runs.filterIsInstance<Run.Equation>().map { it.id to it.middle } }
        assertEquals(
            listOf("e1a2b3c4" to false, "e5d6e7f8" to true, "e9a0b1c2" to true, "e3d4e5f6" to false,
                "e7a8b9c0" to true, "e1b2c3d4" to false, "e5b6c7d8" to true),
            ids,
        )
        assertTrue(ids.all { (id, _) -> box.equations.containsKey(id) })
        assertTrue(text.plain().contains("Änderungsrate"))
        assertTrue(text.plain().contains("✓ 🎉"))
    }

    @Test
    fun `lists nest, number and tick`() {
        val text = box("Vorgehen")
        val items = text.blocks.filter { it.kind == Block.Kind.LIST_ITEM }
        assertEquals(listOf(1, 1, 2, 2, 1, 1, 1), items.map { it.depth })
        assertEquals(listOf(false, false, false, false, false, true, true), items.map { it.ordered })
        assertEquals(listOf(1, 2), items.filter { it.ordered }.map { it.number })
        val heading = text.blocks.first().runs.first() as Run.Text
        assertEquals(14.0, heading.style.sizePt)
        assertTrue(heading.style.bold)

        val checklist = box("Aufgabe 1").blocks.filter { it.kind == Block.Kind.LIST_ITEM }
        assertEquals(listOf(false, true), checklist.map { it.checked })
    }

    @Test
    fun `inline styles are read`() {
        val runs = box("fett kursiv").blocks.single().runs.filterIsInstance<Run.Text>().associateBy { it.text.trim() }
        assertTrue(runs.getValue("fett").style.bold)
        assertTrue(runs.getValue("kursiv").style.italic)
        assertTrue(runs.getValue("unterstrichen").style.underline)
        assertTrue(runs.getValue("durch").style.strike)
        assertEquals("#2f8a4c", runs.getValue("grün").style.color)
        assertEquals("#fff176", runs.getValue("markiert").style.background)
        assertEquals("https://example.org/", runs.getValue("Link").style.href)
    }

    @Test
    fun `tables keep rows and cells`() {
        val table = box("x\t1\t2\t3").blocks.single { it.kind == Block.Kind.TABLE }
        assertEquals(2, table.rows.size)
        assertEquals(listOf("f(x)", "1", "4", "9"), table.rows[1].map { cell -> cell.joinToString { it.plain() } })
    }

    // Both checked against QTextDocument.setHtml (PySide6 6.10).
    @Test
    fun `an empty line is one line, and the empty line before a table takes no room`() {
        val empty = """<p style="-qt-paragraph-type:empty; margin-top:0px;"><br /></p>"""
        val html = """<body><p>a</p>$empty$empty<table border="1"><tr><td>x</td></tr></table>$empty<p>b<br /></p></body>"""
        val blocks = QtHtml.parse(html).blocks
        assertEquals(listOf("PARAGRAPH", "PARAGRAPH", "TABLE", "PARAGRAPH", "PARAGRAPH"), blocks.map { it.kind.name })
        assertTrue(blocks[1].runs.isEmpty() && blocks[3].runs.isEmpty())
        val style = blocks[4].runs.filterIsInstance<Run.Text>().single().style
        assertEquals(listOf(Run.Text("b", style), Run.Break(style)), blocks[4].runs)
    }

    @Test
    fun `a list item written with two style attributes takes both`() {
        val html = """<body><ul><li style=" font-weight:700;" style=" margin-top:12px;">Label:<span style=" font-weight:400;"> text</span></li><li>next</li></ul></body>"""
        val (first, second) = QtHtml.parse(html).blocks
        assertEquals(12.0, first.marginTop)
        assertEquals(listOf(700, 400), first.runs.filterIsInstance<Run.Text>().map { it.style.weight })
        assertEquals(listOf(400), second.runs.filterIsInstance<Run.Text>().map { it.style.weight ?: 400 })
    }

    @Test
    fun `a root frame written as a table reads as plain paragraphs`() {
        val html = """<body><table border="0" style="-qt-table-type: root; margin-top:0px;"><tr><td style="border: none;">""" +
            """<p>first</p><p>second</p></td></tr></table></body>"""
        val blocks = QtHtml.parse(html).blocks
        assertEquals(listOf("PARAGRAPH", "PARAGRAPH"), blocks.map { it.kind.name })
        assertEquals("first\nsecond", blocks.joinToString("\n") { it.plain() })
    }

    @Test
    fun `an empty list item has no line break in it`() {
        val html = """<body><ul><li style="-qt-paragraph-type:empty; margin-top:0px;"><br /></li></ul><p>next</p></body>"""
        val blocks = QtHtml.parse(html).blocks
        assertTrue(blocks[0].runs.isEmpty())
        assertEquals("next", blocks[1].plain())
    }

    @Test
    fun `a list is indented by its own list indent, not by its nesting`() {
        val html = """<body><ul style="-qt-list-indent: 2;"><li>a<ul style="-qt-list-indent: 3;"><li>b</li></ul></li><li>c</li></ul>""" +
            """<ol><li>d</li></ol><table><tr><td></td></tr></table></body>"""
        val blocks = QtHtml.parse(html).blocks
        assertEquals(listOf(2, 3, 2, 1), blocks.filter { it.kind == Block.Kind.LIST_ITEM }.map { it.depth })
        // A cell with nothing written in it still holds one (empty) line, as in Qt.
        assertEquals(1, blocks.single { it.kind == Block.Kind.TABLE }.rows.single().single().size)
    }
}
