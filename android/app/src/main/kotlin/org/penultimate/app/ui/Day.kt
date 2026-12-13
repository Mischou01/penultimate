package org.penultimate.app.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectDragGesturesAfterLongPress
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.scrollBy
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.zIndex
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.json.Py
import org.penultimate.format.model.Agenda
import org.penultimate.format.model.EventText
import java.time.LocalDate
import java.time.LocalTime
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit
import java.util.Locale
import java.util.UUID
import kotlin.math.roundToInt

private const val DAY = 24 * 60
/** The file keeps today and later (`Agenda.to_dict`), so the days run forward a year. */
private const val DAYS_AHEAD = 366
private const val SNAP = 15
private val HOUR = 64.dp
private val LABELS = 52.dp
private val PAD = 12.dp

internal fun nowMinute(): Int = LocalTime.now().let { it.hour * 60 + it.minute }

/** The minute as it turns, for what is on now. */
@Composable
internal fun minuteNow(): Int {
    var minute by remember { mutableIntStateOf(nowMinute()) }
    LaunchedEffect(Unit) {
        while (true) {
            delay(60_000 - System.currentTimeMillis() % 60_000)
            minute = nowMinute()
        }
    }
    return minute
}

private val WEEKDAY = DateTimeFormatter.ofPattern("EEEE", Locale.UK)
private val DATE = DateTimeFormatter.ofPattern("EEEE d MMMM", Locale.UK)

internal fun dayTitle(day: LocalDate, today: LocalDate): String = when (ChronoUnit.DAYS.between(today, day)) {
    0L -> "Today"
    1L -> "Tomorrow"
    in 2L..6L -> day.format(WEEKDAY)
    else -> day.format(DATE)
}

/**
 * The schedule a day at a time: the hours down the side, each event where it
 * falls, a line at now. Tap a free half hour to add an event there, tap an
 * event for its details, hold one to move it or its lower edge to change its
 * length; swipe for the days ahead.
 */
@Composable
internal fun DayScreen(agenda: Agenda, first: LocalDate, onEdit: (AgendaEdit) -> Unit, onBack: () -> Unit) {
    val today = LocalDate.now()
    val pager = rememberPagerState(ChronoUnit.DAYS.between(today, first).toInt().coerceIn(0, DAYS_AHEAD - 1)) { DAYS_AHEAD }
    val scope = rememberCoroutineScope()
    val shown = today.plusDays(pager.currentPage.toLong())
    Column(Modifier.fillMaxSize().safeDrawingPadding()) {
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(start = 16.dp, end = 8.dp, top = 12.dp)) {
            BackButton(onBack)
            Spacer(Modifier.weight(1f))
            if (pager.currentPage > 1) TextButton(onClick = { scope.launch { pager.animateScrollToPage(0) } }) { Text("Today") }
            TextButton(onClick = { scope.launch { pager.animateScrollToPage(pager.currentPage - 1) } }, enabled = pager.currentPage > 0) {
                Text("‹", style = MaterialTheme.typography.titleLarge)
            }
            TextButton(onClick = { scope.launch { pager.animateScrollToPage(pager.currentPage + 1) } }, enabled = pager.currentPage < DAYS_AHEAD - 1) {
                Text("›", style = MaterialTheme.typography.titleLarge)
            }
        }
        Column(Modifier.padding(horizontal = 20.dp).padding(top = 8.dp, bottom = 4.dp)) {
            val title = dayTitle(shown, today)
            Text(title, style = MaterialTheme.typography.headlineLarge, fontWeight = FontWeight.Bold)
            val date = shown.format(DATE)
            Text(if (date == title) " " else date, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        HorizontalPager(pager, Modifier.weight(1f), key = { it }) { page ->
            DayGrid(agenda, today.plusDays(page.toLong()), today, onEdit)
        }
    }
}

private class Item(val event: JsonObject, val uid: String, val start: Int, val end: Int)
private class Placed(val item: Item, val x: Float, val y: Float, val w: Float, val h: Float) {
    fun contains(p: Offset) = p.x in x..(x + w) && p.y in y..(y + h)
}
/** A held event: what it was, and whether the drag moves it or stretches its end. */
private class Grab(val uid: String, val stretch: Boolean, val start: Int, val end: Int, val pressY: Float)

/** Overlapping events side by side, as on the desktop (`start_today._lanes`): (item, lane, lanes in its cluster). */
private fun lanes(items: List<Item>): List<Triple<Item, Int, Int>> {
    val out = ArrayList<Triple<Item, Int, Int>>()
    val cluster = ArrayList<Pair<Item, Int>>()
    val laneEnds = ArrayList<Int>()
    var clusterEnd = -1
    for (item in items.sortedWith(compareBy({ it.start }, { it.end }))) {
        if (cluster.isNotEmpty() && item.start >= clusterEnd) {
            cluster.forEach { (it, lane) -> out += Triple(it, lane, laneEnds.size) }
            cluster.clear(); laneEnds.clear()
        }
        val lane = laneEnds.indexOfFirst { it <= item.start }.takeIf { it >= 0 } ?: laneEnds.size
        if (lane == laneEnds.size) laneEnds += item.end else laneEnds[lane] = item.end
        cluster += item to lane
        clusterEnd = if (cluster.size == 1) item.end else maxOf(clusterEnd, item.end)
    }
    cluster.forEach { (it, lane) -> out += Triple(it, lane, laneEnds.size) }
    return out
}

@Composable
private fun DayGrid(agenda: Agenda, day: LocalDate, today: LocalDate, onEdit: (AgendaEdit) -> Unit) {
    val density = LocalDensity.current
    val hourPx = with(density) { HOUR.toPx() }
    val padPx = with(density) { PAD.toPx() }
    val labelsPx = with(density) { LABELS.toPx() }
    val events = timedOn(agenda, day)
    val allDay = LocalOutside.current(day).filter(::allDayOf)
    val isToday = day == today
    val minute = minuteNow()
    fun yOf(m: Int) = padPx + m / 60f * hourPx

    // Opens an hour before now, or at the day's first event (8:00 at the latest).
    val opening = if (isToday) minute / 60 - 1 else minOf(8, (events.firstOrNull()?.let(::startOf)?.toInt() ?: 480) / 60)
    val scroll = rememberScrollState((opening.coerceIn(0, 23) * hourPx).roundToInt())
    var opened by remember { mutableStateOf<String?>(null) }
    var draft by remember { mutableStateOf<Int?>(null) }
    var grab by remember { mutableStateOf<Grab?>(null) }
    var span by remember { mutableStateOf<Pair<Int, Int>?>(null) }
    var fingerY by remember { mutableFloatStateOf(0f) }
    var viewport by remember { mutableIntStateOf(0) }
    var heldTap by remember { mutableStateOf(false) }
    val haptics = LocalHapticFeedback.current
    val focus = LocalFocusManager.current
    val edit by rememberUpdatedState(onEdit)

    Column(Modifier.fillMaxSize()) {
    if (allDay.isNotEmpty()) AllDayRow(allDay) { opened = Py.string(it["uid"]) }
    BoxWithConstraints(Modifier.fillMaxSize().onSizeChanged { viewport = it.height }) {
        val widthPx = constraints.maxWidth.toFloat()
        val laneLeft = labelsPx
        val laneW = widthPx - laneLeft - with(density) { 12.dp.toPx() }
        val items = events.map { e ->
            val uid = Py.string(e["uid"]) ?: ""
            val held = grab?.takeIf { it.uid == uid }?.let { span }
            Item(e, uid, held?.first ?: startOf(e).toInt(), held?.second ?: endOf(e).toInt().coerceAtMost(DAY))
        }
        val minH = with(density) { 22.dp.toPx() }
        val placed = lanes(items).map { (item, lane, count) ->
            val w = laneW / count
            val top = yOf(item.start)
            Placed(item, laneLeft + lane * w, top + 1, w - 3, maxOf(minH, yOf(item.end) - top - 2))
        }
        val placedNow by rememberUpdatedState(placed)

        fun moveTo() {
            val g = grab ?: return
            val delta = (((fingerY + scroll.value - g.pressY) / hourPx * 60 / SNAP).roundToInt()) * SNAP
            val next = if (g.stretch) g.start to (g.end + delta).coerceIn(g.start + SNAP, DAY)
            else (delta.coerceIn(-g.start, DAY - g.end)).let { g.start + it to g.end + it }
            if (next != span) {
                haptics.performHapticFeedback(HapticFeedbackType.SegmentFrequentTick)
                span = next
            }
        }
        fun drop() {
            val g = grab ?: return
            val s = span
            if (s != null && s != (g.start to g.end)) {
                val at = System.currentTimeMillis() / 1000.0
                edit { updateEvent(g.uid, at, mapOf("start" to Py.int(s.first.toLong()), "end" to Py.int(s.second.toLong()))) }
            }
            grab = null
            span = null
        }
        // Near the top or bottom while holding an event, the day scrolls on under it.
        LaunchedEffect(grab != null) {
            if (grab == null) return@LaunchedEffect
            val edge = with(density) { 72.dp.toPx() }
            while (grab != null) {
                val push = when {
                    fingerY < edge -> fingerY - edge
                    fingerY > viewport - edge -> fingerY - (viewport - edge)
                    else -> 0f
                }
                if (push != 0f) { scroll.scrollBy(push * 0.2f); moveTo() }
                withFrameNanos { }
            }
        }

        // The keyboard shrinks the day: a new event's box is lifted above it.
        LaunchedEffect(draft, viewport) {
            val start = draft ?: return@LaunchedEffect
            val bottom = (yOf(start) + hourPx + padPx).roundToInt()
            if (bottom > scroll.value + viewport) scroll.animateScrollTo(bottom - viewport)
        }
        Box(Modifier.fillMaxWidth().verticalScroll(scroll)) {
            Box(
                Modifier.fillMaxWidth().height(PAD * 2 + HOUR * 24)
                    .pointerInput(day) {
                        detectTapGestures(onPress = { heldTap = false }) { at ->
                            if (heldTap) return@detectTapGestures
                            if (draft != null) { focus.clearFocus(); return@detectTapGestures }
                            val hit = placedNow.lastOrNull { it.contains(at) }
                            if (hit != null) opened = hit.item.uid
                            else if (at.x >= laneLeft) {
                                val half = ((at.y - padPx) / hourPx * 2).toInt().coerceIn(0, 47)
                                draft = half * 30
                            }
                        }
                    }
                    .pointerInput(day) {
                        detectDragGesturesAfterLongPress(
                            onDragStart = { at ->
                                heldTap = true
                                val hit = placedNow.lastOrNull { it.contains(at) } ?: return@detectDragGesturesAfterLongPress
                                if (readOnly(hit.item.event)) { opened = hit.item.uid; return@detectDragGesturesAfterLongPress }
                                val edge = minOf(20.dp.toPx(), hit.h / 3)
                                haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                                fingerY = at.y - scroll.value
                                grab = Grab(hit.item.uid, at.y >= hit.y + hit.h - edge, hit.item.start, hit.item.end, at.y)
                                span = hit.item.start to hit.item.end
                            },
                            onDrag = { change, amount ->
                                if (grab == null) return@detectDragGesturesAfterLongPress
                                change.consume()
                                fingerY += amount.y
                                moveTo()
                            },
                            onDragEnd = { drop() },
                            onDragCancel = { drop() },
                        )
                    },
            ) {
                val line = MaterialTheme.colorScheme.outlineVariant
                val accent = MaterialTheme.colorScheme.primary
                Canvas(Modifier.fillMaxSize()) {
                    for (h in 0..24) drawLine(line, Offset(laneLeft - 6.dp.toPx(), yOf(h * 60)), Offset(size.width, yOf(h * 60)), 1.dp.toPx())
                    if (isToday) {
                        val y = yOf(minute)
                        drawLine(accent, Offset(laneLeft, y), Offset(size.width, y), 2.dp.toPx())
                        drawCircle(accent, 4.dp.toPx(), Offset(laneLeft, y))
                    }
                }
                for (h in 0..23) {
                    Text("%02d".format(h), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.offset { IntOffset(16.dp.roundToPx(), (yOf(h * 60) - 8.dp.toPx()).roundToInt()) })
                }
                for (p in placed) {
                    val held = grab?.uid == p.item.uid
                    EventBlock(p, held, past = isToday && p.item.end <= minute)
                }
                draft?.let { start ->
                    DraftBlock(start, laneLeft, yOf(start), laneW, hourPx) { typed ->
                        draft = null
                        val parsed = EventText.parse(typed, start) ?: return@DraftBlock
                        val uid = UUID.randomUUID().toString().replace("-", "")
                        val at = System.currentTimeMillis() / 1000.0
                        edit { addEvent(parsed.start, parsed.end, parsed.title, day, uid, at) }
                    }
                }
            }
        }
    }

    }
    agenda.events.firstOrNull { Py.string(it["uid"]) == opened }?.let { e ->
        androidx.compose.runtime.key(opened) { EventSheet(e, day, onEdit) { opened = null } }
    }
    (events + allDay).firstOrNull { readOnly(it) && Py.string(it["uid"]) == opened }?.let { e ->
        androidx.compose.runtime.key(opened) { OutsideSheet(e, day) { opened = null } }
    }
}

@Composable
private fun EventBlock(p: Placed, held: Boolean, past: Boolean) {
    val density = LocalDensity.current
    val shape = RoundedCornerShape(8.dp)
    val e = p.item.event
    val own = colourOf(e)
    val bar = own ?: MaterialTheme.colorScheme.primary
    val fill = own?.copy(alpha = 0.22f)?.compositeOver(MaterialTheme.colorScheme.surface) ?: MaterialTheme.colorScheme.primaryContainer
    val ink = if (own != null) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.onPrimaryContainer
    with(density) {
        Box(
            Modifier.offset { IntOffset(p.x.roundToInt(), p.y.roundToInt()) }.size(p.w.toDp(), p.h.toDp())
                .zIndex(if (held) 1f else 0f)
                .then(if (held) Modifier.shadow(8.dp, shape) else Modifier)
                .alpha(if (past && !held) 0.55f else 1f)
                .clip(shape).background(fill),
        ) {
            Box(Modifier.width(3.dp).height(p.h.toDp()).background(bar))
            Column(Modifier.padding(start = 9.dp, end = 6.dp, top = 3.dp)) {
                val tall = p.h >= 40.dp.toPx()
                Text(Py.string(e["title"]) ?: "", style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.SemiBold,
                    color = ink, maxLines = if (p.h >= 60.dp.toPx()) 2 else 1, overflow = TextOverflow.Ellipsis)
                if (tall || held) {
                    val place = Py.string(e["location"])?.trim().orEmpty()
                    val time = "${hhmm(p.item.start.toLong())}–${hhmm(p.item.end.toLong())}"
                    Text(listOf(time, place).filter { it.isNotEmpty() }.joinToString(" · "), style = MaterialTheme.typography.bodySmall,
                        color = ink.copy(alpha = 0.8f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
    }
}

/** Other calendars' all-day events, over the hours: three at most, then how many more. */
@Composable
private fun AllDayRow(events: List<JsonObject>, onOpen: (JsonObject) -> Unit) {
    var all by remember { mutableStateOf(false) }
    val shown = if (all || events.size <= 3) events else events.take(2)
    Column(Modifier.fillMaxWidth().padding(start = LABELS, end = 12.dp, bottom = 4.dp)) {
        for (e in shown) {
            val colour = colourOf(e) ?: MaterialTheme.colorScheme.primary
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier.fillMaxWidth().padding(vertical = 2.dp).clip(RoundedCornerShape(6.dp))
                    .background(colour.copy(alpha = 0.22f).compositeOver(MaterialTheme.colorScheme.surface))
                    .clickable { onOpen(e) },
            ) {
                Box(Modifier.width(3.dp).height(26.dp).background(colour))
                Text(Py.string(e["title"]) ?: "", style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.Medium,
                    maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(horizontal = 8.dp))
            }
        }
        if (shown.size < events.size) Text("+${events.size - shown.size} more", style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.clip(RoundedCornerShape(6.dp)).clickable { all = true }.padding(6.dp))
    }
}

/** A new event where the free half hour was tapped: its title typed in place. A time typed with it wins. */
@Composable
private fun DraftBlock(start: Int, x: Float, y: Float, w: Float, h: Float, onCommit: (String) -> Unit) {
    val density = LocalDensity.current
    val shape = RoundedCornerShape(8.dp)
    with(density) {
        Column(
            Modifier.offset { IntOffset(x.roundToInt(), y.roundToInt() + 1) }.size((w - 3).toDp(), (h - 2).toDp()).zIndex(2f)
                .clip(shape).background(MaterialTheme.colorScheme.surface)
                .border(1.5.dp, MaterialTheme.colorScheme.primary, shape).padding(horizontal = 10.dp, vertical = 4.dp),
        ) {
            Text("${hhmm(start.toLong())}–${hhmm(minOf(start + 60, DAY).toLong())}", style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.primary)
            LineField("", Modifier.fillMaxWidth(), editing = true, placeholder = "New event", onCommit = onCommit)
        }
    }
}
