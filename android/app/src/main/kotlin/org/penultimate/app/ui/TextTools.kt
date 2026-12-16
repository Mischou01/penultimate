package org.penultimate.app.ui

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.union
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.inset
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.penultimate.app.page.TextLook
import org.penultimate.format.html.TextEdit
import org.penultimate.render.Palette

/** How much of the page's foot the row takes, above the keyboard. */
val TEXT_TOOLS_ROOM = 52.dp

/** Narrow enough that the next button peeks in at the edge: there is more to scroll to. */
private val KEY = 42.dp

private enum class Picking { COLOUR, HIGHLIGHT }

/**
 * The row over the keyboard while typing in a text box: style, colours, lists,
 * headings and indent, showing what the caret stands in ([look]).
 */
@Composable
fun TextTools(look: TextLook, palette: Palette, act: (TextEdit.() -> Unit) -> Unit, onDone: () -> Unit, modifier: Modifier = Modifier) {
    var picking by remember { mutableStateOf<Picking?>(null) }
    Surface(color = MaterialTheme.colorScheme.surface, shadowElevation = 8.dp, modifier = modifier.fillMaxWidth()) {
        Column(Modifier.windowInsetsPadding(WindowInsets.ime.union(WindowInsets.navigationBars))) {
            AnimatedVisibility(picking != null, enter = expandVertically() + fadeIn(), exit = shrinkVertically() + fadeOut()) {
                val highlighting = picking == Picking.HIGHLIGHT
                Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    fun pick(css: String?) {
                        if (highlighting) act { highlight(css) } else act { colour(css) }
                        picking = null
                    }
                    if (highlighting) ToolButton("No highlight", look.highlight == null, { pick(null) }) { Struck(it) }
                    for (c in if (highlighting) MARKER_CHOICES else PEN_CHOICES) {
                        // Black is the page's own ink, which turns light in the dark.
                        val css = c.takeIf { highlighting || it != "#000000" }
                        val on = if (highlighting) look.highlight?.let { rgb(it) == rgb(c) } == true else look.colour?.lowercase() == css
                        Box(Modifier.size(44.dp).clip(CircleShape).clickable { pick(css) }.semantics { contentDescription = "Colour $c"; selected = on },
                            contentAlignment = Alignment.Center) { Swatch(c, on, palette, 24.dp) }
                    }
                }
            }
            Row(Modifier.fillMaxWidth().height(TEXT_TOOLS_ROOM), verticalAlignment = Alignment.CenterVertically) {
                Row(Modifier.weight(1f).horizontalScroll(rememberScrollState()).padding(start = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                    Glyph("Bold", "B", look.bold, TextStyle(fontWeight = FontWeight.Black)) { act { toggleBold() } }
                    Glyph("Italic", "I", look.italic, TextStyle(fontStyle = FontStyle.Italic, fontFamily = FontFamily.Serif, fontWeight = FontWeight.SemiBold)) { act { toggleItalic() } }
                    Glyph("Underline", "U", look.underline, TextStyle(textDecoration = TextDecoration.Underline)) { act { toggleUnderline() } }
                    Glyph("Strikethrough", "S", look.strike, TextStyle(textDecoration = TextDecoration.LineThrough)) { act { toggleStrike() } }
                    Divider()
                    val ink = Color(palette.ink(look.colour ?: "#000000"))
                    ToolButton("Text colour", picking == Picking.COLOUR, { picking = if (picking == Picking.COLOUR) null else Picking.COLOUR }, KEY) { InkedLetter(it, ink) }
                    val mark = look.highlight?.let(::rgb)?.let { Color(it or (0xFF shl 24)) }
                    ToolButton("Highlight", picking == Picking.HIGHLIGHT, { picking = if (picking == Picking.HIGHLIGHT) null else Picking.HIGHLIGHT }, KEY) { MarkedLetter(it, mark) }
                    Divider()
                    ToolButton("Bullets", look.bullets, { act { toggleList(ordered = false) } }, KEY) { Bullets(it) }
                    ToolButton("Numbers", look.numbers, { act { toggleList(ordered = true) } }, KEY) { Numbers(it) }
                    ToolButton("Checklist", look.checks, { act { toggleChecks() } }, KEY) { Boxes(it) }
                    ToolButton("Indent less", false, { act { indent(-1) } }, KEY) { Indent(it, less = true) }
                    ToolButton("Indent more", false, { act { indent(1) } }, KEY) { Indent(it, less = false) }
                    Divider()
                    for (level in 1..3) Glyph("Heading $level", "H$level", look.heading == level, TextStyle(fontWeight = FontWeight.Bold, fontSize = 15.sp)) { act { toggleHeading(level) } }
                }
                Divider()
                ToolButton("Done", selected = false, onClick = onDone) { Check(it) }
                Box(Modifier.size(4.dp))
            }
        }
    }
}

/** A colour's red, green and blue, which is what says two highlights are the same one. */
private fun rgb(css: String): Int = Palette.parse(css) and 0xFFFFFF

@Composable
private fun Glyph(label: String, text: String, on: Boolean, style: TextStyle, onClick: () -> Unit) {
    Box(Modifier.size(KEY).clip(CircleShape).background(if (on) MaterialTheme.colorScheme.primaryContainer else Color.Transparent)
        .clickable(onClick = onClick).semantics { contentDescription = label; selected = on }, contentAlignment = Alignment.Center) {
        Text(text, color = if (on) MaterialTheme.colorScheme.onPrimaryContainer else MaterialTheme.colorScheme.onSurface, fontSize = 19.sp, style = style)
    }
}

// ── Icons, drawn in a 22 dp box ──────────────────────────────────────

private fun DrawScope.stroke(ink: Color, x1: Float, y1: Float, x2: Float, y2: Float) =
    drawLine(ink, Offset(size.width * x1, size.height * y1), Offset(size.width * x2, size.height * y2), 1.8.dp.toPx(), StrokeCap.Round)

private fun DrawScope.letterA(ink: Color, bottom: Float) {
    val p = Path().apply {
        moveTo(size.width * 0.24f, size.height * bottom)
        lineTo(size.width * 0.5f, size.height * 0.08f)
        lineTo(size.width * 0.76f, size.height * bottom)
    }
    drawPath(p, ink, style = line())
    stroke(ink, 0.34f, bottom * 0.68f, 0.66f, bottom * 0.68f)
}

/** An A over a bar in [bar]. */
private fun DrawScope.InkedLetter(ink: Color, bar: Color) {
    letterA(ink, 0.68f)
    drawRoundRect(bar, Offset(size.width * 0.1f, size.height * 0.82f), Size(size.width * 0.8f, size.height * 0.16f), androidx.compose.ui.geometry.CornerRadius(2.dp.toPx()))
}

/** An A on a patch of [mark], or in a frame when there is none. */
private fun DrawScope.MarkedLetter(ink: Color, mark: Color?) {
    val r = androidx.compose.ui.geometry.CornerRadius(4.dp.toPx())
    if (mark != null) drawRoundRect(mark.copy(alpha = 0.55f), Offset.Zero, size, r) else drawRoundRect(ink, Offset.Zero, size, r, style = line())
    inset(size.width * 0.14f) { letterA(ink, 0.86f) }
}

private fun DrawScope.Struck(ink: Color) {
    drawCircle(ink, size.width * 0.4f, style = line())
    stroke(ink, 0.22f, 0.78f, 0.78f, 0.22f)
}

private fun DrawScope.Bullets(ink: Color) {
    for (y in listOf(0.2f, 0.5f, 0.8f)) {
        drawCircle(ink, 1.7.dp.toPx(), Offset(size.width * 0.12f, size.height * y))
        stroke(ink, 0.36f, y, 0.94f, y)
    }
}

/** 1 and 2 beside their lines. */
private fun DrawScope.Numbers(ink: Color) {
    stroke(ink, 0.44f, 0.26f, 0.94f, 0.26f)
    stroke(ink, 0.44f, 0.76f, 0.94f, 0.76f)
    val thin = androidx.compose.ui.graphics.drawscope.Stroke(1.5.dp.toPx(), cap = StrokeCap.Round, join = androidx.compose.ui.graphics.StrokeJoin.Round)
    drawPath(Path().apply {
        moveTo(size.width * 0.06f, size.height * 0.16f); lineTo(size.width * 0.16f, size.height * 0.08f); lineTo(size.width * 0.16f, size.height * 0.44f)
        moveTo(size.width * 0.04f, size.height * 0.66f)
        cubicTo(size.width * 0.06f, size.height * 0.52f, size.width * 0.28f, size.height * 0.56f, size.width * 0.22f, size.height * 0.72f)
        lineTo(size.width * 0.04f, size.height * 0.94f); lineTo(size.width * 0.26f, size.height * 0.94f)
    }, ink, style = thin)
}

/** A ticked box and an open one beside their lines. */
private fun DrawScope.Boxes(ink: Color) {
    val side = size.width * 0.3f
    val r = androidx.compose.ui.geometry.CornerRadius(1.5.dp.toPx())
    for (y in listOf(0.08f, 0.6f)) {
        drawRoundRect(ink, Offset(size.width * 0.02f, size.height * y), Size(side, side), r, style = line())
        stroke(ink, 0.52f, y + 0.15f, 0.96f, y + 0.15f)
    }
    drawPath(Path().apply {
        moveTo(size.width * 0.1f, size.height * 0.23f); lineTo(size.width * 0.16f, size.height * 0.3f); lineTo(size.width * 0.26f, size.height * 0.16f)
    }, ink, style = line())
}

/** Lines stepped in, with an arrow the way they go. */
private fun DrawScope.Indent(ink: Color, less: Boolean) {
    stroke(ink, 0.04f, 0.14f, 0.96f, 0.14f)
    stroke(ink, 0.5f, 0.38f, 0.96f, 0.38f)
    stroke(ink, 0.5f, 0.62f, 0.96f, 0.62f)
    stroke(ink, 0.04f, 0.86f, 0.96f, 0.86f)
    val from = if (less) 0.26f else 0.08f
    val to = if (less) 0.08f else 0.26f
    stroke(ink, from, 0.38f, to, 0.5f)
    stroke(ink, to, 0.5f, from, 0.62f)
}
