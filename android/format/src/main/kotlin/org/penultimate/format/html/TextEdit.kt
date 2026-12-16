package org.penultimate.format.html

/**
 * A text box being typed in: its text, the caret and what the desktop's keys
 * and commands do to them (`text_markdown.py`, `text_commands.py`, Qt's own
 * editing under them); pinned by spec/make_text_edit_golden.py.
 *
 * Positions count UTF-16 units of [text]: one for the end of a line, a line
 * break (U+2028), and a formula, a table or a rule (U+FFFC). A table or rule
 * is kept whole: it can be deleted, not changed.
 *
 * Nothing here is drawn or saved; [rich] is what to lay out and to write.
 */
class TextEdit(source: RichText) {
    private val frame = source.copy(blocks = emptyList())

    /** The lines, never none, with one after a closing table to go on in. */
    var lines: List<Block> = emptyList()
        private set

    /** Where the selection was begun; the caret when nothing is selected. */
    var anchor = 0
        private set
    var caret = 0
        private set
    /** What the next thing typed wears, once a style was picked with nothing selected. */
    private var next: Style? = null

    init {
        settle(source.blocks.map(::joined))
    }

    val start: Int get() = minOf(anchor, caret)
    val end: Int get() = maxOf(anchor, caret)
    val selecting: Boolean get() = anchor != caret
    val text: String get() = lines.joinToString("\n") { it.text }
    val isBlank: Boolean get() = lines.all { !it.solid && it.text.isBlank() }

    /** Every line, for laying out: positions in it are those here. */
    val shown: RichText get() = frame.copy(blocks = lines)

    /** The text as it stands, without the line kept after a closing table while nothing is on it. */
    val rich: RichText get() = frame.copy(
        blocks = if (lines.size > 1 && lines[lines.size - 2].solid && lines.last().let { it.isEmpty && it.list == null }) lines.dropLast(1) else lines,
    )

    /** The line position [at] is on, and how far into it. */
    fun locate(at: Int): Pair<Int, Int> {
        var left = at.coerceAtLeast(0)
        lines.forEachIndexed { i, line ->
            if (left <= line.length) return i to left
            left -= line.length + 1
        }
        return lines.lastIndex to lines.last().length
    }

    fun startOf(line: Int): Int = (0 until line).sumOf { lines[it].length + 1 }

    fun select(anchor: Int, caret: Int = anchor) {
        val length = length
        val a = anchor.coerceIn(0, length)
        val c = caret.coerceIn(0, length)
        if (a == this.anchor && c == this.caret) return
        this.anchor = a
        this.caret = c
        next = null
    }

    private val length: Int get() = startOf(lines.size) - 1

    // ── Typing ───────────────────────────────────────────────────────

    /**
     * [typed] takes the place of [from] until [to], as a keyboard hands it
     * over: a line end is Return, and a Markdown mark is acted on once it is
     * complete. The caret goes after it.
     */
    fun type(typed: String, from: Int = start, to: Int = end) {
        if (from != start || to != end) select(from, to)
        val style = styleAtCaret()
        if (selecting) {
            remove(start, end)
            next = style
        }
        val parts = typed.replace("\r\n", "\n").split('\n', '\r', ' ')
        parts.forEachIndexed { i, part ->
            if (i > 0) newLine()
            if (part.isNotEmpty()) {
                insert(part, styleAtCaret())
                if (part.endsWith(' ')) markLine()
                else markRun()
            }
        }
    }

    /** Puts [copied] lines in at the caret, in their own styles; the first and last join the line around them. */
    fun paste(copied: List<Block>) {
        if (copied.isEmpty()) return
        // Their lists are lists of their own here, however often they are put in.
        val lists = HashMap<ListFormat, ListFormat>()
        val pieces = copied.map { b -> b.copy(list = b.list?.let { l -> lists.getOrPut(l) { ListFormat(l.ordered, l.indent, l.type, l.start) } }) }
        if (selecting) remove(start, end)
        val (i, offset) = locate(caret)
        val line = lines[i]
        if (line.solid) return
        val tail = line.cut(offset, line.length)
        val head = line.with(line.cut(0, offset))
        if (pieces.size == 1 && !pieces[0].solid) {
            val middle = head.with(head.runs + pieces[0].runs)
            val at = startOf(i) + middle.length
            return become(lines.take(i) + middle.with(middle.runs + tail) + lines.drop(i + 1), at)
        }
        val put = pieces.toMutableList()
        if (!put[0].solid) { if (!head.isEmpty) put[0] = head.with(head.runs + put[0].runs) } else if (!head.isEmpty) put.add(0, head)
        if (put.last().solid) put += line.with(emptyList())
        val at = startOf(i) + put.sumOf { it.length + 1 } - 1
        put[put.lastIndex] = put.last().let { it.with(it.runs + tail) }
        become(lines.take(i) + put + lines.drop(i + 1), at)
    }

    /** The selected lines, cut to the selection, for [paste]. */
    fun copied(): List<Block> {
        val (i, a) = locate(start)
        val (j, b) = locate(end)
        return (i..j).map { n ->
            val line = lines[n]
            if (line.solid) line else line.with(line.cut(if (n == i) a else 0, if (n == j) b else line.length))
        }
    }

    /** Plain text in at the caret, as it is: no Markdown in it is acted on. */
    fun paste(plain: String) {
        val style = styleAtCaret()
        paste(plain.replace("\r\n", "\n").split('\n', '\r', '\u2029').map { Block(if (it.isEmpty()) emptyList() else listOf(Run.Text(it, style)), style = style) })
    }

    fun backspace() {
        if (selecting) return remove(start, end)
        val (i, offset) = locate(caret)
        val line = lines[i]
        if (offset > 0) {
            val text = line.text
            return remove(caret - if (offset > 1 && Character.isSurrogatePair(text[offset - 2], text[offset - 1])) 2 else 1, caret)
        }
        when {
            line.list != null -> indent(-1)
            line.indent > 0 -> change(i) { it.copy(indent = it.indent - 1) }
            // Nothing to join with: the table goes, whole.
            i > 0 && lines[i - 1].solid -> become(lines.filterIndexed { n, _ -> n != i - 1 }, caret - 2)
            i > 0 -> remove(caret - 1, caret)
        }
    }

    /** The Delete key. */
    fun delete() {
        if (selecting) return remove(start, end)
        if (caret >= length) return
        val (i, offset) = locate(caret)
        val text = lines[i].text
        remove(caret, caret + if (offset + 1 < text.length && Character.isSurrogatePair(text[offset], text[offset + 1])) 2 else 1)
    }

    /** Return (`handle_return_markdown`, `handle_list_return`, `break_paragraph`). */
    private fun newLine() {
        val (i, offset) = locate(caret)
        val line = lines[i]
        val style = styleAtCaret()
        val atEnd = offset == line.length
        if (line.solid) return become(lines.take(i + 1) + Block(emptyList()) + lines.drop(i + 1), startOf(i) + line.length + 1)
        // Out of a heading or a quote onto a plain line.
        if (atEnd && (line.heading > 0 || line.marginLeft > 0)) {
            return become(lines.take(i + 1) + Block(emptyList()) + lines.drop(i + 1), caret + 1)
        }
        // Out of a list from an empty item, still in its style.
        if (line.list != null && line.isEmpty) return change(i) { it.plain().copy(style = style) }
        val first = line.with(line.cut(0, offset))
        val second = line.with(line.cut(offset, line.length)).copy(style = style, checked = line.checked?.let { false })
        become(lines.take(i) + first + second + lines.drop(i + 1), caret + 1)
    }

    private fun insert(piece: String, style: Style) {
        val (i, offset) = locate(caret)
        val line = lines[i]
        if (line.solid) {
            // Beside a table: on a line of its own, after it unless before was asked for.
            val at = if (offset == 0) i else i + 1
            return become(lines.take(at) + Block(listOf(Run.Text(piece, style))) + lines.drop(at), (0 until at).sumOf { lines[it].length + 1 } + piece.length)
        }
        val runs = line.cut(0, offset) + Run.Text(piece, style) + line.cut(offset, line.length)
        become(lines.take(i) + line.with(runs) + lines.drop(i + 1), caret + piece.length)
    }

    /**
     * Takes [from] until [to] out. Lines join in the first one's format,
     * unless nothing is left of it, as Qt joins them.
     */
    private fun remove(from: Int, to: Int) {
        val (i, a) = locate(from)
        val (j, b) = locate(to)
        val first = lines[i]
        val last = lines[j]
        if (i == j) {
            if (first.solid) return become(lines.take(i) + Block(emptyList()) + lines.drop(i + 1), startOf(i))
            return become(lines.take(i) + first.with(first.cut(0, a) + first.cut(b, first.length)) + lines.drop(i + 1), from)
        }
        val head = if (first.solid) null else first.with(first.cut(0, a))
        val tail = if (last.solid) null else last.with(last.cut(b, last.length))
        val middle = when {
            // A table stays unless the selection covers it.
            first.solid && a == 0 -> listOfNotNull(tail ?: last.takeIf { b == 0 })
            first.solid -> listOfNotNull(first, tail ?: last.takeIf { b == 0 })
            last.solid && b == 0 -> listOfNotNull(head, last)
            tail == null -> listOfNotNull(head)
            head!!.isEmpty -> listOf(tail.copy(style = first.style ?: Style()))
            else -> listOf(head.with(head.runs + tail.runs))
        }
        become(lines.take(i) + middle + lines.drop(j + 1), from)
    }

    // ── Markdown ─────────────────────────────────────────────────────

    /** A space after `-`, `1.`, `[]`, `#` or `>` at the start of a line makes it what that says. */
    private fun markLine() {
        val (i, offset) = locate(caret)
        val line = lines[i]
        val mark = line.text.substring(0, offset - 1)
        val number = mark.removeSuffix(".").takeIf { it.length < mark.length && it.isNotEmpty() && it.length < 9 && it.all(Char::isDigit) }?.toInt()
        val act: () -> Unit = when {
            mark == "-" || mark == "*" -> ({ list(ordered = false) })
            number != null -> ({ list(ordered = true, number = number) })
            mark == "[]" || mark == "[ ]" -> ({ check("☐ ") })
            mark == "[x]" || mark == "[X]" -> ({ check("☑ ") })
            mark == "#" || mark == "##" || mark == "###" -> ({ heading(mark.length) })
            mark == ">" -> ({ quote() })
            else -> return
        }
        // The line keeps the style its mark was typed in.
        val style = line.styleAt(0)
        remove(caret - offset, caret)
        if (lines[i].isEmpty) next = style
        act()
    }

    /** A closing `*`, `_`, `` ` `` or `~` formats what it closes (`detect_inline_emphasis`). */
    private fun markRun() {
        val (i, offset) = locate(caret)
        val text = lines[i].text.substring(0, offset)
        val (from, size) = emphasis(text) ?: return
        val mark = text.substring(offset - size)
        val base = startOf(i)
        val code = mark == "`"
        remove(base + offset - size, base + offset)
        remove(base + from, base + from + size)
        val until = base + offset - 2 * size
        restyle(base + from, until) {
            when (mark) {
                "**" -> it.copy(weight = 700)
                "~~" -> it.copy(strike = true)
                "`" -> it.copy(families = listOf("monospace"), background = CODE)
                else -> it.copy(italic = true)
            }
        }
        select(until)
        next = styleAtCaret().let {
            when {
                code -> it.copy(families = frame.bodyFamilies.take(1), background = null)
                mark == "**" -> it.copy(weight = 400)
                mark == "~~" -> it.copy(strike = false)
                else -> it.copy(italic = false)
            }
        }
    }

    /** Where the emphasis just closed at the end of [text] opens, and how long its mark is. */
    private fun emphasis(text: String): Pair<Int, Int>? {
        val last = text.lastOrNull()?.takeIf { it in "*_`~" } ?: return null
        val double = text.length > 1 && text[text.length - 2] == last && (last == '*' || last == '~')
        if (last == '~' && !double) return null
        val size = if (double) 2 else 1
        val close = text.length - size
        val from = text.substring(0, close).lastIndexOf(last.toString().repeat(size))
        if (from < 0) return null
        val inner = text.substring(from + size, close)
        if (inner.isEmpty() || inner.first().isWhitespace() || inner.last().isWhitespace()) return null
        if (double) return if (inner.first() == last || inner.last() == last) null else from to size
        if (from > 0 && text[from - 1] == last) return null
        if (last == '_' && from > 0 && !text[from - 1].isWhitespace()) return null
        return from to size
    }

    // ── Character style ──────────────────────────────────────────────

    /** What is typed at the caret, or over the selection, wears: the style picked for it, else that of the letter before its end (Qt's `charFormat`). */
    fun styleAtCaret(): Style = next ?: locate(end).let { (i, offset) -> lines[i].styleAt(offset) }

    /**
     * What the buttons show and switch: the first selected letter's style
     * (`_shown_char_format`), else the caret's. The caret can be at either end
     * of a selection, and the letter before it outside.
     */
    val shownStyle: Style get() {
        if (!selecting) return styleAtCaret()
        val (i, a) = locate(start)
        val first = (i..locate(end).first).firstOrNull { !lines[it].solid && (it > i || a < lines[it].length) } ?: return styleAtCaret()
        return lines[first].styleAt(if (first == i) a + 1 else 0)
    }

    /** Styles the selection, or what is typed next, and the bullets and numbers of the lines it starts. */
    fun style(how: (Style) -> Style) {
        if (selecting) {
            restyle(start, end, how)
            val (i, a) = locate(start)
            val (j, b) = locate(end)
            set(lines.mapIndexed { n, line -> if (n in i..j && (n > i || a == 0) && (n < j || b > 0)) line.marked() else line })
        } else {
            val style = how(styleAtCaret())
            val (i, _) = locate(caret)
            if (lines[i].isEmpty) change(i) { it.copy(style = (it.style ?: Style()).markerOf(style)) }
            next = style
        }
    }

    val bold: Boolean get() = (shownStyle.weight ?: frame.bodyWeight) >= 600
    fun toggleBold() = (!bold).let { on -> style { it.copy(weight = if (on) 700 else 400) } }
    fun toggleItalic() = (!shownStyle.italic).let { on -> style { it.copy(italic = on) } }
    fun toggleUnderline() = (!shownStyle.underline).let { on -> style { it.copy(underline = on) } }
    fun toggleStrike() = (!shownStyle.strike).let { on -> style { it.copy(strike = on) } }

    /** Text colour; null for the page's own ink. */
    fun colour(css: String?) = style { it.copy(color = css) }

    /** A highlight in [rgb] (`#rrggbb`) at the highlighter's own strength, or none. */
    fun highlight(rgb: String?) {
        val css = rgb?.let { val c = it.removePrefix("#").toInt(16); "rgba(${c shr 16 and 255},${c shr 8 and 255},${c and 255},$HIGHLIGHT)" }
        if (selecting) restyle(start, end) { it.copy(background = css) } else next = styleAtCaret().copy(background = css)
    }

    private fun restyle(from: Int, to: Int, how: (Style) -> Style) {
        if (from >= to) return
        var at = 0
        set(lines.map { line ->
            val a = from - at
            val b = to - at
            at += line.length + 1
            if (line.solid || b <= -1 || a > line.length) return@map line
            // The end of the line before holds the style this one is empty in.
            val own = if (a < 0) line.copy(style = how(line.style ?: Style())) else line
            if (b <= 0 || a >= line.length) return@map own
            own.with(line.cut(0, a) + line.cut(a, b).map { it.restyled(how) } + line.cut(b, line.length))
        })
    }

    // ── Lines ────────────────────────────────────────────────────────

    /** The line the caret is on, for what the buttons show. */
    val line: Block get() = lines[locate(caret).first]

    private fun selectedLines(): IntRange = locate(start).first..locate(end).first

    /** Makes the selected lines one new list (`create_list_at_cursor`). */
    private fun list(ordered: Boolean, number: Int = 1) {
        val carried = if (selecting) 0 else line.indent
        val list = ListFormat.atDepth(ordered, carried + 1, number)
        val style = next ?: styleAtCaret()
        edit { if (it.isEmpty) it.copy(style = (it.style ?: Style()).markerOf(style)).itemOf(list, carried) else it.itemOf(list, carried) }
    }

    private fun Block.itemOf(list: ListFormat, carried: Int) =
        copy(kind = Block.Kind.LIST_ITEM, list = list, indent = indent - carried).marked()

    /** Bullets or numbers on the selected lines, or off again when they all have them. */
    fun toggleList(ordered: Boolean) {
        val on = selectedLines().map { lines[it] }.filter { !it.solid }
        if (on.isNotEmpty() && on.all { it.list?.ordered == ordered }) return edit { it.plain() }
        edit { if (it.list != null) it.plain() else it }
        list(ordered)
    }

    private fun check(box: String) = prefix { box }

    /** A box to tick in front of each selected line, or none again when they all have one. */
    fun toggleChecks() {
        val on = selectedLines().map { lines[it] }.filter { !it.solid }
        if (on.isEmpty() || !on.all { it.isCheck }) return prefix { if (it.isCheck) "" else "☐ " }
        val at = intArrayOf(anchor, caret)
        for (i in selectedLines().reversed()) {
            val from = startOf(i)
            val gone = if (lines[i].text.startsWith("☐ ") || lines[i].text.startsWith("☑ ")) 2 else if (lines[i].isCheck) 1 else 0
            set(lines.toMutableList().also { it[i] = lines[i].with(lines[i].cut(gone, lines[i].length)) })
            for (k in 0..1) if (at[k] > from) at[k] = maxOf(from, at[k] - gone)
        }
        anchor = at[0].coerceIn(0, length)
        caret = at[1].coerceIn(0, length)
    }

    private fun prefix(box: (Block) -> String) {
        val at = intArrayOf(anchor, caret)
        for (i in selectedLines().reversed()) {
            val line = lines[i]
            val mark = if (line.solid) "" else box(line)
            if (mark.isEmpty()) continue
            val from = startOf(i)
            val style = if (line.isEmpty) next ?: line.style ?: Style() else line.styleAt(0)
            set(lines.toMutableList().also { it[i] = line.with(listOf(Run.Text(mark, style)) + line.runs) })
            for (k in 0..1) if (at[k] >= from) at[k] += mark.length
        }
        anchor = at[0].coerceIn(0, length)
        caret = at[1].coerceIn(0, length)
    }

    /** Ticks or unticks the line at [i] (`_toggle_checkbox_block`); false when there is nothing to tick. */
    fun tick(i: Int): Boolean {
        val line = lines.getOrNull(i)?.takeIf { it.isCheck } ?: return false
        val mark = if (line.text[0] == '☐') "☑" else "☐"
        set(lines.toMutableList().also { it[i] = line.with(listOf(Run.Text(mark, line.styleAt(0))) + line.cut(1, line.length)) })
        return true
    }

    /** Tab and Shift+Tab, or the indent buttons, on the selected lines (`apply_indent_at_cursor`). */
    fun indent(by: Int) {
        for (i in selectedLines()) {
            val line = lines.getOrNull(i) ?: break
            val list = line.list
            val changed = when {
                line.solid -> continue
                list == null -> line.copy(indent = maxOf(0, line.indent + by))
                list.indent + by < 1 -> line.plain()
                else -> {
                    val wanted = ListFormat.atDepth(list.ordered, list.indent + by)
                    line.copy(list = neighbour(i, wanted) ?: wanted)
                }
            }
            set(lines.toMutableList().also { it[i] = changed })
        }
    }

    /** The Tab key: past the start of a line of plain text it moves only what follows. */
    fun tab(back: Boolean = false) {
        val (_, offset) = locate(caret)
        if (selecting || line.list != null || offset == 0) return indent(if (back) -1 else 1)
        if (!back) insert("\t", styleAtCaret())
        else if (line.text[offset - 1] == '\t') remove(caret - 1, caret)
        else indent(-1)
    }

    /** A list like [wanted] that line [i] borders on, across list lines only (`_adjacent_list`). */
    private fun neighbour(i: Int, wanted: ListFormat): ListFormat? {
        for (step in intArrayOf(-1, 1)) {
            var n = i + step
            while (n in lines.indices) {
                val list = lines[n].list ?: break
                if (list.like(wanted)) return list
                n += step
            }
        }
        return null
    }

    /** Heading [level] 1 to 3 on the selected lines; 0, or the level they have, makes them plain text again. */
    fun toggleHeading(level: Int) = heading(if (level == line.heading) 0 else level)

    private fun heading(level: Int) {
        val lone = !selecting
        edit { line ->
            val size = if (level == 0) null else (if (line.heading > 0) frame.bodySizePt else line.styleAt(0).sizePt ?: frame.bodySizePt) * HEADING_SCALE[level]
            val how = { s: Style -> s.copy(sizePt = size, weight = if (level == 0) null else 700) }
            val styled = line.copy(heading = level, style = how((if (lone && line.isEmpty) next else null) ?: line.style ?: Style()))
            styled.with(line.runs.map { it.restyled(how) })
        }
        next = null
    }

    private fun quote() {
        edit { line ->
            val how = { s: Style -> s.copy(italic = true) }
            line.copy(marginLeft = QUOTE_MARGIN, style = how(line.style ?: Style())).with(line.runs.map { it.restyled(how) })
        }
        next = null
    }

    // ── Keeping it whole ─────────────────────────────────────────────

    private fun edit(how: (Block) -> Block) {
        val picked = selectedLines()
        set(lines.mapIndexed { i, line -> if (i in picked && !line.solid) how(line) else line })
    }

    private fun change(i: Int, how: (Block) -> Block) = set(lines.mapIndexed { n, line -> if (n == i) how(line) else line })

    private fun set(next: List<Block>) = settle(next)

    /** New lines with the caret at [at]; a style picked for what comes next is used up. */
    private fun become(next: List<Block>, at: Int) {
        anchor = at
        caret = at
        settle(next)
        this.next = null
    }

    /**
     * Lists number their items, there is always a line to type on, and an empty
     * line right above a table goes into it: Qt gives it no room. Typing before
     * the table brings a line back.
     */
    private fun settle(next: List<Block>) {
        val counts = HashMap<ListFormat, Int>()
        val numbered = next.map { line ->
            val list = line.list ?: return@map line
            val number = list.start + (counts[list] ?: 0)
            counts[list] = (counts[list] ?: 0) + 1
            if (line.number == number) line else line.copy(number = number)
        }
        lines = if (numbered.isEmpty() || numbered.last().solid) numbered + Block(emptyList()) else numbered
        for (i in lines.indices.reversed()) {
            val table = lines.getOrNull(i + 1)?.takeIf { it.kind == Block.Kind.TABLE && it.before == null } ?: continue
            if (lines[i].kind != Block.Kind.PARAGRAPH || !lines[i].isEmpty) continue
            val from = startOf(i)
            lines = lines.take(i) + table.copy(before = lines[i]) + lines.drop(i + 2)
            if (anchor > from) anchor--
            if (caret > from) caret--
        }
        anchor = anchor.coerceIn(0, length)
        caret = caret.coerceIn(0, length)
    }

    companion object {
        /** `markdown_autoformat.HEADING_SCALE`, by level. */
        private val HEADING_SCALE = listOf(1.0, 1.8, 1.5, 1.25)
        private const val QUOTE_MARGIN = 18.0
        /** Inline code's tint, and how strong a highlight is (90 of 255), in Qt's spelling. */
        private const val CODE = "rgba(135,131,120,0.156863)"
        private const val HIGHLIGHT = "0.352941"

        /** Line breaks go into the text they are in, and text of one style is one run. */
        private fun joined(b: Block): Block = if (b.solid) b else b.with(b.runs.map { if (it is Run.Break) Run.Text(" ", it.style) else it })
    }
}

// ── A line's text and runs ───────────────────────────────────────────

internal val Run.length: Int get() = when (this) {
    is Run.Text -> text.length
    is Run.Equation, is Run.Break -> 1
    is Run.Anchor -> 0
}

val Block.length: Int get() = if (solid) 1 else runs.sumOf { it.length }

/** The line as a keyboard sees it: U+FFFC for a formula, a table or a rule. */
val Block.text: String get() = if (solid) "￼" else runs.joinToString("") {
    when (it) { is Run.Text -> it.text; is Run.Equation -> "￼"; is Run.Break -> " "; is Run.Anchor -> "" }
}

/** Starts with a box to tick. */
val Block.isCheck: Boolean get() = !solid && (runs.firstOrNull { it.length > 0 } as? Run.Text)?.text?.firstOrNull().let { it == '☐' || it == '☑' }

private val Run.styled: Style? get() = when (this) {
    is Run.Text -> style
    is Run.Equation -> style
    is Run.Break -> style
    is Run.Anchor -> null
}

private fun Run.restyled(how: (Style) -> Style): Run = when (this) {
    is Run.Text -> copy(style = how(style))
    is Run.Equation -> copy(style = how(style))
    is Run.Break -> copy(style = how(style))
    is Run.Anchor -> this
}

/** The style at [offset]: of the letter before it, at the start of the line the first one's, on an empty line the line's own. */
internal fun Block.styleAt(offset: Int): Style {
    var at = 0
    for (run in runs) {
        val style = run.styled ?: continue
        if (run.length == 0) continue
        at += run.length
        if (at >= maxOf(1, offset)) return style
    }
    return runs.lastOrNull { it.length > 0 }?.styled ?: style ?: Style()
}

/** The runs between [from] and [to]. */
internal fun Block.cut(from: Int, to: Int): List<Run> {
    val out = ArrayList<Run>()
    var at = 0
    for (run in runs) {
        val a = maxOf(from - at, 0)
        val b = minOf(to - at, run.length)
        if (run is Run.Text) { if (a < b) out += run.copy(text = run.text.substring(a, b)) }
        // A named place goes with the text after it.
        else if (run is Run.Anchor) { if (at in from until to) out += run }
        else if (a < b) out += run
        at += run.length
    }
    return out
}

/** This line holding [runs], text of one style as one run. */
internal fun Block.with(runs: List<Run>): Block {
    val out = ArrayList<Run>(runs.size)
    for (run in runs) {
        val last = out.lastOrNull()
        if (run is Run.Text && last is Run.Text && last.style == run.style) out[out.lastIndex] = last.copy(text = last.text + run.text)
        else if (run !is Run.Text || run.text.isNotEmpty()) out += run
    }
    return copy(runs = out)
}

/** Out of its list, flush left. */
private fun Block.plain(): Block = if (list == null) this else copy(kind = Block.Kind.PARAGRAPH, list = null, number = 0, indent = 0)

/** Its own style brought in step with its first word, which is what a bullet is drawn in. */
private fun Block.marked(): Block = (runs.firstOrNull { it.length > 0 } as? Run.Text)?.let { copy(style = (style ?: Style()).markerOf(it.style)) } ?: this
