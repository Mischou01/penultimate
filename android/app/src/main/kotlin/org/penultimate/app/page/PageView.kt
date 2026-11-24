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
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

/**
 * A page to read: one finger pans and flings, two pinch, a double tap zooms
 * in on the spot or back to the width. Nothing here edits the page.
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
    private var travel = 0f // vertical scroll in one direction so far, px; + is down the page

    fun show(scene: PageScene, topInsetPx: Float) {
        this.scene = scene
        topInset = topInsetPx
        if (width > 0) fit() else post { fit() }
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
        s.draw(canvas, visible, scale, palette)
        canvas.restore()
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

    private val scaleDetector = ScaleGestureDetector(context, object : ScaleGestureDetector.SimpleOnScaleGestureListener() {
        override fun onScale(d: ScaleGestureDetector): Boolean {
            axis = Axis.FREE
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
        scaleDetector.onTouchEvent(event)
        if (!scaleDetector.isInProgress) gestures.onTouchEvent(event)
        return true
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
    }
}

private operator fun FloatArray.component5(): Float = this[4]
