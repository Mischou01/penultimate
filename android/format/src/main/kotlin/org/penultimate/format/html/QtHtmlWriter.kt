package org.penultimate.format.html

import java.math.BigDecimal
import java.math.MathContext
import kotlin.math.abs

/**
 * Text written as Qt's `QTextDocument::toHtml()` writes it (Qt 6.11,
 * `QTextHtmlExporter`), with the span the desktop puts round a formula that has
 * a style of its own (`math_object.equation_html`). What the desktop saved, read
 * by [QtHtml] and written here, comes out byte for byte the same; pinned by
 * spec/make_text_edit_golden.py.
 */
object QtHtmlWriter {
    private const val HEAD = "<!DOCTYPE HTML PUBLIC \"-//W3C//DTD HTML 4.0//EN\" \"http://www.w3.org/TR/REC-html40/strict.dtd\">\n" +
        "<html><head><meta name=\"qrichtext\" content=\"1\" /><meta charset=\"utf-8\" /><style type=\"text/css\">\n" +
        "p, li { white-space: pre-wrap; }\nhr { height: 1px; border-width: 0; }\n" +
        "li.unchecked::marker { content: \"\\2610\"; }\nli.checked::marker { content: \"\\2612\"; }\n</style></head>"

    /** [text] as html; only right for text that is [RichText.complete]. */
    fun write(text: RichText): String = Writer(text).run()

    private class Writer(private val text: RichText) {
        private val html = StringBuilder(HEAD)
        private val blocks = text.blocks
        private val closing = ArrayDeque<String>()
        private val body = Style(sizePt = text.bodySizePt, weight = text.bodyWeight, italic = text.bodyItalic, families = text.bodyFamilies)
        /** What text that says nothing about itself looks like where we are: the box's font, or the list item's. */
        private var plain = body
        private val firstOf = HashMap<ListFormat, Int>()
        private val lastOf = HashMap<ListFormat, Int>()

        init {
            blocks.forEachIndexed { i, b -> b.list?.let { firstOf.putIfAbsent(it, i); lastOf[it] = i } }
        }

        fun run(): String {
            html.append("<body style=\"").append(families(text.bodyFamilies)).append(" font-size:").append(number(text.bodySizePt)).append("pt; font-weight:")
                .append(text.bodyWeight).append("; font-style:").append(if (text.bodyItalic) "italic" else "normal").append(";\">")
            if (blocks.isEmpty()) block(Block(emptyList()), 0)
            blocks.forEachIndexed { i, b ->
                when {
                    b.kind == Block.Kind.TABLE -> {
                        b.before?.let { block(it, -1) }
                        html.append('\n').append(b.source)
                    }
                    b.kind == Block.Kind.RULE -> html.append("\n<hr />")
                    else -> block(b, i)
                }
            }
            return html.append("</body></html>").toString()
        }

        private fun block(b: Block, i: Int) {
            html.append('\n')
            val outer = plain
            val list = b.list
            // A bullet or number is set like the first word beside it, as the desktop makes it on loading.
            val style = (b.style ?: Style()).let { own -> if (list == null) own else (b.runs.firstOrNull { it !is Run.Anchor } as? Run.Text)?.let { own.markerOf(it.style) } ?: own }
            if (list != null) {
                if (firstOf[list] == i) {
                    html.append(if (list.ordered) "<ol" else "<ul")
                    list.type?.let { html.append(" type=\"").append(it).append('"') }
                    if (list.ordered && list.start != 1) html.append(" start=\"").append(list.start).append('"')
                    html.append(" style=\"margin-top: 0px; margin-bottom: 0px; margin-left: 0px; margin-right: 0px; -qt-list-indent: ")
                        .append(list.indent).append(";\">\n")
                }
                html.append("<li")
                val own = css(style)
                if (own.isNotEmpty()) html.append(" style=\"").append(own).append('"')
                plain = resolved(style)
                b.checked?.let { html.append(if (it) " class=\"checked\"" else " class=\"unchecked\"") }
            } else html.append(if (b.heading > 0) "<h${b.heading}" else "<p")
            b.align?.let { html.append(" align=\"").append(it).append('"') }
            html.append(" style=\"")
            if (b.isEmpty) html.append("-qt-paragraph-type:empty;")
            html.append(" margin-top:").append(number(b.marginTop)).append("px; margin-bottom:").append(number(b.marginBottom))
                .append("px; margin-left:").append(number(b.marginLeft)).append("px; margin-right:").append(number(b.marginRight))
                .append("px; -qt-block-indent:").append(b.indent).append("; text-indent:").append(number(b.textIndent)).append("px;")
            // Only an empty line says how it is set: otherwise its text does.
            if (b.isEmpty) html.append(css(style))
            html.append("\">")
            if (b.isEmpty) html.append("<br />")
            runs(b.runs)
            if (list == null) html.append(if (b.heading > 0) "</h${b.heading}>" else "</p>")
            else closeItem(list, i)
            plain = outer
        }

        /** Ends an item, unless a deeper list follows that belongs inside it. */
        private fun closeItem(list: ListFormat, i: Int) {
            val last = lastOf[list] == i
            val tags = "</li>" + if (!last) "" else if (list.ordered) "</ol>" else "</ul>"
            val next = blocks.getOrNull(i + 1)?.list
            if (next != null && firstOf[next] == i + 1 && next.indent > list.indent) {
                closing += tags + if (last) closing.removeLastOrNull().orEmpty() else ""
            } else {
                html.append(tags)
                if (last) closing.removeLastOrNull()?.let(html::append)
            }
        }

        private fun runs(runs: List<Run>) {
            for (run in merged(runs)) when (run) {
                is Run.Anchor -> html.append("<a name=\"").append(escape(run.name)).append("\"></a>")
                is Run.Break -> html.append("<br />")
                is Run.Equation -> {
                    // The desktop measures a formula against the box, even in a list item.
                    val own = css(run.style, body).trim()
                    if (own.isNotEmpty()) html.append("<span style=\"").append(own).append("\">")
                    html.append("<img src=\"eqn:").append(escape(run.id)).append('"')
                    if (run.middle) html.append(" style=\"vertical-align: middle;\"")
                    html.append(" />")
                    if (own.isNotEmpty()) html.append("</span>")
                }
                is Run.Text -> {
                    run.style.href?.let { html.append("<a href=\"").append(escape(it)).append("\">") }
                    val own = css(run.style)
                    if (own.isNotEmpty()) html.append("<span style=\"").append(own).append("\">")
                    html.append(escape(run.text).replace("\u2028", "<br />"))
                    if (own.isNotEmpty()) html.append("</span>")
                    if (run.style.href != null) html.append("</a>")
                }
            }
        }

        /** A line break belongs to the text around it, and text of one style is one piece. */
        private fun merged(runs: List<Run>): List<Run> {
            val out = ArrayList<Run>()
            for (run in runs) {
                val piece = if (run is Run.Break) Run.Text("\u2028", run.style) else run
                val last = out.lastOrNull()
                if (piece is Run.Text && last is Run.Text && resolved(last.style) == resolved(piece.style)) out[out.lastIndex] = last.copy(text = last.text + piece.text)
                else if (piece !is Run.Text || piece.text.isNotEmpty()) out += piece
            }
            return out
        }

        /** [s] with what it leaves unsaid filled in from the box, which is what it means even in a bold list item. */
        private fun resolved(s: Style) = s.copy(
            sizePt = s.sizePt ?: body.sizePt, weight = s.weight ?: body.weight, families = s.families ?: body.families,
            color = s.color?.let(::colour), background = s.background?.let(::colour),
        )

        /** Where [said] departs from [plain], in the order Qt writes it. */
        private fun css(said: Style, plain: Style = this.plain): String = buildString {
            val s = resolved(said)
            s.families?.takeIf { it != plain.families }?.let { append(families(it)) }
            s.sizePt?.takeIf { abs(it - plain.sizePt!!) > 1e-9 }?.let { append(" font-size:").append(number(it)).append("pt;") }
            s.weight?.takeIf { it != plain.weight }?.let { append(" font-weight:").append(it).append(';') }
            if (s.italic != plain.italic) append(if (s.italic) " font-style:italic;" else " font-style:normal;")
            if (s.underline != plain.underline || s.strike != plain.strike) {
                append(" text-decoration:")
                if (s.underline) append(" underline")
                if (s.strike) append(" line-through")
                if (!s.underline && !s.strike) append("none")
                append(';')
            }
            s.color?.takeIf { it != plain.color }?.let { append(" color:").append(it).append(';') }
            s.background?.takeIf { it != plain.background }?.let { append(" background-color:").append(it).append(';') }
            s.vertical?.takeIf { it != plain.vertical }?.let { append(" vertical-align:").append(it).append(';') }
        }

        private fun families(names: List<String>) = names.joinToString(",", " font-family:", ";") { name ->
            if ('\'' in name) "&quot;${escape(name)}&quot;" else "'${escape(name)}'"
        }
    }

    /** `QString::toHtmlEscaped`. */
    private fun escape(s: String) = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\"", "&quot;")

    /** `QString::number(double)`: six digits that count, no trailing zeros. */
    internal fun number(v: Double): String =
        if (v == 0.0) "0" else BigDecimal(v).round(MathContext(6)).stripTrailingZeros().toPlainString()

    /** A colour as it was read: turning its opacity into Qt's 1/255 and back would shift it a little on every save. */
    internal fun colour(css: String): String = css.trim().lowercase()
}

/** No text, formula or line break; a named place in it does not count. */
val Block.isEmpty: Boolean get() = !solid && runs.none { it !is Run.Anchor && !(it is Run.Text && it.text.isEmpty()) }

/** This style in the font and ink of [first], what a list marker is drawn in (`match_marker_to_text`). */
internal fun Style.markerOf(first: Style): Style =
    copy(families = first.families, sizePt = first.sizePt, weight = first.weight, italic = first.italic, color = first.color)
