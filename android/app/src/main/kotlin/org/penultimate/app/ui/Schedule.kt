package org.penultimate.app.ui

import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TimePicker
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.material3.rememberTimePickerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.json.Py
import org.penultimate.format.model.Agenda
import java.time.LocalDate

private const val DAY = 24 * 60

/** Other calendars' events on a day, shaped as the agenda's own and marked read-only (data/OutsideCalendars). */
internal val LocalOutside = androidx.compose.runtime.staticCompositionLocalOf<(LocalDate) -> List<JsonObject>> { { emptyList() } }

/** From another calendar: shown and opened, never changed here. */
internal fun readOnly(e: JsonObject) = e["read_only"] != null
internal fun allDayOf(e: JsonObject) = (e["all_day"] as? kotlinx.serialization.json.JsonPrimitive)?.content == "true"

/** An event's colour: its calendar's, or null for the notebook's own (the accent). */
internal fun colourOf(e: JsonObject): androidx.compose.ui.graphics.Color? =
    Py.string(e["colour"])?.takeIf { it.length == 7 && it.startsWith("#") }?.let {
        androidx.compose.ui.graphics.Color(0xFF000000.toInt() or it.substring(1).toInt(16))
    }

/** The day's timed events, the notebook's own and other calendars', by start. */
@Composable
internal fun timedOn(agenda: Agenda, day: LocalDate): List<JsonObject> =
    (agenda.eventsOn(day) + LocalOutside.current(day).filter { !allDayOf(it) }).sortedBy(::startOf)

internal fun hhmm(minutes: Long): String = minOf(DAY.toLong(), maxOf(0L, minutes)).let { "%02d:%02d".format(it / 60, it % 60) }

internal fun startOf(e: JsonObject) = Py.toInt(e["start"]) ?: 0L
internal fun endOf(e: JsonObject) = Py.toInt(e["end"]) ?: 0L
private fun repeatOf(e: JsonObject) = Py.string(e["repeat"]).takeIf { it in Agenda.REPEATS } ?: ""
private fun everyOf(e: JsonObject) = maxOf(1L, Py.toInt(e["every"]) ?: 1L).toInt()

/** "Every week", "Every 2 months"; "" when it does not repeat (`Event.repeat_words`). */
internal fun repeatWords(e: JsonObject): String {
    val repeat = repeatOf(e).ifEmpty { return "" }
    val every = everyOf(e)
    return if (every == 1) "Every $repeat" else "Every $every ${repeat}s"
}

/**
 * Today's schedule at a glance on Home: what is on now and what comes next.
 * The whole of it opens the day (where events are added and changed).
 */
@Composable
internal fun ScheduleGlance(events: List<JsonObject>, onOpen: () -> Unit) {
    val minute = minuteNow()
    val ahead = events.filter { endOf(it) > minute }
    val rows = ahead.take(3)
    val later = ahead.size - rows.size
    Column(Modifier.fillMaxWidth().padding(top = 4.dp).clip(RoundedCornerShape(12.dp)).clickable(onClick = onOpen).padding(vertical = 4.dp)) {
        for (e in rows) Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(vertical = 5.dp)) {
            val on = startOf(e) <= minute
            Text(if (on) "Now" else hhmm(startOf(e)), fontWeight = FontWeight.Bold, color = colourOf(e) ?: MaterialTheme.colorScheme.primary,
                modifier = Modifier.width(56.dp))
            Column(Modifier.weight(1f)) {
                Text(Py.string(e["title"]) ?: "", fontWeight = FontWeight.Medium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                val under = listOf(if (on) "until ${hhmm(endOf(e))}" else "", Py.string(e["location"])?.trim().orEmpty()).filter { it.isNotEmpty() }
                if (under.isNotEmpty()) Text(under.joinToString(" · "), style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
        }
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(vertical = 5.dp)) {
            val note = when {
                events.isEmpty() -> "Nothing planned"
                rows.isEmpty() -> "Nothing more today"
                later > 0 -> "$later more later"
                else -> ""
            }
            Text(note, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.weight(1f))
            Text("Schedule ›", style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary)
        }
    }
}

/** Android's clock, open at [minutes] after midnight; [onPick] gets the new time, then it closes. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun TimeDialog(minutes: Int, onDismiss: () -> Unit, onPick: (Int) -> Unit) {
    val state = rememberTimePickerState(minutes / 60, minutes % 60, is24Hour = true)
    AlertDialog(
        onDismissRequest = onDismiss,
        confirmButton = { TextButton(onClick = { onPick(state.hour * 60 + state.minute); onDismiss() }) { Text("OK") } },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
        text = { TimePicker(state) },
    )
}

/** An event's details, as the desktop's details card has them, plus its times. */
@OptIn(ExperimentalMaterial3Api::class, androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
internal fun EventSheet(event: JsonObject, day: LocalDate, onEdit: (AgendaEdit) -> Unit, onDismiss: () -> Unit) {
    val uid = Py.string(event["uid"]) ?: return
    val oldTitle = Py.string(event["title"]) ?: ""
    var title by remember { mutableStateOf(oldTitle) }
    var start by remember { mutableIntStateOf(startOf(event).toInt()) }
    var end by remember { mutableIntStateOf(endOf(event).toInt()) }
    var location by remember { mutableStateOf(Py.string(event["location"]) ?: "") }
    var notes by remember { mutableStateOf(Py.string(event["notes"]) ?: "") }
    var repeat by remember { mutableStateOf(repeatOf(event)) }
    var every by remember { mutableIntStateOf(everyOf(event)) }
    var picking by remember { mutableStateOf<String?>(null) }
    var deleting by remember { mutableStateOf(false) }
    val context = LocalContext.current
    val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = true)

    fun save() {
        val changes = mapOf<String, JsonElement>(
            "title" to Py.str(title.split(Regex("\\s+")).filter { it.isNotEmpty() }.joinToString(" ").ifEmpty { oldTitle }),
            "start" to Py.int(start.toLong()),
            "end" to Py.int((if (end > start) end else minOf(start + 60, DAY)).toLong()),
            "location" to Py.str(location.trim()),
            "notes" to Py.str(notes.trim()),
            "repeat" to Py.str(repeat),
            "every" to Py.int(if (repeat.isEmpty()) 1L else every.toLong()),
        )
        val at = System.currentTimeMillis() / 1000.0
        onEdit { updateEvent(uid, at, changes) }
        onDismiss()
    }

    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = sheet) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(start = 24.dp, end = 24.dp, bottom = 32.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(dayTitle(day, LocalDate.now()), style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
            OutlinedTextField(title, { title = it.replace('\n', ' ') }, label = { Text("Title") }, singleLine = true,
                keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences), modifier = Modifier.fillMaxWidth())
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = { picking = "start" }) { Text(hhmm(start.toLong())) }
                Text("to", color = MaterialTheme.colorScheme.onSurfaceVariant)
                OutlinedButton(onClick = { picking = "end" }) { Text(hhmm(end.toLong())) }
            }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(location, { location = it.replace('\n', ' ') }, label = { Text("Where") }, singleLine = true,
                    placeholder = { Text("A place or an address") }, modifier = Modifier.weight(1f))
                TextButton(onClick = { openMaps(context, location.trim()) }, enabled = location.isNotBlank()) { Text("Maps") }
            }
            OutlinedTextField(notes, { notes = it }, label = { Text("Notes") }, placeholder = { Text("Anything to remember") },
                minLines = 3, keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences),
                modifier = Modifier.fillMaxWidth())
            Label("Repeat")
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                for ((label, value) in listOf("Never" to "", "Daily" to "day", "Weekly" to "week", "Monthly" to "month", "Yearly" to "year")) {
                    FilterChip(selected = repeat == value, onClick = { repeat = value }, label = { Text(label) })
                }
            }
            // How many of them from one time to the next: "every 2 weeks".
            if (repeat.isNotEmpty()) Row(verticalAlignment = Alignment.CenterVertically) {
                Text("Every", modifier = Modifier.padding(end = 4.dp))
                TextButton(onClick = { every = maxOf(1, every - 1) }, enabled = every > 1) { Text("−") }
                Text("$every", fontWeight = FontWeight.SemiBold)
                TextButton(onClick = { every = minOf(99, every + 1) }, enabled = every < 99) { Text("+") }
                Text(if (every > 1) "${repeat}s" else repeat)
            }
            Spacer(Modifier.size(4.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = {
                    if (repeatOf(event).isNotEmpty()) deleting = true
                    else { onEdit { removeEvent(uid) }; onDismiss() }
                }) { Text("Delete", color = MaterialTheme.colorScheme.error) }
                Spacer(Modifier.weight(1f))
                TextButton(onClick = onDismiss) { Text("Cancel") }
                Button(onClick = ::save) { Text("Save") }
            }
        }
    }

    picking?.let { which ->
        val minutes = if (which == "start") start else minOf(end, DAY - 1)
        TimeDialog(minutes, onDismiss = { picking = null }) { picked ->
            if (which == "start") {
                // The event keeps its length when its start moves.
                end = minOf(picked + maxOf(end - start, 15), DAY)
                start = picked
            } else end = picked
        }
    }

    if (deleting) AlertDialog(
        onDismissRequest = { deleting = false },
        title = { Text("Delete a repeating event") },
        text = { Text("“$oldTitle” repeats ${repeatWords(event).lowercase()}.") },
        confirmButton = {
            TextButton(onClick = {
                val at = System.currentTimeMillis() / 1000.0
                onEdit { skipDay(uid, day, at) }
                deleting = false
                onDismiss()
            }) { Text(if (day == LocalDate.now()) "Only today" else "Only this one") }
        },
        dismissButton = {
            TextButton(onClick = { onEdit { removeEvent(uid) }; deleting = false; onDismiss() }) { Text("Every time") }
        },
    )
}

/** Another calendar's event: what it says, to read. It can't be changed here. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun OutsideSheet(event: JsonObject, day: LocalDate, onDismiss: () -> Unit) {
    val context = LocalContext.current
    val place = Py.string(event["location"]).orEmpty()
    val notes = Py.string(event["notes"]).orEmpty()
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(start = 24.dp, end = 24.dp, bottom = 32.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)) {
            val time = if (allDayOf(event)) "All day" else "${hhmm(startOf(event))}–${hhmm(endOf(event))}"
            Text("${dayTitle(day, LocalDate.now())}, $time", style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Text(Py.string(event["title"]) ?: "", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Box(Modifier.size(10.dp).clip(androidx.compose.foundation.shape.CircleShape)
                    .then(Modifier.background(colourOf(event) ?: MaterialTheme.colorScheme.primary)))
                Text(Py.string(event["calendar_name"]).orEmpty().ifEmpty { "Other calendar" }, style = MaterialTheme.typography.bodyMedium)
            }
            if (place.isNotEmpty()) Row(verticalAlignment = Alignment.CenterVertically) {
                Text(place, modifier = Modifier.weight(1f))
                TextButton(onClick = { openMaps(context, place) }) { Text("Maps") }
            }
            if (notes.isNotEmpty()) androidx.compose.foundation.text.selection.SelectionContainer { Text(notes, style = MaterialTheme.typography.bodyMedium) }
            Text("From another calendar: change it there.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Row { Spacer(Modifier.weight(1f)); Button(onClick = onDismiss) { Text("Close") } }
        }
    }
}

/** The phone's maps app, or Google Maps in the browser as the desktop opens it. */
private fun openMaps(context: android.content.Context, place: String) {
    if (place.isEmpty()) return
    val geo = Intent(Intent.ACTION_VIEW, Uri.parse("geo:0,0?q=" + Uri.encode(place)))
    try {
        context.startActivity(geo)
    } catch (_: ActivityNotFoundException) {
        context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("https://www.google.com/maps/search/?api=1&query=" + Uri.encode(place))))
    }
}
