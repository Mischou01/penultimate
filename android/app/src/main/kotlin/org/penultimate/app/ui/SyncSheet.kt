package org.penultimate.app.ui

import android.text.format.DateUtils
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalClipboard
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.penultimate.app.data.Sync
import org.penultimate.sync.Item
import org.penultimate.sync.KDrive

/** A dot and a few words under the notebook's name: where sync stands. Tap for the sheet. */
@Composable
fun SyncStatus(sync: Sync, onClick: () -> Unit) {
    // Re-read once a minute so "2 min ago" moves on.
    val minute by produceState(0) { while (true) { delay(60_000); value++ } }
    val (colour, text) = when {
        sync.source == null -> MaterialTheme.colorScheme.outline to "Not syncing · Connect kDrive"
        sync.running -> MaterialTheme.colorScheme.primary to (sync.progress?.let { (d, t) -> "Syncing · $d of $t" } ?: "Syncing…")
        sync.error.isNotEmpty() -> MaterialTheme.colorScheme.error to sync.error
        sync.lastSync > 0 -> SYNCED to "Synced ${ago(sync.lastSync, minute)}"
        else -> MaterialTheme.colorScheme.outline to "Waiting to sync"
    }
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp),
        modifier = Modifier.clip(RoundedCornerShape(8.dp)).clickable(onClick = onClick).padding(vertical = 4.dp)) {
        Box(Modifier.size(7.dp).clip(CircleShape).background(colour))
        Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2)
    }
}

private val SYNCED = Color(0xFF6F8455)

@Suppress("UNUSED_PARAMETER")
private fun ago(seconds: Double, tick: Int): String {
    val ms = (seconds * 1000).toLong()
    val now = System.currentTimeMillis()
    return if (now - ms < 60_000) "just now"
    else DateUtils.getRelativeTimeSpanString(ms, now, DateUtils.MINUTE_IN_MILLIS, DateUtils.FORMAT_ABBREV_RELATIVE).toString()
}

/** Connect a kDrive and pick the notebook, or see where it comes from and stop. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SyncSheet(sync: Sync, onDismiss: () -> Unit) {
    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(Modifier.fillMaxWidth().padding(start = 24.dp, end = 24.dp, bottom = 32.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            val source = sync.source
            if (source != null) Linked(sync, source, onDismiss) else Connect(sync, onDismiss)
        }
    }
}

@Composable
private fun Linked(sync: Sync, source: String, onDismiss: () -> Unit) {
    Text("Sync", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
    Text("This phone keeps a copy of $source on kDrive. It only receives: what you write on the laptop shows up here, nothing goes back.",
        color = MaterialTheme.colorScheme.onSurfaceVariant)
    SyncStatus(sync) {}
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Button(onClick = { sync.now() }, enabled = !sync.running) { Text("Sync now") }
        TextButton(onClick = { sync.unlink(); onDismiss() }) { Text("Disconnect") }
    }
    Text("Disconnecting forgets the token; the notebook stays on the phone.", style = MaterialTheme.typography.bodySmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant)
}

/** Where the connect steps are. */
private enum class Step { TOKEN, DRIVE, NOTEBOOK }

@Composable
private fun Connect(sync: Sync, onDismiss: () -> Unit) {
    var step by remember { mutableStateOf(Step.TOKEN) }
    var token by remember { mutableStateOf("") }
    var address by remember { mutableStateOf("") }
    var drives by remember { mutableStateOf<List<Pair<Long, String>>>(emptyList()) }
    var driveId by remember { mutableStateOf<Long?>(null) }
    var notebooks by remember { mutableStateOf<List<Item>>(emptyList()) }
    var busy by remember { mutableStateOf(false) }
    var problem by remember { mutableStateOf("") }
    val scope = rememberCoroutineScope()
    val links = LocalUriHandler.current
    val clipboard = LocalClipboard.current

    fun work(block: suspend () -> Unit) {
        busy = true
        problem = ""
        scope.launch {
            try { block() } catch (e: Exception) { problem = e.message ?: "Couldn't reach kDrive." }
            busy = false
        }
    }
    fun openDrive(id: Long) = work {
        notebooks = withContext(Dispatchers.IO) { sync.notebooks(token, id) }
        driveId = id
        step = Step.NOTEBOOK
    }

    Text("Connect kDrive", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
    when (step) {
        Step.TOKEN -> {
            Numbered(1, "Make a key for this phone") {
                Text("On Infomaniak's token page, tap Create, give it any name, pick the scope “drive” and no expiry date. Copy the token it shows.",
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
                OutlinedButton(onClick = { links.openUri(KDrive.TOKEN_URL) }) { Text("Open the token page ↗") }
            }
            Numbered(2, "Paste it here") {
                OutlinedTextField(token, { token = it.trim() }, label = { Text("API token") }, singleLine = true,
                    visualTransformation = PasswordVisualTransformation(),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password), modifier = Modifier.fillMaxWidth(),
                    trailingIcon = {
                        TextButton(onClick = {
                            scope.launch { clipboard.getClipEntry()?.clipData?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.text?.let { token = it.toString().trim() } }
                        }) { Text("Paste") }
                    })
            }
            Busy(busy) {
                Button(enabled = !busy && token.isNotEmpty(), onClick = {
                    work {
                        drives = withContext(Dispatchers.IO) { KDrive.drives(token) }
                        if (drives.size == 1) openDrive(drives[0].first) else step = Step.DRIVE
                    }
                }) { Text("Continue") }
            }
        }
        Step.DRIVE -> {
            if (drives.isNotEmpty()) {
                Text("Which kDrive does the laptop sync to?", color = MaterialTheme.colorScheme.onSurfaceVariant)
                for ((id, name) in drives) Choice(name) { if (!busy) openDrive(id) }
            } else {
                Numbered(3, "Which kDrive?") {
                    Text("Open kDrive and copy the page's address: the number after /drive/ is the one. Pasting the whole address works too.",
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                    OutlinedButton(onClick = { links.openUri(KDrive.WEB_URL) }) { Text("Open kDrive ↗") }
                    OutlinedTextField(address, { address = it }, label = { Text("kDrive address or number") }, singleLine = true,
                        placeholder = { Text("https://ksuite.infomaniak.com/…/drive/123456/…") }, modifier = Modifier.fillMaxWidth())
                }
            }
            Busy(busy) {
                val typed = KDrive.parseDriveId(address)
                if (drives.isEmpty()) Button(enabled = !busy && typed != null, onClick = { openDrive(typed!!) }) { Text("Continue") }
                TextButton(onClick = { step = Step.TOKEN }) { Text("Back") }
            }
        }
        Step.NOTEBOOK -> {
            Text(if (notebooks.isEmpty()) "No notebooks in the Penultimate folder yet." else "Which notebook should this phone show? It replaces what is on the phone now.",
                color = MaterialTheme.colorScheme.onSurfaceVariant)
            for (folder in notebooks) Choice(folder.name) {
                sync.link(token, driveId!!, folder)
                onDismiss()
            }
            TextButton(onClick = { step = if (drives.size == 1) Step.TOKEN else Step.DRIVE }) { Text("Back") }
        }
    }
    if (problem.isNotEmpty()) Text(problem, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
    Spacer(Modifier.height(4.dp))
}

@Composable
private fun Numbered(n: Int, title: String, content: @Composable () -> Unit) {
    Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Surface(shape = CircleShape, color = MaterialTheme.colorScheme.primary.copy(alpha = 0.14f), modifier = Modifier.size(26.dp)) {
            Box(contentAlignment = Alignment.Center) {
                Text("$n", style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary, fontWeight = FontWeight.Bold)
            }
        }
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(title, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
            content()
        }
    }
}

@Composable
private fun Choice(label: String, onClick: () -> Unit) {
    Surface(shape = RoundedCornerShape(16.dp), color = MaterialTheme.colorScheme.surfaceVariant,
        modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(16.dp)).clickable(onClick = onClick)) {
        Text(label, style = MaterialTheme.typography.titleMedium, modifier = Modifier.padding(16.dp))
    }
}

@Composable
private fun Busy(busy: Boolean, buttons: @Composable () -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        buttons()
        if (busy) CircularProgressIndicator(Modifier.size(22.dp), strokeWidth = 2.dp)
    }
}
