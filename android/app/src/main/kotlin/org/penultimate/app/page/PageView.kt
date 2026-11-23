package org.penultimate.app.page

import android.content.Context
import android.graphics.Canvas
import android.graphics.Matrix
import android.graphics.RectF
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
import kotlin.math.max
import kotlin.math.min

/**
 * A page to read: one finger pans and flings, two pinch, a double tap zooms
 * in on the spot or back to the width. Nothing here edits the page.
 *
 * The controls over the page get out of the way while reading down it, and
 * come back on a tap or a short scroll up: [onChrome] is told when.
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
        if (oldw == 0) fit()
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
            zoomBy(d.scaleFactor, d.focusX, d.focusY)
            return true
        }
    })

    private val gestures = GestureDetector(context, object : GestureDetector.SimpleOnGestureListener() {
        override fun onDown(e: MotionEvent): Boolean {
            scroller.forceFinished(true)
            return true
        }

        override fun onScroll(e1: MotionEvent?, e2: MotionEvent, dx: Float, dy: Float): Boolean {
            travel = if ((dy > 0) == (travel > 0)) travel + dy else dy
            val dp = resources.displayMetrics.density
            if (travel > HIDE_AFTER_DP * dp) chrome(false) else if (travel < -SHOW_AFTER_DP * dp) chrome(true)
            offsetX -= dx
            offsetY -= dy
            clamp()
            invalidate()
            return true
        }

        override fun onFling(e1: MotionEvent?, e2: MotionEvent, vx: Float, vy: Float): Boolean {
            val (minX, maxX, minY, maxY) = limits()
            scroller.fling(offsetX.toInt(), offsetY.toInt(), vx.toInt(), vy.toInt(), minX.toInt(), maxX.toInt(), minY.toInt(), maxY.toInt())
            postInvalidateOnAnimation()
            return true
        }

        override fun onSingleTapConfirmed(e: MotionEvent): Boolean {
            chrome(!chromeShown)
            return true
        }

        override fun onDoubleTap(e: MotionEvent): Boolean {
            val target = if (scale > fitScale * 1.2f) fitScale else fitScale * 2.5f
            zoomBy(target / scale, e.x, e.y)
            return true
        }
    })

    override fun onTouchEvent(event: MotionEvent): Boolean {
        scaleDetector.onTouchEvent(event)
        if (!scaleDetector.isInProgress) gestures.onTouchEvent(event)
        return true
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
        private const val MIN_SCALE = 0.15f
        private const val MAX_SCALE = 12f
        private const val HIDE_AFTER_DP = 24f
        private const val SHOW_AFTER_DP = 48f
    }
}

private operator fun FloatArray.component5(): Float = this[4]
