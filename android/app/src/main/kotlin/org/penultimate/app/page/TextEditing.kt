package org.penultimate.app.page

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.graphics.Canvas
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Rect
import android.graphics.RectF
import android.os.Bundle
import android.os.SystemClock
import android.text.Selection
import android.text.SpannableStringBuilder
import android.text.InputType
import android.view.ActionMode
import android.view.HapticFeedbackConstants
import android.view.KeyEvent
import android.view.Menu
import android.view.MenuItem
import android.view.MotionEvent
import android.view.View
import android.view.inputmethod.BaseInputConnection
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.ExtractedText
import android.view.inputmethod.ExtractedTextRequest
import android.view.inputmethod.InputConnection
import android.view.inputmethod.InputMethodManager
import android.widget.Magnifier
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.html.Block
import org.penultimate.format.html.QtHtml
import org.penultimate.format.html.QtHtmlWriter
import org.penultimate.format.html.RichText
import org.penultimate.format.html.Run
import org.penultimate.format.html.TextEdit
import org.penultimate.format.html.isCheck
import org.penultimate.format.model.TextBox
import org.penultimate.format.model.newUid
import org.penultimate.render.PageScene
import org.penultimate.render.text.TextDrawable
import kotlin.math.hypot

/** What the formatting buttons show about where the caret is. */
data class TextLook(
    val bold: Boolean, val italic: Boolean, val underline: Boolean, val strike: Boolean,
    val colour: String?, val highlight: String?,
    val bullets: Boolean, val numbers: Boolean, val checks: Boolean, val heading: Int,
)

/**
 * A text box being typed in on [view]. [edit] is the truth: the keyboard works
 * on a plain copy of its text ([mirror]), and what it changes there is done to
 * [edit], which may make more of it than was typed (a list out of "- "), in
 * which case the copy is made anew.
 *
 * The page hears of it ([PageView.onText]) at every pause and before anything
 * that is not typing, so each of those is one step back.
 */
class TextEditing(private val view: PageView, private var scene: PageScene, box: TextBox) {
    /** The box as the page last had it, or an empty one it has not got yet. */
    private var box = box
    private var edit = TextEdit(QtHtml.parse(box.html))
    private var written: RichText = edit.rich
    private var equations: JsonObject = box.equations
    private var text = TextDrawable(box, scene.fonts, edit.shown)
    private val known get() = scene.page.textBoxes.any { it.uid == box.uid }
    val uid: String get() = box.uid

    private val dp = view.resources.displayMetrics.density
    private val keyboard = view.context.getSystemService(InputMethodManager::class.java)
    private val commitSoon = Runnable { commit() }

    constructor(view: PageView, scene: PageScene, box: TextBox, body: RichText) : this(view, scene, box) {
        edit = TextEdit(body)
        written = edit.rich
        lay()
    }

    init {
        lay()
    }

    // ── Laying out ───────────────────────────────────────────────────

    /** Draws the text as it stands, the box taking the size the desktop would give it (`_auto_fit_width`). */
    private fun lay() {
        val rich = edit.shown
        val known = text.box
        var width = known.width
        var auto = known.autoWidth
        var next = TextDrawable(known, scene.fonts, rich, text)
        if (auto) {
            if (rich.blocks.any { it.kind == Block.Kind.TABLE }) {
                auto = false
                width = maxOf(width, cap())
            } else if (rich.blocks.size > MAX_AUTO_LINES) auto = false
            else width = (next.naturalWidth() + 1.0).coerceIn(MIN_WIDTH, cap())
        }
        // A box nothing was done to keeps its size to the last digit.
        if (edit.rich == written && this.known) width = box.width
        if (width != known.width) next = TextDrawable(known.sized(width, known.height, auto), scene.fonts, rich, next)
        val height = if (edit.rich == written && this.known) box.height else maxOf(next.textHeight.toDouble(), MIN_HEIGHT)
        if (height != known.height || auto != known.autoWidth) next = TextDrawable(next.box.sized(width, height, auto), scene.fonts, rich, next)
        text = next
        scene.editing = scene.spot(text)
        view.invalidate()
    }

    private fun cap(): Double {
        if (box.rotation != 0.0 || box.parentUid != null) return MAX_WIDTH
        val edge = scene.paperSpan?.second ?: return MAX_WIDTH
        return (edge - box.x - EDGE_PAD).coerceIn(MIN_WIDTH, MAX_WIDTH)
    }

    /** How wide the box is or may soon be, for how close to look at it. */
    val reach: Double get() = if (text.box.autoWidth) maxOf(text.box.width, minOf(cap(), AUTO_REACH)) else text.box.width

    /** How tall the letters at the caret are, in scene units. */
    val letter: Float get() = TextDrawable.pt(edit.styleAtCaret().sizePt ?: edit.shown.bodySizePt)

    /** The box and the caret in scene units. */
    fun boxInScene() = RectF(0f, 0f, text.box.width.toFloat(), text.box.height.toFloat()).also { scene.editing!!.toScene.mapRect(it) }
    fun caretInScene() = RectF(text.caretAt(edit.caret)).also { scene.editing!!.toScene.mapRect(it) }

    // ── The page ─────────────────────────────────────────────────────

    /** What was typed since the page last heard becomes a step of its own. */
    fun commit() {
        view.removeCallbacks(commitSoon)
        val rich = edit.rich
        if (rich == written || (edit.isBlank && !known)) return
        val had = ids(written)
        val has = ids(rich)
        // A formula that was deleted goes; one nothing ever pointed at is not ours to drop.
        equations = JsonObject(equations.filterKeys { it in has || it !in had })
        written = rich
        box = text.box.written(QtHtmlWriter.write(rich), equations, now())
        text = TextDrawable(box, scene.fonts, edit.shown, text)
        scene.editing = scene.spot(text)
        view.onText?.invoke(box)
    }

    private fun ids(text: RichText) = text.blocks.flatMap { b -> b.runs.filterIsInstance<Run.Equation>().map { it.id } }.toSet()

    private fun now() = System.currentTimeMillis() / 1000.0

    /** The page changed under the box: a step back, or another version of it. False when the box is gone from it. */
    fun follow(next: PageScene): Boolean {
        scene = next
        val there = next.page.textBoxes.firstOrNull { it.uid == box.uid }
        if (there === box || there == null && edit.rich == written && box.html.isEmpty()) {
            next.editing = next.spot(text)
            return true
        }
        if (there == null) return false
        view.removeCallbacks(commitSoon)
        val before = edit.text
        val anchor = edit.anchor
        val caret = edit.caret
        box = there
        edit = TextEdit(QtHtml.parse(there.html))
        written = edit.rich
        equations = there.equations
        text = TextDrawable(there, next.fonts, edit.shown)
        val after = edit.text
        if (after == before) edit.select(anchor, caret)
        else {
            // The caret goes to the end of what came back or went.
            val head = before.commonPrefixWith(after).length
            edit.select(after.length - minOf(before.commonSuffixWith(after).length, before.length - head, after.length - head))
        }
        next.editing = next.spot(text)
        mirrored()
        shown()
        return true
    }

    fun begin(at: Int) {
        edit.select(at)
        Selection.setSelection(mirror.also { it.replace(0, it.length, edit.text) }, at)
        view.requestFocus()
        keyboard.restartInput(view)
        keyboard.showSoftInput(view, 0)
        shown()
    }

    /** Typing is over: the page gets the last of it, and a box left empty goes. */
    fun end() {
        commit()
        view.removeCallbacks(commitSoon)
        menu?.finish()
        magnifier?.dismiss()
        scene.editing = null
        if (edit.isBlank && known) view.onTextGone?.invoke(box.uid)
        keyboard.hideSoftInputFromWindow(view.windowToken, 0)
        view.invalidate()
    }

    // ── Keyboard ─────────────────────────────────────────────────────

    private val mirror = SpannableStringBuilder()
    private var batch = 0
    private var watching: Int? = null

    fun connect(info: EditorInfo): InputConnection {
        info.inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE or
            InputType.TYPE_TEXT_FLAG_CAP_SENTENCES or InputType.TYPE_TEXT_FLAG_AUTO_CORRECT
        info.imeOptions = EditorInfo.IME_FLAG_NO_FULLSCREEN or EditorInfo.IME_FLAG_NO_EXTRACT_UI or EditorInfo.IME_ACTION_NONE
        info.initialSelStart = Selection.getSelectionStart(mirror)
        info.initialSelEnd = Selection.getSelectionEnd(mirror)
        info.setInitialSurroundingText(mirror)
        batch = 0
        watching = null
        return Connection().also { info.initialCapsMode = it.getCursorCapsMode(info.inputType) }
    }

    private inner class Connection : BaseInputConnection(view, true) {
        override fun getEditable() = mirror

        override fun beginBatchEdit(): Boolean {
            batch++
            return true
        }

        override fun endBatchEdit(): Boolean {
            if (batch > 0 && --batch == 0) typed()
            return batch > 0
        }

        override fun setSelection(start: Int, end: Int): Boolean {
            beginBatchEdit()
            return super.setSelection(start, end).also { endBatchEdit() }
        }

        override fun getExtractedText(request: ExtractedTextRequest?, flags: Int): ExtractedText {
            if (flags and InputConnection.GET_EXTRACTED_TEXT_MONITOR != 0) watching = request?.token
            return extracted()
        }

        override fun performContextMenuAction(id: Int): Boolean = action(id)
    }

    private fun extracted() = ExtractedText().apply {
        text = mirror
        partialStartOffset = -1
        partialEndOffset = -1
        selectionStart = Selection.getSelectionStart(mirror)
        selectionEnd = Selection.getSelectionEnd(mirror)
    }

    /** The keyboard is done with one change to [mirror]: it is done to the text. */
    private fun typed() {
        val old = edit.text
        val new = mirror.toString()
        val start = Selection.getSelectionStart(mirror).coerceAtLeast(0)
        val end = Selection.getSelectionEnd(mirror).coerceAtLeast(0)
        if (old != new) {
            // What follows the caret was not touched, which tells "l|l" from "ll|".
            val tail = minOf(old.commonSuffixWith(new).length, new.length - end)
            val head = minOf(old.commonPrefixWith(new).length, minOf(old.length, new.length) - tail)
            val gone = old.length - tail
            val put = new.substring(head, new.length - tail)
            if (put.isEmpty()) {
                // One letter back is the key itself: at the start of a list item it steps out, not up.
                if (gone - head == 1 && edit.caret == gone && !edit.selecting) edit.backspace()
                else { edit.select(head, gone); edit.backspace() }
            } else edit.type(put, head, gone)
            changed()
        } else if (start != edit.anchor || end != edit.caret) commit()
        if (edit.text == new) {
            edit.select(start, end)
            tell()
        } else mirrored()
        shown()
    }

    /** The text changed in a way the keyboard did not do itself: it starts over from what is there. */
    private fun mirrored() {
        mirror.clearSpans()
        mirror.replace(0, mirror.length, edit.text)
        Selection.setSelection(mirror, edit.anchor, edit.caret)
        keyboard.restartInput(view)
    }

    private fun tell() {
        if (batch > 0) return
        keyboard.updateSelection(view, Selection.getSelectionStart(mirror), Selection.getSelectionEnd(mirror),
            BaseInputConnection.getComposingSpanStart(mirror), BaseInputConnection.getComposingSpanEnd(mirror))
        watching?.let { keyboard.updateExtractedText(view, it, extracted()) }
    }

    private fun changed() {
        lay()
        view.removeCallbacks(commitSoon)
        view.postDelayed(commitSoon, PAUSE_MS)
    }

    /** The caret or the text is somewhere else now: shown, and on screen. */
    private fun shown() {
        blinkFrom = SystemClock.uptimeMillis()
        view.keepCaret()
        view.onTextLook?.invoke(look())
        if (!edit.selecting) menu?.finish() else menu?.invalidateContentRect()
        view.invalidate()
    }

    private fun look(): TextLook {
        val style = edit.shownStyle
        val line = edit.line
        return TextLook(edit.bold, style.italic, style.underline, style.strike, style.color, style.background,
            line.list?.ordered == false, line.list?.ordered == true, line.isCheck, line.heading)
    }

    /** Anything but typing done to the text: a step of its own, with the typing before it one too. */
    fun act(how: TextEdit.() -> Unit) {
        commit()
        val before = edit.rich
        val was = edit.text
        edit.how()
        if (edit.rich != before) {
            lay()
            commit()
        }
        if (edit.text != was) mirrored() else {
            Selection.setSelection(mirror, edit.anchor, edit.caret)
            tell()
        }
        shown()
    }

    private fun select(anchor: Int, caret: Int = anchor) {
        if (anchor == edit.anchor && caret == edit.caret) return shown()
        commit()
        edit.select(anchor, caret)
        Selection.setSelection(mirror, edit.anchor, edit.caret)
        tell()
        shown()
    }

    /** A key of a real keyboard, or one a soft keyboard sends instead of an edit. */
    fun key(code: Int, e: KeyEvent): Boolean {
        val length = edit.text.length
        fun go(to: Int) = select(if (e.isShiftPressed) edit.anchor else to, to)
        if (e.isCtrlPressed) {
            when (code) {
                KeyEvent.KEYCODE_B -> act { toggleBold() }
                KeyEvent.KEYCODE_I -> act { toggleItalic() }
                KeyEvent.KEYCODE_U -> act { toggleUnderline() }
                KeyEvent.KEYCODE_A -> return action(android.R.id.selectAll)
                KeyEvent.KEYCODE_C -> return action(android.R.id.copy)
                KeyEvent.KEYCODE_X -> return action(android.R.id.cut)
                KeyEvent.KEYCODE_V -> return action(android.R.id.paste)
                KeyEvent.KEYCODE_Z -> view.onTextUndo?.invoke(e.isShiftPressed)
                else -> return false
            }
            return true
        }
        when (code) {
            KeyEvent.KEYCODE_DEL -> typeKey { backspace() }
            KeyEvent.KEYCODE_FORWARD_DEL -> typeKey { delete() }
            KeyEvent.KEYCODE_ENTER, KeyEvent.KEYCODE_NUMPAD_ENTER -> typeKey { if (e.isShiftPressed) type(" ") else type("\n") }
            KeyEvent.KEYCODE_TAB -> typeKey { tab(back = e.isShiftPressed) }
            KeyEvent.KEYCODE_DPAD_LEFT -> go(if (edit.selecting && !e.isShiftPressed) edit.start else text.step(edit.caret, -1).coerceAtLeast(0))
            KeyEvent.KEYCODE_DPAD_RIGHT -> go(if (edit.selecting && !e.isShiftPressed) edit.end else text.step(edit.caret, 1).coerceAtMost(length))
            KeyEvent.KEYCODE_DPAD_UP, KeyEvent.KEYCODE_DPAD_DOWN -> {
                val c = text.caretAt(edit.caret)
                go(text.offsetAt(c.left, if (code == KeyEvent.KEYCODE_DPAD_UP) c.top - 1f else c.bottom + 1f))
            }
            KeyEvent.KEYCODE_MOVE_HOME, KeyEvent.KEYCODE_MOVE_END -> {
                val c = text.caretAt(edit.caret)
                go(text.offsetAt(if (code == KeyEvent.KEYCODE_MOVE_HOME) -1e6f else 1e6f, c.centerY()))
            }
            else -> {
                val c = e.unicodeChar
                if (c == 0 || Character.isISOControl(c) || c and android.view.KeyCharacterMap.COMBINING_ACCENT != 0) return false
                typeKey { type(String(Character.toChars(c))) }
            }
        }
        return true
    }

    private fun typeKey(how: TextEdit.() -> Unit) {
        edit.how()
        changed()
        mirrored()
        shown()
    }

    // ── Touch ────────────────────────────────────────────────────────

    private fun local(x: Float, y: Float) = floatArrayOf(x, y).also { view.toScene.mapPoints(it); scene.editing!!.toBox.mapPoints(it) }

    /** Whether screen point ([x], [y]) is on the box, give or take a finger. */
    fun holds(x: Float, y: Float): Boolean {
        val p = local(x, y)
        val slack = TOUCH_DP * dp / view.zoom
        return p[0] >= -slack && p[1] >= -slack && p[0] <= text.box.width + slack && p[1] <= text.box.height + slack
    }

    fun tap(x: Float, y: Float) {
        val p = local(x, y)
        val check = text.checkAt(p[0], p[1])
        if (check >= 0) return act { tick(check) }
        val at = text.offsetAt(p[0], p[1])
        val again = !edit.selecting && at == edit.caret
        select(at)
        caretHandle = SystemClock.uptimeMillis() + HANDLE_MS
        // A tap where the caret is already asks for what can be done there.
        if (again && menu == null) menu() else if (!edit.selecting) menu?.finish()
        keyboard.showSoftInput(view, 0)
    }

    /** A double tap or a long press takes the word, and a long press then drags on. */
    fun pick(x: Float, y: Float, hold: Boolean = false) {
        val p = local(x, y)
        val word = text.wordAt(text.offsetAt(p[0], p[1]))
        select(word.first, word.last)
        if (hold) {
            view.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS)
            dragging = Grip(CARET, 0f, 0f, word.first, word)
        } else if (edit.selecting) menu()
    }

    private class Grip(val which: Int, val dx: Float, val dy: Float, val fixed: Int, val word: IntRange? = null)
    private var dragging: Grip? = null
    private var caretHandle = 0L
    private var magnifier: Magnifier? = null

    /** Where handle [which] points, on screen. */
    private fun tip(which: Int): FloatArray {
        val c = text.caretAt(when (which) { START -> edit.start; END -> edit.end; else -> edit.caret })
        return floatArrayOf(c.left, c.bottom).also { scene.editing!!.toScene.mapPoints(it); view.toScreen.mapPoints(it) }
    }

    private fun handles(): IntArray = when {
        edit.selecting -> intArrayOf(START, END)
        SystemClock.uptimeMillis() < caretHandle || dragging?.which == CARET -> intArrayOf(CARET)
        else -> intArrayOf()
    }

    /** A handle's share of a touch; false when the event is not on one. */
    fun touch(e: MotionEvent): Boolean {
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                dragging = null
                val r = HANDLE_DP * dp
                for (which in handles()) {
                    val t = tip(which)
                    val middle = t[0] + when (which) { START -> -r / 2; END -> r / 2; else -> 0f }
                    if (hypot(e.x - middle, e.y - (t[1] + r / 2)) > r * 1.1f) continue
                    dragging = Grip(which, t[0] - e.x, t[1] - e.y, if (which == START) edit.end else edit.start)
                    return true
                }
                return false
            }
            MotionEvent.ACTION_MOVE -> {
                val grip = dragging ?: return false
                // Half a line up from the tip is the line the handle is on.
                val c = text.caretAt(edit.caret)
                val half = if (grip.word != null) 0f else c.height() * view.zoom / 2
                val p = local(e.x + grip.dx, e.y + grip.dy - half)
                val at = text.offsetAt(p[0], p[1])
                when {
                    // Whole words, or a finger that isn't quite still would cut into the one it rests on.
                    grip.word != null -> {
                        val here = text.wordAt(at)
                        val back = at < grip.word.first
                        val from = if (back) grip.word.last else grip.word.first
                        val to = if (back) here.first else maxOf(grip.word.last, here.last)
                        if (from != edit.anchor || to != edit.caret) select(from, to)
                    }
                    grip.which == CARET -> if (at != edit.caret) select(at)
                    at != grip.fixed && at != edit.caret -> select(grip.fixed, at)
                }
                magnify(e.x)
                menu?.hide(ActionMode.DEFAULT_HIDE_DURATION.toLong())
                return true
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                if (dragging == null) return false
                dragging = null
                magnifier?.dismiss()
                magnifier = null
                caretHandle = SystemClock.uptimeMillis() + HANDLE_MS
                if (edit.selecting) menu()
                view.invalidate()
                return true
            }
        }
        return dragging != null
    }

    private fun magnify(x: Float) {
        val c = RectF(text.caretAt(edit.caret))
        scene.editing!!.toScene.mapRect(c)
        view.toScreen.mapRect(c)
        (magnifier ?: Magnifier.Builder(view).build().also { magnifier = it }).show(x, c.centerY())
    }

    // ── Cut, copy, paste ─────────────────────────────────────────────

    private var menu: ActionMode? = null

    private fun menu() {
        menu?.let { return it.invalidateContentRect() }
        menu = view.startActionMode(object : ActionMode.Callback2() {
            override fun onCreateActionMode(mode: ActionMode, m: Menu): Boolean {
                fun add(id: Int, label: Int) = m.add(Menu.NONE, id, Menu.NONE, label).setShowAsAction(MenuItem.SHOW_AS_ACTION_ALWAYS)
                if (edit.selecting) {
                    add(android.R.id.cut, android.R.string.cut)
                    add(android.R.id.copy, android.R.string.copy)
                }
                if (clipboard.hasPrimaryClip()) add(android.R.id.paste, android.R.string.paste)
                if (edit.end - edit.start < edit.text.length) add(android.R.id.selectAll, android.R.string.selectAll)
                return m.size() > 0
            }

            override fun onPrepareActionMode(mode: ActionMode, m: Menu) = false
            override fun onActionItemClicked(mode: ActionMode, item: MenuItem): Boolean = action(item.itemId)
            override fun onDestroyActionMode(mode: ActionMode) { menu = null }
            override fun onGetContentRect(mode: ActionMode, v: View, out: Rect) {
                val box = RectF()
                (text.selection(edit.start, edit.end).ifEmpty { listOf(text.caretAt(edit.caret)) }).forEachIndexed { i, r -> if (i == 0) box.set(r) else box.union(r) }
                scene.editing?.toScene?.mapRect(box)
                view.toScreen.mapRect(box)
                box.roundOut(out)
                out.bottom += (HANDLE_DP * dp).toInt()
            }
        }, ActionMode.TYPE_FLOATING)
    }

    private val clipboard get() = view.context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager

    private fun action(id: Int): Boolean {
        when (id) {
            android.R.id.selectAll -> {
                select(0, edit.text.length)
                menu?.finish()
                menu()
                return true
            }
            android.R.id.copy, android.R.id.cut -> {
                if (!edit.selecting) return true
                val plain = edit.text.substring(edit.start, edit.end).replace("￼", "").replace(' ', '\n')
                copied = Copied(plain, edit.copied(), equations)
                clipboard.setPrimaryClip(ClipData.newPlainText(null, plain))
                if (id == android.R.id.cut) act { backspace() }
            }
            android.R.id.paste, android.R.id.pasteAsPlainText -> {
                val plain = clipboard.primaryClip?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.coerceToText(view.context)?.toString() ?: return true
                val own = copied?.takeIf { it.plain == plain && id == android.R.id.paste }
                if (own != null) act { paste(adopted(own)) } else if (plain.isNotEmpty()) act { paste(plain) }
            }
            else -> return false
        }
        menu?.finish()
        return true
    }

    /** Copied lines with their formulas brought along, under ids of their own here. */
    private fun adopted(from: Copied): List<Block> {
        val ids = HashMap<String, String>()
        return from.lines.map { line ->
            line.copy(runs = line.runs.map { run ->
                val tree = (run as? Run.Equation)?.let { from.equations[it.id] } ?: return@map run
                run.copy(id = ids.getOrPut(run.id) { newUid().take(8).also { equations = JsonObject(equations + (it to tree)) } })
            })
        }
    }

    private class Copied(val plain: String, val lines: List<Block>, val equations: JsonObject)

    // ── Drawing ──────────────────────────────────────────────────────

    private var blinkFrom = 0L
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val path = Path()
    private val onScreen = Matrix()

    /** The box's outline, the selection and the caret, over the page. */
    fun draw(canvas: Canvas) {
        onScreen.set(scene.editing?.toScene ?: return)
        onScreen.postConcat(view.toScreen)
        val zoom = view.zoom
        paint.color = view.accent
        canvas.save()
        canvas.concat(onScreen)
        paint.style = Paint.Style.STROKE
        paint.strokeWidth = 1.2f * dp / zoom
        paint.alpha = 90
        val pad = 6f * dp / zoom
        canvas.drawRoundRect(-pad, -pad, text.box.width.toFloat() + pad, text.box.height.toFloat() + pad, 1.6f * pad, 1.6f * pad, paint)
        paint.style = Paint.Style.FILL
        if (edit.selecting) {
            paint.alpha = 70
            for (r in text.selection(edit.start, edit.end)) canvas.drawRect(r, paint)
        } else {
            val since = SystemClock.uptimeMillis() - blinkFrom
            if (since / BLINK_MS % 2 == 0L) {
                paint.alpha = 255
                val c = text.caretAt(edit.caret)
                val w = 2f * dp / zoom
                canvas.drawRoundRect(c.left - w / 2, c.top, c.left + w / 2, c.bottom, w / 2, w / 2, paint)
            }
            view.postInvalidateDelayed(BLINK_MS - since % BLINK_MS)
        }
        canvas.restore()
        paint.alpha = 255
        val r = HANDLE_DP * dp / 2
        for (which in handles()) {
            val t = tip(which)
            canvas.save()
            canvas.translate(t[0], t[1])
            // A drop whose corner is the place it holds.
            if (which == CARET) canvas.rotate(45f)
            path.rewind()
            val corner = r * 2
            if (which == START) path.addRoundRect(-corner, 0f, 0f, corner, floatArrayOf(r, r, 0f, 0f, r, r, r, r), Path.Direction.CW)
            else path.addRoundRect(0f, 0f, corner, corner, floatArrayOf(0f, 0f, r, r, r, r, r, r), Path.Direction.CW)
            canvas.drawPath(path, paint)
            canvas.restore()
        }
    }

    companion object {
        /** The desktop's text box sizes (`text_box_item._AUTO_*`). */
        private const val MIN_WIDTH = 60.0
        private const val MAX_WIDTH = 520.0
        private const val MIN_HEIGHT = 24.0
        private const val MAX_AUTO_LINES = 40
        private const val EDGE_PAD = 3.0
        private const val AUTO_REACH = 400.0

        /** Typing this long paused is a step back of its own. */
        private const val PAUSE_MS = 800L
        private const val BLINK_MS = 530L
        private const val HANDLE_MS = 4000L
        private const val HANDLE_DP = 22f
        private const val TOUCH_DP = 14f
        private const val START = 0
        private const val END = 1
        private const val CARET = 2

        /** What was last copied here, with its styles, as long as the clipboard still says the same. */
        private var copied: Copied? = null
    }
}
