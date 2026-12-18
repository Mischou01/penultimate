package org.penultimate.format.graph

import org.penultimate.format.io.PageRef
import org.penultimate.format.io.Section
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.sin
import kotlin.math.sqrt
import kotlin.random.Random

/** What a dot stands for; a section's and a page's radius grows with its connections. */
enum class NodeKind(internal val base: Double, internal val gain: Double) {
    SECTION(11.0, 2.1), PAGE(7.0, 2.5), TAG(8.0, 2.3)
}

/** How two dots belong together: the line's rest length and how firmly it holds it. */
enum class Relation(internal val length: Double, internal val stiffness: Double) {
    HIERARCHY(86.0, 0.085), LINK(145.0, 0.055), TAG(130.0, 0.045)
}

class GraphNode(val uid: String, val title: String, val kind: NodeKind, /** How deep a section nests. */ val depth: Int = 0) {
    var degree = 0; internal set
    var radius = kind.base; internal set
}

/** A line between the nodes at [from] and [to]. */
class GraphEdge(val from: Int, val to: Int, val relation: Relation)

/** The notebook as dots and lines, as the desktop's graph view has them (`ui/graph_view.py`), and where each starts out. */
class Graph(val nodes: List<GraphNode>, val edges: List<GraphEdge>, val x: DoubleArray, val y: DoubleArray) {
    init {
        for (e in edges) { nodes[e.from].degree++; nodes[e.to].degree++ }
        for (n in nodes) n.radius = min(MAX_RADIUS, n.kind.base + n.kind.gain * sqrt(n.degree.toDouble())) * SUB_SECTION_SHRINK.pow(min(n.depth, 2))
    }

    /** The nodes one line away from [node]. */
    fun neighbours(node: Int): Set<Int> = edges.mapNotNullTo(HashSet()) { if (it.from == node) it.to else if (it.to == node) it.from else null }

    companion object {
        private const val MAX_RADIUS = 27.0
        private const val SUB_SECTION_SHRINK = 0.72
        private val MARKUP = Regex("<[^>]+>")
        private val LINK = Regex("\\[\\[([^\\n]*?)\\]\\]")
        // Python's \w, spelled out: Android's regular expressions have no (?U).
        private val TAG = Regex("#([\\p{L}\\p{N}_]+)")

        /** The graph of [sections]; [html] gives a page's text boxes as they are stored. */
        fun of(sections: List<Section>, html: (PageRef) -> List<String>): Graph {
            val rng = Random(0x9E37) // the same notebook always unfolds into the same shape
            fun jitter(by: Double) = rng.nextDouble(-by, by)
            val nodes = ArrayList<GraphNode>()
            val edges = ArrayList<GraphEdge>()
            val xs = ArrayList<Double>()
            val ys = ArrayList<Double>()
            fun add(node: GraphNode, x: Double, y: Double): Int { nodes += node; xs += x; ys += y; return nodes.lastIndex }

            val byUid = sections.associateBy { it.uid }
            fun depth(s: Section) = generateSequence(byUid[s.parentUid]) { byUid[it.parentUid] }.count()
            val top = sections.count { byUid[it.parentUid] == null }
            val ring = maxOf(180.0, 34.0 * top)
            val sectionAt = HashMap<String, Int>()
            for (s in sections.sortedBy(::depth)) {
                val parent = sectionAt[s.parentUid]
                val angle = if (parent == null) 2 * PI * sectionAt.size / maxOf(1, top) else rng.nextDouble(0.0, 2 * PI)
                val reach = if (parent == null) ring else 110.0
                val at = add(GraphNode(s.uid, s.title, NodeKind.SECTION, if (parent == null) 0 else nodes[parent].depth + 1),
                    (parent?.let { xs[it] } ?: 0.0) + cos(angle) * reach + jitter(8.0), (parent?.let { ys[it] } ?: 0.0) + sin(angle) * reach + jitter(8.0))
                sectionAt[s.uid] = at
                if (parent != null) edges += GraphEdge(parent, at, Relation.HIERARCHY)
            }

            val pageAt = HashMap<String, Int>()
            val titled = HashMap<String, Int>()
            for (s in sections) {
                val home = sectionAt.getValue(s.uid)
                s.pages.forEachIndexed { i, ref ->
                    val angle = 2 * PI * i / s.pages.size
                    val at = add(GraphNode(ref.uid, ref.header.title, NodeKind.PAGE), xs[home] + cos(angle) * 74.0 + jitter(6.0), ys[home] + sin(angle) * 74.0 + jitter(6.0))
                    edges += GraphEdge(home, at, Relation.HIERARCHY)
                    pageAt[ref.uid] = at
                    titled.putIfAbsent(ref.header.title.trim(), at)
                }
            }

            val tagAt = HashMap<String, Int>()
            for (ref in sections.flatMap { it.pages }) {
                val from = pageAt.getValue(ref.uid)
                val links = LinkedHashSet<String>()
                val tags = LinkedHashSet(ref.header.tags)
                for (box in html(ref)) {
                    val text = MARKUP.replace(box, "")
                    LINK.findAll(text).mapTo(links) { it.groupValues[1] }
                    TAG.findAll(text).mapTo(tags) { it.groupValues[1] }
                }
                val ends = links.map { titled[it.trim()] } + ref.header.links.map { (kind, uid) -> (if (kind == "section") sectionAt else pageAt)[uid] }
                for (to in ends) if (to != null && to != from) edges += GraphEdge(from, to, Relation.LINK)
                for (tag in tags) if (tag.isNotEmpty()) {
                    val to = tagAt.getOrPut(tag) {
                        val angle = 2 * PI * tagAt.size / 12.0
                        val reach = ring * 1.9 + 130.0
                        add(GraphNode("tag:$tag", tag, NodeKind.TAG), cos(angle) * reach + jitter(30.0), sin(angle) * reach + jitter(30.0))
                    }
                    edges += GraphEdge(from, to, Relation.TAG)
                }
            }
            return Graph(nodes, edges, xs.toDoubleArray(), ys.toDoubleArray())
        }
    }
}
