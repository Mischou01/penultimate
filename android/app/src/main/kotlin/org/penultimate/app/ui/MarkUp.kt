package org.penultimate.app.ui

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.expandHorizontally
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkHorizontally
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Slider
import androidx.compose.material3.Text
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import org.penultimate.app.data.Settings
import org.penultimate.render.ink.InkDrawable
import kotlin.math.roundToInt
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import org.penultimate.app.page.PageView.Tool
import org.penultimate.format.json.Py
import org.penultimate.format.model.Page
import org.penultimate.render.Palette

/** Pure black is theme ink (it flips in dark mode); the other two start as a red and a blue. */
private val DEFAULT_COLOURS = listOf("#000000", "#c0392b", "#1f5fa8")

/** Theme ink, then the two colours most recently drawn with on this page that aren't it. */
fun recentColours(page: Page): List<String> {
    val recent = page.strokes.filter { it.tool == "pen" }.asReversed().map { it.color.lowercase() }
        .filter { it != "#000000" }.distinct().take(2)
    return (listOf("#000000") + recent + DEFAULT_COLOURS.drop(1)).distinct().take(3)
}

/** Highlighter colours to start from: a yellow, a green and a pink. */
private val DEFAULT_MARKERS = listOf("#ffdd00", "#7ed957", "#ff8ac4")

/** The highlighter colours most recently used on this page, in ink or on PDF text, then the defaults. */
fun recentMarkers(page: Page): List<String> {
    val inked = page.strokes.filter { it.tool == "highlighter" }.asReversed().map { it.color.lowercase() }
    val marked = page.mediaItems.flatMap { m -> m.highlights.mapNotNull { Py.string(it["color"])?.lowercase() } }.asReversed()
    return (inked + marked + DEFAULT_MARKERS).distinct().take(3)
}

/** The way into Mark up, at the foot of a page being read. */
@Composable
fun MarkUpButton(onClick: () -> Unit, modifier: Modifier = Modifier) {
    Island(modifier) { ToolButton("Mark up", selected = false, onClick = onClick) { Pencil(it) } }
}

/** The three dots: [current] stays among them even when picked from the sheet and not drawn with yet. */
fun dots(recent: List<String>, current: String, themeInkFirst: Boolean): List<String> = when {
    recent.any { it.equals(current, ignoreCase = true) } -> recent
    themeInkFirst -> listOf(recent[0], current, recent[1])
    else -> listOf(current) + recent.take(2)
}

/**
 * The floating tools while marking up: pen, highlighter, eraser, lasso and text,
 * three colour dots where a colour means something ([showColours]: the pen,
 * the highlighter, and a lasso holding ink or highlights, which they
 * recolour), and done. Tapping the pen or highlighter again opens its options.
 */
@Composable
fun ToolIsland(tool: Tool, onTool: (Tool) -> Unit, colours: List<String>, colour: String, onColour: (String) -> Unit, showColours: Boolean, palette: Palette, onDone: () -> Unit, modifier: Modifier = Modifier) {
    BoxWithConstraints(modifier) {
        // Five tools, three dots and Done side by side, on a narrow phone too.
        val key = ((maxWidth - 34.dp) / 8.55f).coerceIn(34.dp, 44.dp)
        Island(Modifier) {
            ToolButton("Pen", tool == Tool.PEN, { onTool(Tool.PEN) }, key) { Pencil(it) }
            ToolButton("Highlighter", tool == Tool.HIGHLIGHTER, { onTool(Tool.HIGHLIGHTER) }, key) { Marker(it) }
            ToolButton("Eraser", tool == Tool.ERASER, { onTool(Tool.ERASER) }, key) { Eraser(it) }
            ToolButton("Lasso", tool == Tool.LASSO, { onTool(Tool.LASSO) }, key) { LassoLoop(it) }
            ToolButton("Text", tool == Tool.TEXT, { onTool(Tool.TEXT) }, key) { Letter(it) }
            AnimatedVisibility(showColours, enter = expandHorizontally() + fadeIn(), exit = shrinkHorizontally() + fadeOut()) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Divider()
                    for (c in colours) {
                        val picked = (tool == Tool.PEN || tool == Tool.HIGHLIGHTER) && c.equals(colour, ignoreCase = true)
                        Box(Modifier.size(key * 0.85f).clip(CircleShape).clickable { onColour(c) }.semantics { contentDescription = "Colour $c" },
                            contentAlignment = Alignment.Center) { Swatch(c, picked, palette, 22.dp) }
                    }
                }
            }
            Divider()
            ToolButton("Done", selected = false, onClick = onDone, size = key) { Check(it) }
        }
    }
}

@Composable
internal fun Divider() = Box(Modifier.padding(horizontal = 6.dp).width(1.dp).height(24.dp).background(MaterialTheme.colorScheme.outlineVariant))

@Composable
internal fun Swatch(c: String, picked: Boolean, palette: Palette, size: Dp) {
    Box(Modifier.size(if (picked) size + 4.dp else size).clip(CircleShape).background(Color(palette.ink(c)))
        .then(if (picked) Modifier.border(2.dp, MaterialTheme.colorScheme.primary, CircleShape) else Modifier))
}

/** The desktop's colour choices (toolbar `COLOR_CHOICES`), black as theme ink and without white, which is theme ink too. */
internal val PEN_CHOICES = listOf("#000000", "#ff0000", "#0066ff", "#00aa44", "#ff8800", "#9933cc", "#ffdd00")
internal val MARKER_CHOICES = DEFAULT_MARKERS + listOf("#ff8800", "#0066ff", "#9933cc")

/**
 * The pen's or highlighter's options, from tapping it again: width (the
 * desktop's range, in half-pixel steps) with a stroke drawn at the page's
 * current zoom, and every colour on offer, the page's recent ones first.
 */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
fun ToolOptions(
    highlighter: Boolean, width: Double, onWidth: (Double) -> Unit, recent: List<String>, colour: String, onColour: (String) -> Unit,
    palette: Palette, zoom: Float, onDismiss: () -> Unit,
) {
    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(Modifier.padding(start = 24.dp, end = 24.dp, bottom = 32.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(if (highlighter) "Highlighter" else "Pen", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
            val ink = Color(palette.ink(colour)).let { if (highlighter) it.copy(alpha = InkDrawable.HIGHLIGHTER_ALPHA / 255f) else it }
            Canvas(Modifier.fillMaxWidth().height(64.dp).semantics { contentDescription = "Preview" }) {
                val wave = Path().apply {
                    moveTo(size.width * 0.08f, size.height * 0.6f)
                    cubicTo(size.width * 0.3f, size.height * 0.05f, size.width * 0.5f, size.height * 1.0f, size.width * 0.7f, size.height * 0.4f)
                    quadraticTo(size.width * 0.82f, size.height * 0.1f, size.width * 0.92f, size.height * 0.45f)
                }
                drawPath(wave, ink, style = Stroke((width * zoom).toFloat().coerceAtLeast(1f), cap = StrokeCap.Round, join = StrokeJoin.Round))
            }
            val range = if (highlighter) Settings.MARKER_WIDTHS else Settings.PEN_WIDTHS
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("Width", modifier = Modifier.weight(1f))
                Text("%.1f".format(width), color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            Slider(width.toFloat(), { onWidth((it * 2).roundToInt() / 2.0) },
                valueRange = range.start.toFloat()..range.endInclusive.toFloat(), modifier = Modifier.semantics { contentDescription = "Width" })
            Text("Colour")
            FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                for (c in (recent + if (highlighter) MARKER_CHOICES else PEN_CHOICES).map { it.lowercase() }.distinct()) {
                    Box(Modifier.size(44.dp).clip(CircleShape).clickable { onColour(c) }.semantics { contentDescription = "Colour $c" },
                        contentAlignment = Alignment.Center) { Swatch(c, c.equals(colour, ignoreCase = true), palette, 30.dp) }
                }
            }
        }
    }
}

/** What can be done with what the lasso holds: duplicate it (not for highlights alone) and delete it. */
@Composable
fun SelectionActions(canDuplicate: Boolean, onDuplicate: () -> Unit, onDelete: () -> Unit, modifier: Modifier = Modifier) {
    Island(modifier) {
        if (canDuplicate) ToolButton("Duplicate", selected = false, onClick = onDuplicate) { Copies(it) }
        ToolButton("Delete", selected = false, onClick = onDelete) { Bin(it) }
    }
}

/** Undo, with a long press for redo, and redo beside it while there is any. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun UndoPill(canUndo: Boolean, canRedo: Boolean, onUndo: () -> Unit, onRedo: () -> Unit, modifier: Modifier = Modifier) {
    val haptics = LocalHapticFeedback.current
    Island(modifier) {
        Box(Modifier.size(40.dp).clip(CircleShape).alpha(if (canUndo) 1f else 0.35f)
            .combinedClickable(enabled = canUndo || canRedo, onClick = { if (canUndo) onUndo() },
                onLongClick = { if (canRedo) { haptics.performHapticFeedback(HapticFeedbackType.LongPress); onRedo() } })
            .semantics { contentDescription = "Undo" }, contentAlignment = Alignment.Center) {
            val ink = MaterialTheme.colorScheme.onSurface
            Canvas(Modifier.size(20.dp)) { Turn(ink, mirrored = false) }
        }
        if (canRedo) ToolButton("Redo", selected = false, onClick = onRedo) { Turn(it, mirrored = true) }
    }
}

@Composable
private fun Island(modifier: Modifier, content: @Composable () -> Unit) {
    Surface(shape = RoundedCornerShape(26.dp), color = MaterialTheme.colorScheme.surface.copy(alpha = 0.96f), shadowElevation = 6.dp, modifier = modifier) {
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(4.dp)) { content() }
    }
}

@Composable
internal fun ToolButton(label: String, selected: Boolean, onClick: () -> Unit, size: Dp = 44.dp, icon: DrawScope.(Color) -> Unit) {
    val ink = if (selected) MaterialTheme.colorScheme.onPrimaryContainer else MaterialTheme.colorScheme.onSurface
    Box(Modifier.size(size).clip(CircleShape).background(if (selected) MaterialTheme.colorScheme.primaryContainer else Color.Transparent)
        .clickable(onClick = onClick).semantics { contentDescription = label }, contentAlignment = Alignment.Center) {
        Canvas(Modifier.size(22.dp)) { icon(ink) }
    }
}

// ── Icons, drawn in a 22 dp box ──────────────────────────────────────

internal fun DrawScope.line() = Stroke(width = 1.8.dp.toPx(), cap = StrokeCap.Round, join = StrokeJoin.Round)

private fun DrawScope.Pencil(ink: Color) = rotate(45f) {
    val w = size.width * 0.26f
    val left = center.x - w / 2
    val top = size.height * 0.08f
    val shaft = size.height * 0.66f
    drawRoundRect(ink, Offset(left, top), Size(w, shaft), style = line())
    drawLine(ink, Offset(left, top + size.height * 0.16f), Offset(left + w, top + size.height * 0.16f), 1.8.dp.toPx())
    val tip = Path().apply {
        moveTo(left, top + shaft); lineTo(center.x, size.height * 0.94f); lineTo(left + w, top + shaft)
    }
    drawPath(tip, ink, style = line())
}

/** A chisel-tipped marker, leaning like the pencil. */
private fun DrawScope.Marker(ink: Color) = rotate(45f) {
    val w = size.width * 0.34f
    val left = center.x - w / 2
    val top = size.height * 0.06f
    val body = size.height * 0.6f
    drawRoundRect(ink, Offset(left, top), Size(w, body), androidx.compose.ui.geometry.CornerRadius(2.dp.toPx()), style = line())
    val tip = Path().apply {
        moveTo(left + w * 0.12f, top + body)
        lineTo(left + w * 0.3f, size.height * 0.92f)
        lineTo(left + w * 0.88f, size.height * 0.84f)
        lineTo(left + w * 0.88f, top + body)
    }
    drawPath(tip, ink, style = line())
}

private fun DrawScope.Eraser(ink: Color) = rotate(-40f) {
    val w = size.width * 0.78f
    val h = size.height * 0.4f
    val tl = Offset(center.x - w / 2, center.y - h / 2)
    drawRoundRect(ink, tl, Size(w, h), androidx.compose.ui.geometry.CornerRadius(3.dp.toPx()), style = line())
    drawLine(ink, Offset(tl.x + w * 0.42f, tl.y), Offset(tl.x + w * 0.42f, tl.y + h), 1.8.dp.toPx())
}

/** A dashed loop with its tail, the lasso. */
private fun DrawScope.LassoLoop(ink: Color) {
    val dashed = Stroke(width = 1.8.dp.toPx(), cap = StrokeCap.Round, pathEffect = androidx.compose.ui.graphics.PathEffect.dashPathEffect(floatArrayOf(3.dp.toPx(), 3.dp.toPx())))
    drawOval(ink, Offset(size.width * 0.1f, size.height * 0.12f), Size(size.width * 0.8f, size.height * 0.56f), style = dashed)
    val tail = Path().apply {
        moveTo(size.width * 0.34f, size.height * 0.66f)
        cubicTo(size.width * 0.3f, size.height * 0.8f, size.width * 0.42f, size.height * 0.86f, size.width * 0.36f, size.height * 0.96f)
    }
    drawPath(tail, ink, style = line())
}

/** A serif T. */
private fun DrawScope.Letter(ink: Color) {
    val p = Path().apply {
        moveTo(size.width * 0.18f, size.height * 0.3f)
        lineTo(size.width * 0.18f, size.height * 0.16f)
        lineTo(size.width * 0.82f, size.height * 0.16f)
        lineTo(size.width * 0.82f, size.height * 0.3f)
        moveTo(center.x, size.height * 0.16f)
        lineTo(center.x, size.height * 0.86f)
        moveTo(size.width * 0.38f, size.height * 0.86f)
        lineTo(size.width * 0.62f, size.height * 0.86f)
    }
    drawPath(p, ink, style = line())
}

/** Two sheets, one over the other. */
private fun DrawScope.Copies(ink: Color) {
    val r = androidx.compose.ui.geometry.CornerRadius(2.5.dp.toPx())
    drawRoundRect(ink, Offset(size.width * 0.12f, size.height * 0.3f), Size(size.width * 0.52f, size.height * 0.58f), r, style = line())
    drawRoundRect(ink, Offset(size.width * 0.36f, size.height * 0.1f), Size(size.width * 0.52f, size.height * 0.58f), r, style = line())
}

/** A bin with a lid. */
private fun DrawScope.Bin(ink: Color) {
    drawLine(ink, Offset(size.width * 0.16f, size.height * 0.24f), Offset(size.width * 0.84f, size.height * 0.24f), 1.8.dp.toPx(), StrokeCap.Round)
    drawLine(ink, Offset(size.width * 0.4f, size.height * 0.12f), Offset(size.width * 0.6f, size.height * 0.12f), 1.8.dp.toPx(), StrokeCap.Round)
    val body = Path().apply {
        moveTo(size.width * 0.24f, size.height * 0.3f)
        lineTo(size.width * 0.3f, size.height * 0.9f)
        lineTo(size.width * 0.7f, size.height * 0.9f)
        lineTo(size.width * 0.76f, size.height * 0.3f)
    }
    drawPath(body, ink, style = line())
}

internal fun DrawScope.Check(ink: Color) {
    val p = Path().apply {
        moveTo(size.width * 0.18f, size.height * 0.52f)
        lineTo(size.width * 0.42f, size.height * 0.76f)
        lineTo(size.width * 0.84f, size.height * 0.26f)
    }
    drawPath(p, ink, style = line())
}

/** A curved arrow turning back to the left (undo), or to the right. */
private fun DrawScope.Turn(ink: Color, mirrored: Boolean) {
    val s = size.width
    fun x(f: Float) = if (mirrored) s - f * s else f * s
    val p = Path().apply {
        moveTo(x(0.22f), s * 0.42f)
        lineTo(x(0.62f), s * 0.42f)
        cubicTo(x(0.92f), s * 0.42f, x(0.92f), s * 0.84f, x(0.62f), s * 0.84f)
        lineTo(x(0.4f), s * 0.84f)
    }
    drawPath(p, ink, style = line())
    val head = Path().apply {
        moveTo(x(0.38f), s * 0.24f); lineTo(x(0.2f), s * 0.42f); lineTo(x(0.38f), s * 0.6f)
    }
    drawPath(head, ink, style = line())
}
