package org.penultimate.app.ui

import android.animation.ValueAnimator
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculateCentroid
import androidx.compose.foundation.gestures.calculatePan
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.positionChanged
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextLayoutResult
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.toSize
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.withContext
import org.penultimate.app.data.SearchIndex
import org.penultimate.app.data.Thumbnails
import org.penultimate.format.graph.Graph
import org.penultimate.format.graph.GraphEdge
import org.penultimate.format.graph.GraphLayout
import org.penultimate.format.graph.NodeKind
import org.penultimate.format.graph.Relation
import org.penultimate.format.io.Notebook
import org.penultimate.format.io.PageRef
import org.penultimate.format.search.SearchReader
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min

/** The graph as it stands, kept while a page is looked at so that going back finds it as it was. */
class Graphing {
    internal var graph by mutableStateOf<Graph?>(null); private set
    internal lateinit var layout: GraphLayout; private set
    internal var shown by mutableStateOf(Relation.entries.toSet()); private set
    /** The dot that was tapped, -1 for none. */
    internal var picked by mutableIntStateOf(-1)

    /** The place in the graph at the middle of the view, and pixels to a unit of it. */
    internal var centre by mutableStateOf(Offset.Zero)
    internal var scale by mutableFloatStateOf(1f)
    internal var view = Size.Zero
    /** Keep all of it in view while it unfolds, until it is moved by hand. */
    internal var following = true

    internal var frame by mutableIntStateOf(0)
    internal var awake by mutableStateOf(false)

    /** Each page's text boxes, read again only where the page changed. */
    private val texts = HashMap<String, Pair<String, List<String>>>()

    internal suspend fun load(book: Notebook) {
        val fresh = withContext(Dispatchers.IO) {
            Graph.of(SearchIndex.searchable(book)) { ref ->
                texts[ref.uid]?.takeIf { it.first == ref.digest }?.second ?: SearchReader.html(ref.file).also { texts[ref.uid] = ref.digest to it }
            }
        }
        val old = graph
        if (old != null && described(old) == described(fresh)) return
        val places = old?.nodes.orEmpty().withIndex().associate { (i, n) -> n.uid to i }
        fresh.nodes.forEachIndexed { i, n -> places[n.uid]?.let { fresh.x[i] = layout.x[it]; fresh.y[i] = layout.y[it] } }
        val held = old?.nodes?.getOrNull(picked)?.uid
        picked = fresh.nodes.indexOfFirst { it.uid == held }
        layout = GraphLayout(fresh)
        graph = fresh
        arrange()
    }

    private fun described(g: Graph) = g.nodes.map { listOf(it.uid, it.title, it.depth) } to g.edges.map { Triple(it.from, it.to, it.relation) }

    internal fun toggle(relation: Relation) {
        shown = if (relation in shown) shown - relation else shown + relation
        if (picked >= 0 && !visible(picked)) picked = -1
        arrange()
    }

    internal fun visible(node: Int): Boolean = when (graph!!.nodes[node].kind) {
        NodeKind.SECTION -> Relation.HIERARCHY in shown
        NodeKind.PAGE -> true
        NodeKind.TAG -> Relation.TAG in shown
    }

    internal fun visible(edge: GraphEdge) = edge.relation in shown && visible(edge.from) && visible(edge.to)

    private fun arrange() {
        layout.show(::visible) { it.relation in shown }
        awake = true
    }

    internal fun toView(x: Double, y: Double) = Offset((x.toFloat() - centre.x) * scale + view.width / 2, (y.toFloat() - centre.y) * scale + view.height / 2)
    internal fun toGraph(at: Offset) = Offset((at.x - view.width / 2) / scale + centre.x, (at.y - view.height / 2) / scale + centre.y)

    /** Zooms by [by] and moves by [pan], what is under [at] staying there. */
    internal fun move(at: Offset, pan: Offset, by: Float, unit: Float) {
        following = false
        val under = toGraph(at)
        scale = (scale * by).coerceIn(ZOOM_MIN * unit, ZOOM_MAX * unit)
        centre = under - (at + pan - Offset(view.width, view.height) / 2f) / scale
    }

    /** All of it in view, clear of the [top] and [bottom] pixels that controls cover. */
    internal fun fit(unit: Float, top: Float, bottom: Float) {
        val at = layout.x.indices.filter(::visible)
        if (at.isEmpty() || view.width <= 0f) return
        val left = at.minOf { layout.x[it] } - PAD
        val right = at.maxOf { layout.x[it] } + PAD
        val over = at.minOf { layout.y[it] } - PAD
        val under = at.maxOf { layout.y[it] } + PAD
        val room = max(1f, view.height - top - bottom)
        fun within(side: Float) = min(max(1f, view.width - 2 * side * unit) / (right - left), room / (under - over)).toFloat()
        // Names keep their size at any zoom, so the outermost need their room in pixels: only where they show,
        // and else just short of where they would.
        val close = within(8f)
        val names = LABEL_MIN_ZOOM * unit
        scale = (if (close < names) close else max(names * 0.999f, within(LABEL_HALF))).coerceIn(ZOOM_MIN * unit, 1.6f * unit)
        centre = Offset(((left + right) / 2).toFloat(), ((over + under) / 2).toFloat() + (bottom - top) / 2 / scale)
    }

    /** The dot nearest to [at] that a finger there could mean, -1 for none. */
    internal fun nodeAt(at: Offset, reach: Float): Int {
        val g = graph ?: return -1
        return g.nodes.indices.filter(::visible)
            .map { it to (toView(layout.x[it], layout.y[it]) - at).getDistance() }
            .filter { (i, far) -> far <= max(reach, g.nodes[i].radius.toFloat() * scale) }
            .minByOrNull { it.second }?.first ?: -1
    }

    private companion object {
        const val ZOOM_MIN = 0.06f
        const val ZOOM_MAX = 4f
        const val PAD = 14.0
    }
}

/** The way to the graph from Home. */
@Composable
internal fun GraphButton(onClick: () -> Unit) {
    val ink = MaterialTheme.colorScheme.onSurfaceVariant
    Box(Modifier.size(48.dp).clip(CircleShape).clickable(onClick = onClick).semantics { contentDescription = "Graph" }, contentAlignment = Alignment.Center) {
        Canvas(Modifier.size(22.dp)) {
            val line = 1.8.dp.toPx()
            val r = size.minDimension * 0.15f
            val dots = listOf(Offset(0.2f, 0.3f), Offset(0.82f, 0.2f), Offset(0.6f, 0.82f)).map { Offset(it.x * size.width, it.y * size.height) }
            for ((a, b) in listOf(0 to 1, 0 to 2)) {
                val way = (dots[b] - dots[a]).let { it / it.getDistance() } * (r + line / 2)
                drawLine(ink, dots[a] + way, dots[b] - way, line, StrokeCap.Round)
            }
            for (d in dots) drawCircle(ink, r, d, style = Stroke(line))
        }
    }
}

@Composable
internal fun GraphScreen(book: Notebook, graphing: Graphing, thumbs: Thumbnails, onBack: () -> Unit, onPage: (PageRef) -> Unit, onSection: (String) -> Unit) {
    LaunchedEffect(book) { graphing.load(book) }
    val graph = graphing.graph
    Box(Modifier.fillMaxSize()) {
        when {
            graph == null -> CircularProgressIndicator(Modifier.align(Alignment.Center))
            graph.nodes.isEmpty() -> Text("Nothing to show yet", color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.align(Alignment.Center))
            else -> Dots(graph, graphing)
        }
        Row(Modifier.safeDrawingPadding().padding(horizontal = 16.dp, vertical = 12.dp), verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            BackButton(onBack)
            for ((relation, label) in listOf(Relation.HIERARCHY to "Sections", Relation.LINK to "Links", Relation.TAG to "Tags"))
                if (graph?.edges.orEmpty().any { it.relation == relation })
                    FilterChip(relation in graphing.shown, { graphing.toggle(relation) }, label = { Text(label) })
        }
        if (graph != null) {
            // What was picked stays on the card while it leaves.
            var last by remember(graph) { mutableIntStateOf(graphing.picked) }
            if (graphing.picked >= 0) last = graphing.picked
            AnimatedVisibility(graphing.picked >= 0, Modifier.align(Alignment.BottomCenter),
                enter = fadeIn() + slideInVertically { it / 2 }, exit = fadeOut() + slideOutVertically { it / 2 }) {
                if (last >= 0) Picked(book, graph, last, thumbs, onPage, onSection)
            }
        }
    }
}

/** What a tapped dot stands for, and the way there. */
@Composable
private fun Picked(book: Notebook, graph: Graph, node: Int, thumbs: Thumbnails, onPage: (PageRef) -> Unit, onSection: (String) -> Unit) {
    val dot = graph.nodes[node]
    Surface(shape = RoundedCornerShape(24.dp), color = MaterialTheme.colorScheme.surface, shadowElevation = 6.dp,
        modifier = Modifier.safeDrawingPadding().padding(16.dp).widthIn(max = 480.dp).fillMaxWidth()) {
        Row(Modifier.padding(14.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
            val section = book.sections.firstOrNull { s -> if (dot.kind == NodeKind.PAGE) s.pages.any { it.uid == dot.uid } else s.uid == dot.uid }
            val ref = section?.pages?.firstOrNull { it.uid == dot.uid }
            if (ref != null) PageThumb(ref, thumbs, Modifier.width(60.dp), corner = 10.dp, shared = true)
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text(if (dot.kind == NodeKind.TAG) "#${dot.title}" else dot.title, fontWeight = FontWeight.SemiBold, maxLines = 2, overflow = TextOverflow.Ellipsis)
                val about = when (dot.kind) {
                    NodeKind.PAGE -> section?.title.orEmpty()
                    NodeKind.SECTION -> contents(section?.pages?.size ?: 0, book.sections.count { it.parentUid == dot.uid && !it.hidden })
                    NodeKind.TAG -> if (dot.degree == 1) "1 page" else "${dot.degree} pages"
                }
                Text(about, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            if (ref != null) Button({ onPage(ref) }) { Text("Open") }
            else if (dot.kind == NodeKind.SECTION) Button({ onSection(dot.uid) }) { Text("Open") }
        }
    }
}

@Composable
private fun Dots(graph: Graph, graphing: Graphing) {
    val density = LocalDensity.current
    val unit = density.density
    val colours = MaterialTheme.colorScheme
    val dark = isSystemInDarkTheme()
    val page = if (dark) Color(0xFFBCAE95) else Color(0xFFA3927A)
    val tag = if (dark) Color(0xFF9AA87F) else Color(0xFF7F8F63)
    val measurer = rememberTextMeasurer(0)
    val style = MaterialTheme.typography.labelSmall.copy(textAlign = TextAlign.Center)
    val labels = remember(graph, style, unit) { arrayOfNulls<TextLayoutResult>(graph.nodes.size) }

    val dim by animateFloatAsState(if (graphing.picked >= 0) 1f else 0f, label = "dim")
    // What was picked stays lit while the rest comes back.
    var root by remember(graph) { mutableIntStateOf(graphing.picked) }
    if (graphing.picked >= 0) root = graphing.picked
    val near = remember(graph, root) { if (root >= 0) graph.neighbours(root) + root else emptySet() }

    LaunchedEffect(graph) {
        val layout = graphing.layout
        val top = with(density) { 96.dp.toPx() }
        val bottom = with(density) { 40.dp.toPx() }
        while (true) {
            snapshotFlow { graphing.awake }.first { it }
            var last = withFrameNanos { it }
            var owed = 0L
            while (layout.moving) withFrameNanos { now ->
                // Animations turned off in Android: straight to where it ends up.
                if (!ValueAnimator.areAnimatorsEnabled() && layout.held < 0) while (layout.step()) { }
                owed = min(owed + now - last, 3 * STEP_NS)
                last = now
                while (owed >= STEP_NS) { layout.step(); owed -= STEP_NS }
                if (graphing.following) graphing.fit(unit, top, bottom)
                graphing.frame++
            }
            graphing.awake = false
        }
    }

    Canvas(
        Modifier.fillMaxSize().semantics { contentDescription = "Graph of the notebook" }
            .onSizeChanged { graphing.view = it.toSize(); if (graphing.following) graphing.awake = true }
            .pointerInput(graph) {
                awaitEachGesture {
                    val down = awaitFirstDown()
                    val node = graphing.nodeAt(down.position, 24.dp.toPx())
                    // From the finger to the dot's middle, so it doesn't jump when taken.
                    val grip = if (node >= 0) graphing.toView(graphing.layout.x[node], graphing.layout.y[node]) - down.position else Offset.Zero
                    var moved = false
                    var pinched = false
                    try {
                        while (true) {
                            val event = awaitPointerEvent()
                            val pressed = event.changes.filter { it.pressed }
                            if (pressed.isEmpty()) break
                            if (pressed.size > 1 && !pinched) {
                                pinched = true
                                if (graphing.layout.held >= 0) graphing.layout.release()
                            }
                            if (!moved && !pinched) {
                                if ((pressed[0].position - down.position).getDistance() < viewConfiguration.touchSlop) continue
                                moved = true
                            }
                            if (node >= 0 && !pinched) {
                                val to = graphing.toGraph(pressed[0].position + grip)
                                graphing.following = false
                                graphing.layout.hold(node, to.x.toDouble(), to.y.toDouble())
                                graphing.awake = true
                            } else {
                                val at = event.calculateCentroid(useCurrent = false)
                                if (at != Offset.Unspecified) graphing.move(at, event.calculatePan(), event.calculateZoom(), unit)
                            }
                            event.changes.forEach { if (it.positionChanged()) it.consume() }
                        }
                        if (!moved && !pinched) graphing.picked = if (node == graphing.picked) -1 else node
                    } finally {
                        if (graphing.layout.held >= 0) graphing.layout.release()
                    }
                }
            },
    ) {
        graphing.frame // drawn anew whenever something moved
        val layout = graphing.layout
        val scale = graphing.scale
        val zoom = scale / unit
        val line = (1.4f / max(zoom, 0.35f)).coerceIn(0.9f, 3.2f) * scale
        val dots = PathEffect.dashPathEffect(floatArrayOf(line, line * 2.5f))
        for (edge in graph.edges) {
            if (!graphing.visible(edge)) continue
            val a = graphing.toView(layout.x[edge.from], layout.y[edge.from])
            val b = graphing.toView(layout.x[edge.to], layout.y[edge.to])
            // Trimmed back to each dot's rim.
            val far = hypot(b.x - a.x, b.y - a.y)
            val from = (graph.nodes[edge.from].radius.toFloat() + 1.5f) * scale
            val to = (graph.nodes[edge.to].radius.toFloat() + 1.5f) * scale
            if (far <= from + to + 2f * scale) continue
            val way = (b - a) / far
            val lit = edge.from == root || edge.to == root
            val (colour, strength) = when (edge.relation) {
                Relation.HIERARCHY -> colours.onBackground to (if (dark) 0.18f else 0.24f)
                Relation.LINK -> colours.primary to (if (dark) 0.47f else 0.51f)
                Relation.TAG -> tag to (if (dark) 0.41f else 0.49f)
            }
            val gain = if (lit) 1f + 0.6f * dim else 1f - dim * DIM
            drawLine(colour.copy(alpha = (strength * gain).coerceIn(0f, 1f)), a + way * from, b - way * to, if (lit) line * (1f + 0.25f * dim) else line,
                StrokeCap.Round, if (edge.relation == Relation.TAG) dots else null)
        }
        for ((i, node) in graph.nodes.withIndex()) {
            if (!graphing.visible(i)) continue
            val at = graphing.toView(layout.x[i], layout.y[i])
            val r = node.radius.toFloat() * scale
            val reach = r + LABEL_HALF * unit
            if (at.x < -reach || at.y < -reach || at.x > size.width + reach || at.y > size.height + reach) continue
            val fade = if (i in near) 1f else 1f - DIM * dim
            val colour = when (node.kind) { NodeKind.SECTION -> colours.primary; NodeKind.PAGE -> page; NodeKind.TAG -> tag }
            if (i == root && dim > 0f) drawCircle(colour, r + 7f * unit, at, alpha = 0.22f * dim)
            if (node.kind == NodeKind.TAG) {
                drawCircle(colour, r, at, alpha = fade, style = Stroke(2.2f * scale))
                drawCircle(colour, r * 0.34f, at, alpha = fade)
            } else drawCircle(colour, r, at, alpha = fade)
            if (node.kind == NodeKind.SECTION && node.depth == 0) drawCircle(colour, r + 3.5f * scale, at, alpha = 0.35f * fade, style = Stroke(1.2f * scale))
            // Zoomed out, pages' names would run into each other: only sections' stay.
            if (zoom < LABEL_MIN_ZOOM && node.kind != NodeKind.SECTION && !(i in near && dim > 0f)) continue
            val label = labels[i] ?: measurer.measure(node.title, if (node.kind == NodeKind.SECTION) style.copy(fontWeight = FontWeight.SemiBold) else style,
                TextOverflow.Ellipsis, maxLines = 1, constraints = Constraints(maxWidth = (2 * LABEL_HALF * unit).toInt())).also { labels[i] = it }
            drawText(label, if (i == root && dim > 0f) colours.onBackground else colours.onSurfaceVariant, at + Offset(-label.size.width / 2f, r + 5f * unit), alpha = fade)
        }
    }
}

private const val STEP_NS = 16_000_000L
private const val DIM = 0.8f
private const val LABEL_HALF = 58f
private const val LABEL_MIN_ZOOM = 0.5f
