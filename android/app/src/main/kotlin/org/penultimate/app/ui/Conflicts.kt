package org.penultimate.app.ui

import android.text.format.DateUtils
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.serialization.json.JsonObject
import org.penultimate.app.data.Thumbnails
import org.penultimate.format.io.Conflicts
import org.penultimate.format.io.History
import org.penultimate.format.io.Folder
import org.penultimate.format.io.PageRef
import org.penultimate.format.json.PyJson
import org.penultimate.format.model.Page

/** A page or its waiting copy, to be drawn like any page. Read off the main thread. */
internal fun refOf(file: java.io.File): PageRef? = runCatching {
    val raw = file.readBytes()
    PageRef(file, Page.read(PyJson.parse(String(raw, Charsets.UTF_8)) as JsonObject, withContent = false), Folder.sha256(raw), file.lastModified())
}.getOrNull()

/** One waiting copy, with both sides read for their pictures. */
internal class Waiting(val copy: Conflicts.Copy, val now: PageRef, val other: PageRef)

internal fun waiting(folder: java.io.File): List<Waiting> = Conflicts.list(folder).mapNotNull { c ->
    Waiting(c, refOf(c.page) ?: return@mapNotNull null, refOf(c.file) ?: return@mapNotNull null)
}

/**
 * Pages that changed here and on another device before a sync could carry
 * one to the other (design §5.3): the page as it stands and the copy set
 * aside, side by side; keep one. Keeping the copy puts what the page held
 * into its history first, as the desktop does, so either way back is open.
 */
@Composable
internal fun ConflictCard(waiting: List<Waiting>, thumbs: Thumbnails, onKeep: (Conflicts.Copy, Boolean) -> Unit) {
    var discarding by remember { mutableStateOf<Conflicts.Copy?>(null) }
    Card {
        Text(if (waiting.size == 1) "1 page couldn't be merged" else "${waiting.size} pages couldn't be merged",
            style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
        Text("Two devices held different copies that sync couldn't fold together. Keep one of each; keeping the other copy saves this one to the page's history first.",
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.padding(top = 4.dp))
        for (w in waiting) {
            Text(w.now.header.title, fontWeight = FontWeight.Medium, maxLines = 1, overflow = TextOverflow.Ellipsis,
                modifier = Modifier.padding(top = 14.dp, bottom = 8.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                Side(w.now, thumbs, w.copy.pageDevice, "On the page now", Modifier.weight(1f)) { discarding = w.copy }
                Side(w.other, thumbs, w.copy.copyDevice, listOfNotNull(w.copy.copyDevice?.name?.ifEmpty { null } ?: "Other copy", arrived(w.copy.arrived)).joinToString(" · "),
                    Modifier.weight(1f)) { onKeep(w.copy, true) }
            }
        }
    }
    discarding?.let { copy ->
        AlertDialog(
            onDismissRequest = { discarding = null },
            title = { Text("Discard the other copy?") },
            text = { Text("The copy that arrived from another device is thrown away. What is on the page now stays.") },
            confirmButton = { TextButton(onClick = { onKeep(copy, false); discarding = null }) { Text("Discard") } },
            dismissButton = { TextButton(onClick = { discarding = null }) { Text("Cancel") } },
        )
    }
}

@Composable
private fun Side(ref: PageRef, thumbs: Thumbnails, device: History.Device?, caption: String, modifier: Modifier, onKeep: () -> Unit) {
    Column(modifier) {
        PageThumb(ref, thumbs, Modifier.fillMaxWidth(), corner = 12.dp)
        val muted = MaterialTheme.colorScheme.onSurfaceVariant
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp),
            modifier = Modifier.padding(top = 6.dp)) {
            if (device != null) DeviceIcon(device.kind, muted)
            Text(caption, style = MaterialTheme.typography.bodySmall, color = muted, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        FilledTonalButton(onClick = onKeep, modifier = Modifier.fillMaxWidth().padding(top = 4.dp)) { Text("Keep this") }
    }
}

private fun arrived(seconds: Double): String {
    val ms = (seconds * 1000).toLong()
    val now = System.currentTimeMillis()
    return if (now - ms < 60_000) "just now"
    else DateUtils.getRelativeTimeSpanString(ms, now, DateUtils.MINUTE_IN_MILLIS).toString()
}
