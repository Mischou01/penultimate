package org.penultimate.app.ui

import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.penultimate.app.data.Captures
import org.penultimate.format.io.Notebook
import java.io.File

/** Where a capture goes. */
internal sealed interface Target {
    data class NewPage(val section: String) : Target
    data class ToPage(val uid: String) : Target
}

/**
 * What the capture sheet opens with: files [shared] from another app, a
 * [page] (uid, title) it can add to, chosen at first when [onPage], and what
 * to [start] straight away (a widget's Scan, Photo or File).
 */
internal data class CaptureRequest(
    val shared: List<Uri> = emptyList(),
    val page: Pair<String, String>? = null,
    val onPage: Boolean = false,
    val start: Captures.Kind? = null,
    /** The section (uid, title) it was opened from: its new page goes there, with nothing to choose. */
    val section: Pair<String, String>? = null,
)

/**
 * The capture sheet (design §5.8): a scan, a photo, or PDFs and pictures
 * from files (or shared from another app), onto a new page in a section
 * (the one used last comes first) or below what a page already holds.
 * [onCapture] gets what to read, our own files to clear away after, what it
 * was and where it goes.
 */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
internal fun CaptureSheet(book: Notebook, lastSection: String, request: CaptureRequest,
                          onCapture: (uris: List<Uri>, ours: List<File>, kind: Captures.Kind, target: Target) -> Unit, onDismiss: () -> Unit) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val sections = remember(book) { book.sections.filter { !it.hidden } }
    var into by rememberSaveable { mutableStateOf(sections.firstOrNull { it.uid == lastSection }?.uid ?: sections.firstOrNull()?.uid ?: "") }
    var toPage by rememberSaveable { mutableStateOf(request.onPage && request.page != null) }
    val target: Target? = if (request.section != null) Target.NewPage(request.section.first) else if (toPage && request.page != null) Target.ToPage(request.page.first) else into.takeIf { it.isNotEmpty() }?.let(Target::NewPage)
    // The photo the camera is writing; whether it is a scan; the scan's photos and straightened pages so far.
    var photo by rememberSaveable { mutableStateOf<String?>(null) }
    var scanning by rememberSaveable { mutableStateOf(false) }
    var cornering by rememberSaveable { mutableStateOf<String?>(null) }
    var photos by rememberSaveable { mutableStateOf(listOf<String>()) }
    var pages by rememberSaveable { mutableStateOf(listOf<String>()) }
    var straightening by remember { mutableStateOf(false) }

    fun ours() = (photos + pages + listOfNotNull(photo)).map(::File)
    fun dismiss() {
        Captures.forget(context, ours())
        onDismiss()
    }
    fun finish(uris: List<Uri>, kind: Captures.Kind) {
        val t = target ?: return
        val files = ours()
        onDismiss()
        onCapture(uris, files, kind, t)
    }
    val camera = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { taken ->
        val file = photo?.let(::File)
        when {
            !taken || file == null || file.length() == 0L -> {
                file?.delete()
                photo = null
                // A widget's Scan or Photo given up: nothing left to show.
                if (request.start != null && pages.isEmpty()) dismiss()
            }
            scanning -> { photos = photos + file.path; photo = null; cornering = file.path }
            else -> finish(listOf(Uri.fromFile(file)), Captures.Kind.PHOTO)
        }
    }
    fun shoot(scan: Boolean) {
        scanning = scan
        val file = Captures.photoFile(context)
        photo = file.path
        camera.launch(Captures.photoUri(context, file))
    }
    val files = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        if (uris.isNotEmpty()) finish(uris, Captures.Kind.FILES)
        else if (request.start != null) dismiss()
    }
    fun pick() = files.launch(arrayOf("application/pdf", "image/*"))
    fun addScan() = finish(pages.map { Uri.fromFile(File(it)) }, Captures.Kind.SCAN)

    var started by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(Unit) {
        if (started || target == null) return@LaunchedEffect
        started = true
        when (request.start) {
            Captures.Kind.SCAN -> shoot(scan = true)
            Captures.Kind.PHOTO -> shoot(scan = false)
            Captures.Kind.FILES -> pick()
            null -> {}
        }
    }

    cornering?.let { path ->
        ScanCorners(File(path), page = pages.size + 1, busy = straightening,
            onRetake = { cornering = null; shoot(scan = true) },
            onKeep = { corners, more ->
                straightening = true
                scope.launch {
                    val page = withContext(Dispatchers.Default) { runCatching { Captures.straighten(File(path), corners) }.getOrNull() }
                    straightening = false
                    cornering = null
                    if (page != null) pages = pages + page.path
                    if (more) shoot(scan = true) else if (pages.isNotEmpty()) addScan()
                }
            },
            onBack = { cornering = null; if (request.start != null && pages.isEmpty()) dismiss() })
        return
    }
    // A widget's Scan, Photo or File shows only what it opens, until there is something to choose.
    if (request.start != null && pages.isEmpty() && target != null) return

    ModalBottomSheet(onDismissRequest = ::dismiss) {
        Column(Modifier.navigationBarsPadding().padding(horizontal = 24.dp).padding(bottom = 16.dp)) {
            val heading = when {
                pages.isNotEmpty() -> if (pages.size == 1) "Scan · 1 page" else "Scan · ${pages.size} pages"
                request.shared.isEmpty() -> "Capture"
                request.shared.size == 1 -> "Add a file"
                else -> "Add ${request.shared.size} files"
            }
            Text(heading, style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.SemiBold)
            if (request.section != null) Text("On a new page in ${request.section.second}", color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(top = 4.dp))
            else Column(Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState()).padding(top = 12.dp)) {
                request.page?.let { (_, title) ->
                    Choice(toPage, { toPage = true }) {
                        Text("At the end of ", color = MaterialTheme.colorScheme.onSurfaceVariant)
                        Text(title, fontWeight = FontWeight.Medium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                }
                Choice(!toPage, { toPage = false }) { Text("On a new page in", color = MaterialTheme.colorScheme.onSurfaceVariant) }
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.padding(start = 12.dp)) {
                    for (s in sections) FilterChip(selected = !toPage && s.uid == into, onClick = { into = s.uid; toPage = false }, label = { Text(s.title) })
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp), modifier = Modifier.fillMaxWidth().padding(top = 16.dp)) {
                val ready = target != null
                when {
                    pages.isNotEmpty() -> {
                        OutlinedButton(enabled = ready, onClick = { shoot(scan = true) }, modifier = Modifier.weight(1f)) { Text("Scan another page") }
                        Button(enabled = ready, onClick = ::addScan, modifier = Modifier.weight(1f)) { Text("Add") }
                    }
                    request.shared.isNotEmpty() ->
                        Button(enabled = ready, onClick = { finish(request.shared, Captures.Kind.FILES) }, modifier = Modifier.weight(1f)) { Text("Add") }
                    else -> {
                        Button(enabled = ready, onClick = { shoot(scan = true) }, modifier = Modifier.weight(1f)) { Text("Scan") }
                        FilledTonalButton(enabled = ready, onClick = { shoot(scan = false) }, modifier = Modifier.weight(1f)) { Text("Photo") }
                        FilledTonalButton(enabled = ready, onClick = ::pick, modifier = Modifier.weight(1f)) { Text("File") }
                    }
                }
            }
        }
    }
}

@Composable
private fun Choice(selected: Boolean, onClick: () -> Unit, label: @Composable () -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth().heightIn(min = 44.dp).clickable(onClick = onClick)) {
        RadioButton(selected, onClick)
        Row(Modifier.weight(1f)) { label() }
    }
}
