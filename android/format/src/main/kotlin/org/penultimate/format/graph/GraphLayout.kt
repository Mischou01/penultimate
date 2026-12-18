package org.penultimate.format.graph

import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.sqrt

/**
 * Finds each node of [graph] its place, a [step] per frame: nodes push each
 * other away, lines pull, and it all cools until it rests. The desktop's
 * simulation (`GraphScene.step`), number for number.
 */
class GraphLayout(private val graph: Graph) {
    private val n = graph.nodes.size
    val x: DoubleArray = graph.x.copyOf()
    val y: DoubleArray = graph.y.copyOf()
    private val vx = DoubleArray(n)
    private val vy = DoubleArray(n)
    private val fx = DoubleArray(n)
    private val fy = DoubleArray(n)
    private val radius = DoubleArray(n) { graph.nodes[it].radius }
    private var shown = IntArray(n) { it }
    private var edges = graph.edges

    /** How much is left in it: 1 as it unfolds, 0 at rest. */
    var alpha = 1.0; private set
    /** The node held by a finger, which goes where [hold] puts it; -1 for none. */
    var held = -1; private set
    val moving: Boolean get() = n > 0 && (alpha > 0.0 || held >= 0)

    /** Lays out only these from here on; what is left out stays where it was. */
    fun show(nodes: (Int) -> Boolean, lines: (GraphEdge) -> Boolean) {
        shown = (0 until n).filter(nodes).toIntArray()
        edges = graph.edges.filter { it.from != it.to && nodes(it.from) && nodes(it.to) && lines(it) }
        vx.fill(0.0); vy.fill(0.0)
        reheat(0.45)
    }

    fun reheat(to: Double) { alpha = max(alpha, to) }

    fun hold(node: Int, atX: Double, atY: Double) {
        held = node
        x[node] = atX; y[node] = atY
        reheat(0.4)
    }

    fun release() {
        held = -1
        reheat(0.35)
    }

    /** Moves everything on by a frame; false once it has come to rest. */
    fun step(): Boolean {
        if (shown.isEmpty()) { alpha = 0.0; return false }
        if (held >= 0) alpha = max(alpha, 0.30)
        for (i in shown) { fx[i] = -x[i] * CENTER_PULL; fy[i] = -y[i] * CENTER_PULL }
        push()
        pull()
        if (held >= 0) { fx[held] = 0.0; fy[held] = 0.0; vx[held] = 0.0; vy[held] = 0.0 }
        for (i in shown) {
            vx[i] = (vx[i] + fx[i] * alpha) * VELOCITY_DECAY
            vy[i] = (vy[i] + fy[i] * alpha) * VELOCITY_DECAY
            val speed = hypot(vx[i], vy[i])
            if (speed > MAX_SPEED) { vx[i] *= MAX_SPEED / speed; vy[i] *= MAX_SPEED / speed }
            x[i] += vx[i]
            y[i] += vy[i]
        }
        if (alpha > RECENTER_ABOVE && held < 0) {
            val mx = shown.sumOf { x[it] } / shown.size
            val my = shown.sumOf { y[it] } / shown.size
            for (i in shown) { x[i] -= mx; y[i] -= my }
        }
        alpha *= 1.0 - ALPHA_DECAY
        if (alpha < ALPHA_MIN && held < 0) {
            alpha = 0.0
            vx.fill(0.0); vy.fill(0.0)
        }
        return alpha > 0.0
    }

    private fun push() {
        for (a in shown.indices) {
            val i = shown[a]
            for (b in a + 1 until shown.size) {
                val j = shown[b]
                val dx = x[i] - x[j]
                val dy = y[i] - y[j]
                val d2 = dx * dx + dy * dy
                val touch = radius[i] + radius[j] + COLLIDE_PAD
                if (d2 >= REPULSION_RANGE2 && d2 >= touch * touch) continue
                val dist = sqrt(d2)
                var force = if (d2 < REPULSION_RANGE2) REPULSION / max(d2, MIN_DIST2) else 0.0
                if (touch > dist) force += (touch - dist) * COLLIDE_K
                force /= max(dist, 1e-6)
                fx[i] += dx * force; fy[i] += dy * force
                fx[j] -= dx * force; fy[j] -= dy * force
            }
        }
    }

    private fun pull() {
        for (e in edges) {
            val dx = x[e.to] - x[e.from]
            val dy = y[e.to] - y[e.from]
            val dist = max(hypot(dx, dy), 1e-6)
            val force = (dist - e.relation.length) * e.relation.stiffness / dist
            // The better-connected end is the heavier one and yields less.
            val di = max(1, graph.nodes[e.from].degree).toDouble()
            val dj = max(1, graph.nodes[e.to].degree).toDouble()
            fx[e.from] += dx * force * dj / (di + dj); fy[e.from] += dy * force * dj / (di + dj)
            fx[e.to] -= dx * force * di / (di + dj); fy[e.to] -= dy * force * di / (di + dj)
        }
    }

    private companion object {
        const val REPULSION = 26_000.0
        const val REPULSION_RANGE2 = 720.0 * 720.0
        const val MIN_DIST2 = 110.0
        const val CENTER_PULL = 0.013
        const val COLLIDE_PAD = 13.0
        const val COLLIDE_K = 0.38
        const val VELOCITY_DECAY = 0.62
        const val MAX_SPEED = 14.0
        const val ALPHA_DECAY = 0.021
        const val ALPHA_MIN = 0.006
        const val RECENTER_ABOVE = 0.30
    }
}
