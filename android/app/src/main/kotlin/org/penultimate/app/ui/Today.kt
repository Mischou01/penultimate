package org.penultimate.app.ui

import androidx.compose.animation.ExperimentalSharedTransitionApi
import androidx.compose.animation.animateBounds
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.spring
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectDragGesturesAfterLongPress
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.isImeVisible
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.zIndex
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathMeasure
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.layout.LookaheadScope
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.json.Py
import org.penultimate.format.model.Agenda
import java.time.LocalDate
import java.util.UUID

/** An edit to the agenda: applied to what is shown at once, and to the file on the sync thread. */
typealias AgendaEdit = Agenda.() -> Agenda

private fun now() = System.currentTimeMillis() / 1000.0
private fun uidOf(t: JsonObject) = Py.string(t["uid"]) ?: ""
private fun doneOf(t: JsonObject) = (Py.toFloat(t["done_at"]) ?: 0.0) > 0.0

/**
 * The desktop Start page's Today card: today's events, then the to-dos. Tick
 * one and it is struck through and sinks under the open ones; tap its text to
 * change it or take it off; hold it to drag it among the open ones; the line
 * at the bottom adds one.
 */
@OptIn(ExperimentalSharedTransitionApi::class)
@Composable
internal fun Today(agenda: Agenda, today: LocalDate, onEdit: (AgendaEdit) -> Unit, addFocus: Int = 0) {
    val events = agenda.eventsOn(today)
    val todos = agenda.visibleTodos(today)
    val byUid = todos.associateBy(::uidOf)
    // What is left to do first, the ticked ones under it, as on the desktop.
    // A moment passes before a ticked one moves, so the tick is seen landing.
    val wanted = todos.sortedBy(::doneOf).map(::uidOf)
    var order by remember { mutableStateOf(wanted) }
    LaunchedEffect(wanted) {
        if (wanted.toSet() == order.toSet()) delay(450)
        order = wanted
    }
    val shown = (order.filter { it in byUid } + wanted.filter { it !in order }).map(byUid::getValue)
    val left = todos.count { !doneOf(it) }

    // A held to-do follows the finger; the others make room as it passes their
    // middles (where they stood when it was lifted), as on the desktop.
    val haptics = LocalHapticFeedback.current
    val scope = rememberCoroutineScope()
    // The gesture outlives this composition: it reads the list as it is now.
    val rowsNow by rememberUpdatedState(shown.map(::uidOf))
    val openNow by rememberUpdatedState(todos.filter { !doneOf(it) }.map(::uidOf).toSet())
    val edit by rememberUpdatedState(onEdit)
    val heights = remember { mutableStateMapOf<String, Int>() }
    var held by remember { mutableStateOf<String?>(null) }
    var dragging by remember { mutableStateOf(false) }
    var lifted by remember { mutableStateOf(emptyList<String>()) }
    var fingerDy by remember { mutableFloatStateOf(0f) }
    val settle = remember { Animatable(0f) }
    fun topOf(uid: String, rows: List<String>) = rows.takeWhile { it != uid }.sumOf { heights[it] ?: 0 }.toFloat()
    fun lift(uid: String) {
        haptics.performHapticFeedback(HapticFeedbackType.LongPress)
        held = uid
        dragging = true
        lifted = rowsNow
        fingerDy = 0f
        scope.launch { settle.snapTo(0f) }
    }
    fun follow(dy: Float) {
        val uid = held ?: return
        fingerDy += dy
        val centre = topOf(uid, lifted) + fingerDy + (heights[uid] ?: 0) / 2f
        val open = lifted.filter { it != uid && it in openNow }
        val at = open.count { topOf(it, lifted) + (heights[it] ?: 0) / 2f < centre }
        val rows = order.filter { it != uid }.toMutableList()
        rows.add(rows.indexOf(open.getOrNull(at)).takeIf { it >= 0 } ?: (rows.indexOfLast { it in open } + 1), uid)
        if (rows != order) {
            haptics.performHapticFeedback(HapticFeedbackType.SegmentFrequentTick)
            order = rows
        }
    }
    fun drop() {
        val uid = held ?: return
        if (!dragging) return
        val open = order.filter { it in openNow }
        val before = open.getOrNull(open.indexOf(uid) + 1)
        if (open != lifted.filter { it in openNow }) {
            val at = now()
            edit { moveTodo(uid, before, today, at) }
        }
        // Down into its new place from wherever the finger let go of it.
        scope.launch {
            settle.snapTo(topOf(uid, lifted) + fingerDy - topOf(uid, order))
            dragging = false
            settle.animateTo(0f, spring(stiffness = Spring.StiffnessMediumLow))
            held = null
        }
    }
    fun offsetOf(uid: String): Float =
        if (dragging) topOf(uid, lifted) + fingerDy - topOf(uid, order) else settle.value

    Card {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("Today", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f))
            val count = if (left > 0) "$left left" else if (todos.isNotEmpty()) "All done" else ""
            Text(count, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        for (e in events) EventLine(e)
        LookaheadScope {
            Column {
                for (t in shown) key(uidOf(t)) {
                    val uid = uidOf(t)
                    val isHeld = uid == held
                    val place = if (isHeld) {
                        Modifier.zIndex(1f).graphicsLayer {
                            translationY = offsetOf(uid)
                            shadowElevation = 6.dp.toPx()
                            shape = RoundedCornerShape(12.dp)
                        }.background(MaterialTheme.colorScheme.surface, RoundedCornerShape(12.dp))
                    } else Modifier.animateBounds(this@LookaheadScope, boundsTransform = { _, _ -> spring(stiffness = Spring.StiffnessMediumLow) })
                    TodoLine(
                        t,
                        Modifier.onSizeChanged { heights[uid] = it.height }.then(place).then(
                            if (doneOf(t)) Modifier else Modifier.pointerInput(uid) {
                                detectDragGesturesAfterLongPress(
                                    onDragStart = { lift(uid) },
                                    onDrag = { change, amount -> change.consume(); follow(amount.y) },
                                    onDragEnd = { drop() },
                                    onDragCancel = { drop() },
                                )
                            },
                        ),
                        onToggle = { done -> val at = now(); onEdit { setDone(uidOf(t), done, at) } },
                        onRename = { text -> val at = now(); onEdit { renameTodo(uidOf(t), text, at) } },
                        onRemove = { onEdit { removeTodo(uidOf(t)) } },
                    )
                }
                AddTodo(Modifier.animateBounds(this@LookaheadScope), addFocus) { text ->
                    val uid = UUID.randomUUID().toString().replace("-", "")
                    val at = now()
                    onEdit { addTodo(text, uid, at) }
                }
            }
        }
    }
}

@Composable
private fun EventLine(e: JsonObject) {
    val start = Py.toInt(e["start"]) ?: 0L
    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 8.dp)) {
        Text("%02d:%02d".format(start / 60, start % 60), fontWeight = FontWeight.Bold, color = MaterialTheme.colorScheme.primary,
            modifier = Modifier.width(56.dp))
        Column {
            Text(Py.string(e["title"]) ?: "", fontWeight = FontWeight.Medium)
            Py.string(e["location"])?.takeIf { it.isNotBlank() }?.let {
                Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
}

@Composable
private fun TodoLine(todo: JsonObject, modifier: Modifier, onToggle: (Boolean) -> Unit, onRename: (String) -> Unit, onRemove: () -> Unit) {
    val done = doneOf(todo)
    val text = Py.string(todo["text"]) ?: ""
    var editing by remember { mutableStateOf(false) }
    val haptics = LocalHapticFeedback.current
    // The box beside the first line of a to-do that wraps: 40 dp centres it on a line padded by 8.
    Row(verticalAlignment = Alignment.Top, modifier = modifier.padding(top = 4.dp)) {
        Check(done, Modifier.clickable(remember { MutableInteractionSource() }, indication = null) {
            haptics.performHapticFeedback(if (done) HapticFeedbackType.ToggleOff else HapticFeedbackType.ToggleOn)
            onToggle(!done)
        })
        Spacer(Modifier.width(8.dp))
        if (editing) {
            LineField(text, Modifier.weight(1f), done = done, editing = true) { typed ->
                editing = false
                // As on the desktop: emptied means taken off.
                if (typed.isEmpty()) onRemove() else if (typed != text) onRename(typed)
            }
            Cross(Modifier.clickable { editing = false; onRemove() })
        } else {
            val ink by animateColorAsState(
                if (done) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface, label = "todo ink",
            )
            Text(
                text, color = ink,
                textDecoration = if (done) TextDecoration.LineThrough else null,
                modifier = Modifier.weight(1f).clickable { editing = true }.padding(vertical = 8.dp),
            )
        }
    }
}

/** The tick box: a spring when it changes, the tick drawn in. Big enough for a thumb, small to look at. */
@Composable
private fun Check(done: Boolean, modifier: Modifier) {
    val scale = remember { Animatable(1f) }
    var first by remember { mutableStateOf(true) }
    LaunchedEffect(done) {
        if (first) { first = false; return@LaunchedEffect }
        scale.snapTo(0.8f)
        scale.animateTo(1f, spring(dampingRatio = 0.4f, stiffness = Spring.StiffnessMedium))
    }
    val drawn by animateFloatAsState(if (done) 1f else 0f, spring(stiffness = Spring.StiffnessMediumLow), label = "tick")
    val fill by animateColorAsState(
        if (done) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.25f), label = "tick fill",
    )
    val tick = MaterialTheme.colorScheme.onPrimary
    Box(modifier.size(40.dp), contentAlignment = Alignment.Center) {
        Canvas(Modifier.size(20.dp).scale(scale.value).clip(RoundedCornerShape(6.dp)).background(fill)) {
            if (drawn <= 0f) return@Canvas
            val path = Path().apply {
                moveTo(size.width * 0.26f, size.height * 0.52f)
                lineTo(size.width * 0.43f, size.height * 0.69f)
                lineTo(size.width * 0.75f, size.height * 0.33f)
            }
            val part = Path()
            PathMeasure().apply { setPath(path, false); getSegment(0f, length * drawn, part, true) }
            drawPath(part, tick, style = Stroke(width = 2.2.dp.toPx(), cap = StrokeCap.Round, join = StrokeJoin.Round))
        }
    }
}

@Composable
private fun Cross(modifier: Modifier) {
    val ink = MaterialTheme.colorScheme.onSurfaceVariant
    Box(modifier.size(40.dp), contentAlignment = Alignment.Center) {
        Canvas(Modifier.size(12.dp)) {
            val w = 1.6.dp.toPx()
            drawLine(ink, Offset.Zero, Offset(size.width, size.height), w, StrokeCap.Round)
            drawLine(ink, Offset(size.width, 0f), Offset(0f, size.height), w, StrokeCap.Round)
        }
    }
}

/** "Add a to-do": the line stays open after each one, for the next. */
@Composable
private fun AddTodo(modifier: Modifier, focusSignal: Int, onAdd: (String) -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically, modifier = modifier.padding(top = 4.dp)) {
        Box(Modifier.size(40.dp), contentAlignment = Alignment.Center) {
            Text("+", style = MaterialTheme.typography.titleMedium, color = MaterialTheme.colorScheme.primary)
        }
        Spacer(Modifier.width(8.dp))
        LineField("", Modifier.weight(1f), placeholder = "Add a to-do", clearOnCommit = true, focusSignal = focusSignal) { typed ->
            if (typed.isNotEmpty()) onAdd(typed)
        }
    }
}

/**
 * A to-do's text, wrapping as the to-do itself does. Done (or Enter) commits
 * it; so does the keyboard going away, or anything else taking the focus, when
 * it is a to-do being edited ([editing]). The add line ([clearOnCommit]) only
 * lets the keyboard go, keeping what was typed for later.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun LineField(
    initial: String,
    modifier: Modifier,
    done: Boolean = false,
    editing: Boolean = false,
    placeholder: String = "",
    clearOnCommit: Boolean = false,
    focusSignal: Int = 0,
    onCommit: (String) -> Unit,
) {
    var value by remember { mutableStateOf(TextFieldValue(initial, TextRange(initial.length))) }
    // Done, then the field going away, would otherwise commit twice.
    var committed by remember { mutableStateOf(false) }
    val commit = {
        if (!committed) {
            committed = editing
            onCommit(value.text.trim())
            if (clearOnCommit) value = TextFieldValue("")
        }
    }
    val requester = remember { FocusRequester() }
    val focusManager = LocalFocusManager.current
    var focused by remember { mutableStateOf(false) }
    if (editing) LaunchedEffect(Unit) { requester.requestFocus() }
    LaunchedEffect(focusSignal) { if (focusSignal > 0) requester.requestFocus() }

    // Back, or the keyboard's own hide key, closes the keyboard but leaves the
    // field focused: take that as leaving it.
    val ime = WindowInsets.isImeVisible
    var imeWasUp by remember { mutableStateOf(false) }
    LaunchedEffect(ime) {
        if (imeWasUp && !ime && focused) focusManager.clearFocus()
        imeWasUp = ime
    }

    val ink = if (done) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface
    BasicTextField(
        value = value,
        onValueChange = { next ->
            // A to-do is one paragraph: Enter means Done, a pasted line break a space.
            if ('\n' in next.text) {
                if (next.text.replace("\n", "") == value.text) commit().also { if (editing) focusManager.clearFocus() }
                else value = next.copy(text = next.text.replace('\n', ' '))
            } else value = next
        },
        textStyle = MaterialTheme.typography.bodyLarge.merge(TextStyle(color = ink)),
        cursorBrush = SolidColor(MaterialTheme.colorScheme.primary),
        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done, capitalization = KeyboardCapitalization.Sentences),
        keyboardActions = KeyboardActions(onDone = { commit() }),
        modifier = modifier.focusRequester(requester).padding(vertical = 8.dp).onFocusChanged {
            if (focused && !it.isFocused && editing) commit()
            focused = it.isFocused
        },
        decorationBox = { inner ->
            Box {
                if (value.text.isEmpty() && placeholder.isNotEmpty()) {
                    Text(placeholder, style = MaterialTheme.typography.bodyLarge, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                inner()
            }
        },
    )
}
