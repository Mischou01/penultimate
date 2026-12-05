package org.penultimate.app.ui

import android.content.Context
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.penultimate.app.data.Thumbnails
import org.penultimate.format.io.Folder
import org.penultimate.format.io.History
import org.penultimate.format.io.PageRef
import java.io.File
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

/** One version of the page, written out to the cache so it can be pictured like any page; [current] is what the page holds now. */
private class Past(val version: History.Version, val ref: PageRef?, val current: Boolean)

private fun cacheDir(context: Context) = File(context.cacheDir, "history-pages")

private fun pasts(context: Context, folder: File, ref: PageRef): List<Past> {
    val dir = cacheDir(context).apply { mkdirs() }
    val now = runCatching { Folder.sha256(ref.file.readBytes()) }.getOrNull()
    return History.versions(folder, ref.uid).map { v ->
        val file = File(dir, v.hash)
        if (!file.isFile) History.read(folder, v.hash)?.let(file::writeBytes)
        Past(v, if (file.isFile) refOf(file) else null, v.hash == now)
    }
}

/** The desktop's `format_when`: a time today and yesterday, else the date, with the year once it isn't this one. */
internal fun whenLabel(seconds: Double, today: LocalDate = LocalDate.now()): String {
    val at = Instant.ofEpochMilli((seconds * 1000).toLong()).atZone(ZoneId.systemDefault())
    val days = today.toEpochDay() - at.toLocalDate().toEpochDay()
    val time = at.format(DateTimeFormatter.ofPattern("HH:mm"))
    return when {
        days <= 0 -> "Today, $time"
        days == 1L -> "Yesterday, $time"
        at.year != today.year -> at.format(DateTimeFormatter.ofPattern("d MMM yyyy, HH:mm", Locale.getDefault()))
        else -> at.format(DateTimeFormatter.ofPattern("d MMM, HH:mm", Locale.getDefault()))
    }
}

private fun sizeLabel(bytes: Long) = when {
    bytes <= 0 -> ""
    bytes < 1024 -> "$bytes B"
    bytes < 1024 * 1024 -> "${(bytes + 512) / 1024} KB"
    else -> "%.1f MB".format(bytes / 1048576.0)
}

/**
 * A page's history (design §7 phase 3): the versions this phone saved of it,
 * newest first, each pictured; tap one to put it back. What the page holds
 * then is saved first, so a restore can itself be undone from here.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun PageHistorySheet(ref: PageRef, folder: File, keeping: Boolean, onRestore: (History.Version) -> Unit, onDismiss: () -> Unit) {
    val context = LocalContext.current
    val thumbs = remember(folder) { Thumbnails(context, folder, "history-thumbnails") }
    val pasts by produceState<List<Past>?>(null, ref.uid, ref.digest) { value = withContext(Dispatchers.IO) { pasts(context, folder, ref) } }
    var asking by remember { mutableStateOf<History.Version?>(null) }
    DisposableEffect(Unit) { onDispose { cacheDir(context).deleteRecursively() } }

    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(Modifier.padding(start = 24.dp, end = 24.dp, bottom = 32.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text("Page history", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
            val list = pasts
            when {
                list == null -> CircularProgressIndicator(Modifier.size(24.dp), strokeWidth = 2.dp)
                list.none { !it.current } -> Text(
                    if (keeping) "No earlier versions on this phone yet. One is saved when the app opens, every 15 minutes while you write, and before a sync changes the page."
                    else "Page history is off on this phone. It can be turned on in Settings.",
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                else -> {
                    Text("Versions saved on this phone. Tap one to go back to it.", color = MaterialTheme.colorScheme.onSurfaceVariant)
                    LazyColumn(Modifier.heightIn(max = 520.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        items(list, key = { it.version.snapshotId }) { p -> Row(p, thumbs) { asking = p.version } }
                    }
                }
            }
        }
    }
    asking?.let { v ->
        AlertDialog(
            onDismissRequest = { asking = null },
            title = { Text("Go back to this version?") },
            text = { Text("“${ref.header.title}” becomes what it was ${whenLabel(v.createdAt).replaceFirstChar { it.lowercase() }}. What it holds now is saved to its history first, so this can be undone.") },
            confirmButton = { TextButton(onClick = { asking = null; onRestore(v) }) { Text("Restore") } },
            dismissButton = { TextButton(onClick = { asking = null }) { Text("Cancel") } },
        )
    }
}

@Composable
private fun Row(p: Past, thumbs: Thumbnails, onPick: () -> Unit) {
    val v = p.version
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp),
        modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp)).clickable(enabled = !p.current && p.ref != null, onClick = onPick).padding(6.dp)) {
        if (p.ref != null) PageThumb(p.ref, thumbs, Modifier.width(64.dp), corner = 8.dp)
        Column(Modifier.weight(1f)) {
            Text(if (p.current) "Now" else whenLabel(v.createdAt), fontWeight = FontWeight.Medium)
            val muted = MaterialTheme.colorScheme.onSurfaceVariant
            val device = v.editedOn.takeIf { !p.current }
            val detail = listOfNotNull(
                device?.name?.takeIf { it.isNotEmpty() },
                when (v.label) {
                    History.BEFORE_SYNC -> "Before a sync"
                    History.OVERRULED -> "Replaced by sync"
                    "assistant" -> "From an assistant"
                    History.PRE_RESTORE -> "Before a restore"
                    else -> null
                },
                sizeLabel(v.size).takeIf { it.isNotEmpty() },
                if (p.ref == null) "can't be read" else null,
            ).joinToString(" · ")
            if (detail.isNotEmpty()) Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                if (device != null) DeviceIcon(device.kind, muted)
                Text(detail, style = MaterialTheme.typography.bodySmall, color = muted)
            }
        }
    }
}
