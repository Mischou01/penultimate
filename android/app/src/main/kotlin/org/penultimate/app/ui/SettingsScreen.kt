package org.penultimate.app.ui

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
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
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
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import org.penultimate.app.data.Settings
import org.penultimate.app.data.Sync
import org.penultimate.render.Accent

/**
 * Settings (design §5.9), the rows that exist so far: the notebook and where
 * it syncs, when it syncs, theme, accent and About.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun SettingsScreen(sync: Sync, notebook: String, onSyncSheet: () -> Unit, onBack: () -> Unit) {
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
                text = { Text("Every earlier version saved on this phone goes. The pages themselves and the laptop's history stay as they are.") },
                confirmButton = { TextButton(onClick = { asking = false; sync.clearHistory { used = 0 } }) { Text("Clear") } },
                dismissButton = { TextButton(onClick = { asking = false }) { Text("Cancel") } },
            )
        }

        Card {
            Heading("Theme")
            Choices(listOf("System" to "system", "Light" to "light", "Dark" to "dark"), settings.theme, settings::updateTheme)
            Label("Accent")
            Hint("The laptop's colourways, so the phone can match it.")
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
            Hint("Free software under the GPL, version 3 or later. The phone shares only the notebook's files with the laptop app.")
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

private fun minutes(m: Int) = if (m < 60 || m % 60 != 0) "$m min" else if (m == 60) "1 hour" else "${m / 60} hours"
