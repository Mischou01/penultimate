package org.penultimate.render

import android.graphics.Canvas
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.RectF
import android.text.TextPaint
import org.penultimate.format.model.Page
import org.penultimate.format.model.PageGeometry
import org.penultimate.format.model.PageGeometry.isColumn
import org.penultimate.format.model.Stroke
import org.penultimate.render.ink.InkDrawable
import org.penultimate.render.media.MediaDrawable
import org.penultimate.render.media.MediaLoader
import org.penultimate.render.paper.PaperPainter
import org.penultimate.render.text.Fonts
import org.penultimate.render.text.TextDrawable
import java.io.File

/**
 * Everything drawn for one page, stacked as the desktop stacks it
 * (`CanvasScene.load_page`): media cards at the bottom, each carrying the ink
 * and text drawn onto it in its own coordinates; then free ink; then free text.
 */
class PageScene(
    val page: Page,
    notebook: File,
    private val fonts: Fonts,
    loader: MediaLoader,
    /** See [MediaDrawable]: below 1 only for pictures of the page smaller than life. */
    mediaMinScale: Float = 1f,
    onChanged: () -> Unit,
) {
    private class Card(val media: MediaDrawable, val transform: Matrix, var ink: List<InkDrawable>, val texts: List<TextDrawable>)

    private val paper = PaperPainter()
    private val inkPaint = Paint()
    private val cards: List<Card>
    private var ink: List<InkDrawable>
    private val texts: List<TextDrawable>
    private val titlePaint = TextPaint(TextDrawable.TEXT_FLAGS).apply {
        typeface = fonts.face(600, false)
        textSize = TextDrawable.pt(18.0)
    }

    init {
        val byMedia = page.mediaItems.associateBy { it.uid }
        val strokesOn = page.strokes.groupBy { s -> s.parentUid?.takeIf { it in byMedia } }
        val textsOn = page.textBoxes.groupBy { t -> t.parentUid?.takeIf { it in byMedia } }
        cards = page.mediaItems.map { m ->
            Card(
                MediaDrawable(m, notebook, loader, onChanged, mediaMinScale),
                Matrix().apply { setRotate(m.rotation.toFloat()); postTranslate(m.x.toFloat(), m.y.toFloat()) },
                strokesOn[m.uid].orEmpty().map { InkDrawable(it) },
                textsOn[m.uid].orEmpty().map { TextDrawable(it, fonts) },
            )
        }
        ink = strokesOn[null].orEmpty().map { InkDrawable(it) }
        texts = textsOn[null].orEmpty().map { TextDrawable(it, fonts) }
    }

    /** The stroke being drawn, in scene units, over everything else. */
    var wet: InkDrawable? = null

    /**
     * Shows [strokes] (the page's, after an edit) in place of what is shown:
     * strokes still there keep their built outlines, so an edit costs only
     * the ones it added.
     */
    fun setStrokes(strokes: List<Stroke>) {
        val built = java.util.IdentityHashMap<Stroke, InkDrawable>()
        ink.forEach { built[it.stroke] = it }
        cards.forEach { c -> c.ink.forEach { built[it.stroke] = it } }
        val byMedia = cards.associateBy { it.media.item.uid }
        val on = strokes.groupBy { s -> s.parentUid?.takeIf { it in byMedia } }
        for ((uid, card) in byMedia) card.ink = on[uid].orEmpty().map { built[it] ?: InkDrawable(it) }
        ink = on[null].orEmpty().map { built[it] ?: InkDrawable(it) }
    }

    /**
     * The card a stroke over [bounds] (scene units) belongs to, as the desktop
     * decides it: the one covering most of it, if that is more than half.
     * Returns its uid and the matrix from scene to card coordinates.
     */
    fun mediaUnder(bounds: RectF): Pair<String, Matrix>? {
        fun covered(c: Card): Float {
            val box = RectF(0f, 0f, c.media.item.width.toFloat(), c.media.item.height.toFloat()).also(c.transform::mapRect)
            return if (box.intersect(bounds)) box.width() * box.height() else 0f
        }
        val best = cards.maxByOrNull(::covered) ?: return null
        if (covered(best) <= bounds.width() * bounds.height() * 0.5f) return null
        val inverse = Matrix()
        return if (best.transform.invert(inverse)) best.media.item.uid to inverse else null
    }

    /** The topmost stroke passing within [radius] of scene point ([x], [y]). */
    fun strokeAt(x: Float, y: Float, radius: Float): Stroke? {
        ink.asReversed().firstOrNull { it.hit(x, y, radius) }?.let { return it.stroke }
        val p = FloatArray(2)
        val inverse = Matrix()
        for (card in cards.asReversed()) {
            if (card.ink.isEmpty() || !card.transform.invert(inverse)) continue
            p[0] = x; p[1] = y
            inverse.mapPoints(p)
            card.ink.asReversed().firstOrNull { it.hit(p[0], p[1], radius) }?.let { return it.stroke }
        }
        return null
    }

    /** Where there is something to look at, in scene units: paper, title and every item. */
    val contentBounds: RectF by lazy {
        val box = RectF(titleBox())
        PageGeometry.sheetRects(page).forEach { box.union(it.x.toFloat(), it.y.toFloat(), it.right.toFloat(), it.bottom.toFloat()) }
        if (page.layout.isColumn) PageGeometry.templateSize(page)?.let { box.union(0f, 0f, it.first.toFloat(), it.second.toFloat()) }
        ink.forEach { box.union(it.bounds) }
        texts.forEach { box.union(it.bounds) }
        cards.forEach { box.union(it.media.bounds) }
        box
    }

    /** The page's sheets top to bottom, where its paper has them. */
    val sheets: List<RectF> by lazy {
        PageGeometry.sheetRects(page).map { RectF(it.x.toFloat(), it.y.toFloat(), it.right.toFloat(), it.bottom.toFloat()) }
    }

    /** The paper's own extent left to right, when it has edges (fixed sheets, A4/A5 column). */
    val paperSpan: Pair<Float, Float>? get() {
        val sheets = PageGeometry.sheetRects(page)
        if (sheets.isNotEmpty()) return sheets.minOf { it.x }.toFloat() to sheets.maxOf { it.right }.toFloat()
        if (page.layout.isColumn) return PageGeometry.templateSize(page)?.let { 0f to it.first.toFloat() }
        return null
    }

    /** Draw the [visible] scene rect; the canvas already maps scene units to the screen at [scale]. */
    fun draw(canvas: Canvas, visible: RectF, scale: Float, palette: Palette) {
        paper.draw(canvas, page, visible, scale, palette)
        drawTitle(canvas, palette)
        for (card in cards) {
            if (!RectF.intersects(card.media.bounds, visible)) continue
            card.media.draw(canvas, scale, palette)
            if (card.ink.isEmpty() && card.texts.isEmpty()) continue
            canvas.save()
            canvas.concat(card.transform)
            card.ink.forEach { it.draw(canvas, palette, inkPaint) }
            card.texts.forEach { it.draw(canvas, palette) }
            canvas.restore()
        }
        for (stroke in ink) if (RectF.intersects(stroke.bounds, visible)) stroke.draw(canvas, palette, inkPaint)
        for (text in texts) if (RectF.intersects(text.bounds, visible)) text.draw(canvas, palette)
        wet?.draw(canvas, palette, inkPaint)
    }

    /** Where a tap at scene point ([x], [y]) leads: a link in text or in a PDF, if one is there. */
    fun linkAt(x: Float, y: Float): String? {
        for (text in texts.asReversed()) if (text.bounds.contains(x, y)) text.hrefAt(x, y)?.let { return it }
        val p = FloatArray(2)
        val inverse = Matrix()
        for (card in cards.asReversed()) {
            if (!card.media.bounds.contains(x, y)) continue
            if (card.texts.isNotEmpty() && card.transform.invert(inverse)) {
                p[0] = x; p[1] = y
                inverse.mapPoints(p)
                for (text in card.texts.asReversed()) if (text.bounds.contains(p[0], p[1])) text.hrefAt(p[0], p[1])?.let { return it }
            }
            card.media.linkAt(x, y)?.let { return it }
        }
        return null
    }

    private fun titleBox(): RectF {
        val (anchor, centred) = PageGeometry.contentAnchor(page)
        val w = titlePaint.getRunAdvance(page.title, 0, page.title.length, 0, page.title.length, false, page.title.length)
        val x = if (centred) anchor.toFloat() - w / 2 else anchor.toFloat()
        return RectF(x, TITLE_TOP, x + w, TITLE_TOP + 41f)
    }

    private fun drawTitle(canvas: Canvas, palette: Palette) {
        val box = titleBox()
        titlePaint.color = palette.text
        canvas.drawText(page.title, box.left, box.top - titlePaint.fontMetrics.ascent + 4f, titlePaint)
    }

    companion object {
        private const val TITLE_TOP = 34f
    }
}
