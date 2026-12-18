package org.penultimate.app.ui

import android.content.ClipData
import android.content.Context
import android.content.Intent
import android.widget.Toast
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.core.content.FileProvider
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.penultimate.format.model.Page
import org.penultimate.render.PagePdf
import org.penultimate.render.text.Fonts
import java.io.File

/** Makes a PDF of the page it is given the way to, and opens Android's share sheet on it. */
@Composable
internal fun rememberPdfShare(notebook: File): (() -> Page) -> Unit {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var making by remember { mutableStateOf<Job?>(null) }
    if (making != null) Dialog(onDismissRequest = { making?.cancel(); making = null }) {
        Surface(shape = RoundedCornerShape(20.dp), color = MaterialTheme.colorScheme.surface) {
            Row(Modifier.padding(24.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                CircularProgressIndicator(Modifier.size(24.dp), strokeWidth = 2.dp)
                Text("Making the PDF…")
            }
        }
    }
    return { page ->
        making?.cancel()
        making = scope.launch {
            val made = withContext(Dispatchers.Default) { runCatching { pdfOf(context, page(), notebook) } }
            making = null
            made.onSuccess { send(context, it) }.onFailure {
                android.util.Log.w("Penultimate", "no PDF made", it)
                Toast.makeText(context, "This page couldn't be made into a PDF", Toast.LENGTH_LONG).show()
            }
        }
    }
}

private fun pdfOf(context: Context, page: Page, notebook: File): File {
    val dir = File(context.cacheDir, "shared").apply { mkdirs() }
    // An app a PDF was shared with may still be reading it, so only old ones go.
    dir.listFiles()?.filter { System.currentTimeMillis() - it.lastModified() > DAY_MS }?.forEach { it.delete() }
    val file = File(dir, pdfName(page.title))
    file.outputStream().buffered().use { PagePdf.write(page, notebook, Fonts(context.assets), it) }
    return file
}

internal fun pdfName(title: String): String =
    title.replace(Regex("""[\\/:*?"<>|\p{Cntrl}]"""), " ").replace(Regex("\\s+"), " ").trim(' ', '.').take(80).trim().ifEmpty { "Page" } + ".pdf"

private fun send(context: Context, file: File) {
    val uri = FileProvider.getUriForFile(context, context.packageName + ".captures", file)
    val intent = Intent(Intent.ACTION_SEND).setType("application/pdf").putExtra(Intent.EXTRA_STREAM, uri)
        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    intent.clipData = ClipData.newRawUri(null, uri) // what the share sheet itself may read
    context.startActivity(Intent.createChooser(intent, null))
}

private const val DAY_MS = 24 * 60 * 60 * 1000L
