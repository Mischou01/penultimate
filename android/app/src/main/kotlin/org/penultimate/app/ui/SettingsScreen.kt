package org.penultimate.app.ui

import android.content.Intent
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.foundation.layout.Spacer
import androidx.compose.material3.AlertDialog
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import org.penultimate.app.data.NotebookStore
import org.penultimate.app.data.OutsideCalendars
import org.penultimate.app.data.Reminders
import org.penultimate.app.data.Settings
import org.penultimate.app.data.Sync
import org.penultimate.render.Accent

/**
 * Settings (design §5.9), the rows that exist so far: the notebook and where
 * it syncs, when it syncs, theme, accent and About.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun SettingsScreen(sync: Sync, store: NotebookStore, notebook: String, onSyncSheet: () -> Unit, onDeleted: () -> Unit, onBack: () -> Unit) {
    val settings = Settings.get(LocalContext.current)
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).safeDrawingPadding()
            .padding(horizontal = 16.dp).padding(bottom = 24.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        BackButton(onBack, Modifier.padding(top = 12.dp))
        Text("Settings", style = MaterialTheme.typography.headlineLarge, fontWeight = FontWeight.Bold,
            modifier = Modifier.padding(horizontal = 4.dp))

        Card {
            Heading("Notebook")
            Text(notebook, fontWeight = FontWeight.Medium)
            SyncStatus(sync, onSyncSheet)
            Row(Modifier.padding(top = 4.dp)) {
                TextButton(onClick = onSyncSheet) { Text(if (sync.source == null) "Connect a drive or folder" else "Where it syncs") }
                if (sync.source != null) TextButton(onClick = { sync.unlink() }) { Text("Stop syncing") }
            }
            if (sync.source != null) Hint(STOP_HINT)
            TextButton(onClick = onDeleted, modifier = Modifier.padding(top = 4.dp)) { Text("Recently deleted") }
        }

        Card {
            Heading("Sync")
            Choices(
                listOf("Automatically" to Settings.AUTO, "Opening and closing" to Settings.OPEN, "Only by hand" to Settings.HAND),
                settings.syncWhen,
            ) { settings.updateSync(`when` = it); sync.settingsChanged() }
            Hint(when (settings.syncWhen) {
                Settings.AUTO -> "At the interval below, counted from the last sync even while you're in other apps; half a minute after a change made here; and while the app is closed, every ${minutes(Settings.closedInterval(settings.interval))}."
                Settings.OPEN -> "When you come back to the app after a couple of minutes away, half a minute after a change made here, and on leaving if a change hasn't gone out yet."
                else -> "Only when you pull down on Home or tap Sync now."
            })
            if (settings.syncWhen == Settings.AUTO) {
                Label("Every")
                Choices(Settings.INTERVALS.map { minutes(it) to it }, settings.interval) {
                    settings.updateSync(minutes = it); sync.settingsChanged()
                }
            }
            if (settings.syncWhen != Settings.HAND && !sync.onPhone) Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 8.dp)) {
                Column(Modifier.weight(1f)) {
                    Text("Wi-Fi only")
                    Hint("On mobile data, wait for Wi-Fi. Syncing by hand still works.")
                }
                Switch(settings.wifiOnly, { settings.updateSync(wifi = it); sync.settingsChanged() })
            }
        }

        CalendarsCard(sync, store)

        NotificationsCard(settings)

        Card {
            Heading("Writing")
            Label("Finger drawing")
            Choices(listOf("In Mark up" to true, "Never" to false), settings.fingerDraws, settings::updateFingerDraws)
            Hint(if (settings.fingerDraws) "One finger draws while marking up, two move the page. Once a stylus touches the page, fingers only move it."
                else "Only a stylus draws. Fingers always move the page.")
        }

        Card {
            Heading("Page history")
            var used by remember { mutableStateOf<Long?>(null) }
            var asking by remember { mutableStateOf(false) }
            LaunchedEffect(settings.keepHistory) { used = withContext(Dispatchers.IO) { sync.historyBytes() } }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text("Keep earlier versions")
                    Hint("Saved on this phone when the app opens, every 15 minutes while you write and before a sync changes a page; kept for a week. Each page's clock button lists them.")
                }
                Switch(settings.keepHistory, settings::updateKeepHistory)
            }
            used?.takeIf { it > 0 }?.let { bytes ->
                Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 4.dp)) {
                    Hint("Takes ${"%.1f".format(bytes / 1048576.0)} MB on this phone.")
                    Spacer(Modifier.weight(1f))
                    TextButton(onClick = { asking = true }) { Text("Clear") }
                }
            }
            if (asking) AlertDialog(
                onDismissRequest = { asking = false },
                title = { Text("Clear page history?") },
                text = { Text("Every earlier version saved on this phone goes. The pages themselves and your computer's history stay as they are.") },
                confirmButton = { TextButton(onClick = { asking = false; sync.clearHistory { used = 0 } }) { Text("Clear") } },
                dismissButton = { TextButton(onClick = { asking = false }) { Text("Cancel") } },
            )
        }

        Card {
            Heading("Theme")
            Choices(listOf("System" to "system", "Light" to "light", "Dark" to "dark"), settings.theme, settings::updateTheme)
            Label("Accent")
            Hint("The same accents as on your computer.")
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(8.dp),
                modifier = Modifier.padding(top = 8.dp)) {
                val dark = isSystemInDarkTheme()
                for ((id, preset) in Accent.PRESETS) {
                    Swatch(preset.first, Color(0xFF000000.toInt() or Accent.derive(id, dark).border), id == settings.accent) {
                        settings.updateAccent(id)
                    }
                }
            }
        }

        Card {
            Heading("About")
            Text("Penultimate for Android", fontWeight = FontWeight.Medium)
            Hint("Free software under the GPL, version 3 or later.")
        }
    }
}

@Composable
private fun Heading(text: String) {
    Text(text, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold, modifier = Modifier.padding(bottom = 6.dp))
}

@Composable
private fun Hint(text: String) {
    Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 4.dp))
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun <T> Choices(options: List<Pair<String, T>>, chosen: T, onChoose: (T) -> Unit) {
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        for ((label, value) in options) FilterChip(selected = value == chosen, onClick = { onChoose(value) }, label = { Text(label) })
    }
}

/** An accent's colour, ringed when it is the chosen one. */
@Composable
private fun Swatch(name: String, colour: Color, chosen: Boolean, onClick: () -> Unit) {
    Column(horizontalAlignment = Alignment.CenterHorizontally, modifier = Modifier.widthIn(min = 48.dp)) {
        Box(
            Modifier.size(40.dp).clip(CircleShape).clickable(onClick = onClick)
                .border(2.dp, if (chosen) MaterialTheme.colorScheme.onSurface else Color.Transparent, CircleShape)
                .padding(5.dp).clip(CircleShape).background(colour)
                .semantics { contentDescription = name; selected = chosen },
        )
        Text(name, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

private fun minutes(m: Int): String {
    fun of(n: Int, unit: String) = if (n == 1) "1 $unit" else "$n ${unit}s"
    return if (m == 0 || m % 60 != 0) "$m min" else if (m % DAY != 0) of(m / 60, "hour") else of(m / DAY, "day")
}

private const val DAY = 24 * 60

private fun leadText(minutes: Int) = if (minutes == 0) "At the start" else minutes(minutes)

/** Any number of minutes, hours or days before an event, open at [current]. */
@OptIn(androidx.compose.material3.ExperimentalMaterial3Api::class)
@Composable
private fun LeadDialog(current: Int, onDismiss: () -> Unit, onPick: (Int) -> Unit) {
    val units = listOf("Minutes" to 1, "Hours" to 60, "Days" to DAY)
    var unit by remember { mutableStateOf(if (current == 0) 1 else units.map { it.second }.last { current % it == 0 }) }
    // Selected, so typing replaces it.
    var number by remember { mutableStateOf("${current / unit}".let { TextFieldValue(it, TextRange(0, it.length)) }) }
    val lead = number.text.toIntOrNull()?.times(unit)?.takeIf { it <= Reminders.MAX_LEAD }
    val focus = remember { FocusRequester() }
    LaunchedEffect(Unit) { focus.requestFocus() }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("How long before") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                OutlinedTextField(number, { if (it.text.length <= 5 && it.text.all { c -> c in '0'..'9' }) number = it },
                    singleLine = true, isError = number.text.isNotEmpty() && lead == null,
                    textStyle = MaterialTheme.typography.headlineMedium.copy(textAlign = TextAlign.Center),
                    supportingText = { Text("Up to ${minutes(Reminders.MAX_LEAD)}. 0 is at the start.") },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                    modifier = Modifier.fillMaxWidth().focusRequester(focus).semantics { contentDescription = "How long" })
                SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth()) {
                    units.forEachIndexed { i, (label, size) ->
                        SegmentedButton(unit == size, { unit = size }, SegmentedButtonDefaults.itemShape(i, units.size), icon = {}) { Text(label) }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = { lead?.let(onPick); onDismiss() }, enabled = lead != null) { Text("OK") } },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
    )
}

/** Notifications before events, about old to-dos and pages with two versions, and the two Android permissions they need, asked for here. */
@Composable
private fun NotificationsCard(settings: Settings) {
    val context = LocalContext.current
    var allowed by remember { mutableStateOf(Reminders.allowed(context)) }
    var onTime by remember { mutableStateOf(Reminders.onTime(context)) }
    // Both can be changed in Android's settings, which come back here.
    LifecycleResumeEffect(Unit) {
        allowed = Reminders.allowed(context)
        onTime = Reminders.onTime(context)
        onPauseOrDispose {}
    }
    val ask = androidx.activity.compose.rememberLauncherForActivityResult(
        androidx.activity.result.contract.ActivityResultContracts.RequestPermission(),
    ) { allowed = Reminders.allowed(context); if (allowed) Reminders.updateSoon(context) }
    fun askIfNeeded(on: Boolean) {
        if (on && !allowed && android.os.Build.VERSION.SDK_INT >= 33) ask.launch(android.Manifest.permission.POST_NOTIFICATIONS)
    }

    Card {
        Heading("Notifications")
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text("Remind me of events")
                Hint("A notification before each event in this notebook's schedule. Events from your other calendars don't get one.")
            }
            Switch(settings.remind, { settings.updateReminders(on = it); askIfNeeded(it) })
        }
        if (settings.remind) {
            var picking by remember { mutableStateOf(false) }
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 8.dp)) {
                Text("How long before", modifier = Modifier.weight(1f))
                androidx.compose.material3.OutlinedButton(onClick = { picking = true }) { Text(leadText(settings.remindLead)) }
            }
            if (picking) LeadDialog(settings.remindLead, onDismiss = { picking = false }) { settings.updateReminders(lead = it) }
        }
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 12.dp)) {
            Column(Modifier.weight(1f)) {
                Text("Remind me of old to-dos")
                Hint("One notification a day while to-dos have been on the list for over a week.")
            }
            Switch(settings.remindTodos, { settings.updateTodoReminders(on = it); askIfNeeded(it) })
        }
        if (settings.remindTodos) {
            var picking by remember { mutableStateOf(false) }
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 8.dp)) {
                Text("Time of day", modifier = Modifier.weight(1f))
                androidx.compose.material3.OutlinedButton(onClick = { picking = true }) { Text(hhmm(settings.remindTodosAt.toLong())) }
            }
            if (picking) TimeDialog(settings.remindTodosAt, onDismiss = { picking = false }) { settings.updateTodoReminders(at = it) }
        }
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 12.dp)) {
            Column(Modifier.weight(1f)) {
                Text("Pages with two versions")
                Hint("When a page was changed on two devices and sync can't put the changes together, so you choose which one to keep.")
            }
            Switch(settings.tellTwoVersions, { settings.updateTellTwoVersions(it); askIfNeeded(it) })
        }
        if (settings.remind || settings.remindTodos || settings.tellTwoVersions) {
            if (!allowed) {
                Hint("Notifications from Penultimate are turned off on this phone, so none of these show.")
                TextButton(onClick = {
                    context.startActivity(Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                        .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, context.packageName))
                }) { Text("Turn on notifications") }
            } else if (!onTime && settings.remind) {
                Hint("Reminders can come up to an hour late until Penultimate may set alarms.")
                TextButton(onClick = {
                    context.startActivity(Intent(android.provider.Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM,
                        android.net.Uri.fromParts("package", context.packageName, null)))
                }) { Text("Allow alarms") }
            }
        }
    }
}

/** Other calendars on Today and the day view: the notebook's, by their links, and this phone's own. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun CalendarsCard(sync: Sync, store: NotebookStore) {
    val context = LocalContext.current
    val calendars = remember { OutsideCalendars.get(context) }
    val version = calendars.version
    val listed = remember(version, calendars.refreshing) { calendars.listed() }
    var granted by remember { mutableStateOf(calendars.canReadPhone()) }
    val phone = remember(version, granted) { calendars.onPhone() }
    var adding by remember { mutableStateOf(false) }
    var pasting by remember { mutableStateOf<String?>(null) }
    var renaming by remember { mutableStateOf<OutsideCalendars.Listed?>(null) }
    var colouring by remember { mutableStateOf<OutsideCalendars.Listed?>(null) }
    var placing by remember { mutableStateOf<OutsideCalendars.Listed?>(null) }
    val notebooks = remember(version) { calendars.notebooks() }
    val ask = androidx.activity.compose.rememberLauncherForActivityResult(
        androidx.activity.result.contract.ActivityResultContracts.RequestPermission(),
    ) { granted = it }

    Card {
        Heading("Calendars")
        Hint("Events from your other calendars on Today and in the day view, beside your own. They're shown, not changed. Each shows in all your notebooks unless you choose some; the list reaches your other devices with your notebooks.")
        for (c in listed) {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 10.dp)) {
                Box(Modifier.size(28.dp).clip(CircleShape).clickable { colouring = c }.padding(6.dp).clip(CircleShape)
                    .background(Color(0xFF000000.toInt() or c.calendar.colour.removePrefix("#").toInt(16)))
                    .semantics { contentDescription = "Colour" })
                Column(Modifier.weight(1f).padding(horizontal = 8.dp)) {
                    Text(c.calendar.name, fontWeight = FontWeight.Medium)
                    Hint(c.status)
                    if (c.calendar.notebooks.isNotEmpty()) {
                        val titles = notebooks.toMap()
                        Hint("Only in " + andList(c.calendar.notebooks.map { titles[it] ?: "a notebook not on this phone" }) + ".")
                    }
                }
                Switch(c.shown, { calendars.setShown(c.calendar.uid, it) })
            }
            FlowRow(Modifier.padding(start = 28.dp)) {
                if (!c.linked) TextButton(onClick = { pasting = c.account }) { Text("Paste link") }
                TextButton(onClick = { placing = c }) { Text("Show in") }
                TextButton(onClick = { renaming = c }) { Text("Rename") }
                TextButton(onClick = { calendars.remove(sync, store, c.account) }) { Text("Remove") }
            }
        }
        Row(Modifier.padding(top = 4.dp)) {
            TextButton(onClick = { adding = true }) { Text("Add calendar") }
            if (listed.any { it.linked }) TextButton(onClick = { calendars.refresh(store, sync, "manual") }, enabled = !calendars.refreshing) {
                Text(if (calendars.refreshing) "Refreshing…" else "Refresh now")
            }
        }

        Label("On this phone")
        if (!granted) {
            Hint("Calendars this phone already syncs, such as Google or DAVx⁵ ones. Only this phone shows them.")
            TextButton(onClick = { ask.launch(android.Manifest.permission.READ_CALENDAR) }) { Text("Show this phone's calendars") }
        } else if (phone.isEmpty()) Hint("This phone has no calendars.")
        else for (c in phone) Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 6.dp)) {
            Box(Modifier.size(12.dp).clip(CircleShape).background(Color(0xFF000000.toInt() or c.colour.removePrefix("#").toInt(16))))
            Column(Modifier.weight(1f).padding(horizontal = 10.dp)) {
                Text(c.name)
                if (c.account.isNotEmpty() && c.account != c.name) Hint(c.account)
            }
            Switch(c.shown, { calendars.setPhoneShown(c.id, it) })
        }
    }

    if (adding) LinkDialog("Add a calendar", withName = true, onDismiss = { adding = false }) { link, name ->
        calendars.add(store, sync, link, name)
    }
    pasting?.let { account ->
        LinkDialog("Paste the calendar's link", withName = false, onDismiss = { pasting = null }) { link, _ ->
            calendars.paste(store, sync, account, link)
        }
    }
    renaming?.let { c ->
        var name by remember(c) { mutableStateOf(c.calendar.name) }
        AlertDialog(
            onDismissRequest = { renaming = null },
            title = { Text("Rename the calendar") },
            text = { androidx.compose.material3.OutlinedTextField(name, { name = it.replace('\n', ' ') }, singleLine = true) },
            confirmButton = { TextButton(onClick = { calendars.rename(sync, store, c.calendar.uid, name); renaming = null }) { Text("Rename") } },
            dismissButton = { TextButton(onClick = { renaming = null }) { Text("Cancel") } },
        )
    }
    placing?.let { c ->
        var chosen by remember(c) { mutableStateOf(c.calendar.notebooks.toSet()) }
        AlertDialog(
            onDismissRequest = { placing = null },
            title = { Text("Show in") },
            text = {
                Column {
                    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth().clickable { chosen = emptySet() }) {
                        androidx.compose.material3.RadioButton(chosen.isEmpty(), { chosen = emptySet() })
                        Text("All notebooks")
                    }
                    for ((uid, title) in notebooks) Row(verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.fillMaxWidth().clickable { chosen = if (uid in chosen) chosen - uid else chosen + uid }) {
                        androidx.compose.material3.Checkbox(uid in chosen, { chosen = if (it) chosen + uid else chosen - uid })
                        Text(title)
                    }
                }
            },
            confirmButton = {
                TextButton(onClick = {
                    // Kept in the order the list knows them, so the file doesn't change for nothing.
                    calendars.showIn(sync, store, c.calendar.uid, notebooks.map { it.first }.filter { it in chosen } +
                        c.calendar.notebooks.filter { it in chosen && it !in notebooks.toMap() })
                    placing = null
                }) { Text("Done") }
            },
            dismissButton = { TextButton(onClick = { placing = null }) { Text("Cancel") } },
        )
    }
    colouring?.let { c ->
        AlertDialog(
            onDismissRequest = { colouring = null },
            title = { Text("Colour") },
            text = {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    for ((hex, name) in org.penultimate.format.model.Calendars.COLOURS) {
                        Swatch(name, Color(0xFF000000.toInt() or hex.removePrefix("#").toInt(16)), hex == c.calendar.colour) {
                            calendars.recolour(sync, store, c.calendar.uid, hex)
                            colouring = null
                        }
                    }
                }
            },
            confirmButton = { TextButton(onClick = { colouring = null }) { Text("Close") } },
        )
    }
}

/** Asks for an iCal link (and a name, for a new calendar). */
@Composable
private fun LinkDialog(title: String, withName: Boolean, onDismiss: () -> Unit, onDone: (String, String) -> Unit) {
    var link by remember { mutableStateOf("") }
    var name by remember { mutableStateOf("") }
    val valid = OutsideCalendars.httpUrl(link) != null
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                androidx.compose.material3.OutlinedTextField(link, { link = it.trim() }, label = { Text("iCal link") },
                    placeholder = { Text("https://… or webcal://…") }, singleLine = true,
                    isError = link.isNotEmpty() && !valid)
                if (withName) androidx.compose.material3.OutlinedTextField(name, { name = it.replace('\n', ' ') }, label = { Text("Name") },
                    placeholder = { Text("Taken from the calendar if left empty") }, singleLine = true)
                Hint("In Google Calendar: Settings ▸ the calendar ▸ Secret address in iCal format. Nextcloud, Infomaniak, iCloud, Outlook and WebUntis share links work too. The link stays on this phone.")
            }
        },
        confirmButton = { TextButton(onClick = { onDone(link, name); onDismiss() }, enabled = valid) { Text(if (withName) "Add" else "Show it") } },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
    )
}

private fun andList(items: List<String>) = if (items.size == 1) items[0] else items.dropLast(1).joinToString(", ") + " and " + items.last()
