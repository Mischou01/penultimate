package org.penultimate.app.page

import android.content.Context
import android.graphics.Canvas
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.RectF
import android.os.SystemClock
import android.util.Log
import android.view.GestureDetector
import android.view.MotionEvent
import android.view.ScaleGestureDetector
import android.view.View
import android.widget.OverScroller
import org.penultimate.app.BuildConfig
import org.penultimate.render.PageScene
import org.penultimate.render.PageThumbnail
import org.penultimate.render.Palette
import org.penultimate.format.model.PageGeometry
import org.penultimate.format.model.Stroke
import org.penultimate.render.ink.InkDrawable
import kotlin.math.abs
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min

/**
 * A page to read: one finger pans and flings, two pinch and pan, a double tap
 * zooms in on the spot or back to the width.
 *
 * With a [tool] picked (Mark up) one finger draws or erases instead, and a
 * second finger within [CANCEL_MS] takes the stroke back and moves the page.
 * A stylus always draws, and once one has been seen fingers only navigate.
 * Finished strokes and erased ones go to [onStroke] and [onErase]; the page
 * itself is changed by whoever holds it.
 *
 * The controls over the page get out of the way while reading down it, and
 * come back on a tap or a short scroll up: [onChrome] is told when. A tap on
 * a link goes to [onLink] instead. On a long page a thumb on the right edge
 * shows where you are and can be dragged to fly through it.
 */
class PageView(context: Context) : View(context) {
    var palette: Palette = Palette.LIGHT
        set(value) { field = value; invalidate() }

    private var scene: PageScene? = null
    private var scale = 1f
    private var offsetX = 0f // screen px of scene x = 0
    private var offsetY = 0f
    private var fitScale = 1f
    private val matrix = Matrix()
    private val inverse = Matrix()
    private val visible = RectF()
    private val scroller = OverScroller(context)
    private var topInset = 0f
    private var frameTop = 0f
    private var frames = 0
    var onChrome: ((Boolean) -> Unit)? = null
    var onLink: ((String) -> Unit)? = null
    private val dp = resources.displayMetrics.density
    private var scrubUntil = 0L
    private var scrubbing = false
    private var grab = 0f
    private val scrubPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val labelPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { textSize = 13f * resources.displayMetrics.scaledDensity; isFakeBoldText = true }
    private val thumbRect = RectF()
    private var chromeShown = true

    enum class Tool { PEN, ERASER }

    /** Null while reading. */
    var tool: Tool? = null
        set(value) { field = value; scaleDetector.isQuickScaleEnabled = value == null }
    var penColor = "#000000"
    var penWidth = 2.5
    var onStroke: ((Stroke) -> Unit)? = null
    /** A stroke the eraser touched; [first] is false for the rest of the same drag, which is one step back. */
    var onErase: ((stroke: Stroke, first: Boolean) -> Unit)? = null
    /** A stylus touched the page while reading: it draws from now on. */
    var onStylus: (() -> Unit)? = null

    private class Inking(val pointer: Int, val start: Long, val createdAt: Double, val tool: Tool, val finger: Boolean) {
        val points = ArrayList<DoubleArray>()
        var erased = false
        var x = 0f
        var y = 0f
    }

    private var inking: Inking? = null
    /** From the press that started ink to the last finger up: no panning, no taps. */
    private var inkGesture = false
    private var stylusSeen = false
    private var wetDirty = false
    private val eraserPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = 1.5f * resources.displayMetrics.density }
    private var travel = 0f // vertical scroll in one direction so far, px; + is down the page

    /** Shows [scene]; another version of the page already shown keeps its place on screen. */
    fun show(scene: PageScene, topInsetPx: Float) {
        val samePage = this.scene?.page?.uid == scene.page.uid
        this.scene = scene
        topInset = topInsetPx
        if (!samePage) if (width > 0) fit() else post { fit() }
        invalidate()
    }

    /** Fit the page's width; on paper without edges, fit what is written. */
    private fun fit() {
        val s = scene ?: return
        val window = PageThumbnail.window(s)
        fitScale = (width / max(1f, window.width())).coerceIn(MIN_SCALE, 3f)
        scale = fitScale
        offsetX = -window.left * scale
        frameTop = window.top
        offsetY = topInset - window.top * scale
        clamp()
        invalidate()
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        if (oldw == 0 || scene == null) return fit()
        // Turned or unfolded: stay on the same line; a page fitted to the width stays fitted.
        val s = scene ?: return
        val topLine = (topInset - offsetY) / scale
        val fitted = abs(scale - fitScale) < 1e-3f
        val window = PageThumbnail.window(s)
        fitScale = (w / max(1f, window.width())).coerceIn(MIN_SCALE, 3f)
        if (fitted) {
            scale = fitScale
            offsetX = -window.left * scale
        }
        offsetY = topInset - topLine * scale
        clamp()
        invalidate()
    }

    override fun onDraw(canvas: Canvas) {
        val s = scene ?: return
        canvas.drawColor(palette.empty)
        matrix.setScale(scale, scale)
        matrix.postTranslate(offsetX, offsetY)
        matrix.invert(inverse)
        visible.set(0f, 0f, width.toFloat(), height.toFloat())
        inverse.mapRect(visible)
        val t0 = System.nanoTime()
        canvas.save()
        canvas.concat(matrix)
        if (wetDirty) rebuildWet(s)
        s.draw(canvas, visible, scale, palette)
        canvas.restore()
        inking?.takeIf { it.tool == Tool.ERASER }?.let {
            eraserPaint.color = palette.text
            eraserPaint.alpha = 140
            canvas.drawCircle(it.x, it.y, ERASER_DP * dp, eraserPaint)
        }
        drawScrubber(canvas, s)
        if (BuildConfig.DEBUG && ++frames % 60 == 1) Log.d("Penultimate", "frame ${(System.nanoTime() - t0) / 1_000} us")
    }

    override fun computeScroll() {
        if (scroller.computeScrollOffset()) {
            offsetX = scroller.currX.toFloat()
            offsetY = scroller.currY.toFloat()
            postInvalidateOnAnimation()
        }
    }

    // ── Gestures ─────────────────────────────────────────────────────

    private var focusX = 0f
    private var focusY = 0f

    private val scaleDetector = ScaleGestureDetector(context, object : ScaleGestureDetector.SimpleOnScaleGestureListener() {
        override fun onScaleBegin(d: ScaleGestureDetector): Boolean {
            focusX = d.focusX
            focusY = d.focusY
            return true
        }

        override fun onScale(d: ScaleGestureDetector): Boolean {
            if (inking != null) return true
            axis = Axis.FREE
            // In a mark-up gesture [twoFingerPan] already moves the page.
            if (!inkGesture) {
                offsetX += d.focusX - focusX
                offsetY += d.focusY - focusY
            }
            focusX = d.focusX
            focusY = d.focusY
            zoomBy(d.scaleFactor, d.focusX, d.focusY)
            return true
        }
    })

    private val gestures = GestureDetector(context, object : GestureDetector.SimpleOnGestureListener() {
        override fun onDown(e: MotionEvent): Boolean {
            scroller.forceFinished(true)
            axis = Axis.UNDECIDED
            return true
        }

        override fun onScroll(e1: MotionEvent?, e2: MotionEvent, distanceX: Float, distanceY: Float): Boolean {
            if (axis == Axis.UNDECIDED) axis = e1?.let { lockFor(e2.x - it.x, e2.y - it.y) } ?: Axis.FREE
            val dx = if (axis == Axis.VERTICAL) 0f else distanceX
            val dy = if (axis == Axis.HORIZONTAL) 0f else distanceY
            travel = if ((dy > 0) == (travel > 0)) travel + dy else dy
            val dp = resources.displayMetrics.density
            if (travel > HIDE_AFTER_DP * dp) chrome(false) else if (travel < -SHOW_AFTER_DP * dp) chrome(true)
            offsetX -= dx
            offsetY -= dy
            clamp()
            showScrubber()
            invalidate()
            return true
        }

        override fun onFling(e1: MotionEvent?, e2: MotionEvent, vx: Float, vy: Float): Boolean {
            val (minX, maxX, minY, maxY) = limits()
            val fx = if (axis == Axis.VERTICAL) 0 else vx.toInt()
            val fy = if (axis == Axis.HORIZONTAL) 0 else vy.toInt()
            scroller.fling(offsetX.toInt(), offsetY.toInt(), fx, fy, minX.toInt(), maxX.toInt(), minY.toInt(), maxY.toInt())
            showScrubber(FLING_SHOW_MS)
            postInvalidateOnAnimation()
            return true
        }

        override fun onSingleTapConfirmed(e: MotionEvent): Boolean {
            val link = scene?.let { s ->
                val p = floatArrayOf(e.x, e.y)
                inverse.mapPoints(p)
                s.linkAt(p[0], p[1])
            }
            if (link != null) onLink?.invoke(link) else chrome(!chromeShown)
            return true
        }

        override fun onDoubleTap(e: MotionEvent): Boolean {
            val target = if (scale > fitScale * 1.2f) fitScale else fitScale * 2.5f
            zoomBy(target / scale, e.x, e.y)
            return true
        }
    })

    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (scrub(event)) return true
        ink(event)
        twoFingerPan(event)
        scaleDetector.onTouchEvent(event)
        if (!inkGesture && !scaleDetector.isInProgress) gestures.onTouchEvent(event)
        if (event.actionMasked == MotionEvent.ACTION_UP || event.actionMasked == MotionEvent.ACTION_CANCEL) inkGesture = false
        return true
    }

    private var panX = Float.NaN
    private var panY = Float.NaN

    /**
     * Two fingers in a mark-up gesture move the page by their midpoint. The
     * pinch detector only starts once the fingers spread or close, and reading
     * has the scroll detector for this, which a mark-up gesture never feeds.
     */
    private fun twoFingerPan(e: MotionEvent) {
        if (!inkGesture || inking != null || e.pointerCount < 2) {
            panX = Float.NaN
            return
        }
        val lifting = if (e.actionMasked == MotionEvent.ACTION_POINTER_UP) e.actionIndex else -1
        var x = 0f
        var y = 0f
        var n = 0
        for (i in 0 until e.pointerCount) if (i != lifting) { x += e.getX(i); y += e.getY(i); n++ }
        x /= n
        y /= n
        if (e.actionMasked == MotionEvent.ACTION_MOVE && !panX.isNaN()) {
            offsetX += x - panX
            offsetY += y - panY
            clamp()
            invalidate()
        }
        panX = x
        panY = y
    }

    // ── Ink ──────────────────────────────────────────────────────────

    private fun ink(e: MotionEvent) {
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                val type = e.getToolType(0)
                val stylus = type == MotionEvent.TOOL_TYPE_STYLUS || type == MotionEvent.TOOL_TYPE_ERASER
                if (stylus) stylusSeen = true
                val use = when {
                    type == MotionEvent.TOOL_TYPE_ERASER -> Tool.ERASER
                    stylus -> tool ?: Tool.PEN.also { onStylus?.invoke() }
                    stylusSeen -> null
                    else -> tool
                } ?: return
                scroller.forceFinished(true)
                inkGesture = true
                inking = Inking(e.getPointerId(0), e.eventTime, System.currentTimeMillis() / 1000.0, use, !stylus)
                add(e, 0, -1)
            }
            MotionEvent.ACTION_POINTER_DOWN -> {
                val ink = inking ?: return
                // A second finger soon after the first meant to move the page, not to draw.
                if (ink.finger && e.eventTime - ink.start < CANCEL_MS && !ink.erased) discard()
            }
            MotionEvent.ACTION_MOVE -> {
                val ink = inking ?: return
                val i = e.findPointerIndex(ink.pointer).takeIf { it >= 0 } ?: return
                for (h in 0 until e.historySize) add(e, i, h)
                add(e, i, -1)
            }
            MotionEvent.ACTION_POINTER_UP -> if (inking?.pointer == e.getPointerId(e.actionIndex)) finish()
            MotionEvent.ACTION_UP -> if (inking != null) {
                add(e, 0, -1)
                finish()
            }
            MotionEvent.ACTION_CANCEL -> discard()
        }
    }

    /** Pointer [i]'s sample [h] of [e] (-1: the current one) joins the stroke, or erases under it. */
    private fun add(e: MotionEvent, i: Int, h: Int) {
        val ink = inking ?: return
        val s = scene ?: return
        val p = floatArrayOf(
            if (h < 0) e.getX(i) else e.getHistoricalX(i, h),
            if (h < 0) e.getY(i) else e.getHistoricalY(i, h),
        )
        ink.x = p[0]
        ink.y = p[1]
        inverse.mapPoints(p)
        if (ink.tool == Tool.ERASER) {
            s.strokeAt(p[0], p[1], ERASER_DP * dp / scale)?.let {
                onErase?.invoke(it, !ink.erased)
                ink.erased = true
            }
            invalidate()
            return
        }
        val x = p[0].toDouble()
        val y = p[1].toDouble()
        val half = maxOf(penWidth * 0.5, 0.5)
        if (!PageGeometry.onPaper(s.page, x, y, half)) {
            if (ink.points.isEmpty()) inking = null // pressed off the paper: nothing to draw, as on the desktop
            return
        }
        ink.points.lastOrNull()?.let { last ->
            val step = maxOf(0.5, maxOf(1.2, penWidth * 0.1) / scale)
            if (hypot(x - last[0], y - last[1]) < step) return
        }
        val pressure = if (ink.finger) 1.0 else (if (h < 0) e.getPressure(i) else e.getHistoricalPressure(i, h)).toDouble().coerceIn(0.0, 1.0)
        val time = ((if (h < 0) e.eventTime else e.getHistoricalEventTime(h)) - ink.start) / 1000.0
        ink.points += doubleArrayOf(x, y, pressure, time)
        wetDirty = true
        invalidate()
    }

    private fun rebuildWet(s: PageScene) {
        wetDirty = false
        val ink = inking?.takeIf { it.tool == Tool.PEN && it.points.isNotEmpty() }
        s.wet = ink?.let { InkDrawable(Stroke.create(penColor, penWidth, "pen", it.points, it.createdAt)) }
    }

    /** The stroke lands: on the card under most of it, in that card's coordinates, as the desktop does. */
    private fun finish() {
        val ink = inking ?: return
        inking = null
        val s = scene
        if (s != null && ink.tool == Tool.PEN && ink.points.isNotEmpty()) {
            val box = RectF(ink.points[0][0].toFloat(), ink.points[0][1].toFloat(), ink.points[0][0].toFloat(), ink.points[0][1].toFloat())
            ink.points.forEach { box.union(it[0].toFloat(), it[1].toFloat()) }
            box.inset(-penWidth.toFloat(), -penWidth.toFloat())
            val card = s.mediaUnder(box)
            val points = if (card == null) ink.points else ink.points.map { q ->
                val xy = floatArrayOf(q[0].toFloat(), q[1].toFloat()).also(card.second::mapPoints)
                doubleArrayOf(xy[0].toDouble(), xy[1].toDouble(), q[2], q[3])
            }
            onStroke?.invoke(Stroke.create(penColor, penWidth, "pen", points, ink.createdAt, card?.first))
        }
        s?.wet = null
        wetDirty = false
        invalidate()
    }

    private fun discard() {
        inking = null
        scene?.wet = null
        wetDirty = false
        invalidate()
    }

    // ── Scrubber ─────────────────────────────────────────────────────

    /** Long enough to want one: more than three screens of page. */
    private fun long(s: PageScene) = s.contentBounds.height() * scale > height * 3f

    private fun showScrubber(ms: Long = SHOW_MS) {
        scrubUntil = maxOf(scrubUntil, SystemClock.uptimeMillis() + ms)
    }

    /** The thumb's track and where on it the page is, 0 at the top. */
    private fun track(): Triple<Float, Float, Float> {
        val (_, _, minY, maxY) = limits()
        val top = topInset + 8f * dp
        val bottom = height - 40f * dp
        val progress = if (maxY > minY) ((maxY - offsetY) / (maxY - minY)).coerceIn(0f, 1f) else 0f
        return Triple(top, bottom - THUMB_H * dp, progress)
    }

    private fun drawScrubber(canvas: Canvas, s: PageScene) {
        if (!long(s)) return
        val now = SystemClock.uptimeMillis()
        val alpha = if (scrubbing) 1f else ((scrubUntil - now) / FADE_MS.toFloat()).coerceIn(0f, 1f)
        if (alpha <= 0f) return
        val (top, bottom, progress) = track()
        val y = top + (bottom - top) * progress
        val w = (if (scrubbing) 8f else 5f) * dp
        val right = width - 6f * dp
        thumbRect.set(right - w, y, right, y + THUMB_H * dp)
        scrubPaint.color = palette.text
        scrubPaint.alpha = (alpha * (if (scrubbing) 200 else 120)).toInt()
        canvas.drawRoundRect(thumbRect, w / 2, w / 2, scrubPaint)
        sheetLabel(s)?.takeIf { scrubbing || alpha > 0f }?.let { label ->
            val tw = labelPaint.measureText(label)
            val bubble = RectF(thumbRect.left - tw - 34f * dp, y + THUMB_H * dp / 2 - 15f * dp, thumbRect.left - 10f * dp, y + THUMB_H * dp / 2 + 15f * dp)
            scrubPaint.color = palette.pageFill
            scrubPaint.alpha = (alpha * 245).toInt()
            canvas.drawRoundRect(bubble, 15f * dp, 15f * dp, scrubPaint)
            labelPaint.color = palette.text
            labelPaint.alpha = (alpha * 255).toInt()
            canvas.drawText(label, bubble.left + 12f * dp, bubble.centerY() - (labelPaint.ascent() + labelPaint.descent()) / 2, labelPaint)
        }
        if (!scrubbing) postInvalidateDelayed(16)
    }

    /** "Sheet 3 / 7": the sheet across the middle of the screen. */
    private fun sheetLabel(s: PageScene): String? {
        val sheets = s.sheets
        if (sheets.size < 2) return null
        val middle = (height / 2f - offsetY) / scale
        val n = sheets.indexOfLast { it.top <= middle }.coerceAtLeast(0) + 1
        return "Sheet $n / ${sheets.size}"
    }

    /** A drag that starts on the thumb moves the page by the thumb; true while it does. */
    private fun scrub(event: MotionEvent): Boolean {
        val s = scene ?: return false
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                val shown = SystemClock.uptimeMillis() < scrubUntil
                if (!shown || !long(s) || event.x < width - TOUCH_W * dp) return false
                val (top, bottom, progress) = track()
                val y = top + (bottom - top) * progress
                if (event.y < y - 24f * dp || event.y > y + (THUMB_H + 24f) * dp) return false
                scroller.forceFinished(true)
                scrubbing = true
                grab = event.y - y
                parent?.requestDisallowInterceptTouchEvent(true)
                invalidate()
                return true
            }
            MotionEvent.ACTION_MOVE -> if (scrubbing) {
                val (top, bottom, _) = track()
                val (_, _, minY, maxY) = limits()
                val progress = ((event.y - grab - top) / max(1f, bottom - top)).coerceIn(0f, 1f)
                offsetY = maxY - progress * (maxY - minY)
                clamp()
                invalidate()
                return true
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> if (scrubbing) {
                scrubbing = false
                showScrubber()
                invalidate()
                return true
            }
        }
        return scrubbing
    }

    private fun chrome(show: Boolean) {
        if (show == chromeShown) return
        chromeShown = show
        onChrome?.invoke(show)
    }

    private fun zoomBy(factor: Float, fx: Float, fy: Float) {
        val next = (scale * factor).coerceIn(MIN_SCALE, MAX_SCALE)
        val f = next / scale
        offsetX = fx - (fx - offsetX) * f
        offsetY = fy - (fy - offsetY) * f
        scale = next
        clamp()
        invalidate()
    }

    private enum class Axis { UNDECIDED, VERTICAL, HORIZONTAL, FREE }

    /** A drag that starts mostly up or down stays on that axis; only a clearly diagonal one moves freely. */
    private var axis = Axis.UNDECIDED

    private fun lockFor(tx: Float, ty: Float) = when {
        abs(ty) > abs(tx) * AXIS_RATIO -> Axis.VERTICAL
        abs(tx) > abs(ty) * AXIS_RATIO -> Axis.HORIZONTAL
        else -> Axis.FREE
    }

    /** How far the page may move: its content stays at least partly on screen. */
    private fun limits(): FloatArray {
        val b = scene?.contentBounds ?: return floatArrayOf(0f, 0f, 0f, 0f)
        val w = b.width() * scale
        val h = b.height() * scale
        val slack = width * 0.25f
        val minX = if (w + 2 * slack < width) (width - w) / 2f - b.left * scale else width - slack - b.right * scale
        val maxX = if (w + 2 * slack < width) minX else slack - b.left * scale
        val minY = min(topInset - b.top * scale, height - h - b.top * scale - height * 0.4f)
        val maxY = topInset - min(b.top, frameTop) * scale + height * 0.1f
        return floatArrayOf(minX, maxX, minY, max(minY, maxY))
    }

    private fun clamp() {
        val (minX, maxX, minY, maxY) = limits()
        offsetX = offsetX.coerceIn(minX, maxX)
        offsetY = offsetY.coerceIn(minY, maxY)
    }

    companion object {
        private const val AXIS_RATIO = 2f
        private const val MIN_SCALE = 0.15f
        private const val MAX_SCALE = 12f
        private const val HIDE_AFTER_DP = 24f
        private const val SHOW_AFTER_DP = 48f
        private const val THUMB_H = 44f
        private const val TOUCH_W = 40f
        private const val SHOW_MS = 1500L
        private const val FLING_SHOW_MS = 2500L
        private const val FADE_MS = 300L
        private const val CANCEL_MS = 250L
        private const val ERASER_DP = 12f
    }
}

private operator fun FloatArray.component5(): Float = this[4]
