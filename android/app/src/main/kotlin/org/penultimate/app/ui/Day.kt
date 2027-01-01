package org.penultimate.app.ui

import androidx.activity.compose.BackHandler
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.spring
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectDragGesturesAfterLongPress
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.scrollBy
import androidx.compose.foundation.layout.Arrangement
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
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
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
import androidx.compose.ui.unit.sp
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
import java.time.temporal.IsoFields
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
private val WEEK_LABELS = 34.dp
private val WEEK_RIGHT = 6.dp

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
private val DAY_MONTH = DateTimeFormatter.ofPattern("d MMMM", Locale.UK)
private val SHORT_DAY = DateTimeFormatter.ofPattern("EEE", Locale.UK)

internal fun dayTitle(day: LocalDate, today: LocalDate): String = when (ChronoUnit.DAYS.between(today, day)) {
    0L -> "Today"
    1L -> "Tomorrow"
    in 2L..6L -> day.format(WEEKDAY)
    else -> day.format(DATE)
}

private fun mondayOf(day: LocalDate): LocalDate = day.minusDays(day.dayOfWeek.value - 1L)

internal fun weekTitle(monday: LocalDate, today: LocalDate): String = when (ChronoUnit.WEEKS.between(mondayOf(today), monday)) {
    0L -> "This week"
    1L -> "Next week"
    else -> "Week ${monday.get(IsoFields.WEEK_OF_WEEK_BASED_YEAR)}"
}

/** "4 – 10 January", with the year when it isn't this one. */
internal fun weekDates(monday: LocalDate, today: LocalDate): String {
    val last = monday.plusDays(6)
    val from = if (monday.month == last.month) "${monday.dayOfMonth}" else monday.format(DAY_MONTH)
    return "$from – ${last.format(DAY_MONTH)}" + if (last.year != today.year) " ${last.year}" else ""
}

/**
 * The schedule a day or a week at a time: the hours down the side, each event
 * where it falls, a line at now. Tap a free half hour to add an event there,
 * tap an event for its details, hold one to move it or its lower edge to
 * change its length; swipe for what is ahead. A day's name over the week opens
 * that day, and going back from it returns to the week.
 */
@Composable
internal fun DayScreen(agenda: Agenda, first: LocalDate, onEdit: (AgendaEdit) -> Unit, onBack: () -> Unit,
                       startWithWeek: Boolean = false, onWeek: (Boolean) -> Unit = {}) {
    val today = LocalDate.now()
    val monday = mondayOf(today)
    val lastDay = today.plusDays(DAYS_AHEAD - 1L)
    var week by rememberSaveable { mutableStateOf(startWithWeek) }
    var fromWeek by rememberSaveable { mutableStateOf(false) }
    // The day a change of view keeps to.
    var anchor by rememberSaveable { mutableLongStateOf(first.toEpochDay()) }
    fun weekOf(day: LocalDate) = ChronoUnit.WEEKS.between(monday, mondayOf(day)).toInt()
    val pages = if (week) weekOf(lastDay) + 1 else DAYS_AHEAD
    val pager = key(week) {
        val day = LocalDate.ofEpochDay(anchor)
        val page = if (week) weekOf(day) else ChronoUnit.DAYS.between(today, day).toInt()
        rememberPagerState(page.coerceIn(0, pages - 1)) { pages }
    }
    val scope = rememberCoroutineScope()
    val shown = if (week) monday.plusWeeks(pager.currentPage.toLong()) else today.plusDays(pager.currentPage.toLong())

    fun show(day: LocalDate, asWeek: Boolean) {
        anchor = day.toEpochDay()
        week = asWeek
        fromWeek = false
    }
    fun choose(asWeek: Boolean) {
        if (asWeek == week) return
        val kept = LocalDate.ofEpochDay(anchor)
        show(if (week && mondayOf(kept) == shown) kept else maxOf(shown, today), asWeek)
        onWeek(asWeek)
    }
    BackHandler(enabled = fromWeek) { show(shown, true) }

    Column(Modifier.fillMaxSize().safeDrawingPadding()) {
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(start = 16.dp, end = 8.dp, top = 12.dp)) {
            BackButton({ if (fromWeek) show(shown, true) else onBack() })
            Spacer(Modifier.weight(1f))
            if (pager.currentPage > 1) TextButton(onClick = { scope.launch { pager.animateScrollToPage(0) } }) { Text("Today") }
            TextButton(onClick = { scope.launch { pager.animateScrollToPage(pager.currentPage - 1) } }, enabled = pager.currentPage > 0) {
                Text("‹", style = MaterialTheme.typography.titleLarge)
            }
            TextButton(onClick = { scope.launch { pager.animateScrollToPage(pager.currentPage + 1) } }, enabled = pager.currentPage < pages - 1) {
                Text("›", style = MaterialTheme.typography.titleLarge)
            }
        }
        Column(Modifier.padding(horizontal = 20.dp).padding(top = 8.dp)) {
            val title = if (week) weekTitle(shown, today) else dayTitle(shown, today)
            val date = if (week) weekDates(shown, today) else shown.format(DATE)
            Text(title, style = MaterialTheme.typography.headlineLarge, fontWeight = FontWeight.Bold)
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(if (date == title) "" else date, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.weight(1f))
                FilterChip(selected = !week, onClick = { choose(false) }, label = { Text("Day") })
                FilterChip(selected = week, onClick = { choose(true) }, label = { Text("Week") })
            }
        }
        AnimatedContent(
            week to pager, Modifier.weight(1f),
            transitionSpec = { fadeIn(spring(stiffness = Spring.StiffnessMediumLow)).togetherWith(fadeOut(spring(stiffness = Spring.StiffnessMedium))) },
            contentKey = { it.first }, label = "schedule",
        ) { (byWeek, state) ->
            HorizontalPager(state, Modifier.fillMaxSize(), key = { it }) { page ->
                val days = remember(byWeek, page, today) {
                    if (byWeek) List(7) { monday.plusDays(page * 7L + it) } else listOf(today.plusDays(page.toLong()))
                }
                HourGrid(agenda, days, today, onEdit, onDay = { show(it, false); fromWeek = true })
            }
        }
    }
}

private class Item(val event: JsonObject, val uid: String, val start: Int, val end: Int)
private class Placed(val item: Item, val day: LocalDate, val x: Float, val y: Float, val w: Float, val h: Float) {
    fun contains(p: Offset) = p.x in x..(x + w) && p.y in y..(y + h)
}
/** A held event: what it was, and whether the drag moves it or stretches its end. */
private class Grab(val uid: String, val day: LocalDate, val stretch: Boolean, val start: Int, val end: Int, val pressY: Float)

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

/** The hours of [days], a column each: one day, or a week's seven. Days gone by are only looked at. */
@Composable
private fun HourGrid(agenda: Agenda, days: List<LocalDate>, today: LocalDate, onEdit: (AgendaEdit) -> Unit, onDay: (LocalDate) -> Unit) {
    val week = days.size > 1
    val density = LocalDensity.current
    val hourPx = with(density) { HOUR.toPx() }
    val padPx = with(density) { PAD.toPx() }
    val laneLeft = with(density) { (if (week) WEEK_LABELS else LABELS).toPx() }
    val rightPx = with(density) { (if (week) WEEK_RIGHT else 12.dp).toPx() }
    val timed = days.map { timedOn(agenda, it) }
    val allDay = days.map { LocalOutside.current(it).filter(::allDayOf) }
    val minute = minuteNow()
    fun yOf(m: Int) = padPx + m / 60f * hourPx

    // Opens an hour before now, or at the first event (8:00 at the latest).
    val opening = if (today in days) minute / 60 - 1 else minOf(8, (timed.flatten().minOfOrNull(::startOf)?.toInt() ?: 480) / 60)
    val scroll = rememberScrollState((opening.coerceIn(0, 23) * hourPx).roundToInt())
    var opened by remember { mutableStateOf<Pair<String?, LocalDate>?>(null) }
    var draft by remember { mutableStateOf<Pair<LocalDate, Int>?>(null) }
    var grab by remember { mutableStateOf<Grab?>(null) }
    var span by remember { mutableStateOf<Pair<Int, Int>?>(null) }
    var fingerY by remember { mutableFloatStateOf(0f) }
    var viewport by remember { mutableIntStateOf(0) }
    var heldTap by remember { mutableStateOf(false) }
    val haptics = LocalHapticFeedback.current
    val focus = LocalFocusManager.current
    val edit by rememberUpdatedState(onEdit)

    Column(Modifier.fillMaxSize()) {
    if (week) WeekHead(days, today, allDay, onDay) { e, day -> opened = Py.string(e["uid"]) to day }
    else if (allDay[0].isNotEmpty()) AllDayRow(allDay[0]) { opened = Py.string(it["uid"]) to days[0] }
    BoxWithConstraints(Modifier.fillMaxSize().onSizeChanged { viewport = it.height }) {
        val widthPx = constraints.maxWidth.toFloat()
        val columnW = (widthPx - laneLeft - rightPx) / days.size
        val laneW = columnW - if (week) with(density) { 2.dp.toPx() } else 0f
        val minH = with(density) { 22.dp.toPx() }
        val placed = days.flatMapIndexed { column, day ->
            val items = timed[column].map { e ->
                val uid = Py.string(e["uid"]) ?: ""
                val held = grab?.takeIf { it.uid == uid }?.let { span }
                Item(e, uid, held?.first ?: startOf(e).toInt(), held?.second ?: endOf(e).toInt().coerceAtMost(DAY))
            }
            lanes(items).map { (item, lane, count) ->
                val w = laneW / count
                val top = yOf(item.start)
                Placed(item, day, laneLeft + column * columnW + lane * w, top + 1, w - 3, maxOf(minH, yOf(item.end) - top - 2))
            }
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
            val start = draft?.second ?: return@LaunchedEffect
            val bottom = (yOf(start) + hourPx + padPx).roundToInt()
            if (bottom > scroll.value + viewport) scroll.animateScrollTo(bottom - viewport)
        }
        Box(Modifier.fillMaxWidth().verticalScroll(scroll)) {
            Box(
                Modifier.fillMaxWidth().height(PAD * 2 + HOUR * 24)
                    .pointerInput(days, widthPx) {
                        detectTapGestures(onPress = { heldTap = false }) { at ->
                            if (heldTap) return@detectTapGestures
                            if (draft != null) { focus.clearFocus(); return@detectTapGestures }
                            val hit = placedNow.lastOrNull { it.contains(at) }
                            if (hit != null) {
                                if (hit.day >= today || readOnly(hit.item.event)) opened = hit.item.uid to hit.day
                            } else if (at.x >= laneLeft) {
                                val day = days[((at.x - laneLeft) / columnW).toInt().coerceAtMost(days.lastIndex)]
                                val half = ((at.y - padPx) / hourPx * 2).toInt().coerceIn(0, 47)
                                if (day >= today) draft = day to half * 30
                            }
                        }
                    }
                    .pointerInput(days, widthPx) {
                        detectDragGesturesAfterLongPress(
                            onDragStart = { at ->
                                heldTap = true
                                val hit = placedNow.lastOrNull { it.contains(at) } ?: return@detectDragGesturesAfterLongPress
                                if (readOnly(hit.item.event)) { opened = hit.item.uid to hit.day; return@detectDragGesturesAfterLongPress }
                                if (hit.day < today) return@detectDragGesturesAfterLongPress
                                val edge = minOf(20.dp.toPx(), hit.h / 3)
                                haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                                fingerY = at.y - scroll.value
                                grab = Grab(hit.item.uid, hit.day, at.y >= hit.y + hit.h - edge, hit.item.start, hit.item.end, at.y)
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
                val now = days.indexOf(today)
                Canvas(Modifier.fillMaxSize()) {
                    if (week) {
                        if (now >= 0) drawRect(accent.copy(alpha = 0.07f), Offset(laneLeft + now * columnW, padPx), Size(columnW, hourPx * 24))
                        for (i in 1..days.lastIndex) (laneLeft + i * columnW).let { x -> drawLine(line.copy(alpha = 0.5f), Offset(x, padPx), Offset(x, yOf(DAY)), 1.dp.toPx()) }
                    }
                    for (h in 0..24) drawLine(line, Offset(laneLeft - 6.dp.toPx(), yOf(h * 60)), Offset(size.width, yOf(h * 60)), 1.dp.toPx())
                    if (now >= 0) {
                        val y = yOf(minute)
                        val x = laneLeft + now * columnW
                        drawLine(accent, Offset(x, y), Offset(if (week) x + columnW else size.width, y), 2.dp.toPx())
                        drawCircle(accent, 4.dp.toPx(), Offset(x, y))
                    }
                }
                for (h in 0..23) {
                    Text("%02d".format(h), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.offset { IntOffset((if (week) 10.dp else 16.dp).roundToPx(), (yOf(h * 60) - 8.dp.toPx()).roundToInt()) })
                }
                for (p in placed) {
                    val held = grab?.let { it.uid == p.item.uid && it.day == p.day } == true
                    EventBlock(p, held, past = p.day < today || p.day == today && p.item.end <= minute, narrow = week)
                }
                draft?.let { (day, start) ->
                    // A day of the week is too narrow to type in: the box runs on over the days beside it.
                    val w = if (week) with(density) { 184.dp.toPx() } else laneW
                    val x = minOf(laneLeft + days.indexOf(day) * columnW, widthPx - rightPx - w)
                    DraftBlock(start, if (week) day.format(SHORT_DAY) + " " else "", x, yOf(start), w, hourPx) { typed ->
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
    opened?.let { (uid, day) ->
        key(uid, day) {
            val own = agenda.events.firstOrNull { Py.string(it["uid"]) == uid }
            val other = LocalOutside.current(day).firstOrNull { Py.string(it["uid"]) == uid }
            if (own != null) EventSheet(own, day, onEdit) { opened = null }
            else if (other != null) OutsideSheet(other, day) { opened = null }
        }
    }
}

/** The days over the week's columns, each with its all-day events: two at most, then how many more. */
@Composable
private fun WeekHead(days: List<LocalDate>, today: LocalDate, allDay: List<List<JsonObject>>, onDay: (LocalDate) -> Unit, onOpen: (JsonObject, LocalDate) -> Unit) {
    var all by remember { mutableStateOf(false) }
    Row(Modifier.fillMaxWidth().padding(start = WEEK_LABELS, end = WEEK_RIGHT, bottom = 4.dp)) {
        days.forEachIndexed { i, day ->
            Column(Modifier.weight(1f).alpha(if (day < today) 0.5f else 1f), horizontalAlignment = Alignment.CenterHorizontally) {
                val ink = if (day == today) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface
                Column(
                    Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp))
                        .clickable(enabled = day >= today, onClickLabel = "Show this day") { onDay(day) }.padding(vertical = 5.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                ) {
                    Text(day.format(SHORT_DAY), style = MaterialTheme.typography.labelMedium,
                        color = if (day == today) ink else MaterialTheme.colorScheme.onSurfaceVariant)
                    Text("${day.dayOfMonth}", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold, color = ink)
                }
                val events = allDay[i]
                val shown = if (all || events.size <= 2) events else events.take(1)
                for (e in shown) {
                    val colour = colourOf(e) ?: MaterialTheme.colorScheme.primary
                    Text(Py.string(e["title"]) ?: "", style = MaterialTheme.typography.labelSmall.copy(letterSpacing = 0.sp), maxLines = 1, softWrap = false, overflow = TextOverflow.Clip,
                        modifier = Modifier.fillMaxWidth().padding(end = 2.dp, bottom = 2.dp).clip(RoundedCornerShape(4.dp))
                            .background(colour.copy(alpha = 0.3f).compositeOver(MaterialTheme.colorScheme.surface))
                            .clickable { onOpen(e, day) }.padding(horizontal = 4.dp, vertical = 3.dp))
                }
                if (shown.size < events.size) Text("+${events.size - shown.size}", style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.clip(RoundedCornerShape(4.dp)).clickable { all = true }.padding(horizontal = 8.dp, vertical = 3.dp))
            }
        }
    }
}

@Composable
private fun EventBlock(p: Placed, held: Boolean, past: Boolean, narrow: Boolean) {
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
            // A week's columns have room for the title only, over as many lines as fit; the hours say when.
            if (narrow) {
                val style = MaterialTheme.typography.labelSmall.copy(letterSpacing = 0.sp)
                Text(Py.string(e["title"]) ?: "", style = style, fontWeight = FontWeight.SemiBold, color = ink, overflow = TextOverflow.Clip,
                    maxLines = ((p.h - 6.dp.toPx()) / style.lineHeight.toPx()).toInt().coerceAtLeast(1),
                    modifier = Modifier.padding(start = 5.dp, top = 3.dp))
            } else Column(Modifier.padding(start = 9.dp, end = 6.dp, top = 3.dp)) {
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
private fun DraftBlock(start: Int, day: String, x: Float, y: Float, w: Float, h: Float, onCommit: (String) -> Unit) {
    val density = LocalDensity.current
    val shape = RoundedCornerShape(8.dp)
    with(density) {
        Column(
            Modifier.offset { IntOffset(x.roundToInt(), y.roundToInt() + 1) }.size((w - 3).toDp(), (h - 2).toDp()).zIndex(2f)
                .clip(shape).background(MaterialTheme.colorScheme.surface)
                .border(1.5.dp, MaterialTheme.colorScheme.primary, shape).padding(horizontal = 10.dp, vertical = 4.dp),
        ) {
            Text("$day${hhmm(start.toLong())}–${hhmm(minOf(start + 60, DAY).toLong())}", style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.primary)
            LineField("", Modifier.fillMaxWidth(), editing = true, placeholder = "New event", onCommit = onCommit)
        }
    }
}
