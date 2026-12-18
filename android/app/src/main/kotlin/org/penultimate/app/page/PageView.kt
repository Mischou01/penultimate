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
import kotlinx.serialization.json.JsonObject
import org.penultimate.app.BuildConfig
import org.penultimate.render.PageScene
import org.penultimate.render.PageThumbnail
import org.penultimate.render.Palette
import org.penultimate.format.model.PageGeometry
import org.penultimate.format.model.Arrange
import org.penultimate.format.model.Lasso
import org.penultimate.format.model.Selection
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
 * With the text tool one finger pans as in reading, and a tap opens the text
 * box under it, or starts one ([TextEditing]). In reading a double tap on a
 * text box opens it, and a tap ticks a checkbox.
 *
 * The controls over the page get out of the way while it moves and come back
 * once it rests ([onRest]); a tap hides or shows them for good ([onChrome]).
 * A tap on a link goes to [onLink] instead. On a long page a thumb on the right edge
 * shows where you are and can be dragged to fly through it.
 */
class PageView(context: Context) : View(context) {
    init {
        // A pen draws here; it is not for writing into text boxes.
        if (android.os.Build.VERSION.SDK_INT >= 33) isAutoHandwritingEnabled = false
    }

    var palette: Palette = Palette.LIGHT
        set(value) { field = value; invalidate() }

    private var scene: PageScene? = null
    private var scale = 1f
    /** Screen px per scene px right now. */
    val zoom: Float get() = scale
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
    /** The page came to rest (true) or started moving (false). */
    var onRest: ((Boolean) -> Unit)? = null
    private var resting = true
    private var touching = false
    private val rest = object : Runnable {
        override fun run() {
            if (touching) return run { postDelayed(this, REST_MS) }
            resting = true
            onRest?.invoke(true)
        }
    }
    var onLink: ((String) -> Unit)? = null
    private val dp = resources.displayMetrics.density
    private var scrubUntil = 0L
    private var scrubbing = false
    private var grab = 0f
    private val scrubPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val labelPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { textSize = 13f * resources.displayMetrics.scaledDensity; isFakeBoldText = true }
    private val thumbRect = RectF()
    private var chromeShown = true

    enum class Tool { PEN, HIGHLIGHTER, ERASER, LASSO, TEXT }

    /** Null while reading. */
    var tool: Tool? = null
        set(value) {
            if (field == Tool.TEXT && value != Tool.TEXT) endText()
            field = value
            scaleDetector.isQuickScaleEnabled = value == null
        }
    var penColor = "#000000"
    var penWidth = 2.5
    var markerColor = "#ffdd00"
    var markerWidth = 14.0
    var onStroke: ((Stroke) -> Unit)? = null
    /** The highlighter marked text on PDF card [uid], which now wears [highlights]. */
    var onHighlight: ((uid: String, highlights: List<JsonObject>) -> Unit)? = null
    /** A stroke the eraser touched; [first] is false for the rest of the same drag, which is one step back. */
    var onErase: ((stroke: Stroke, first: Boolean) -> Unit)? = null
    /** A highlight on PDF card [uid] the eraser touched, as [onErase]. */
    var onUnmark: ((uid: String, mark: JsonObject, first: Boolean) -> Unit)? = null
    /** A stylus touched the page while reading: it draws from now on. */
    var onStylus: (() -> Unit)? = null

    /** What the lasso holds. The host sets it, and hears of a new one through [onSelect]. */
    var selection: Selection = Selection()
        set(value) { field = value; invalidate() }
    var onSelect: ((Selection) -> Unit)? = null
    /** A dragged selection let go: each x becomes [sx]·x + [tx], each y [sy]·y + [ty] (scene units). */
    var onArrange: ((sel: Selection, sx: Double, sy: Double, tx: Double, ty: Double) -> Unit)? = null
    /** The colour the selection and the lasso's loop are drawn in. */
    var accent: Int = 0xFFD97757.toInt()
        set(value) { field = value; invalidate() }

    private class Inking(val pointer: Int, val start: Long, val createdAt: Double, val tool: Tool, val finger: Boolean) {
        val points = ArrayList<DoubleArray>()
        var erased = false
        /** Set while a highlighter stroke may be marking PDF text rather than laying ink. */
        var mark: PdfMark? = null
        /** Lifted while [mark] still waited for the page's text. */
        var lifted = false
        var x = 0f
        var y = 0f
    }

    /** A text box holds something new: it takes the place of the page's box of its uid, or joins the page. */
    var onText: ((org.penultimate.format.model.TextBox) -> Unit)? = null
    /** A text box was left empty. */
    var onTextGone: ((uid: String) -> Unit)? = null
    /** What the caret stands in, as it moves; null once typing is over. */
    var onTextLook: ((TextLook?) -> Unit)? = null
    /** A text box is opened while reading: the text tool is in use from now on. */
    var onTextOpen: (() -> Unit)? = null
    /** A text box holds something that can't be written back from here. */
    var onTextLocked: (() -> Unit)? = null
    /** Ctrl+Z on a real keyboard, or Ctrl+Shift+Z. */
    var onTextUndo: ((redo: Boolean) -> Unit)? = null

    private var inking: Inking? = null
    /** From the press that started ink to the last finger up: no panning, no taps. */
    private var inkGesture = false
    private var stylusSeen = false
    /** Settings ▸ Finger drawing: false leaves fingers to move the page, as once a stylus is seen. */
    var fingerDraws = true
    private val fingersNavigate get() = stylusSeen || !fingerDraws
    private var wetDirty = false
    private val eraserPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = 1.5f * resources.displayMetrics.density }

    /** Shows [scene]; another version of the page already shown keeps its place on screen. */
    fun show(scene: PageScene, topInsetPx: Float) {
        val samePage = this.scene?.page?.uid == scene.page.uid
        this.scene?.takeIf { it !== scene }?.editing = null
        this.scene = scene
        topInset = topInsetPx
        pageChanged()
        if (!samePage) if (width > 0) fit() else post { fit() }
        invalidate()
    }

    /** Scrolls so page line [y] sits just under the bar (what was just added). */
    fun reveal(y: Double) {
        offsetY = topInset - (y.toFloat() - 16f) * scale
        clamp()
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
        sought?.let(::seek)
    }

    /** What [seek] was asked for before there was a page to show it on. */
    private var sought: List<RectF>? = null
    private var lit: List<RectF> = emptyList()
    private var litAt = 0L
    private var held = false
    private val glowPaint = Paint(Paint.ANTI_ALIAS_FLAG)

    /**
     * Brings [rects] (a search match, in scene units, a rect per line) into
     * view, at about printed size where the match fits the screen at that, and
     * lights them up for a moment, or with [hold] until [unlight].
     */
    fun seek(rects: List<RectF>, hold: Boolean = false) {
        if (rects.isEmpty()) return
        held = hold
        if (scene == null || width == 0) {
            sought = rects
            return
        }
        sought = null
        scroller.forceFinished(true)
        val box = RectF(rects[0]).apply { rects.forEach(::union) }
        val margin = MARGIN_DP * dp
        val fitting = (width - 2 * margin) / max(1f, box.width())
        val next = max(fitScale, min(fitting, max(fitScale, SEEK_DP * dp))).coerceIn(MIN_SCALE, MAX_SCALE)
        val span = scene!!.paperSpan ?: scene!!.contentBounds.let { it.left to it.right }
        // Centred, but with no more than a margin beside the paper's edges.
        val left = margin - span.first * next
        val right = width - margin - span.second * next
        val x = (width / 2f - box.centerX() * next).let { if (right < left) max(right, min(it, left)) else (left + right) / 2f }
        val y = topInset + (height - topInset) * SEEK_AT - box.centerY() * next
        val (minX, maxX, minY, maxY) = limits(next)
        goal = floatArrayOf(next, max(minX, min(x, maxX)), max(minY, min(y, maxY)))
        glide(SEEK_MS)
        lit = rects
        litAt = SystemClock.uptimeMillis() + SEEK_MS / 2
        invalidate()
    }

    fun unlight() {
        held = false
        lit = emptyList()
        invalidate()
    }

    /** By the clock rather than an animator, so it shows with Android's animations turned off too. */
    private fun drawGlow(canvas: Canvas) {
        val t = SystemClock.uptimeMillis() - litAt
        if (!held && t >= GLOW_MS) {
            lit = emptyList()
            return
        }
        if (!held || t < 200) postInvalidateOnAnimation()
        glowPaint.color = accent
        glowPaint.alpha = (90 * min(t / 200f, if (held) 1f else (GLOW_MS - t) / 700f).coerceIn(0f, 1f)).toInt()
        val pad = 3f * dp / scale
        for (r in lit) canvas.drawRoundRect(r.left - pad, r.top - pad, r.right + pad, r.bottom + pad, 2 * pad, 2 * pad, glowPaint)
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
        if (lit.isNotEmpty()) drawGlow(canvas)
        canvas.restore()
        drawLasso(canvas, s)
        text?.draw(canvas)
        inking?.takeIf { it.tool == Tool.ERASER }?.let {
            eraserPaint.color = palette.text
            eraserPaint.alpha = 140
            canvas.drawCircle(it.x, it.y, ERASER_DP * dp, eraserPaint)
        }
        drawScrubber(canvas, s)
        if (BuildConfig.DEBUG && ++frames % 60 == 1) Log.d("Penultimate", "frame ${(System.nanoTime() - t0) / 1_000} us")
    }

    /** The page moved: it is at rest again once it has kept still for [REST_MS] with no finger on it. */
    private fun moved() {
        if (resting) {
            resting = false
            onRest?.invoke(false)
        }
        removeCallbacks(rest)
        postDelayed(rest, REST_MS)
    }

    // ── Text ─────────────────────────────────────────────────────────

    private var text: TextEditing? = null
    val editingText: Boolean get() = text != null
    internal val toScreen: Matrix get() = matrix
    internal val toScene: Matrix get() = inverse

    /** Screen px at the foot of the page that the keyboard and what sits on it cover. */
    var footInset = 0f
        set(value) {
            if (field == value) return
            field = value
            if (text != null) keepCaret()
        }

    /** Where the page was before typing began, to go back to. */
    private var before: FloatArray? = null
    private var strayed = false
    private var glide: android.animation.ValueAnimator? = null
    /** Scale and offsets the page is gliding to, or is at. */
    private var goal = FloatArray(3)

    private fun glide(ms: Long = GLIDE_MS) {
        val from = floatArrayOf(scale, offsetX, offsetY)
        glide?.cancel()
        glide = android.animation.ValueAnimator.ofFloat(0f, 1f).apply {
            duration = ms
            interpolator = android.view.animation.PathInterpolator(0.2f, 0f, 0f, 1f)
            addUpdateListener {
                val t = it.animatedValue as Float
                scale = from[0] + (goal[0] - from[0]) * t
                offsetX = from[1] + (goal[1] - from[1]) * t
                offsetY = from[2] + (goal[2] - from[2]) * t
                invalidate()
            }
            start()
        }
    }

    /** Opens the text box [box], or the new one in font [body], with the caret at screen point ([x], [y]). */
    private fun openText(s: PageScene, box: org.penultimate.format.model.TextBox, body: org.penultimate.format.html.RichText?, x: Float, y: Float) {
        scroller.forceFinished(true)
        endText(goBack = false)
        isFocusable = true
        isFocusableInTouchMode = true
        val t = if (body != null) TextEditing(this, s, box, body) else TextEditing(this, s, box)
        if (before == null) before = floatArrayOf(scale, offsetX, offsetY)
        val p = floatArrayOf(x, y).also(inverse::mapPoints)
        val at = s.editing!!.let { e -> e.toBox.mapPoints(p); e.text.offsetAt(p[0], p[1]) }
        text = t
        // Close enough to read: the box's width if that does it.
        val sp = resources.displayMetrics.scaledDensity
        val fitting = (width - 2 * MARGIN_DP * dp) / t.reach.toFloat()
        val readable = fitting.coerceIn(MIN_TEXT_SP * sp / t.letter, MAX_TEXT_SP * sp / t.letter)
        val next = max(scale, readable).coerceIn(MIN_SCALE, MAX_SCALE)
        val edge = t.boxInScene()
        goal = floatArrayOf(next, x - (x - offsetX) * next / scale, y - (y - offsetY) * next / scale)
        val leftmost = MARGIN_DP * dp - edge.left * next
        val rightmost = width - MARGIN_DP * dp - edge.right * next
        // All of the box on screen where it fits; a box that fits to the pixel has no room between the two.
        if (leftmost <= rightmost + 1f) goal[1] = max(leftmost, min(goal[1], rightmost))
        glide()
        t.begin(at)
    }

    /** Typing is over; the page goes back to where it was unless [goBack] is false. */
    fun endText(goBack: Boolean = true) {
        val t = text ?: return
        text = null
        t.end()
        onTextLook?.invoke(null)
        if (!goBack) return
        clearFocus()
        isFocusable = false
        before?.let { b ->
            val k = b[0] / scale
            // Moved by hand meanwhile: back to the size it was, where it is now.
            goal = if (strayed) floatArrayOf(b[0], width / 2f - (width / 2f - offsetX) * k, topInset - (topInset - offsetY) * k) else b
            glide()
        }
        before = null
        strayed = false
    }

    /** What was typed goes to the page now: before it is saved, and before a step back. */
    fun commitText() = text?.commit()

    /** Does [how] to the text being edited, as one step back. */
    fun format(how: org.penultimate.format.html.TextEdit.() -> Unit) = text?.act(how)

    /** The page is another than the text box was opened on: the box as it is there is shown, if it still is. */
    fun pageChanged() {
        val t = text ?: return
        if (!t.follow(scene ?: return)) {
            text = null
            t.end()
            onTextLook?.invoke(null)
        }
    }

    /** Moves the page as little as it takes to have the caret between the bar and the keyboard. */
    internal fun keepCaret() {
        val c = text?.caretInScene() ?: return
        val gliding = glide?.isRunning == true
        if (!gliding) goal = floatArrayOf(scale, offsetX, offsetY)
        val (k, x, y) = goal
        val margin = MARGIN_DP * dp
        val top = topInset + margin
        val bottom = max(top + c.height() * k, height - footInset - margin)
        val left = c.left * k + x
        goal[1] += if (left < margin) margin - left else if (left > width - margin) width - margin - left else 0f
        goal[2] += if (c.bottom * k + y > bottom) bottom - (c.bottom * k + y) else if (c.top * k + y < top) top - (c.top * k + y) else 0f
        if (gliding || goal[1] == x && goal[2] == y) return
        offsetX = goal[1]
        offsetY = goal[2]
        invalidate()
    }

    /** A tap with the text tool, or a double tap in reading ([create] false: only on text that is there). */
    private fun textTap(x: Float, y: Float, create: Boolean): Boolean {
        val s = scene ?: return false
        val p = toScene(x, y)
        val spot = s.textAt(p[0], p[1], 4f * dp / scale)
        if (spot == null) {
            if (!create) return false
            if (!PageGeometry.onPaper(s.page, p[0].toDouble(), p[1].toDouble())) return true
            val body = TextBoxes.body(s.page)
            openText(s, TextBoxes.new(s.page, p[0], p[1], s.cardAt(p[0], p[1]), body), body, x, y)
            return true
        }
        if (!spot.text.rich.complete) {
            onTextLocked?.invoke()
            return true
        }
        if (tool != Tool.TEXT) onTextOpen?.invoke()
        openText(s, spot.text.box, null, x, y)
        return true
    }

    /** Ticks the checkbox under screen point ([x], [y]), if there is one. */
    private fun tick(x: Float, y: Float): Boolean {
        val s = scene ?: return false
        val p = toScene(x, y)
        val spot = s.textAt(p[0], p[1], 4f * dp / scale)?.takeIf { it.text.rich.complete } ?: return false
        spot.toBox.mapPoints(p)
        val line = spot.text.checkAt(p[0], p[1]).takeIf { it >= 0 } ?: return false
        performHapticFeedback(android.view.HapticFeedbackConstants.CONTEXT_CLICK)
        onText?.invoke(TextBoxes.ticked(spot.text.box, line))
        return true
    }

    override fun onCheckIsTextEditor() = text != null
    override fun onCreateInputConnection(outAttrs: android.view.inputmethod.EditorInfo) = text?.connect(outAttrs)
    override fun onKeyDown(keyCode: Int, event: android.view.KeyEvent) = text?.key(keyCode, event) == true || super.onKeyDown(keyCode, event)

    override fun computeScroll() {
        if (scroller.computeScrollOffset()) {
            moved()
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
            if (inking != null || drag != null) return true
            axis = Axis.FREE
            // In a mark-up gesture [twoFingerPan] already moves the page.
            if (!inkGesture) {
                offsetX += d.focusX - focusX
                offsetY += d.focusY - focusY
            }
            focusX = d.focusX
            focusY = d.focusY
            strayed = text != null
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
            offsetX -= dx
            offsetY -= dy
            strayed = text != null
            clamp()
            moved()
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

        override fun onSingleTapUp(e: MotionEvent): Boolean {
            val t = text
            when {
                t != null && t.holds(e.x, e.y) -> t.tap(e.x, e.y)
                tool != Tool.TEXT -> return false
                tick(e.x, e.y) || textTap(e.x, e.y, create = t == null) -> {}
                else -> endText()
            }
            return true
        }

        override fun onLongPress(e: MotionEvent) {
            text?.takeIf { it.holds(e.x, e.y) }?.pick(e.x, e.y, hold = true)
        }

        override fun onSingleTapConfirmed(e: MotionEvent): Boolean {
            if (tool == Tool.TEXT || tick(e.x, e.y)) return true
            val link = scene?.let { s ->
                val p = floatArrayOf(e.x, e.y)
                inverse.mapPoints(p)
                s.linkAt(p[0], p[1])
            }
            if (link != null) onLink?.invoke(link) else chrome(!chromeShown)
            return true
        }

        override fun onDoubleTap(e: MotionEvent): Boolean {
            text?.let { t ->
                if (t.holds(e.x, e.y)) t.pick(e.x, e.y)
                return true
            }
            if (tool == null && textTap(e.x, e.y, create = false)) return true
            val target = if (scale > fitScale * 1.2f) fitScale else fitScale * 2.5f
            zoomBy(target / scale, e.x, e.y)
            return true
        }
    })

    override fun onTouchEvent(event: MotionEvent): Boolean {
        touching = event.actionMasked != MotionEvent.ACTION_UP && event.actionMasked != MotionEvent.ACTION_CANCEL
        if (text?.touch(event) == true) return true
        // Only one still under way: end() plays a finished one again, which threw the page back to where it had led.
        if (event.actionMasked == MotionEvent.ACTION_DOWN) glide?.takeIf { it.isRunning }?.end()
        if (scrub(event)) return true
        if (!lasso(event)) ink(event)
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
        if (!inkGesture || inking != null || loop != null || drag != null || e.pointerCount < 2) {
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
                    fingersNavigate -> null
                    else -> tool
                }?.takeIf { it != Tool.TEXT } ?: return
                scroller.forceFinished(true)
                inkGesture = true
                val ink = Inking(e.getPointerId(0), e.eventTime, System.currentTimeMillis() / 1000.0, use, !stylus)
                inking = ink
                if (use == Tool.HIGHLIGHTER) startMark(ink, e.getX(0), e.getY(0))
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
        ink.mark?.let { mark ->
            val local = floatArrayOf(p[0], p[1]).also(mark.spot.toCard::mapPoints)
            if (mark.state != PdfMark.State.INK && !mark.move(local[0], local[1])) wetDirty = true
        }
        if (ink.tool == Tool.ERASER) {
            s.strokeAt(p[0], p[1], ERASER_DP * dp / scale)?.let {
                onErase?.invoke(it, !ink.erased)
                ink.erased = true
            }
            s.highlightAt(p[0], p[1], ERASER_DP * dp / scale)?.let { (uid, mark) ->
                onUnmark?.invoke(uid, mark, !ink.erased)
                ink.erased = true
            }
            invalidate()
            return
        }
        val x = p[0].toDouble()
        val y = p[1].toDouble()
        val half = maxOf(width(ink.tool) * 0.5, 0.5)
        if (!PageGeometry.onPaper(s.page, x, y, half)) {
            if (ink.points.isEmpty()) inking = null // pressed off the paper: nothing to draw, as on the desktop
            return
        }
        ink.points.lastOrNull()?.let { last ->
            val step = maxOf(0.5, maxOf(1.2, width(ink.tool) * 0.1) / scale)
            if (hypot(x - last[0], y - last[1]) < step) return
        }
        val pressure = if (ink.finger) 1.0 else (if (h < 0) e.getPressure(i) else e.getHistoricalPressure(i, h)).toDouble().coerceIn(0.0, 1.0)
        val time = ((if (h < 0) e.eventTime else e.getHistoricalEventTime(h)) - ink.start) / 1000.0
        ink.points += doubleArrayOf(x, y, pressure, time)
        wetDirty = true
        invalidate()
    }

    private fun color(tool: Tool) = if (tool == Tool.HIGHLIGHTER) markerColor else penColor
    private fun width(tool: Tool) = if (tool == Tool.HIGHLIGHTER) markerWidth else penWidth
    private fun name(tool: Tool) = if (tool == Tool.HIGHLIGHTER) "highlighter" else "pen"

    /** Ink that shows as it is drawn: not the eraser, nor a highlighter stroke marking text. */
    private fun Inking.inks() = tool != Tool.ERASER && (mark?.state ?: PdfMark.State.INK) == PdfMark.State.INK

    private fun rebuildWet(s: PageScene) {
        wetDirty = false
        val ink = inking?.takeIf { it.inks() && it.points.isNotEmpty() }
        s.wet = ink?.let { InkDrawable(Stroke.create(color(it.tool), width(it.tool), name(it.tool), it.points, it.createdAt)) }
    }

    /** Pressed with the highlighter at screen point ([x], [y]): on a PDF card, it may be marking text. */
    private fun startMark(ink: Inking, x: Float, y: Float) {
        val s = scene ?: return
        val p = floatArrayOf(x, y).also(inverse::mapPoints)
        val spot = s.pdfAt(p[0], p[1]) ?: return
        val local = floatArrayOf(p[0], p[1]).also(spot.toCard::mapPoints)
        ink.mark = PdfMark(spot, local[0], local[1]) { state ->
            if (ink.lifted) {
                // Lifted before the text came: what it turned out to be lands now.
                if (state == PdfMark.State.TEXT) markText(ink) else land(ink)
            } else wetDirty = true
            invalidate()
        }.also { it.colour = markerColor }
    }

    private fun markText(ink: Inking) {
        ink.mark?.finish()?.let { (uid, marks) -> onHighlight?.invoke(uid, marks) }
        ink.mark = null
    }

    private fun finish() {
        val ink = inking ?: return
        inking = null
        when (ink.mark?.state) {
            PdfMark.State.TEXT -> markText(ink)
            PdfMark.State.PENDING -> ink.lifted = true
            else -> land(ink)
        }
        scene?.wet = null
        wetDirty = false
        invalidate()
    }

    /** The stroke lands: on the card under most of it, in that card's coordinates, as the desktop does. */
    private fun land(ink: Inking) {
        val s = scene ?: return
        if (ink.tool == Tool.ERASER || ink.points.isEmpty()) return
        val w = width(ink.tool)
        val box = RectF(ink.points[0][0].toFloat(), ink.points[0][1].toFloat(), ink.points[0][0].toFloat(), ink.points[0][1].toFloat())
        ink.points.forEach { box.union(it[0].toFloat(), it[1].toFloat()) }
        box.inset(-w.toFloat(), -w.toFloat())
        val card = s.mediaUnder(box)
        val points = if (card == null) ink.points else ink.points.map { q ->
            val xy = floatArrayOf(q[0].toFloat(), q[1].toFloat()).also(card.second::mapPoints)
            doubleArrayOf(xy[0].toDouble(), xy[1].toDouble(), q[2], q[3])
        }
        onStroke?.invoke(Stroke.create(color(ink.tool), w, name(ink.tool), points, ink.createdAt, card?.first))
    }

    private fun discard() {
        inking?.mark?.drop()
        inking = null
        scene?.wet = null
        wetDirty = false
        invalidate()
    }


    // ── Lasso ────────────────────────────────────────────────────────

    /** A loop being drawn round what to take, in scene units. */
    private class Loop(val start: Long, val finger: Boolean) {
        val points = ArrayList<Float>()
    }

    /**
     * The selection being dragged: x ↦ sx·x + tx, y ↦ sy·y + ty in scene
     * units. [corner] is the handle held (0 top left, clockwise), -1 the body.
     */
    private class Drag(val pointer: Int, val corner: Int, val bounds: RectF, val lone: String?, val textOnly: Boolean) {
        var sx = 1f
        var sy = 1f
        var tx = 0f
        var ty = 0f
        var lastX = 0f
        var lastY = 0f
        var second = -1
        var lastDist = 0f
        var startX = 0f
        var startY = 0f
        val matrix = Matrix()
        fun refresh() = matrix.setValues(floatArrayOf(sx, 0f, tx, 0f, sy, ty, 0f, 0f, 1f))
    }

    private var loop: Loop? = null
    private var drag: Drag? = null
    private val loopPath = android.graphics.Path()
    private val loopPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { strokeWidth = 1.5f * resources.displayMetrics.density; strokeJoin = Paint.Join.ROUND }
    private val dash = android.graphics.DashPathEffect(floatArrayOf(6f * dp, 5f * dp), 0f)

    private fun toScene(x: Float, y: Float) = floatArrayOf(x, y).also(inverse::mapPoints)

    /** The selection's box on screen, as the drag in flight has it. */
    private fun selectionOnScreen(s: PageScene): RectF? {
        val box = s.boundsOf(selection) ?: return null
        drag?.matrix?.mapRect(box)
        matrix.mapRect(box)
        box.inset(-SELECTION_PAD_DP * dp, -SELECTION_PAD_DP * dp)
        return box
    }

    /** What a press at screen ([x], [y]) takes hold of: a corner (0-3), the body (-1), or nothing. */
    private fun grabAt(s: PageScene, x: Float, y: Float): Int? {
        if (!selection.holdsItems) return null
        val box = selectionOnScreen(s) ?: return null
        val corners = listOf(box.left to box.top, box.right to box.top, box.right to box.bottom, box.left to box.bottom)
        corners.forEachIndexed { i, (cx, cy) -> if (hypot(x - cx, y - cy) < HANDLE_DP * dp) return i }
        return if (box.contains(x, y)) -1 else null
    }

    /** The lasso's share of a touch event; false when the event is not the lasso's. */
    private fun lasso(e: MotionEvent): Boolean {
        val s = scene ?: return false
        if (e.actionMasked == MotionEvent.ACTION_DOWN) {
            val type = e.getToolType(0)
            val stylus = type == MotionEvent.TOOL_TYPE_STYLUS
            if (tool != Tool.LASSO || type == MotionEvent.TOOL_TYPE_ERASER || (!stylus && fingersNavigate)) return false
            if (stylus) stylusSeen = true
            scroller.forceFinished(true)
            inkGesture = true
            val grab = grabAt(s, e.x, e.y)
            if (grab != null) {
                val bounds = s.boundsOf(selection) ?: RectF()
                val lone = if (Arrange.topLevel(s.page, selection) == 1) selection.media.singleOrNull() else null
                val textOnly = Arrange.topLevel(s.page, selection) == 1 && selection.texts.size == 1 && selection.media.isEmpty() && selection.strokes.isEmpty()
                drag = Drag(e.getPointerId(0), grab, bounds, lone, textOnly).apply {
                    lastX = e.x; lastY = e.y; startX = e.x; startY = e.y
                    refresh()
                }
                s.lift = PageScene.Lift(selection, drag!!.matrix, lone)
            } else {
                if (!selection.isEmpty) onSelect?.invoke(Selection())
                loop = Loop(e.eventTime, !stylus).apply { toScene(e.x, e.y).let { points += it[0]; points += it[1] } }
            }
            invalidate()
            return true
        }
        val l = loop
        val d = drag
        if (l == null && d == null) return false
        when (e.actionMasked) {
            MotionEvent.ACTION_POINTER_DOWN -> {
                // A second finger soon after the first meant to move the page.
                if (l != null && l.finger && e.eventTime - l.start < CANCEL_MS) loop = null
                if (d != null && d.corner < 0 && d.second < 0) {
                    d.second = e.getPointerId(e.actionIndex)
                    d.lastDist = pinchDistance(e, d)
                    pinchMid(e, d).let { d.lastX = it[0]; d.lastY = it[1] }
                }
            }
            MotionEvent.ACTION_MOVE -> {
                if (l != null) {
                    for (h in 0 until e.historySize) toScene(e.getHistoricalX(0, h), e.getHistoricalY(0, h)).let { l.points += it[0]; l.points += it[1] }
                    toScene(e.x, e.y).let { l.points += it[0]; l.points += it[1] }
                }
                if (d != null) dragTo(e, d)
            }
            MotionEvent.ACTION_POINTER_UP -> {
                val id = e.getPointerId(e.actionIndex)
                if (d != null && id == d.second) {
                    d.second = -1
                    val i = e.findPointerIndex(d.pointer).takeIf { it >= 0 } ?: 0
                    d.lastX = e.getX(i); d.lastY = e.getY(i)
                } else if (d != null && id == d.pointer) finishDrag(s, d)
            }
            MotionEvent.ACTION_UP -> {
                if (l != null) finishLoop(s, l, e.x, e.y)
                if (d != null) finishDrag(s, d)
            }
            MotionEvent.ACTION_CANCEL -> {
                loop = null
                drag = null
                s.lift = null
            }
        }
        invalidate()
        return true
    }

    private fun pinchMid(e: MotionEvent, d: Drag): FloatArray {
        val a = e.findPointerIndex(d.pointer)
        val b = e.findPointerIndex(d.second)
        if (a < 0 || b < 0) return floatArrayOf(d.lastX, d.lastY)
        return floatArrayOf((e.getX(a) + e.getX(b)) / 2, (e.getY(a) + e.getY(b)) / 2)
    }

    private fun pinchDistance(e: MotionEvent, d: Drag): Float {
        val a = e.findPointerIndex(d.pointer)
        val b = e.findPointerIndex(d.second)
        if (a < 0 || b < 0) return d.lastDist
        return max(1f, hypot(e.getX(a) - e.getX(b), e.getY(a) - e.getY(b)))
    }

    /** Follows the fingers: one moves the selection, a corner scales it from the one opposite, two pinch it. */
    private fun dragTo(e: MotionEvent, d: Drag) {
        if (d.corner >= 0) {
            // The corner slides along its diagonal to the point nearest the finger (desktop `_scale_factors`).
            val b = d.bounds
            val (px, py) = listOf(b.right to b.bottom, b.left to b.bottom, b.left to b.top, b.right to b.top)[d.corner]
            val (cx, cy) = listOf(b.left to b.top, b.right to b.top, b.right to b.bottom, b.left to b.bottom)[d.corner]
            val i = e.findPointerIndex(d.pointer).takeIf { it >= 0 } ?: return
            val dx = (e.getX(i) - d.startX) / scale
            val dy = (e.getY(i) - d.startY) / scale
            val reach = (cx - px) * (cx - px) + (cy - py) * (cy - py)
            if (reach < 1e-6f) return
            val k = max(0.1f, 1f + (dx * (cx - px) + dy * (cy - py)) / reach)
            d.sx = k
            d.sy = if (d.textOnly) 1f else k
            d.tx = px - d.sx * px
            d.ty = py - d.sy * py
        } else if (d.second >= 0) {
            val mid = pinchMid(e, d)
            val dist = pinchDistance(e, d)
            val k = dist / max(1f, d.lastDist)
            // About the fingers' midpoint, in the lifted picture: x ↦ k(x - c) + c + Δ.
            val c = toScene(d.lastX, d.lastY)
            val panX = (mid[0] - d.lastX) / scale
            val panY = (mid[1] - d.lastY) / scale
            d.sx *= k
            d.tx = k * (d.tx - c[0]) + c[0] + panX
            if (!d.textOnly) {
                d.sy *= k
                d.ty = k * (d.ty - c[1]) + c[1] + panY
            } else d.ty += panY
            d.lastX = mid[0]; d.lastY = mid[1]; d.lastDist = dist
        } else {
            val i = e.findPointerIndex(d.pointer).takeIf { it >= 0 } ?: return
            d.tx += (e.getX(i) - d.lastX) / scale
            d.ty += (e.getY(i) - d.lastY) / scale
            d.lastX = e.getX(i); d.lastY = e.getY(i)
        }
        d.sx = d.sx.coerceIn(MIN_SELECTION_SCALE, MAX_SELECTION_SCALE)
        d.sy = d.sy.coerceIn(MIN_SELECTION_SCALE, MAX_SELECTION_SCALE)
        d.refresh()
    }

    /** Let go: kept on the paper by one shift, as the desktop does, then handed to the host. */
    private fun finishDrag(s: PageScene, d: Drag) {
        drag = null
        val moved = RectF(d.bounds).also(d.matrix::mapRect)
        val fix = Arrange.correction(s.page, moved.left.toDouble(), moved.top.toDouble(), moved.right.toDouble(), moved.bottom.toDouble())
        val sel = selection
        if (d.sx != 1f || d.sy != 1f || d.tx != 0f || d.ty != 0f || fix[0] != 0.0 || fix[1] != 0.0) {
            onArrange?.invoke(sel, d.sx.toDouble(), d.sy.toDouble(), d.tx + fix[0], d.ty + fix[1])
        }
        s.lift = null
    }

    /** A loop round things takes them; a tap takes what is under it. */
    private fun finishLoop(s: PageScene, l: Loop, x: Float, y: Float) {
        loop = null
        toScene(x, y).let { l.points += it[0]; l.points += it[1] }
        val pts = l.points
        var minX = pts[0]; var maxX = pts[0]; var minY = pts[1]; var maxY = pts[1]
        var travel = 0f
        for (i in 2 until pts.size step 2) {
            travel += hypot(pts[i] - pts[i - 2], pts[i + 1] - pts[i - 1])
            minX = min(minX, pts[i]); maxX = max(maxX, pts[i]); minY = min(minY, pts[i + 1]); maxY = max(maxY, pts[i + 1])
        }
        val tolerance = TAP_DP * dp / scale
        val picked = if (travel <= tolerance * 1.5f && hypot(maxX - minX, maxY - minY) <= tolerance * 1.5f) {
            s.pickAt(pts[pts.size - 2], pts[pts.size - 1], TAP_DP * dp / scale)
        } else Lasso.pick(s.page, DoubleArray(pts.size) { pts[it].toDouble() })
        onSelect?.invoke(picked)
    }

    private fun drawLasso(canvas: Canvas, s: PageScene) {
        loop?.let { l ->
            loopPath.rewind()
            val p = FloatArray(l.points.size) { l.points[it] }
            matrix.mapPoints(p)
            loopPath.moveTo(p[0], p[1])
            for (i in 2 until p.size step 2) loopPath.lineTo(p[i], p[i + 1])
            loopPath.close()
            loopPaint.pathEffect = null
            loopPaint.style = Paint.Style.FILL
            loopPaint.color = accent
            loopPaint.alpha = 22
            canvas.drawPath(loopPath, loopPaint)
            loopPaint.style = Paint.Style.STROKE
            loopPaint.pathEffect = dash
            loopPaint.alpha = 220
            canvas.drawPath(loopPath, loopPaint)
        }
        if (tool != Tool.LASSO || selection.isEmpty) return
        val box = selectionOnScreen(s) ?: return
        loopPaint.pathEffect = null
        loopPaint.style = Paint.Style.FILL
        loopPaint.color = accent
        loopPaint.alpha = 26
        val r = 10f * dp
        canvas.drawRoundRect(box, r, r, loopPaint)
        if (!selection.holdsItems) return
        // Corner brackets, the desktop's selection look; they are the handles too.
        loopPaint.style = Paint.Style.STROKE
        loopPaint.alpha = 255
        loopPaint.strokeWidth = 3f * dp
        loopPaint.strokeCap = Paint.Cap.ROUND
        val arm = min(16f * dp, min(box.width(), box.height()) / 3)
        loopPath.rewind()
        loopPath.moveTo(box.left, box.top + arm); loopPath.lineTo(box.left, box.top); loopPath.lineTo(box.left + arm, box.top)
        loopPath.moveTo(box.right - arm, box.top); loopPath.lineTo(box.right, box.top); loopPath.lineTo(box.right, box.top + arm)
        loopPath.moveTo(box.right, box.bottom - arm); loopPath.lineTo(box.right, box.bottom); loopPath.lineTo(box.right - arm, box.bottom)
        loopPath.moveTo(box.left + arm, box.bottom); loopPath.lineTo(box.left, box.bottom); loopPath.lineTo(box.left, box.bottom - arm)
        canvas.drawPath(loopPath, loopPaint)
        loopPaint.strokeWidth = 1.5f * dp
        loopPaint.strokeCap = Paint.Cap.BUTT
    }

    // ── Scrubber ─────────────────────────────────────────────────────

    /** Long enough to want one: more than three screens of page at the page's width, so zooming in never brings it up. */
    private fun long(s: PageScene) = s.contentBounds.height() * fitScale > height * 3f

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
                moved()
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
        moved()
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
    private fun limits(scale: Float = this.scale): FloatArray {
        val b = scene?.contentBounds ?: return floatArrayOf(0f, 0f, 0f, 0f)
        val w = b.width() * scale
        val h = b.height() * scale
        val slack = width * 0.25f
        val minX = if (w + 2 * slack < width) (width - w) / 2f - b.left * scale else width - slack - b.right * scale
        val maxX = if (w + 2 * slack < width) minX else slack - b.left * scale
        val minY = min(topInset - b.top * scale, height - h - b.top * scale - max(height * 0.4f, if (text != null) footInset + 2 * MARGIN_DP * dp else 0f))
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
        private const val THUMB_H = 44f
        private const val TOUCH_W = 40f
        private const val SHOW_MS = 1500L
        private const val FLING_SHOW_MS = 2500L
        private const val FADE_MS = 300L
        private const val CANCEL_MS = 250L
        /** How long the page keeps still before the way into Mark up comes back. */
        private const val REST_MS = 600L
        private const val ERASER_DP = 12f
        private const val SELECTION_PAD_DP = 8f
        private const val HANDLE_DP = 28f
        private const val TAP_DP = 10f
        private const val MARGIN_DP = 20f
        private const val GLIDE_MS = 320L
        /** A match is shown at this many dp to the page unit (10 pt text as large as a caption), this far down the screen. */
        private const val SEEK_DP = 1.1f
        private const val SEEK_AT = 0.38f
        private const val SEEK_MS = 480L
        private const val GLOW_MS = 2200L
        /** Text is brought at least this close to type in, and no closer than it takes to see it well. */
        private const val MIN_TEXT_SP = 11f
        private const val MAX_TEXT_SP = 16f
        private const val MIN_SELECTION_SCALE = 0.1f
        private const val MAX_SELECTION_SCALE = 20f
    }
}

private operator fun FloatArray.component5(): Float = this[4]
