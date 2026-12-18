package org.penultimate.format

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.graph.Graph
import org.penultimate.format.graph.GraphEdge
import org.penultimate.format.graph.GraphLayout
import org.penultimate.format.graph.GraphNode
import org.penultimate.format.graph.NodeKind
import org.penultimate.format.graph.Relation
import org.penultimate.format.io.NotebookReader
import org.penultimate.format.io.PageRef
import org.penultimate.format.io.Section
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import org.penultimate.format.model.Page
import org.penultimate.format.search.SearchReader
import java.io.File
import kotlin.math.abs
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** The phone's graph is the desktop's (spec/make_graph_golden.py): the same dots, lines and places. */
class GraphTest {
    private val fixtures = File(System.getProperty("fixtures") ?: "../../spec/fixtures")
    private val golden = PyJson.parse(File(fixtures, "graph.json").readText()) as JsonObject

    private fun JsonElement?.list() = (this as JsonArray).toList()
    private fun JsonElement?.int() = Py.toInt(this)!!.toInt()
    private fun JsonElement?.num() = Py.toFloat(this)!!
    private fun kind(name: String) = NodeKind.valueOf(name.uppercase())
    private fun relation(name: String) = when (name) { "hierarchy" -> Relation.HIERARCHY; "wikilink" -> Relation.LINK; else -> Relation.TAG }

    private fun check(key: String, graph: Graph) {
        val want = golden[key] as JsonObject
        val nodes = want["nodes"].list().map { it.list() }.associateBy { Py.string(it[0])!! }
        assertEquals(nodes.keys, graph.nodes.map { it.uid }.toSet())
        assertEquals(nodes.size, graph.nodes.size)
        for (n in graph.nodes) {
            val w = nodes.getValue(n.uid)
            assertEquals(listOf(Py.string(w[1]), kind(Py.string(w[2])!!), w[3].int(), w[4].int()), listOf(n.title, n.kind, n.depth, n.degree), n.uid)
            assertEquals(w[5].num(), n.radius, 1e-6, n.uid)
        }
        val edges = want["edges"].list().map { e -> e.list().map { Py.string(it)!! }.let { Triple(it[0], it[1], relation(it[2])) } }
        assertEquals(edges.sortedBy { "$it" }, graph.edges.map { Triple(graph.nodes[it.from].uid, graph.nodes[it.to].uid, it.relation) }.sortedBy { "$it" })
    }

    @Test
    fun `the fixture notebook has the desktop's dots and lines`() =
        check("notebook", Graph.of(NotebookReader.read(File(fixtures, "notebook")).sections.filter { !it.hidden }) { SearchReader.html(it.file) })

    @Test
    fun `links and tags are found in text as on the desktop`() {
        val pages = golden["pages"].list().map { it as JsonObject }
        val html = pages.associate { p -> Py.string(p["uid"])!! to p["text_boxes"].list().map { Py.string((it as JsonObject)["html"])!! } }
        val section = Section(linkedMapOf("uid" to Py.str("s"), "title" to Py.str("Made up")), null,
            pages.map { PageRef(File("none"), Page.read(it, withContent = false), "", 0) })
        check("made", Graph.of(listOf(section)) { html.getValue(it.uid) })
    }

    @Test
    fun `it unfolds, gives way to a finger and settles as on the desktop`() {
        val case = golden["layout"] as JsonObject
        val start = case["start"].list().map { it.list() }
        val graph = Graph(
            case["nodes"].list().mapIndexed { i, n -> GraphNode("$i", "$i", kind(Py.string(n.list()[0])!!), n.list()[1].int()) },
            case["edges"].list().map { it.list() }.map { GraphEdge(it[0].int(), it[1].int(), relation(Py.string(it[2])!!)) },
            DoubleArray(start.size) { start[it][0].num() }, DoubleArray(start.size) { start[it][1].num() },
        )
        val layout = GraphLayout(graph)
        val before = mapOf<String, () -> Unit>(
            "held" to { layout.hold(4, 300.0, -220.0) },
            "let go" to { layout.release() },
            "rest" to { layout.show({ graph.nodes[it].kind != NodeKind.TAG }, { it.relation != Relation.TAG }) },
        )
        for (run in case["runs"].list().map { it as JsonObject }) {
            val name = Py.string(run["after"])!!
            before[name]?.invoke()
            repeat(run["steps"].int()) { assertTrue(layout.moving, name); layout.step() }
            run["at"].list().forEachIndexed { i, at ->
                val (wx, wy) = at.list().map { it.num() }
                assertTrue(abs(wx - layout.x[i]) < 1e-3 && abs(wy - layout.y[i]) < 1e-3, "$name, node $i: expected $wx, $wy, got ${layout.x[i]}, ${layout.y[i]}")
            }
        }
        assertTrue(!layout.moving)
    }

    @Test
    fun `the same notebook always unfolds the same way`() {
        val sections = NotebookReader.read(File(fixtures, "notebook")).sections
        val (a, b) = List(2) { GraphLayout(Graph.of(sections) { SearchReader.html(it.file) }).apply { while (step()) Unit } }
        assertTrue(a.x.contentEquals(b.x) && a.y.contentEquals(b.y))
        assertTrue(a.x.all { it.isFinite() })
    }
}
