package org.penultimate.app.page

import android.os.Handler
import android.os.Looper
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.model.PdfHighlights
import org.penultimate.render.PageScene
import org.penultimate.render.media.PdfText

/**
 * A highlighter stroke that began on a PDF card, as the desktop's
 * `HighlighterTool` treats one: pressed on the page's words it marks the
 * characters it passes over (a tap marks the word); pressed anywhere else, or
 * wandering off the line it began on both above and below (round a word, a
 * scribble), or off the card, it is ink after all.
 *
 * The page's text is read on the loader thread; until it arrives the mark is
 * [State.PENDING] and [resolved] says what it turned out to be. Points are in
 * the card's coordinates. Main thread.
 */
class PdfMark(val spot: PageScene.PdfSpot, x: Float, y: Float, private val resolved: (State) -> Unit) {
    enum class State { PENDING, TEXT, INK }

    private val item = spot.media.item
    var state = State.PENDING; private set
    private var text: PdfText? = null
    private var anchor = -1
    private var end = -1
    private var top = 0f
    private var bottom = 0f
    private var above = false
    private var below = false
    private var gone = false
    private val early = ArrayList<FloatArray>()

    init {
        early += floatArrayOf(x, y)
        val main = Handler(Looper.getMainLooper())
        spot.loader.submit {
            val read = runCatching { spot.loader.pdfText(spot.file, item.pageIndex) }.getOrNull()
            main.post { arrived(read, x, y) }
        }
    }

    private fun arrived(read: PdfText?, x: Float, y: Float) {
        if (gone || state != State.PENDING) return
        val index = read?.let { it.charAt(px(it, x), py(it, y)) } ?: -1
        if (read == null || index < 0) return settle(State.INK)
        text = read
        anchor = index
        end = index
        val box = read.box(index)
        top = box[1] * item.height.toFloat() / read.height
        bottom = box[3] * item.height.toFloat() / read.height
        state = State.TEXT
        val samples = early.toList()
        early.clear()
        for (p in samples) if (!move(p[0], p[1])) return
        resolved(State.TEXT)
    }

    /** The stroke moved on to ([x], [y]); false once it has become ink. */
    fun move(x: Float, y: Float): Boolean {
        when (state) {
            State.INK -> return false
            State.PENDING -> { early += floatArrayOf(x, y); return true }
            State.TEXT -> {}
        }
        val t = text!!
        val reach = (bottom - top) * WANDER
        above = above || y < top - reach
        below = below || y > bottom + reach
        val line = bottom - top
        val off = x < -line || y < -line || x > item.width + line || y > item.height + line
        if ((above && below) || off) {
            settle(State.INK)
            return false
        }
        val i = t.charAt(px(t, x), py(t, y))
        if (i >= 0 && i != end) {
            end = i
            spot.media.preview = colour to t.highlightRects(minOf(anchor, end), maxOf(anchor, end))
        }
        return true
    }

    /** The colour the mark previews in, and lands in. */
    var colour = "#ffdd00"
        set(value) {
            field = value
            text?.let { spot.media.preview = value to it.highlightRects(minOf(anchor, end), maxOf(anchor, end)) }
        }

    /**
     * The stroke ended on the text: the card's highlights with the marked run
     * toggled in [colour], or null when that changes nothing to tint.
     */
    fun finish(): Pair<String, List<JsonObject>>? {
        val t = text ?: return null
        drop()
        var a = minOf(anchor, end)
        var b = maxOf(anchor, end)
        if (a == b) t.word(anchor).let { if (!it.isEmpty()) { a = it.first; b = it.last } }
        if (a < 0 || b >= t.count) return null
        val marks = PdfHighlights.toggled(spot.media.highlights, item.pageIndex, a, b, colour) { s, e -> t.highlightRects(s, e) }
        return item.uid to marks
    }

    /** Lets go: no preview, and a result still on its way is ignored. */
    fun drop() {
        gone = true
        spot.media.preview = null
    }

    private fun settle(s: State) {
        state = s
        spot.media.preview = null
        resolved(s)
    }

    private fun px(t: PdfText, x: Float) = x / item.width.toFloat() * t.width
    private fun py(t: PdfText, y: Float) = y / item.height.toFloat() * t.height

    private companion object {
        /** How far past its starting line, as a share of the line's height, a stroke may wander both above and below. */
        const val WANDER = 0.5f
    }
}
