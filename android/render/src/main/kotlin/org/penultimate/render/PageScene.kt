package org.penultimate.render

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.RectF
import android.text.TextPaint
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.penultimate.format.json.Py
import org.penultimate.format.model.Background
import org.penultimate.format.model.Page
import org.penultimate.format.model.PageGeometry
import org.penultimate.format.model.PageGeometry.isColumn
import org.penultimate.format.model.Lasso
import org.penultimate.format.model.Selection
import org.penultimate.format.model.Stroke
import org.penultimate.format.model.TextBox
import org.penultimate.format.search.InkLine
import org.penultimate.format.search.Search
import org.penultimate.render.ink.InkDrawable
import org.penultimate.render.media.MediaDrawable
import org.penultimate.render.media.MediaLoader
import org.penultimate.render.paper.PaperPainter
import org.penultimate.render.text.Fonts
import org.penultimate.render.text.TextDrawable
import java.io.File
import java.util.IdentityHashMap

/**
 * Everything drawn for one page, stacked as the desktop stacks it
 * (`CanvasScene.load_page`): media cards at the bottom, each carrying the ink
 * and text drawn onto it in its own coordinates; then free ink; then free text.
 */
private const val PAPER_MAX_PX = 2400f

class PageScene(
    page: Page,
    private val notebook: File,
    val fonts: Fonts,
    val loader: MediaLoader,
    /** See [MediaDrawable]: below 1 only for pictures of the page smaller than life. */
    private val mediaMinScale: Float = 1f,
    private val onChanged: () -> Unit,
) {
    private class Card(val media: MediaDrawable, val transform: Matrix, var ink: List<InkDrawable>, val texts: List<TextDrawable>)

    /** The page shown; [update] moves it on after an edit. */
    var page: Page = page
        private set
    private val paper = PaperPainter()
    private val inkPaint = Paint()
    private var cards: List<Card> = emptyList()
    private var ink: List<InkDrawable> = emptyList()
    private var texts: List<TextDrawable> = emptyList()
    private val titlePaint = TextPaint(TextDrawable.TEXT_FLAGS).apply {
        typeface = fonts.face(600, false)
        textSize = TextDrawable.pt(18.0)
    }

    private var paperFile: File? = null
    @Volatile private var paperImage: Bitmap? = null

    init {
        build(IdentityHashMap(), IdentityHashMap(), emptyMap())
    }

    /**
     * Builds what is drawn from [page], reusing what an edit left alone: ink
     * and text are kept by identity, and a card that moved keeps showing its
     * picture while the new one is drawn.
     */
    private fun build(inks: IdentityHashMap<Stroke, InkDrawable>, boxes: IdentityHashMap<TextBox, TextDrawable>, media: Map<String, MediaDrawable>) {
        val byMedia = page.mediaItems.associateBy { it.uid }
        val strokesOn = page.strokes.groupBy { s -> s.parentUid?.takeIf { it in byMedia } }
        val textsOn = page.textBoxes.groupBy { t -> t.parentUid?.takeIf { it in byMedia } }
        fun ink(s: Stroke) = inks[s] ?: InkDrawable(s)
        fun text(t: TextBox) = boxes[t] ?: TextDrawable(t, fonts)
        cards = page.mediaItems.map { m ->
            val old = media[m.uid]
            Card(
                if (old != null && old.item === m) old else MediaDrawable(m, notebook, loader, onChanged, mediaMinScale).also { d -> old?.let(d::takeOver) },
                Matrix().apply { setRotate(m.rotation.toFloat()); postTranslate(m.x.toFloat(), m.y.toFloat()) },
                strokesOn[m.uid].orEmpty().map(::ink),
                textsOn[m.uid].orEmpty().map(::text),
            )
        }
        ink = strokesOn[null].orEmpty().map(::ink)
        texts = textsOn[null].orEmpty().map(::text)
        bounds = null
        loadPaperImage()
    }

    /** The custom paper picture, read off the GUI thread once per file. */
    private fun loadPaperImage() {
        val path = (page.header["background_image_path"] as? JsonPrimitive)
            ?.takeIf { it.isString }?.content
        val file = path?.takeIf { page.background == Background.CUSTOM }?.let {
            if (File(it).isAbsolute) File(it) else File(notebook, it)
        }
        if (file == paperFile) return
        paperFile = file
        paperImage = null
        if (file == null) return
        val (w, h) = paperRect().let { it.width() to it.height() }
        val fit = minOf(1f, PAPER_MAX_PX / maxOf(w, h, 1f))
        loader.submit {
            val bitmap = if (file.isFile) runCatching { loader.decodeImage(file, (w * fit).toInt().coerceAtLeast(1), (h * fit).toInt().coerceAtLeast(1)) }.getOrNull() else null
            if (bitmap != null && file == paperFile) {
                paperImage = bitmap
                onChanged()
            }
        }
    }

    /** Where the custom paper picture goes: the first sheet, or what the page holds. */
    private fun paperRect(): RectF {
        PageGeometry.sheetRects(page).firstOrNull()?.let { return RectF(0f, 0f, it.width.toFloat(), it.height.toFloat()) }
        val held = RectF(contentBounds)
        if (held.isEmpty) held.set(0f, 0f, 794f, 1123f)
        if (page.layout.isColumn) PageGeometry.templateSize(page)?.let { held.left = 0f; held.right = it.first.toFloat() }
        return held
    }

    /** Shows [next] (the page after an edit) in place of what is shown. */
    fun update(next: Page) {
        if (next === page) return
        val inks = IdentityHashMap<Stroke, InkDrawable>()
        ink.forEach { inks[it.stroke] = it }
        cards.forEach { c -> c.ink.forEach { inks[it.stroke] = it } }
        val boxes = IdentityHashMap<TextBox, TextDrawable>()
        texts.forEach { boxes[it.box] = it }
        cards.forEach { c -> c.texts.forEach { boxes[it.box] = it } }
        editing?.let { boxes[it.text.box] = it.text }
        val media = cards.associate { it.media.item.uid to it.media }
        page = next
        build(inks, boxes, media)
    }

    /** A text box as placed: [toBox] takes a scene point into its own coordinates, [toScene] back. */
    class TextSpot(val text: TextDrawable, val card: String?, val toScene: Matrix) {
        val toBox = Matrix().also(toScene::invert)
    }

    /** The box being typed in, drawn over everything else in place of the page's own; it may not be on the page yet. */
    var editing: TextSpot? = null
        set(value) { field = value; bounds = null }

    /** [box] placed where it goes, drawn by [text]. */
    fun spot(text: TextDrawable): TextSpot {
        val card = cards.firstOrNull { it.media.item.uid == text.box.parentUid }
        return TextSpot(text, card?.media?.item?.uid, boxMatrix(text.box, card?.transform))
    }

    /** The smallest text box under scene point ([x], [y]), as the desktop picks one; [slack] scene units round it count. */
    fun textAt(x: Float, y: Float, slack: Float = 0f): TextSpot? =
        (cards.flatMap { it.texts } + texts).map { t -> editing?.takeIf { it.text.box.uid == t.box.uid } ?: spot(t) }.filter { s ->
            pt[0] = x; pt[1] = y
            s.toBox.mapPoints(pt)
            pt[0] >= -slack && pt[1] >= -slack && pt[0] <= s.text.box.width + slack && pt[1] <= s.text.box.height + slack
        }.minByOrNull { it.text.box.width * it.text.box.height }

    /**
     * Where [query] first is in text box [uid], in scene units: a rect per line
     * it runs over, or the whole box when the words can't be told apart in it.
     * Null when the box is gone.
     */
    fun textMatch(uid: String, query: String): List<RectF>? {
        val text = (texts + cards.flatMap { it.texts }).firstOrNull { it.box.uid == uid } ?: return null
        val toScene = spot(text).toScene
        return (text.matches(query).firstOrNull() ?: listOf(RectF(0f, 0f, text.box.width.toFloat(), text.box.height.toFloat()))).map { r -> RectF(r).also(toScene::mapRect) }
    }

    /** One place words are on the page, its top left corner at ([x], [y]). A PDF's [rects] are null: [pdfMatch] works them out. */
    class Match(val x: Float, val y: Float, val rects: List<RectF>?, val card: String = "", val nth: Int = 0)

    /**
     * Everywhere [query] is on the page, from the top down, [ink] being its
     * handwriting as the computer read it. [found] hears it on the loader's
     * thread, once the PDFs on the page are read.
     */
    fun matches(query: String, ink: List<InkLine>, found: (List<Match>) -> Unit) {
        fun at(rects: List<RectF>) = Match(rects[0].left, rects[0].top, rects)
        fun lines(near: Boolean) = Search.inkLines(ink, query, near).map { lines -> lines.mapNotNull { it.rect } }.filter { it.isNotEmpty() }
            .map { r -> at(r.map { (x, y, w, h) -> RectF(x.toFloat(), y.toFloat(), (x + w).toFloat(), (y + h).toFloat()) }) }
        val typed = (texts + cards.flatMap { it.texts }).flatMap { text ->
            val toScene = spot(text).toScene
            text.matches(query).map { m -> at(m.map { r -> RectF(r).also(toScene::mapRect) }) }
        }
        val written = lines(near = false)
        val pdfs = cards.mapNotNull { c -> c.media.pdfFile?.let { c.media.item to it } }
        loader.submit {
            val printed = pdfs.flatMap { (item, file) ->
                val words = runCatching { loader.pdfWords(file) }.getOrNull()?.getOrNull(item.pageIndex).orEmpty()
                List(Search.places(words, query).count()) { n -> Match(item.x.toFloat(), item.y.toFloat(), null, item.uid, n) }
            }
            val exact = typed + written + printed
            found(exact.ifEmpty { lines(near = true) }.sortedWith(compareBy({ it.y }, { it.x }, { it.nth })))
        }
    }

    /** As [textMatch] for PDF card [uid], the [nth] place in it; [found] hears it on the loader's thread, once the PDF's text is read. */
    fun pdfMatch(uid: String, query: String, nth: Int = 0, found: (List<RectF>?) -> Unit) {
        val card = cards.firstOrNull { it.media.item.uid == uid }
        val file = card?.media?.pdfFile ?: return found(null)
        val item = card.media.item
        loader.submit {
            val text = runCatching { loader.pdfText(file, item.pageIndex) }.getOrNull()
            val at = text?.let { Search.places(it.text, query).elementAtOrNull(nth) }
            val lines = if (at == null) emptyList() else text.lineBoxes(at.first, at.last)
            val sx = item.width.toFloat() / (text?.width ?: 1f)
            val sy = item.height.toFloat() / (text?.height ?: 1f)
            val rects = lines.map { (l, t, r, b) -> RectF(l * sx, t * sy, r * sx, b * sy) }
                .ifEmpty { listOf(RectF(0f, 0f, item.width.toFloat(), item.height.toFloat())) }
            found(rects.map { r -> r.also(card.transform::mapRect) })
        }
    }

    /** The topmost card under scene point ([x], [y]): its uid and the matrix from scene to card coordinates. */
    fun cardAt(x: Float, y: Float): Pair<String, Matrix>? {
        for (card in cards.asReversed()) {
            val inverse = Matrix()
            if (!card.transform.invert(inverse)) continue
            pt[0] = x; pt[1] = y
            inverse.mapPoints(pt)
            val item = card.media.item
            if (pt[0] in 0f..item.width.toFloat() && pt[1] in 0f..item.height.toFloat()) return item.uid to inverse
        }
        return null
    }

    /** The stroke being drawn, in scene units, over everything else. */
    var wet: InkDrawable? = null

    /** A PDF card under a scene point, with the matrix from scene to card coordinates. */
    class PdfSpot(val media: MediaDrawable, val file: File, val toCard: Matrix, val loader: MediaLoader)

    /** The topmost PDF card under scene point ([x], [y]), if any. */
    fun pdfAt(x: Float, y: Float): PdfSpot? {
        val p = FloatArray(2)
        for (card in cards.asReversed()) {
            val file = card.media.pdfFile ?: continue
            val inverse = Matrix()
            if (!card.transform.invert(inverse)) continue
            p[0] = x; p[1] = y
            inverse.mapPoints(p)
            val item = card.media.item
            if (p[0] in 0f..item.width.toFloat() && p[1] in 0f..item.height.toFloat()) return PdfSpot(card.media, file, inverse, loader)
        }
        return null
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

    /** The topmost PDF highlight within [radius] of scene point ([x], [y]): its card's uid and the highlight. */
    fun highlightAt(x: Float, y: Float, radius: Float): Pair<String, JsonObject>? {
        val p = FloatArray(2)
        val inverse = Matrix()
        for (card in cards.asReversed()) {
            val item = card.media.item
            if (card.media.highlights.isEmpty() || !card.transform.invert(inverse)) continue
            p[0] = x; p[1] = y
            inverse.mapPoints(p)
            val w = item.width.toFloat()
            val h = item.height.toFloat()
            for (mark in card.media.highlights.asReversed()) {
                if ((Py.toInt(mark["page"]) ?: -1L).toInt() != item.pageIndex) continue
                val hit = (mark["rects"] as? JsonArray).orEmpty().any { r ->
                    val v = (r as? JsonArray)?.mapNotNull { Py.toFloat(it)?.toFloat() } ?: return@any false
                    if (v.size < 4) return@any false
                    // The nearest point of the rect to the eraser's middle.
                    val nx = p[0].coerceIn(v[0] * w, (v[0] + v[2]) * w)
                    val ny = p[1].coerceIn(v[1] * h, (v[1] + v[3]) * h)
                    (nx - p[0]) * (nx - p[0]) + (ny - p[1]) * (ny - p[1]) <= radius * radius
                }
                if (hit) return item.uid to mark
            }
        }
        return null
    }

    private var bounds: RectF? = null

    /** Where there is something to look at, in scene units: paper, title and every item. */
    val contentBounds: RectF get() = bounds ?: run {
        val box = RectF(titleBox())
        PageGeometry.sheetRects(page).forEach { box.union(it.x.toFloat(), it.y.toFloat(), it.right.toFloat(), it.bottom.toFloat()) }
        if (page.layout.isColumn) PageGeometry.templateSize(page)?.let { box.union(0f, 0f, it.first.toFloat(), it.second.toFloat()) }
        ink.forEach { box.union(it.bounds) }
        texts.forEach { box.union(it.bounds) }
        editing?.takeIf { it.card == null }?.let { box.union(it.text.bounds) }
        cards.forEach { box.union(it.media.bounds) }
        box.also { bounds = it }
    }

    /** The box round the title and every item, the paper left out. */
    val extent: RectF get() = RectF(titleBox()).also { box ->
        boundsOf(Selection(page.strokes.mapTo(HashSet()) { it.uid }, page.textBoxes.mapTo(HashSet()) { it.uid }, page.mediaItems.mapTo(HashSet()) { it.uid }))?.let(box::union)
    }

    /** The page's sheets top to bottom, where its paper has them. */
    val sheets: List<RectF> get() =
        PageGeometry.sheetRects(page).map { RectF(it.x.toFloat(), it.y.toFloat(), it.right.toFloat(), it.bottom.toFloat()) }

    /** The paper's own extent left to right, when it has edges (fixed sheets, A4/A5 column). */
    val paperSpan: Pair<Float, Float>? get() {
        val sheets = PageGeometry.sheetRects(page)
        if (sheets.isNotEmpty()) return sheets.minOf { it.x }.toFloat() to sheets.maxOf { it.right }.toFloat()
        if (page.layout.isColumn) return PageGeometry.templateSize(page)?.let { 0f to it.first.toFloat() }
        return null
    }

    /**
     * A selection being dragged, drawn where [matrix] (scene units) takes it
     * until the edit lands: ink follows the matrix, boxes and cards move to
     * where it takes their corner, and a lone card being resized ([loneCard])
     * takes the whole matrix with all that is on it.
     */
    class Lift(val sel: Selection, val matrix: Matrix, val loneCard: String?)

    var lift: Lift? = null

    private val shift = Matrix()
    private val pt = FloatArray(2)

    /** The pure shift [l] gives a box whose corner is at scene ([x], [y]). */
    private fun shiftFor(l: Lift, x: Float, y: Float): Matrix {
        pt[0] = x; pt[1] = y
        l.matrix.mapPoints(pt)
        shift.setTranslate(pt[0] - x, pt[1] - y)
        return shift
    }

    /** Draw the [visible] scene rect; the canvas already maps scene units to the screen at [scale]. */
    fun draw(canvas: Canvas, visible: RectF, scale: Float, palette: Palette) {
        val image = paperImage
        paper.draw(canvas, page, visible, scale, palette, image, image?.let { paperRect() })
        drawTitle(canvas, palette)
        val l = lift
        for (card in cards) {
            val item = card.media.item
            val lifted = l != null && item.uid in l.sel.media
            if (!lifted && !RectF.intersects(card.media.bounds, visible)) continue
            canvas.save()
            if (lifted) canvas.concat(if (l!!.loneCard == item.uid) l.matrix else shiftFor(l, item.x.toFloat(), item.y.toFloat()))
            card.media.draw(canvas, scale, palette)
            if (l == null || lifted) {
                canvas.concat(card.transform)
                card.ink.forEach { it.draw(canvas, palette, inkPaint) }
                card.texts.forEach { if (it.box.uid != editing?.text?.box?.uid) it.draw(canvas, palette) }
            } else {
                // Ink or text taken without its card moves by itself.
                for (s in card.ink) {
                    canvas.save()
                    if (s.stroke.uid in l.sel.strokes) canvas.concat(l.matrix)
                    canvas.concat(card.transform)
                    s.draw(canvas, palette, inkPaint)
                    canvas.restore()
                }
                for (t in card.texts) {
                    canvas.save()
                    if (t.box.uid in l.sel.texts) {
                        pt[0] = t.box.x.toFloat(); pt[1] = t.box.y.toFloat()
                        card.transform.mapPoints(pt)
                        canvas.concat(shiftFor(l, pt[0], pt[1]))
                    }
                    canvas.concat(card.transform)
                    t.draw(canvas, palette)
                    canvas.restore()
                }
            }
            canvas.restore()
        }
        for (stroke in ink) {
            if (l != null && stroke.stroke.uid in l.sel.strokes) {
                canvas.save()
                canvas.concat(l.matrix)
                stroke.draw(canvas, palette, inkPaint)
                canvas.restore()
            } else if (RectF.intersects(stroke.bounds, visible)) stroke.draw(canvas, palette, inkPaint)
        }
        for (text in texts) {
            if (text.box.uid == editing?.text?.box?.uid) continue
            if (l != null && text.box.uid in l.sel.texts) {
                canvas.save()
                canvas.concat(shiftFor(l, text.box.x.toFloat(), text.box.y.toFloat()))
                text.draw(canvas, palette)
                canvas.restore()
            } else if (RectF.intersects(text.bounds, visible)) text.draw(canvas, palette)
        }
        editing?.let { e ->
            canvas.save()
            cards.firstOrNull { it.media.item.uid == e.card }?.let { canvas.concat(it.transform) }
            e.text.draw(canvas, palette)
            canvas.restore()
        }
        wet?.draw(canvas, palette, inkPaint)
    }

    /** The scene box round what [sel] holds, with what rides on a selected card; null when it holds nothing here. */
    fun boundsOf(sel: Selection): RectF? {
        val box = RectF()
        var any = false
        fun add(r: RectF) {
            if (any) box.union(r) else box.set(r)
            any = true
        }
        for (s in ink) if (s.stroke.uid in sel.strokes) add(s.bounds)
        for (t in texts) if (t.box.uid in sel.texts) add(boxRect(t.box, null))
        for (c in cards) {
            val item = c.media.item
            val whole = item.uid in sel.media
            if (whole) add(RectF(0f, 0f, item.width.toFloat(), item.height.toFloat()).also(c.transform::mapRect))
            for (s in c.ink) if (whole || s.stroke.uid in sel.strokes) add(RectF(s.bounds).also(c.transform::mapRect))
            for (t in c.texts) if (whole || t.box.uid in sel.texts) add(boxRect(t.box, c.transform))
            if (sel.marks.none { it.card == item.uid }) continue
            for (h in c.media.highlights) {
                if (Selection.Mark.of(item.uid, h) !in sel.marks) continue
                for (r in Lasso.rects(h)) {
                    val w = item.width
                    val ht = item.height
                    add(RectF((r[0] * w).toFloat(), (r[1] * ht).toFloat(), ((r[0] + r[2]) * w).toFloat(), ((r[1] + r[3]) * ht).toFloat()).also(c.transform::mapRect))
                }
            }
        }
        return if (any) box else null
    }

    /** A text box's own rect in scene units, turned as it is and placed on its card if [parent]. */
    private fun boxRect(tb: TextBox, parent: Matrix?): RectF {
        val m = boxMatrix(tb, parent)
        return RectF(0f, 0f, tb.width.toFloat(), tb.height.toFloat()).also(m::mapRect)
    }

    private fun boxMatrix(tb: TextBox, parent: Matrix?) = Matrix().apply {
        setRotate(tb.rotation.toFloat())
        postTranslate(tb.x.toFloat(), tb.y.toFloat())
        parent?.let { postConcat(it) }
    }

    /**
     * What a tap at scene point ([x], [y]) picks, as the desktop's select tool
     * does: ink within [radius], else the smallest text box under it, else the
     * topmost card.
     */
    fun pickAt(x: Float, y: Float, radius: Float): Selection {
        strokeAt(x, y, radius)?.let { return Selection(strokes = setOf(it.uid)) }
        textAt(x, y)?.let { return Selection(texts = setOf(it.text.box.uid)) }
        return cardAt(x, y)?.let { Selection(media = setOf(it.first)) } ?: Selection()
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
