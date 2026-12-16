package org.penultimate.format

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.io.NotebookReader
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import org.penultimate.format.search.InkLine
import org.penultimate.format.search.Search
import org.penultimate.format.search.SearchHit
import org.penultimate.format.search.SearchHit.Source
import org.penultimate.format.search.SearchPage
import org.penultimate.format.search.SearchReader
import org.penultimate.format.search.Words
import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** The phone finds what the desktop finds (spec/make_search_golden.py), and text in PDFs besides. */
class SearchTest {
    private val fixtures = File(System.getProperty("fixtures") ?: "../../spec/fixtures")
    private val golden = PyJson.parse(File(fixtures, "search.json").readText()) as JsonObject

    private fun list(key: String, of: JsonObject = golden) = (of[key] as JsonArray).map { it as JsonObject }

    /** A hit spelled as the golden spells the desktop's. */
    private fun spelled(h: SearchHit): List<Any?> = listOf(h.pageUid, h.sectionTitle, h.pageTitle, if (h.source == Source.INK) "ink" else "text",
        h.uid, h.snippet, h.matchStart, h.matchLength, h.count, h.rect, h.approximate)

    private fun wanted(h: JsonObject): List<Any?> = listOf(Py.string(h["page"]), Py.string(h["section"]), Py.string(h["title"]), Py.string(h["kind"]),
        Py.string(h["box"]), Py.string(h["snippet"]), Py.toInt(h["start"])!!.toInt(), Py.toInt(h["len"])!!.toInt(), Py.toInt(h["count"])!!.toInt(),
        (h["rect"] as? JsonArray)?.map { Py.toFloat(it)!! }, Py.truthy(h["approximate"]))

    private fun check(key: String, pages: List<SearchPage>, golden: JsonObject = this.golden) {
        for (case in list(key, golden)) {
            val query = Py.string(case["query"])!!
            assertEquals(list("hits", case).map(::wanted), Search.pages(pages.asSequence(), query).map(::spelled), "“$query”")
        }
    }

    @Test
    fun `the fixture notebook is searched as on the desktop`() = check("notebook", read(File(fixtures, "notebook")))

    private fun read(dir: File) = NotebookReader.read(dir).sections.flatMap { s ->
        s.pages.map { p -> SearchPage(s.uid, s.title, p.uid, p.header.title, SearchReader.content(p.file)!!.boxes, SearchReader.ink(dir, p.uid)) }
    }

    /** A notebook of your own: `make_search_golden.py --notebook`, then `-Dsearch=<file>`. */
    @Test
    fun `another notebook is searched as on the desktop`() {
        val own = PyJson.parse(File(System.getProperty("search") ?: return).readText()) as JsonObject
        val t0 = System.nanoTime()
        val pages = read(File(Py.string(own["folder"])!!))
        val t1 = System.nanoTime()
        check("notebook", pages, own)
        println("${pages.size} pages read in ${(t1 - t0) / 1_000_000} ms, ${list("notebook", own).size} searches in ${(System.nanoTime() - t1) / 1_000_000} ms")
    }

    @Test
    fun `awkward pages are searched as on the desktop`() = check("made", list("pages").map { p ->
        SearchPage("s", "Made up", Py.string(p["uid"])!!, Py.string(p["title"])!!,
            list("boxes", p).map { Words(Py.string(it["uid"])!!, Search.plain(Py.string(it["html"])!!)) },
            list("ink", p).map { l -> InkLine(Py.string(l["text"])!!, (l["rect"] as? JsonArray)?.map { Py.toFloat(it)!! }?.takeIf { it.size >= 4 }?.toDoubleArray()) })
    })

    @Test
    fun `letters fold and html reads as on the desktop`() {
        for (c in list("fold")) Search.fold(Py.string(c["text"])!!).let { f ->
            assertEquals(Py.string(c["folded"]), f.text, Py.string(c["text"]))
            assertEquals((c["from"] as JsonArray).map { Py.toInt(it)!!.toInt() }, f.from.toList(), Py.string(c["text"]))
        }
        for (c in list("plain")) assertEquals(Py.string(c["text"]), Search.plain(Py.string(c["html"])!!), Py.string(c["html"]))
    }

    @Test
    fun `a page reads the same with its ink skipped`() {
        val pages = File(fixtures, "notebook").walk().filter { it.name.endsWith(".page") }.toList()
        for (file in pages) {
            val whole = PyJson.parse(file.readText()) as JsonObject
            val cut = org.penultimate.format.io.PageHeader.afterInk(file.readBytes())!!
            for (key in listOf("text_boxes", "media_items")) assertEquals(whole[key], cut[key], file.name)
        }
        assertEquals(true, pages.any { SearchReader.content(it)!!.pdfs.isNotEmpty() })
    }

    private fun page(boxes: List<String> = emptyList(), ink: List<String> = emptyList(), pdfs: List<String> = emptyList(), title: String = "T") =
        SearchPage("s", "S", "p", title, boxes.mapIndexed { i, t -> Words("b$i", t) }, ink.map { InkLine(it, doubleArrayOf(0.0, 0.0, 1.0, 1.0)) },
            pdfs.mapIndexed { i, t -> Words("m$i", Search.plainPdf(t)) })

    @Test
    fun `text in a PDF is found across its lines and hyphens`() {
        val raw = "Die Ablei￾\r\ntung\r\nder  Funktion"
        val hit = Search.page(page(pdfs = listOf("nichts", raw)), "ableitung der")!!
        assertEquals(Source.PDF to "m1", hit.source to hit.uid)
        assertEquals("Ableitung der", hit.snippet.substring(hit.matchStart, hit.matchStart + hit.matchLength))
        val at = Search.locate(raw, "ableitung der")!!
        assertEquals("Ablei￾\r\ntung\r\nder", raw.substring(at))
    }

    @Test
    fun `a certain match in a PDF beats handwriting that nearly matches, and typed text beats both`() {
        val page = page(ink = listOf("Eigenvolues"), pdfs = listOf("eigenvalues eigenvalues"))
        assertEquals(Source.PDF, Search.page(page, "eigenvalues")!!.source)
        assertEquals(true, Search.page(page, "eigenvalues", setOf(Source.INK))!!.approximate)
        assertNull(Search.page(page, "eigenvalues", setOf(Source.TYPED, Source.TITLE)))
        val typed = Search.page(page(boxes = listOf("Eigenvalues"), ink = listOf("eigenvalues"), pdfs = listOf("eigenvalues")), "eigenvalues")!!
        assertEquals(Source.TYPED to 3, typed.source to typed.count)
        assertNull(Search.page(page(title = "Eigenvalues"), "eigenvalues", setOf(Source.PDF)))
    }

    @Test
    fun `a match is placed in the text as laid out`() {
        val raw = "ab\n\u00a0\uFFFCcd\t ef"
        assertEquals("cd\t e", raw.substring(Search.locate(raw, "cd e")!!))
        assertEquals("b\n\u00a0\uFFFCc", raw.substring(Search.locate(raw, " B C ")!!))
        assertNull(Search.locate("abc", "  "))
        assertNull(Search.locate("abc", "x"))
        assertEquals(0..2, Search.locate("İab", "İab"))
    }

    @Test
    fun `a snippet never cuts an emoji in half`() {
        for (pad in 30..40) {
            val text = "🙂".repeat(pad) + "x".repeat(pad % 2) + "Ziel" + "🙂".repeat(pad)
            val hit = Search.page(page(boxes = listOf(text)), "ziel")!!
            assertEquals("Ziel", hit.snippet.substring(hit.matchStart, hit.matchStart + 4))
            val bare = hit.snippet.removePrefix("… ").removeSuffix(" …")
            assertEquals(false, bare.first().isLowSurrogate() || bare.last().isHighSurrogate())
        }
    }
}
