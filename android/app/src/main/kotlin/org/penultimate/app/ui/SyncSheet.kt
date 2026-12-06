package org.penultimate.app.ui

import android.net.Uri
import android.text.format.DateUtils
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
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
import androidx.compose.material3.AlertDialog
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
import androidx.compose.runtime.DisposableEffect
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
import androidx.compose.ui.platform.LocalContext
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
import org.penultimate.sync.GoogleAuth
import org.penultimate.sync.GoogleClient
import org.penultimate.sync.GoogleSignIn
import org.penultimate.sync.KDrive

/** A dot and a few words under the notebook's name: where sync stands. Tap for the sheet. */
@Composable
fun SyncStatus(sync: Sync, onClick: () -> Unit) {
    // Re-read once a minute so "2 min ago" moves on.
    val minute by produceState(0) { while (true) { delay(60_000); value++ } }
    val (colour, text) = when {
        sync.source == null -> MaterialTheme.colorScheme.outline to "Not syncing · Connect a drive"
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

/** Connect a drive and pick the notebook, or see where it comes from and stop. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SyncSheet(sync: Sync, onDismiss: () -> Unit) {
    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(Modifier.fillMaxWidth().padding(start = 24.dp, end = 24.dp, bottom = 32.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            val source = sync.source
            var via by remember { mutableStateOf<Via?>(null) }
            var another by remember { mutableStateOf(false) }
            when {
                source != null && !another -> Linked(sync, source, onDismiss) { another = true }
                via == null -> {
                    Text(if (source == null) "Connect a drive" else "Use another drive or folder", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
                    Text(if (source == null) "Which one does your computer sync to?"
                        else "The notebook open now stays on the phone, still signed in, so you can switch back to it.",
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Choice("kDrive") { via = Via.KDRIVE }
                    Choice("Google Drive") { via = Via.GOOGLE }
                    Choice("A folder on this phone", "Kept in step by Syncthing or another sync app") { via = Via.FOLDER }
                    if (source != null) TextButton(onClick = { another = false }) { Text("Back") }
                    else KeptOnPhone(sync, onDismiss)
                }
                via == Via.GOOGLE -> ConnectGoogle(sync, onDismiss) { via = null }
                via == Via.FOLDER -> ConnectFolder(sync, onDismiss) { via = null }
                else -> Connect(sync, onDismiss)
            }
        }
    }
}

private enum class Via { KDRIVE, GOOGLE, FOLDER }

@Composable
private fun Linked(sync: Sync, source: String, onDismiss: () -> Unit, onAnother: () -> Unit) {
    Text("Sync", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
    Text(if (sync.onPhone) "This phone syncs with the folder $source: what reaches it from your computer shows up here, and what you change here goes back into it."
        else "This phone syncs with $source on ${sync.providerLabel}: what you write on your computer shows up here, and what you change here goes back.",
        color = MaterialTheme.colorScheme.onSurfaceVariant)
    SyncStatus(sync) {}
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Button(onClick = { sync.now() }, enabled = !sync.running) { Text("Sync now") }
        TextButton(onClick = onAnother) { Text("Use another") }
        TextButton(onClick = { sync.unlink(); onDismiss() }) { Text("Stop syncing") }
    }
    Text(STOP_HINT, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    KeptOnPhone(sync, onDismiss)
}

internal const val STOP_HINT = "Stopping keeps the notebook on the phone but forgets the sign-in. " +
    "To sync with another drive or folder for a while, choose Use another: this notebook stays here, signed in, until you switch back."

/** Notebooks kept on the phone besides the open one: a tap opens one again, signed in as it was left. */
@Composable
private fun KeptOnPhone(sync: Sync, onDismiss: () -> Unit) {
    if (sync.kept.isEmpty()) return
    var removing by remember { mutableStateOf<Sync.Kept?>(null) }
    Text("Also on this phone", style = MaterialTheme.typography.titleSmall, modifier = Modifier.padding(top = 8.dp))
    for (kept in sync.kept) Row(verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.weight(1f)) {
            Choice(kept.label, kept.provider?.let { "On $it · switch back without signing in again" } ?: "Not syncing") {
                sync.switchTo(kept.slot)
                onDismiss()
            }
        }
        TextButton(onClick = { removing = kept }) { Text("Remove") }
    }
    removing?.let { kept ->
        AlertDialog(
            onDismissRequest = { removing = null },
            title = { Text("Remove ${kept.label} from this phone?") },
            text = {
                Text(kept.provider?.let { "Its copy here and its sign-in go. What it synced stays on $it; anything changed here since its last sync is lost." }
                    ?: "Its copy here goes, and nothing else has it.")
            },
            confirmButton = { TextButton(onClick = { sync.forget(kept.slot); removing = null }) { Text("Remove") } },
            dismissButton = { TextButton(onClick = { removing = null }) { Text("Cancel") } },
        )
    }
}

/** A folder a sync app keeps on the phone: pick it, then the notebook in it. */
@Composable
private fun ConnectFolder(sync: Sync, onDismiss: () -> Unit, onBack: () -> Unit) {
    var tree by remember { mutableStateOf<Uri?>(null) }
    var notebooks by remember { mutableStateOf<List<Item>>(emptyList()) }
    var busy by remember { mutableStateOf(false) }
    var problem by remember { mutableStateOf("") }
    val scope = rememberCoroutineScope()
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        busy = true
        problem = ""
        scope.launch {
            try {
                notebooks = withContext(Dispatchers.IO) { sync.notebooks(uri) }
                tree = uri
                if (notebooks.isEmpty()) problem = "There's no notebook in that folder. Pick the notebook's own folder (the one holding workspace.json) or the one above it."
            } catch (e: Exception) {
                problem = e.message ?: "Couldn't read that folder."
            }
            busy = false
        }
    }

    Text("Connect a folder", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
    if (tree == null || notebooks.isEmpty()) {
        Text("Pick the folder your sync app keeps the notebook in. Penultimate works on its own copy and keeps the two level, both ways.",
            color = MaterialTheme.colorScheme.onSurfaceVariant)
        Busy(busy) {
            Button(enabled = !busy, onClick = { pick.launch(null) }) { Text("Choose folder") }
            TextButton(onClick = onBack) { Text("Back") }
        }
    } else {
        Text("Which notebook should this phone show? The one open now stays on the phone.", color = MaterialTheme.colorScheme.onSurfaceVariant)
        for (folder in notebooks) Choice(folder.name) {
            sync.link(tree!!, folder)
            onDismiss()
        }
        TextButton(onClick = { tree = null }) { Text("Back") }
    }
    if (problem.isNotEmpty()) Text(problem, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
    Spacer(Modifier.height(4.dp))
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
                Text("Which kDrive does your computer sync to?", color = MaterialTheme.colorScheme.onSurfaceVariant)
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
            Text(if (notebooks.isEmpty()) "No notebooks in the Penultimate folder yet." else "Which notebook should this phone show? The one open now stays on the phone.",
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
private fun Choice(label: String, detail: String? = null, onClick: () -> Unit) {
    Surface(shape = RoundedCornerShape(16.dp), color = MaterialTheme.colorScheme.surfaceVariant,
        modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(16.dp)).clickable(onClick = onClick)) {
        Column(Modifier.padding(16.dp)) {
            Text(label, style = MaterialTheme.typography.titleMedium)
            if (detail != null) Text(detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@Composable
private fun Busy(busy: Boolean, buttons: @Composable () -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        buttons()
        if (busy) CircularProgressIndicator(Modifier.size(22.dp), strokeWidth = 2.dp)
    }
}

/**
 * Google Drive: the OAuth client the laptop signs in as (Google shows a client
 * only the files it made, so it must be the same one), then a sign-in in the
 * browser, then the notebook.
 */
@Composable
private fun ConnectGoogle(sync: Sync, onDismiss: () -> Unit, onBack: () -> Unit) {
    var clientText by remember { mutableStateOf("") }
    val client = GoogleClient.parse(clientText)
    var refresh by remember { mutableStateOf<String?>(null) }
    var notebooks by remember { mutableStateOf<List<Item>>(emptyList()) }
    var signIn by remember { mutableStateOf<GoogleSignIn?>(null) }
    var problem by remember { mutableStateOf("") }
    val scope = rememberCoroutineScope()
    val links = LocalUriHandler.current
    val context = LocalContext.current
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) clientText = runCatching { context.contentResolver.openInputStream(uri)?.use { it.readBytes().decodeToString() } }.getOrNull().orEmpty()
    }
    DisposableEffect(Unit) { onDispose { signIn?.cancel() } }

    Text("Connect Google Drive", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
    if (refresh == null) {
        Numbered(1, "Your computer's OAuth client") {
            Text("The phone signs in as the same client your computer uses. In the Google Cloud Console, open that client (a Desktop app) and download its JSON, then choose the file here or paste what is in it.",
                color = MaterialTheme.colorScheme.onSurfaceVariant)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = { links.openUri(GoogleAuth.CLIENT_URL) }) { Text("Cloud Console ↗") }
                OutlinedButton(onClick = { pick.launch(arrayOf("application/json", "text/plain", "*/*")) }) { Text("Choose file") }
            }
            OutlinedTextField(clientText, { clientText = it }, label = { Text("Client JSON") }, minLines = 2, maxLines = 4,
                isError = clientText.isNotBlank() && client == null, modifier = Modifier.fillMaxWidth(),
                supportingText = { if (client != null) Text("Client ${client.id.take(24)}…") else if (clientText.isNotBlank()) Text("That isn't a client JSON.") })
        }
        Numbered(2, "Sign in") {
            Text("Google opens in the browser. Once it says “Signed in”, tap “Back to Penultimate”.",
                color = MaterialTheme.colorScheme.onSurfaceVariant)
            Busy(signIn != null) {
                Button(enabled = client != null && signIn == null, onClick = {
                    val c = client ?: return@Button
                    problem = ""
                    val s = try { sync.googleSignIn(c) } catch (e: Exception) { problem = e.message ?: "Couldn't start the sign-in."; return@Button }
                    signIn = s
                    links.openUri(s.url)
                    scope.launch {
                        try {
                            val token = withContext(Dispatchers.IO) { s.await() }
                            notebooks = withContext(Dispatchers.IO) { sync.notebooks(c, token) }
                            refresh = token
                        } catch (e: Exception) {
                            problem = e.message ?: "Couldn't reach Google."
                        }
                        signIn = null
                    }
                }) { Text("Sign in with Google") }
                if (signIn != null) TextButton(onClick = { signIn?.cancel() }) { Text("Cancel") }
                else TextButton(onClick = onBack) { Text("Back") }
            }
        }
    } else {
        Text(if (notebooks.isEmpty()) "No notebooks in the Penultimate folder yet." else "Which notebook should this phone show? The one open now stays on the phone.",
            color = MaterialTheme.colorScheme.onSurfaceVariant)
        for (folder in notebooks) Choice(folder.name) {
            sync.link(client!!, refresh!!, folder)
            onDismiss()
        }
        TextButton(onClick = { refresh = null }) { Text("Back") }
    }
    if (problem.isNotEmpty()) Text(problem, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
    Spacer(Modifier.height(4.dp))
}
