package org.penultimate.format.html

/**
 * A text box's html read into blocks and styled runs (spec/format.md §7.1).
 * Covers what Qt's `toHtml()` writes, plus the fragments an assistant writes
 * by hand; anything else is read for its text.
 */
data class RichText(val bodySizePt: Double, val bodyFamilies: List<String>, val blocks: List<Block>)

data class Block(
    val runs: List<Run>,
    val kind: Kind = Kind.PARAGRAPH,
    /** Lists: nesting from 1. Paragraphs: `-qt-block-indent`. */
    val depth: Int = 0,
    val ordered: Boolean = false,
    /** Number within its list, from 1. */
    val number: Int = 0,
    val checked: Boolean? = null,
    val marginTop: Double = 0.0,
    val marginBottom: Double = 0.0,
    val textIndent: Double = 0.0,
    val align: String? = null,
    /** Table rows of cells, each cell a list of blocks. */
    val rows: List<List<List<Block>>> = emptyList(),
    val table: TableFormat? = null,
    /** The paragraph's own character style: what an empty line is set in. */
    val style: Style? = null,
) {
    enum class Kind { PARAGRAPH, LIST_ITEM, TABLE }
}

/** A table's frame as Qt reads it from html; Qt's defaults where an attribute is missing. */
data class TableFormat(
    val border: Double = 0.0,
    val cellPadding: Double = 0.0,
    val cellSpacing: Double = 2.0,
    val collapse: Boolean = false,
    val width: Length? = null,
    /** Per column, from the first cell in it that names a width. */
    val columns: List<Length?> = emptyList(),
    val borderColor: String? = null,
)

/** An html width: `40%` or `120` (px). */
data class Length(val value: Double, val percent: Boolean) {
    companion object {
        fun parse(s: String?): Length? {
            val t = s?.trim() ?: return null
            return if (t.endsWith("%")) t.dropLast(1).trim().toDoubleOrNull()?.let { Length(it, true) }
            else t.removeSuffix("px").trim().toDoubleOrNull()?.let { Length(it, false) }
        }
    }
}

sealed interface Run {
    data class Text(val text: String, val style: Style) : Run
    data class Equation(val id: String, val style: Style, val middle: Boolean) : Run
    data object Break : Run
}

data class Style(
    val sizePt: Double? = null,
    val weight: Int? = null,
    val italic: Boolean = false,
    val underline: Boolean = false,
    val strike: Boolean = false,
    val color: String? = null,
    val background: String? = null,
    val href: String? = null,
    val families: List<String>? = null,
) {
    val bold: Boolean get() = (weight ?: 400) >= 600
}

object QtHtml {
    fun parse(html: String): RichText = Parser(html).run()

    private class Tag(val name: String, val attrs: Map<String, String>, val closing: Boolean, val selfClosing: Boolean)

    private class Parser(private val src: String) {
        private var pos = 0
        private var bodySize = 10.0
        private var bodyFamilies = listOf("Adwaita Sans")

        private val styles = ArrayDeque<Style>().apply { add(Style()) }
        private val lists = ArrayDeque<Pair<Boolean, IntArray>>() // ordered, [counter, indent]
        private var runs = mutableListOf<Run>()
        private var block: Block? = null
        private var blocks = mutableListOf<Block>()

        // Tables nest: the stack keeps the outer blocks while a cell collects its own.
        private val tables = ArrayDeque<TableState>()
        // Per open <table>: true for `-qt-table-type: root`, which is no table but how Qt
        // writes a formatted root frame; it reads back as plain paragraphs.
        private val rootTables = ArrayDeque<Boolean>()

        private class TableState(val outer: MutableList<Block>, val format: TableFormat, val marginTop: Double, val marginBottom: Double) {
            val rows = mutableListOf<MutableList<List<Block>>>()
            val columns = mutableListOf<Length?>()
        }

        fun run(): RichText {
            val headEnd = src.indexOf("</head>", ignoreCase = true)
            if (headEnd >= 0) pos = headEnd + 7
            while (pos < src.length) {
                val lt = src.indexOf('<', pos)
                if (lt < 0) { text(src.substring(pos)); break }
                if (lt > pos) text(src.substring(pos, lt))
                if (src.startsWith("<!--", lt)) {
                    val end = src.indexOf("-->", lt)
                    pos = if (end < 0) src.length else end + 3
                    continue
                }
                val gt = findTagEnd(lt)
                if (gt < 0) { text(src.substring(lt)); break }
                tag(parseTag(src.substring(lt + 1, gt)))
                pos = gt + 1
            }
            endBlock()
            return RichText(bodySize, bodyFamilies, blocks)
        }

        private fun findTagEnd(from: Int): Int {
            var quote: Char? = null
            for (i in from + 1 until src.length) {
                val c = src[i]
                if (quote != null) { if (c == quote) quote = null }
                else if (c == '"' || c == '\'') quote = c
                else if (c == '>') return i
            }
            return -1
        }

        private fun parseTag(inner: String): Tag {
            var s = inner.trim()
            val closing = s.startsWith("/")
            if (closing) s = s.substring(1)
            val selfClosing = s.endsWith("/")
            if (selfClosing) s = s.dropLast(1)
            val name = s.takeWhile { !it.isWhitespace() }.lowercase()
            val attrs = mutableMapOf<String, String>()
            ATTR.findAll(s.substring(name.length)).forEach { m ->
                val key = m.groupValues[1].lowercase()
                val value = unescape(m.groupValues[3].ifEmpty { m.groupValues[4] }.ifEmpty { m.groupValues[5] })
                // Qt sometimes writes two style attributes on one tag and applies both.
                attrs[key] = if (key == "style" && key in attrs) attrs[key] + ";" + value else value
            }
            return Tag(name, attrs, closing, selfClosing)
        }

        private fun tag(t: Tag) {
            val css = css(t.attrs["style"])
            when (t.name) {
                "body" -> if (!t.closing) {
                    css["font-size"]?.let { pt(it) }?.let { bodySize = it }
                    css["font-family"]?.let { bodyFamilies = families(it) }
                }
                "p", "div", "h1", "h2", "h3", "h4", "h5", "h6" ->
                    if (t.closing) endBlock() else startBlock(Block(emptyList(), depth = blockIndent(css), marginTop = px(css["margin-top"]),
                        marginBottom = px(css["margin-bottom"]), textIndent = px(css["text-indent"]), align = t.attrs["align"]),
                        // An empty heading line is as tall as the body on the desktop: no heading scale.
                        heading(t.name).takeIf { css["-qt-paragraph-type"] != "empty" }, css)
                        .also { emptyParagraph = css["-qt-paragraph-type"] == "empty" }
                "ul", "ol" -> if (t.closing) { endBlock(); lists.removeLastOrNull() } else {
                    endBlock()
                    // Qt indents a list by its own -qt-list-indent, however it is nested in the html.
                    val indent = css["-qt-list-indent"]?.trim()?.toIntOrNull() ?: (lists.size + 1)
                    lists.addLast((t.name == "ol") to intArrayOf(0, indent))
                }
                "li" -> if (t.closing) endBlock() else {
                    val (ordered, counter) = lists.lastOrNull() ?: (false to intArrayOf(0, 1))
                    counter[0]++
                    val cls = t.attrs["class"]
                    startBlock(Block(emptyList(), Block.Kind.LIST_ITEM, depth = maxOf(1, counter[1]), ordered = ordered,
                        number = counter[0], checked = when (cls) { "checked" -> true; "unchecked" -> false; else -> null },
                        marginTop = px(css["margin-top"]), marginBottom = px(css["margin-bottom"])), null, css)
                    emptyParagraph = css["-qt-paragraph-type"] == "empty"
                }
                "table" -> if (t.closing) {
                    if (rootTables.removeLastOrNull() == true) { endBlock(); return }
                    val table = tables.removeLastOrNull() ?: return
                    blocks = table.outer
                    blocks += Block(emptyList(), Block.Kind.TABLE, rows = table.rows, table = table.format.copy(columns = table.columns.toList()),
                        marginTop = table.marginTop, marginBottom = table.marginBottom)
                } else {
                    endBlock()
                    val root = css["-qt-table-type"] == "root"
                    rootTables.addLast(root)
                    if (root) return
                    // Qt hangs a table on the empty line before it: that line takes no room.
                    if (blocks.lastOrNull()?.let { it.kind == Block.Kind.PARAGRAPH && it.runs.isEmpty() } == true) blocks.removeAt(blocks.size - 1)
                    val format = TableFormat(
                        border = t.attrs["border"]?.toDoubleOrNull() ?: 0.0,
                        cellPadding = t.attrs["cellpadding"]?.toDoubleOrNull() ?: 0.0,
                        cellSpacing = t.attrs["cellspacing"]?.toDoubleOrNull() ?: 2.0,
                        collapse = css["border-collapse"] == "collapse",
                        width = Length.parse(t.attrs["width"]),
                        borderColor = css["border-color"],
                    )
                    tables.addLast(TableState(blocks, format, px(css["margin-top"]), px(css["margin-bottom"])))
                    blocks = mutableListOf()
                }
                "tr" -> if (!t.closing && rootTables.lastOrNull() != true) tables.lastOrNull()?.rows?.add(mutableListOf())
                "td", "th" -> if (rootTables.lastOrNull() == true) endBlock() else if (t.closing) {
                    endBlock()
                    // A cell always holds a line in Qt, an empty one if nothing is written in it.
                    if (blocks.isEmpty()) blocks += Block(emptyList(), style = styles.last())
                    tables.lastOrNull()?.rows?.lastOrNull()?.add(blocks.toList())
                    blocks = mutableListOf()
                } else {
                    endBlock()
                    blocks = mutableListOf()
                    tables.lastOrNull()?.let { table ->
                        val column = table.rows.lastOrNull()?.size ?: 0
                        while (table.columns.size <= column) table.columns += null
                        if (table.columns[column] == null) table.columns[column] = Length.parse(t.attrs["width"])
                    }
                }
                // Qt writes an empty line as a <br /> it doesn't read back.
                "br" -> if (!emptyParagraph) { ensureBlock(); runs += Run.Break }
                "span" -> if (t.closing) pop() else push(css, null)
                "b", "strong" -> if (t.closing) pop() else push(mapOf("font-weight" to "700"), null)
                "i", "em" -> if (t.closing) pop() else push(mapOf("font-style" to "italic"), null)
                "u" -> if (t.closing) pop() else push(mapOf("text-decoration" to "underline"), null)
                "s", "strike", "del" -> if (t.closing) pop() else push(mapOf("text-decoration" to "line-through"), null)
                "a" -> if (t.closing) pop() else push(css, t.attrs["href"])
                "img" -> {
                    val src = t.attrs["src"] ?: return
                    if (src.startsWith("eqn:")) {
                        ensureBlock()
                        runs += Run.Equation(src.removePrefix("eqn:"), styles.last(), css["vertical-align"] == "middle")
                    }
                }
            }
        }

        private fun heading(name: String): Double? = when (name) {
            "h1" -> 2.0; "h2" -> 1.5; "h3" -> 1.17; "h4" -> 1.0; "h5" -> 0.83; "h6" -> 0.67; else -> null
        }

        /** A block's own style (a `<li style="font-weight:700">`) holds for its text, until it ends. */
        private fun startBlock(b: Block, headingScale: Double?, css: Map<String, String>) {
            endBlock()
            block = b
            val heading = if (headingScale != null) mapOf("font-weight" to "700") else emptyMap()
            push(heading + css, null, sizePt = headingScale?.let { bodySize * it }, mark = true)
            block = b.copy(style = styles.last())
        }

        private var headingPushed = false
        private var emptyParagraph = false

        private fun ensureBlock() {
            if (block == null) block = Block(emptyList())
        }

        private fun endBlock() {
            val b = block ?: return
            blocks += b.copy(runs = runs.toList())
            runs = mutableListOf()
            block = null
            emptyParagraph = false
            if (headingPushed) { pop(); headingPushed = false }
        }

        private fun push(css: Map<String, String>, href: String?, sizePt: Double? = null, mark: Boolean = false) {
            val base = styles.last()
            val deco = css["text-decoration"].orEmpty()
            styles.addLast(
                base.copy(
                    sizePt = sizePt ?: css["font-size"]?.let { pt(it) } ?: base.sizePt,
                    weight = css["font-weight"]?.let { weight(it) } ?: base.weight,
                    italic = css["font-style"]?.let { it == "italic" } ?: base.italic,
                    underline = if ("underline" in deco) true else if (deco == "none") false else base.underline,
                    strike = if ("line-through" in deco) true else if (deco == "none") false else base.strike,
                    color = css["color"] ?: base.color,
                    background = css["background-color"]?.takeIf { it != "transparent" } ?: base.background,
                    href = href ?: base.href,
                    families = css["font-family"]?.let { families(it) } ?: base.families,
                ),
            )
            if (mark) headingPushed = true
        }

        private fun pop() {
            if (styles.size > 1) styles.removeLast()
        }

        private fun text(raw: String) {
            // Qt writes structural newlines between tags; text itself keeps
            // its spaces (white-space: pre-wrap).
            val t = unescape(raw.replace("\n", ""))
            if (t.isEmpty()) return
            if (block == null && t.isBlank()) return
            ensureBlock()
            runs += Run.Text(t, styles.last())
        }

        private fun blockIndent(css: Map<String, String>) = css["-qt-block-indent"]?.trim()?.toIntOrNull() ?: 0
    }

    private val ATTR = Regex("""([\w:-]+)\s*=\s*("([^"]*)"|'([^']*)'|([^\s"'>]+))""")

    /** `a:b; c:d` into a map, keys lower-cased. */
    fun css(style: String?): Map<String, String> {
        if (style.isNullOrBlank()) return emptyMap()
        return style.split(';').mapNotNull { decl ->
            val colon = decl.indexOf(':')
            if (colon < 0) null else decl.substring(0, colon).trim().lowercase() to decl.substring(colon + 1).trim()
        }.toMap()
    }

    private fun pt(value: String): Double? = when {
        value.endsWith("pt") -> value.removeSuffix("pt").trim().toDoubleOrNull()
        value.endsWith("px") -> value.removeSuffix("px").trim().toDoubleOrNull()?.let { it * 72.0 / 96.0 }
        else -> value.trim().toDoubleOrNull()
    }

    private fun px(value: String?): Double = value?.removeSuffix("px")?.trim()?.toDoubleOrNull() ?: 0.0

    private fun weight(value: String): Int = when (value.trim()) {
        "bold" -> 700
        "normal" -> 400
        else -> value.trim().toIntOrNull() ?: 400
    }

    private fun families(value: String): List<String> =
        value.split(',').map { it.trim().trim('\'', '"') }.filter { it.isNotEmpty() }

    private val ENTITY = Regex("&(#x[0-9a-fA-F]+|#[0-9]+|[a-zA-Z]+);")
    private val NAMED = mapOf("amp" to "&", "lt" to "<", "gt" to ">", "quot" to "\"", "apos" to "'", "nbsp" to " ")

    fun unescape(text: String): String = if ('&' !in text) text else ENTITY.replace(text) { m ->
        val e = m.groupValues[1]
        when {
            e.startsWith("#x") -> e.substring(2).toIntOrNull(16)?.let { String(Character.toChars(it)) }
            e.startsWith("#") -> e.substring(1).toIntOrNull()?.let { String(Character.toChars(it)) }
            else -> NAMED[e]
        } ?: m.value
    }
}
