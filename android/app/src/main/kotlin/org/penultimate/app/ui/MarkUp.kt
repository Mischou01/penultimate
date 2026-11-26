package org.penultimate.app.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Box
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

/** The way into Mark up, at the foot of a page being read. */
@Composable
fun MarkUpButton(onClick: () -> Unit, modifier: Modifier = Modifier) {
    Island(modifier) { ToolButton("Mark up", selected = false, onClick = onClick) { Pencil(it) } }
}

/**
 * The floating tools while marking up: pen and eraser, the three colour dots,
 * and done.
 */
@Composable
fun ToolIsland(tool: Tool, onTool: (Tool) -> Unit, colours: List<String>, colour: String, onColour: (String) -> Unit, palette: Palette, onDone: () -> Unit, modifier: Modifier = Modifier) {
    Island(modifier) {
        ToolButton("Pen", tool == Tool.PEN, { onTool(Tool.PEN) }) { Pencil(it) }
        ToolButton("Eraser", tool == Tool.ERASER, { onTool(Tool.ERASER) }) { Eraser(it) }
        Box(Modifier.padding(horizontal = 6.dp).width(1.dp).height(24.dp).background(MaterialTheme.colorScheme.outlineVariant))
        for (c in colours) {
            val picked = tool == Tool.PEN && c.equals(colour, ignoreCase = true)
            Box(Modifier.size(40.dp).clip(CircleShape).clickable { onColour(c) }.semantics { contentDescription = "Colour $c" },
                contentAlignment = Alignment.Center) {
                Box(Modifier.size(if (picked) 26.dp else 22.dp).clip(CircleShape).background(Color(palette.ink(c)))
                    .then(if (picked) Modifier.border(2.dp, MaterialTheme.colorScheme.primary, CircleShape) else Modifier))
            }
        }
        Box(Modifier.padding(horizontal = 6.dp).width(1.dp).height(24.dp).background(MaterialTheme.colorScheme.outlineVariant))
        ToolButton("Done", selected = false, onClick = onDone) { Check(it) }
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
private fun ToolButton(label: String, selected: Boolean, onClick: () -> Unit, icon: DrawScope.(Color) -> Unit) {
    val ink = if (selected) MaterialTheme.colorScheme.onPrimaryContainer else MaterialTheme.colorScheme.onSurface
    Box(Modifier.size(44.dp).clip(CircleShape).background(if (selected) MaterialTheme.colorScheme.primaryContainer else Color.Transparent)
        .clickable(onClick = onClick).semantics { contentDescription = label }, contentAlignment = Alignment.Center) {
        Canvas(Modifier.size(22.dp)) { icon(ink) }
    }
}

// ── Icons, drawn in a 22 dp box ──────────────────────────────────────

private fun DrawScope.line() = Stroke(width = 1.8.dp.toPx(), cap = StrokeCap.Round, join = StrokeJoin.Round)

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

private fun DrawScope.Eraser(ink: Color) = rotate(-40f) {
    val w = size.width * 0.78f
    val h = size.height * 0.4f
    val tl = Offset(center.x - w / 2, center.y - h / 2)
    drawRoundRect(ink, tl, Size(w, h), androidx.compose.ui.geometry.CornerRadius(3.dp.toPx()), style = line())
    drawLine(ink, Offset(tl.x + w * 0.42f, tl.y), Offset(tl.x + w * 0.42f, tl.y + h), 1.8.dp.toPx())
}

private fun DrawScope.Check(ink: Color) {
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
