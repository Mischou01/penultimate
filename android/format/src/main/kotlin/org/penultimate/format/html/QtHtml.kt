package org.penultimate.format.html

/**
 * A text box's html read into blocks and styled runs (spec/format.md §7.1).
 * Covers what Qt's `toHtml()` writes, plus the fragments an assistant writes
 * by hand; anything else is read for its text.
 */
data class RichText(
    val bodySizePt: Double,
    val bodyFamilies: List<String>,
    val blocks: List<Block>,
    val bodyWeight: Int = 400,
    val bodyItalic: Boolean = false,
    /**
     * Everything in the html was understood, so [QtHtmlWriter] can write it
     * back without losing any of it. A text box that isn't is not edited.
     */
    val complete: Boolean = true,
)

data class Block(
    val runs: List<Run>,
    val kind: Kind = Kind.PARAGRAPH,
    /** `-qt-block-indent`, on top of the list's own indent. */
    val indent: Int = 0,
    /** The list it is an item of; items share the object. */
    val list: ListFormat? = null,
    /** What its list numbers it, from the list's start. */
    val number: Int = 0,
    /** 1 to 3 (6 in html from elsewhere), 0 for plain text. */
    val heading: Int = 0,
    val checked: Boolean? = null,
    val marginTop: Double = 0.0,
    val marginBottom: Double = 0.0,
    val marginLeft: Double = 0.0,
    val marginRight: Double = 0.0,
    val textIndent: Double = 0.0,
    val align: String? = null,
    /** Table rows of cells, each cell a list of blocks. */
    val rows: List<List<List<Block>>> = emptyList(),
    val table: TableFormat? = null,
    /** The paragraph's own character style: what an empty line is set in. */
    val style: Style? = null,
    /** A table's own html, written back as it was read. */
    val source: String = "",
    /** The empty line a table hangs on, which takes no room. */
    val before: Block? = null,
) {
    enum class Kind { PARAGRAPH, LIST_ITEM, TABLE, RULE }

    val ordered: Boolean get() = list?.ordered == true

    /** Indent steps from the box's left: the list's and the paragraph's. */
    val depth: Int get() = indent + (list?.indent ?: 0)

    /** A table or a rule: no text of its own to put a caret in. */
    val solid: Boolean get() = kind == Kind.TABLE || kind == Kind.RULE
}

/** One list, as Qt keeps it: its items point at it, so two lists of the same shape stay two. */
class ListFormat(val ordered: Boolean, val indent: Int, val type: String? = null, val start: Int = 1) {
    /** Bullets and numbers of the same kind at the same depth. */
    fun like(other: ListFormat) = ordered == other.ordered && indent == other.indent && type == other.type

    fun marker(number: Int): String = when {
        !ordered -> when (type) { "circle" -> "◦"; "square" -> "▪"; else -> "•" }
        type.equals("a", ignoreCase = true) -> cased(letters(number)) + "."
        type.equals("i", ignoreCase = true) -> cased(roman(number)) + "."
        else -> "$number."
    }

    private fun cased(s: String) = if (type!![0].isUpperCase()) s.uppercase() else s

    private fun letters(n: Int): String {
        var left = n
        val out = StringBuilder()
        while (left > 0) {
            left--
            out.insert(0, 'a' + left % 26)
            left /= 26
        }
        return out.toString()
    }

    private fun roman(n: Int): String {
        var left = n
        return buildString {
            for ((value, letters) in ROMAN) while (left >= value) { append(letters); left -= value }
        }
    }

    companion object {
        private val ROMAN = listOf(1000 to "m", 900 to "cm", 500 to "d", 400 to "cd", 100 to "c", 90 to "xc",
            50 to "l", 40 to "xl", 10 to "x", 9 to "ix", 5 to "v", 4 to "iv", 1 to "i")

        /** The bullet or number a list at [indent] gets: they change with depth (`list_style_for_depth`). */
        fun atDepth(ordered: Boolean, indent: Int, start: Int = 1) = ListFormat(
            ordered, indent, (if (ordered) listOf(null, "a", "i") else listOf(null, "circle", "square"))[maxOf(0, indent - 1) % 3], start,
        )
    }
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
    data class Break(val style: Style = Style()) : Run

    /** `<a name>`: a place in the text, with nothing to see. */
    data class Anchor(val name: String) : Run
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
    /** `super`, `sub`, …: kept, not drawn. */
    val vertical: String? = null,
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
        private var bodySized = false
        private var bodyWeight = 400
        private var bodyItalic = false
        private var complete = true

        private val styles = ArrayDeque<Style>().apply { add(Style()) }

        /** An open `<ul>` or `<ol>`; hand-written ones have room above and below that Qt puts on the items. */
        private class OpenList(val format: ListFormat, var top: Double, val bottom: Double) {
            var count = 0
            var last = -1
        }
        private val lists = ArrayDeque<OpenList>()
        private var runs = mutableListOf<Run>()
        private var block: Block? = null
        private var blocks = mutableListOf<Block>()

        // Tables nest: the stack keeps the outer blocks while a cell collects its own.
        private val tables = ArrayDeque<TableState>()
        // Per open <table>: true for `-qt-table-type: root`, which is no table but how Qt
        // writes a formatted root frame; it reads back as plain paragraphs.
        private val rootTables = ArrayDeque<Boolean>()

        private class TableState(val outer: MutableList<Block>, val format: TableFormat, val marginTop: Double, val marginBottom: Double, val from: Int, val before: Block?) {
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
                val t = parseTag(src.substring(lt + 1, gt))
                pos = gt + 1
                // A table is written back from its own html, whatever is in it.
                if (tables.isEmpty() && !known(t)) complete = false
                tag(t, lt)
            }
            endBlock()
            return RichText(bodySize, bodyFamilies, blocks, bodyWeight, bodyItalic, complete)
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

        /** Whether [t] holds nothing that reading it would lose. */
        private fun known(t: Tag): Boolean {
            if (t.closing) return t.name in KNOWN
            val (attrs, css) = KNOWN[t.name] ?: return false
            if (t.attrs.keys.any { it != "style" && it !in attrs }) return false
            if (css(t.attrs["style"]).any { (k, v) -> k !in css && !(k in HARMLESS && v == HARMLESS[k]) }) return false
            return when (t.name) {
                "img" -> t.attrs["src"]?.startsWith("eqn:") == true && css(t.attrs["style"])["vertical-align"].let { it == null || it == "middle" }
                "table" -> css(t.attrs["style"])["-qt-table-type"] != "root"
                "span", "p", "li" -> css(t.attrs["style"])["font-size"].let { it == null || pt(it) != null }
                else -> true
            }
        }

        private fun tag(t: Tag, at: Int) {
            val css = css(t.attrs["style"])
            when (t.name) {
                "body" -> if (!t.closing) {
                    css["font-size"]?.let { pt(it) }?.let { bodySize = it; bodySized = true }
                    css["font-family"]?.let { bodyFamilies = families(it) }
                    css["font-weight"]?.let { bodyWeight = weight(it) }
                    bodyItalic = css["font-style"] == "italic"
                }
                "p", "div", "h1", "h2", "h3", "h4", "h5", "h6" ->
                    if (t.closing) endBlock() else {
                        val level = if (t.name[0] == 'h') t.name[1].digitToInt() else 0
                        startBlock(block(css, if (t.name == "div") 0.0 else HEADING_TOP[level], if (t.name == "div") 0.0 else if (level == 5) 4.0 else 12.0)
                            .copy(heading = level, align = t.attrs["align"]),
                            // An empty heading line is as tall as the body on the desktop: no heading scale. Nor
                            // does one scale in a box that names its size: that size is then the heading's own.
                            heading(t.name).takeIf { css["-qt-paragraph-type"] != "empty" && !bodySized }, css)
                        emptyParagraph = css["-qt-paragraph-type"] == "empty"
                    }
                "ul", "ol" -> if (t.closing) {
                    endBlock()
                    lists.removeLastOrNull()?.let { l ->
                        if (l.bottom > 0 && l.last >= 0) blocks[l.last] = blocks[l.last].copy(marginBottom = maxOf(blocks[l.last].marginBottom, l.bottom))
                    }
                } else {
                    endBlock()
                    // Qt indents a list by its own -qt-list-indent, however it is nested in the html.
                    val indent = css["-qt-list-indent"]?.trim()?.toIntOrNull() ?: (lists.size + 1)
                    val outermost = lists.isEmpty()
                    fun margin(name: String) = css[name]?.let(::px) ?: if (outermost) 12.0 else 0.0
                    val ordered = t.name == "ol"
                    val type = t.attrs["type"]?.takeIf { it in (if (ordered) setOf("a", "A", "i", "I") else setOf("circle", "square")) }
                    lists.addLast(OpenList(ListFormat(ordered, maxOf(1, indent), type, if (ordered) t.attrs["start"]?.trim()?.toIntOrNull() ?: 1 else 1),
                        margin("margin-top"), margin("margin-bottom")))
                }
                "li" -> if (t.closing) endBlock() else {
                    endBlock()
                    val list = lists.lastOrNull() ?: OpenList(ListFormat(false, 1), 0.0, 0.0).also(lists::addLast)
                    startBlock(block(css, list.top, 0.0).copy(kind = Block.Kind.LIST_ITEM, list = list.format, number = list.format.start + list.count,
                        align = t.attrs["align"], checked = when (t.attrs["class"]) { "checked" -> true; "unchecked" -> false; else -> null }), null, css)
                    list.top = 0.0
                    list.count++
                    list.last = blocks.size
                    emptyParagraph = css["-qt-paragraph-type"] == "empty"
                }
                "hr" -> { endBlock(); blocks += Block(emptyList(), Block.Kind.RULE) }
                "table" -> if (t.closing) {
                    if (rootTables.removeLastOrNull() == true) { endBlock(); return }
                    val table = tables.removeLastOrNull() ?: return
                    blocks = table.outer
                    blocks += Block(emptyList(), Block.Kind.TABLE, source = src.substring(table.from, pos), before = table.before, rows = table.rows, table = table.format.copy(columns = table.columns.toList()),
                        marginTop = table.marginTop, marginBottom = table.marginBottom)
                } else {
                    endBlock()
                    val root = css["-qt-table-type"] == "root"
                    rootTables.addLast(root)
                    if (root) return
                    // Qt hangs a table on the empty line before it: that line takes no room.
                    val before = if (blocks.lastOrNull()?.let { it.kind == Block.Kind.PARAGRAPH && it.runs.isEmpty() } == true) blocks.removeAt(blocks.size - 1) else null
                    val format = TableFormat(
                        border = t.attrs["border"]?.toDoubleOrNull() ?: 0.0,
                        cellPadding = t.attrs["cellpadding"]?.toDoubleOrNull() ?: 0.0,
                        cellSpacing = t.attrs["cellspacing"]?.toDoubleOrNull() ?: 2.0,
                        collapse = css["border-collapse"] == "collapse",
                        width = Length.parse(t.attrs["width"]),
                        borderColor = css["border-color"],
                    )
                    tables.addLast(TableState(blocks, format, px(css["margin-top"]), px(css["margin-bottom"]), at, before))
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
                "br" -> if (!emptyParagraph) { ensureBlock(); runs += Run.Break(styles.last()) }
                "span" -> if (t.closing) pop() else push(css, null)
                "b", "strong" -> if (t.closing) pop() else push(mapOf("font-weight" to "700"), null)
                "i", "em" -> if (t.closing) pop() else push(mapOf("font-style" to "italic"), null)
                "u" -> if (t.closing) pop() else push(mapOf("text-decoration" to "underline"), null)
                "s", "strike", "del" -> if (t.closing) pop() else push(mapOf("text-decoration" to "line-through"), null)
                "a" -> if (t.closing) pop() else {
                    t.attrs["name"]?.let { ensureBlock(); runs += Run.Anchor(it) }
                    push(css, t.attrs["href"])
                }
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
            val heading = if (b.heading > 0) mapOf("font-weight" to "700") else emptyMap()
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
                    vertical = css["vertical-align"]?.takeIf { it in VERTICAL } ?: base.vertical,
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

        private fun block(css: Map<String, String>, top: Double, bottom: Double) = Block(
            emptyList(), indent = css["-qt-block-indent"]?.trim()?.toIntOrNull() ?: 0,
            marginTop = css["margin-top"]?.let(::px) ?: top, marginBottom = css["margin-bottom"]?.let(::px) ?: bottom,
            marginLeft = px(css["margin-left"]), marginRight = px(css["margin-right"]), textIndent = px(css["text-indent"]),
        )
    }

    /** Qt's room above a paragraph and above each heading level that names none. */
    private val HEADING_TOP = listOf(12.0, 18.0, 16.0, 14.0, 12.0, 12.0, 12.0)

    private val VERTICAL = setOf("super", "sub", "middle", "top", "bottom")

    private val TEXT_CSS = setOf("font-family", "font-size", "font-weight", "font-style", "text-decoration", "color", "background-color", "vertical-align")
    private val BLOCK_CSS = setOf("margin-top", "margin-bottom", "margin-left", "margin-right", "-qt-block-indent", "text-indent", "-qt-paragraph-type") + TEXT_CSS
    private val LIST_CSS = setOf("margin-top", "margin-bottom", "margin-left", "margin-right", "-qt-list-indent")

    /** Css that says what is so anyway. */
    private val HARMLESS = mapOf("white-space" to "pre-wrap")

    /** Per tag, the attributes and css the reader understands whole. */
    private val KNOWN: Map<String, Pair<Set<String>, Set<String>>> = buildMap {
        put("html", emptySet<String>() to emptySet())
        put("body", emptySet<String>() to setOf("font-family", "font-size", "font-weight", "font-style"))
        for (name in listOf("p", "div", "h1", "h2", "h3", "h4", "h5", "h6")) put(name, setOf("align") to BLOCK_CSS)
        put("li", setOf("align", "class") to BLOCK_CSS)
        put("ul", setOf("type") to LIST_CSS)
        put("ol", setOf("type", "start") to LIST_CSS)
        for (name in listOf("span", "b", "strong", "i", "em", "u", "s", "strike", "del")) put(name, emptySet<String>() to TEXT_CSS)
        put("a", setOf("href", "name") to TEXT_CSS)
        put("br", emptySet<String>() to emptySet())
        put("hr", emptySet<String>() to emptySet())
        put("img", setOf("src", "width", "height") to setOf("vertical-align"))
        put("table", setOf("border", "width", "cellspacing", "cellpadding", "align", "bgcolor") to
            setOf("margin-top", "margin-bottom", "margin-left", "margin-right", "border-collapse", "border-color", "border-style", "float", "-qt-table-type"))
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

    /** Css `rgb()` or `rgba()` as ARGB, read as Qt does: an alpha of 1 or less, or a percentage, is a fraction of 255 (cut, not rounded). */
    fun rgb(v: String): Int? {
        val open = v.indexOf('(')
        val close = v.lastIndexOf(')')
        if (open < 0 || close < open) return null
        val parts = v.substring(open + 1, close).split(',').map { it.trim() }
        if (parts.size !in 3..4) return null
        fun channel(s: String): Int? = if (s.endsWith('%')) {
            s.dropLast(1).toDoubleOrNull()?.let { (it * 255 / 100).toInt() }
        } else s.toDoubleOrNull()?.toInt()
        val (r, g, b) = parts.take(3).map { channel(it)?.coerceIn(0, 255) ?: return null }
        val a = parts.getOrNull(3)?.let { s ->
            val n = s.removeSuffix("%").toDoubleOrNull() ?: return null
            when {
                s.endsWith('%') -> (n * 255 / 100).toInt()
                n <= 1.0 -> (n * 255).toInt()
                else -> n.toInt()
            }.coerceIn(0, 255)
        } ?: 255
        return (a shl 24) or (r shl 16) or (g shl 8) or b
    }
}
