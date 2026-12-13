package org.penultimate.app.ui

import android.graphics.Bitmap
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathFillType
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.penultimate.app.data.Captures
import java.io.File
import kotlin.math.roundToInt

/** Corners start this far in from the photo's edges, where a sheet held up to the camera usually is. */
private const val INSET = 0.08f

/**
 * A scanned page's photo with four corners to drag onto the sheet's own
 * corners; what is inside them is pulled flat ([Captures.straighten]). A
 * loupe above the finger shows the corner up close while it moves.
 */
@Composable
internal fun ScanCorners(photo: File, page: Int, busy: Boolean, onRetake: () -> Unit,
                         onKeep: (corners: List<Pair<Float, Float>>, more: Boolean) -> Unit, onBack: () -> Unit) {
    val picture by produceState<Bitmap?>(null, photo) { value = withContext(Dispatchers.IO) { runCatching { Captures.upright(photo, 1800) }.getOrNull() } }
    val corners = remember(photo) {
        mutableStateListOf(Offset(INSET, INSET), Offset(1 - INSET, INSET), Offset(1 - INSET, 1 - INSET), Offset(INSET, 1 - INSET))
    }
    var held by remember { mutableStateOf(-1) }
    val accent = MaterialTheme.colorScheme.primary
    Dialog(onDismissRequest = onBack, properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
        Column(Modifier.fillMaxSize().background(Color(0xFF1F1E1D)).safeDrawingPadding()) {
            Text("Page $page · drag the corners onto the sheet's corners", color = Color(0xFFE8E5DC),
                style = MaterialTheme.typography.titleSmall, modifier = Modifier.padding(20.dp))
            BoxWithConstraints(Modifier.weight(1f).fillMaxWidth().padding(horizontal = 20.dp), contentAlignment = Alignment.Center) {
                val bmp = picture
                if (bmp == null) CircularProgressIndicator()
                else {
                    val density = LocalDensity.current
                    val boxW = with(density) { maxWidth.toPx() }
                    val boxH = with(density) { maxHeight.toPx() }
                    val fit = minOf(boxW / bmp.width, boxH / bmp.height)
                    val w = bmp.width * fit
                    val h = bmp.height * fit
                    val left = (boxW - w) / 2
                    val top = (boxH - h) / 2
                    val image = remember(bmp) { bmp.asImageBitmap() }
                    val grab = with(density) { 36.dp.toPx() }
                    fun at(c: Offset) = Offset(left + c.x * w, top + c.y * h)
                    Box(Modifier.fillMaxSize().pointerInput(w, h) {
                        detectDragGestures(
                            onDragStart = { p ->
                                val near = corners.indices.minBy { (at(corners[it]) - p).getDistance() }
                                held = if ((at(corners[near]) - p).getDistance() < grab * 1.5f) near else -1
                            },
                            onDragEnd = { held = -1 },
                            onDragCancel = { held = -1 },
                        ) { change, drag ->
                            if (held < 0) return@detectDragGestures
                            change.consume()
                            val c = corners[held]
                            corners[held] = Offset((c.x + drag.x / w).coerceIn(0f, 1f), (c.y + drag.y / h).coerceIn(0f, 1f))
                        }
                    }) {
                        Image(image, contentDescription = "Scanned page", contentScale = ContentScale.Fit, modifier = Modifier.fillMaxSize())
                        Canvas(Modifier.fillMaxSize()) {
                            val shape = Path().apply {
                                moveTo(at(corners[0]).x, at(corners[0]).y)
                                for (i in 1..3) lineTo(at(corners[i]).x, at(corners[i]).y)
                                close()
                            }
                            // Dims what is left out, so the sheet stands out.
                            drawPath(Path().apply {
                                fillType = PathFillType.EvenOdd
                                addRect(androidx.compose.ui.geometry.Rect(left, top, left + w, top + h))
                                addPath(shape)
                            }, Color.Black.copy(alpha = 0.45f))
                            drawPath(shape, accent, style = Stroke(2.dp.toPx()))
                            for ((i, c) in corners.withIndex()) {
                                val p = at(c)
                                if (i == held) drawCircle(Color.White.copy(alpha = 0.2f), grab * 0.6f, p)
                                drawCircle(accent, grab * 0.6f, p, style = Stroke(2.5.dp.toPx()))
                                drawCircle(accent, 3.dp.toPx(), p)
                            }
                        }
                        if (held >= 0) Loupe(image.let { bmp }, corners[held], at(corners[held]), accent)
                    }
                }
                if (busy) CircularProgressIndicator()
            }
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier.fillMaxWidth().padding(20.dp)) {
                TextButton(onClick = onRetake, enabled = !busy) { Text("Retake", color = Color(0xFFE8E5DC)) }
                Box(Modifier.weight(1f))
                val corner = corners.map { it.x to it.y }
                OutlinedButton(onClick = { onKeep(corner, true) }, enabled = !busy && picture != null) { Text("Next page", color = Color(0xFFE8E5DC)) }
                Button(onClick = { onKeep(corner, false) }, enabled = !busy && picture != null) { Text("Done") }
            }
        }
    }
}

/** The photo around corner [c] (a fraction of it), magnified, held above the finger at [p]. */
@Composable
private fun Loupe(bmp: Bitmap, c: Offset, p: Offset, ring: Color) {
    val density = LocalDensity.current
    val size = 112.dp
    val px = with(density) { size.toPx() }
    val lift = with(density) { 96.dp.toPx() }
    val zoomed = remember(bmp, c) {
        val span = (bmp.width.coerceAtMost(bmp.height) * 0.08f).toInt().coerceAtLeast(8)
        val x = (c.x * bmp.width - span / 2).roundToInt().coerceIn(0, maxOf(0, bmp.width - span))
        val y = (c.y * bmp.height - span / 2).roundToInt().coerceIn(0, maxOf(0, bmp.height - span))
        Bitmap.createBitmap(bmp, x, y, minOf(span, bmp.width - x), minOf(span, bmp.height - y)).asImageBitmap()
    }
    Box(Modifier.offset { IntOffset((p.x - px / 2).roundToInt(), (p.y - lift - px).coerceAtLeast(0f).roundToInt()) }.size(size)) {
        Canvas(Modifier.fillMaxSize()) {
            val clip = Path().apply { addOval(androidx.compose.ui.geometry.Rect(0f, 0f, this@Canvas.size.width, this@Canvas.size.height)) }
            drawContext.canvas.save()
            drawContext.canvas.clipPath(clip)
            drawImage(zoomed, dstSize = androidx.compose.ui.unit.IntSize(this.size.width.toInt(), this.size.height.toInt()))
            drawContext.canvas.restore()
            drawCircle(ring, this.size.minDimension / 2, style = Stroke(3.dp.toPx()))
            drawLine(ring, Offset(center.x - 10.dp.toPx(), center.y), Offset(center.x + 10.dp.toPx(), center.y), 1.5.dp.toPx())
            drawLine(ring, Offset(center.x, center.y - 10.dp.toPx()), Offset(center.x, center.y + 10.dp.toPx()), 1.5.dp.toPx())
        }
    }
}
