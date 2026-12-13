package org.penultimate.app.ui

import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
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
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import org.penultimate.app.data.Captures
import org.penultimate.format.io.Notebook
import java.io.File

/**
 * The capture sheet (design §5.8): a photo, or PDFs and pictures from files
 * (or [shared] from another app), onto a new page in the section chosen,
 * which starts as the one used last.
 */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
internal fun CaptureSheet(book: Notebook, lastSection: String, shared: List<Uri>,
                          onCapture: (uris: List<Uri>, photo: File?, sectionUid: String) -> Unit, onDismiss: () -> Unit) {
    val context = LocalContext.current
    val sections = remember(book) { book.sections.filter { !it.hidden } }
    var into by rememberSaveable { mutableStateOf(sections.firstOrNull { it.uid == lastSection }?.uid ?: sections.firstOrNull()?.uid ?: "") }
    var photo by rememberSaveable { mutableStateOf<String?>(null) }
    val camera = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { taken ->
        val file = photo?.let(::File)
        if (taken && file != null && file.length() > 0) { onDismiss(); onCapture(listOf(Uri.fromFile(file)), file, into) }
        else file?.delete()
    }
    val files = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        if (uris.isNotEmpty()) { onDismiss(); onCapture(uris, null, into) }
    }
    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(Modifier.navigationBarsPadding().padding(horizontal = 24.dp).padding(bottom = 16.dp)) {
            Text(if (shared.isEmpty()) "Capture" else if (shared.size == 1) "Add to a new page" else "Add ${shared.size} files to a new page",
                style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.SemiBold)
            Text("A new page in", style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(top = 16.dp, bottom = 4.dp))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp),
                modifier = Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState())) {
                for (s in sections) FilterChip(selected = s.uid == into, onClick = { into = s.uid }, label = { Text(s.title) })
            }
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp), modifier = Modifier.fillMaxWidth().padding(top = 16.dp)) {
                if (shared.isNotEmpty()) {
                    Button(enabled = into.isNotEmpty(), onClick = { onDismiss(); onCapture(shared, null, into) }, modifier = Modifier.weight(1f)) { Text("Add") }
                } else {
                    Button(enabled = into.isNotEmpty(), modifier = Modifier.weight(1f), onClick = {
                        val file = Captures.photoFile(context)
                        photo = file.path
                        camera.launch(Captures.photoUri(context, file))
                    }) { Text("Take a photo") }
                    FilledTonalButton(enabled = into.isNotEmpty(), modifier = Modifier.weight(1f),
                        onClick = { files.launch(arrayOf("application/pdf", "image/*")) }) { Text("Choose files") }
                }
            }
        }
    }
}
