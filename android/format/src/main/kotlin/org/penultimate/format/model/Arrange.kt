package org.penultimate.format.model

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.json.Py
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.sin

/** What a lasso holds: items by uid, and PDF highlights by their card and (page, start, end). */
data class Selection(
    val strokes: Set<String> = emptySet(),
    val texts: Set<String> = emptySet(),
    val media: Set<String> = emptySet(),
    val marks: Set<Mark> = emptySet(),
) {
    data class Mark(val card: String, val page: Long, val start: Long, val end: Long) {
        companion object {
            fun of(card: String, highlight: JsonObject) = Mark(
                card, Py.toInt(highlight["page"]) ?: -1, Py.toInt(highlight["start"]) ?: -1, Py.toInt(highlight["end"]) ?: -1,
            )
        }
    }

    val isEmpty: Boolean get() = !holdsItems && marks.isEmpty()

    /** Something that moves and scales; highlights stay on their words. */
    val holdsItems: Boolean get() = strokes.isNotEmpty() || texts.isNotEmpty() || media.isNotEmpty()

    /** One item and nothing else: a lone card or box is resized rather than only moved by a scale. */
    val itemCount: Int get() = strokes.size + texts.size + media.size
}

/**
 * Moving, scaling, deleting, duplicating and recolouring a selection, with
 * the desktop's rules (`SelectionOverlayItem`, `delete_selected_items`, the
 * canvas copy and paste, `restyle`); pinned by spec/make_selection_golden.py.
 *
 * Ink and text drawn on a card live in its coordinates and ride along when
 * the card itself is selected. Shifts are given in scene units and put into a
 * card's coordinates the way Qt does it, so a move writes the same numbers.
 */
object Arrange {
    /** A card's frame: scene = rotate(rotation) · p + (x, y), as `CanvasScene` places it. */
    private class Frame(val x: Double, val y: Double, rotation: Double) {
        private val rad = Math.toRadians(rotation)
        private val c = if (rotation % 360.0 == 0.0) 1.0 else cos(rad)
        private val s = if (rotation % 360.0 == 0.0) 0.0 else sin(rad)

        fun toScene(px: Double, py: Double) = doubleArrayOf(c * px - s * py + x, s * px + c * py + y)
        fun toLocal(sx: Double, sy: Double): DoubleArray {
            val dx = sx - x
            val dy = sy - y
            return doubleArrayOf(c * dx + s * dy, -s * dx + c * dy)
        }
    }

    /** How many things [sel] moves on its own: what rides on a selected card is not counted. */
    fun topLevel(page: Page, sel: Selection): Int {
        fun rides(parent: String?) = parent != null && parent in sel.media
        return page.strokes.count { it.uid in sel.strokes && !rides(it.parentUid) } +
            page.textBoxes.count { it.uid in sel.texts && !rides(it.parentUid) } + sel.media.size
    }

    private fun frames(page: Page): Map<String, Frame> = page.mediaItems.associate { it.uid to Frame(it.x, it.y, it.rotation) }

    /** Everything in [sel] moved by ([dx], [dy]) scene units; moved boxes and cards are stamped [now]. */
    fun move(page: Page, sel: Selection, dx: Double, dy: Double, now: Double): Page {
        if (dx == 0.0 && dy == 0.0) return page
        val frames = frames(page)
        fun rides(parent: String?) = parent != null && parent in sel.media
        val strokes = page.strokes.map { st ->
            if (st.uid !in sel.strokes || rides(st.parentUid)) return@map st
            val f = st.parentUid?.let(frames::get)
            if (f == null) st.translated(dx, dy)
            else {
                // The item sat at the card's origin; Qt maps where it is going back into the card.
                val o = f.toScene(0.0, 0.0)
                val l = f.toLocal(o[0] + dx, o[1] + dy)
                st.translated(l[0], l[1])
            }
        }
        val texts = page.textBoxes.map { tb ->
            if (tb.uid !in sel.texts || rides(tb.parentUid)) return@map tb
            val f = tb.parentUid?.let(frames::get)
            if (f == null) tb.placed(tb.x + dx, tb.y + dy, now)
            else {
                val o = f.toScene(tb.x, tb.y)
                val l = f.toLocal(o[0] + dx, o[1] + dy)
                tb.placed(l[0], l[1], now)
            }
        }
        val media = page.mediaItems.map { m -> if (m.uid in sel.media) m.placed(m.x + dx, m.y + dy, now = now) else m }
        return page.withItems(strokes, texts, media)
    }

    /**
     * Everything in [sel] scaled by ([sx], [sy]) about scene point ([px], [py]).
     * Ink is redrawn at the new size (its width kept). A lone card or box
     * changes size; in a group, cards and boxes only move to where their
     * corner goes, as on the desktop. What sits on a selected card rides
     * along, and grows with it when the card is resized (the desktop leaves
     * it where it was, off the picture it was drawn on).
     */
    fun scale(page: Page, sel: Selection, px: Double, py: Double, sx: Double, sy: Double, now: Double): Page {
        if (sx == 1.0 && sy == 1.0) return page
        val frames = frames(page)
        fun rides(parent: String?) = parent != null && parent in sel.media
        // Counted without what rides on a selected card: a lassoed PDF with its ink is a lone card.
        val lone = topLevel(page, sel) == 1
        val loneCard = if (lone) sel.media.singleOrNull() else null
        fun map(x: Double, y: Double) = doubleArrayOf(px + (x - px) * sx, py + (y - py) * sy)
        val strokes = page.strokes.map { st ->
            if (loneCard != null && st.parentUid == loneCard) return@map st.mapped { x, y -> doubleArrayOf(x * sx, y * sy) }
            if (st.uid !in sel.strokes || rides(st.parentUid)) return@map st
            val f = st.parentUid?.let(frames::get)
            st.mapped { x, y ->
                if (f == null) map(x, y)
                else f.toScene(x, y).let { s -> map(s[0], s[1]) }.let { s -> f.toLocal(s[0], s[1]) }
            }
        }
        val texts = page.textBoxes.map { tb ->
            if (loneCard != null && tb.parentUid == loneCard) return@map tb.placed(tb.x * sx, tb.y * sy, now)
            if (tb.uid !in sel.texts || rides(tb.parentUid)) return@map tb
            val f = tb.parentUid?.let(frames::get)
            val at = if (f == null) map(tb.x, tb.y) else f.toScene(tb.x, tb.y).let { map(it[0], it[1]) }.let { f.toLocal(it[0], it[1]) }
            tb.placed(at[0], at[1], now, width = if (lone) max(40.0, tb.width * sx) else null)
        }
        val media = page.mediaItems.map { m ->
            if (m.uid !in sel.media) return@map m
            val at = map(m.x, m.y)
            if (lone) m.placed(at[0], at[1], max(48.0, m.width * sx), max(48.0, m.height * sy), now)
            else m.placed(at[0], at[1], now = now)
        }
        return page.withItems(strokes, texts, media)
    }

    /** [sel] gone: items with what is drawn on a card that goes, and highlights off their words. */
    fun delete(page: Page, sel: Selection): Page {
        fun gone(parent: String?) = parent != null && parent in sel.media
        return page.withItems(
            page.strokes.filter { it.uid !in sel.strokes && !gone(it.parentUid) },
            page.textBoxes.filter { it.uid !in sel.texts && !gone(it.parentUid) },
            page.mediaItems.filter { it.uid !in sel.media }.map { m -> m.withMarks(sel) { null } },
        )
    }

    /** Ink in [sel] drawn in [colour], highlights in it worn in [colour] lowercased. */
    fun recolour(page: Page, sel: Selection, colour: String): Page = page.withItems(
        page.strokes.map { if (it.uid in sel.strokes && it.color != colour) it.recoloured(colour) else it },
        page.textBoxes,
        page.mediaItems.map { m -> m.withMarks(sel) { h -> JsonObject(h + ("color" to Py.str(colour.lowercase()))) } },
    )

    /**
     * A copy of the items in [sel] [offset] scene units down and right, as the
     * desktop's copy and paste makes one: fresh uids, ink and text taken off
     * their card into scene coordinates, appended on top. Returns the page and
     * the copy, selected.
     */
    fun duplicate(page: Page, sel: Selection, offset: Double = 24.0, uid: () -> String = ::newUid): Pair<Page, Selection> {
        val frames = frames(page)
        val strokes = page.strokes.filter { it.uid in sel.strokes }.map { st ->
            val f = st.parentUid?.let(frames::get)
            val flat = if (f == null) st else st.mapped { x, y -> f.toScene(x, y) }
            flat.mapped { x, y -> doubleArrayOf(x + offset, y + offset) }.copied(uid())
        }
        val texts = page.textBoxes.filter { it.uid in sel.texts }.map { tb ->
            val at = tb.parentUid?.let(frames::get)?.toScene(tb.x, tb.y) ?: doubleArrayOf(tb.x, tb.y)
            tb.copied(uid(), at[0] + offset, at[1] + offset)
        }
        val media = page.mediaItems.filter { it.uid in sel.media }.map { m -> m.copied(uid(), m.x + offset, m.y + offset) }
        val next = page.withItems(page.strokes + strokes, page.textBoxes + texts, page.mediaItems + media)
        return next to Selection(strokes.map { it.uid }.toSet(), texts.map { it.uid }.toSet(), media.map { it.uid }.toSet())
    }

    /** This card with each highlight [sel] names replaced by [edit]'s answer, or dropped on null. */
    private fun MediaItem.withMarks(sel: Selection, edit: (JsonObject) -> JsonObject?): MediaItem {
        if (sel.marks.none { it.card == uid }) return this
        val next = highlights.mapNotNull { h -> if (Selection.Mark.of(uid, h) in sel.marks) edit(h) else h }
        return if (next == highlights) this else withHighlights(next)
    }

    /** The shift that brings scene rect [l], [t], [r], [b] back onto the paper (`page_bounds.correction`). */
    fun correction(page: Page, l: Double, t: Double, r: Double, b: Double): DoubleArray {
        val sheets = PageGeometry.sheetRects(page)
        val inf = Double.POSITIVE_INFINITY
        val (minX, minY, maxX, maxY) = when {
            sheets.isNotEmpty() -> listOf(0.0, 0.0, sheets.maxOf { it.right }, sheets.maxOf { it.bottom })
            page.layout == PageLayout.SEMI_INFINITE -> listOf(0.0, 0.0, inf, inf)
            page.layout == PageLayout.A4_INFINITE || page.layout == PageLayout.A5_INFINITE ->
                PageGeometry.templateSize(page)?.let { listOf(0.0, -inf, it.first, inf) } ?: listOf(-inf, -inf, inf, inf)
            else -> listOf(-inf, -inf, inf, inf)
        }
        fun axis(low: Double, high: Double, lo: Double, hi: Double) = when {
            high - low > hi - lo -> 0.0
            low < lo -> lo - low
            high > hi -> hi - high
            else -> 0.0
        }
        return doubleArrayOf(axis(l, r, minX, maxX), axis(t, b, minY, maxY))
    }
}

private fun JsonObject.with(vararg pairs: Pair<String, JsonElement>): JsonObject = JsonObject(this + pairs)

private fun JsonArray.mapPoints(f: (Double, Double) -> DoubleArray): JsonArray = JsonArray(map { raw ->
    val p = raw as JsonArray
    val xy = f(Py.toFloat(p[0])!!, Py.toFloat(p[1])!!)
    JsonArray(listOf(Py.float(xy[0]), Py.float(xy[1]), p[2], p[3]))
})

/** Moved by ([dx], [dy]) in its own coordinates, as `point.x += dx` does it. */
internal fun Stroke.translated(dx: Double, dy: Double): Stroke = mapped { x, y -> doubleArrayOf(x + dx, y + dy) }

internal fun Stroke.mapped(f: (Double, Double) -> DoubleArray): Stroke = withJson(json.with("points" to points.mapPoints(f)))

internal fun Stroke.recoloured(colour: String): Stroke = withJson(json.with("color" to Py.str(colour)))

/** A pasted copy: a fresh uid, on no card. */
internal fun Stroke.copied(uid: String): Stroke = withJson(json.with("uid" to Py.str(uid), "parent_uid" to JsonNull))

internal fun TextBox.placed(x: Double, y: Double, now: Double, width: Double? = null): TextBox {
    val changes = mutableListOf("x" to Py.float(x), "y" to Py.float(y), "modified_at" to Py.float(now))
    if (width != null) changes += listOf("width" to Py.float(width), "auto_width" to Py.bool(false))
    return withJson(json.with(*changes.toTypedArray<Pair<String, JsonElement>>()))
}

internal fun TextBox.copied(uid: String, x: Double, y: Double): TextBox =
    withJson(json.with("uid" to Py.str(uid), "x" to Py.float(x), "y" to Py.float(y), "parent_uid" to JsonNull))

internal fun MediaItem.placed(x: Double, y: Double, width: Double? = null, height: Double? = null, now: Double): MediaItem {
    val changes = mutableListOf("x" to Py.float(x), "y" to Py.float(y), "modified_at" to Py.float(now))
    if (width != null && height != null) changes += listOf("width" to Py.float(width), "height" to Py.float(height))
    return withJson(json.with(*changes.toTypedArray<Pair<String, JsonElement>>()))
}

internal fun MediaItem.copied(uid: String, x: Double, y: Double): MediaItem =
    withJson(json.with("uid" to Py.str(uid), "x" to Py.float(x), "y" to Py.float(y)))
