package org.penultimate.format.search

import org.penultimate.format.html.QtHtml
import java.text.Normalizer

/** Words on a page with what carries them: a text box, or a PDF card. */
class Words(val uid: String, val text: String)

/** A line of handwriting as the desktop read it; [rect] is x, y, width, height on the page. */
class InkLine(val text: String, val rect: DoubleArray?) {
    internal val folded by lazy { Search.fold(text) }
}

/** What there is to find on one page. */
class SearchPage(
    val sectionUid: String,
    val sectionTitle: String,
    val uid: String,
    val title: String,
    val boxes: List<Words> = emptyList(),
    val ink: List<InkLine> = emptyList(),
    val pdfs: List<Words> = emptyList(),
)

/** A page that matches: its first match, and how many there are. */
data class SearchHit(
    val sectionUid: String,
    val sectionTitle: String,
    val pageUid: String,
    val pageTitle: String,
    val source: Source,
    /** The text box or PDF card the match is in; empty for handwriting and titles. */
    val uid: String,
    val snippet: String,
    val matchStart: Int,
    val matchLength: Int,
    /** 0 when only the title matches. */
    val count: Int,
    /** Where the handwriting is on the page. */
    val rect: List<Double>? = null,
    /** Found only by allowing for misread letters. */
    val approximate: Boolean = false,
) {
    enum class Source { TYPED, INK, PDF, TITLE }
}

/**
 * Search as the desktop does it (`core/text_search.py`; pinned by
 * `spec/fixtures/search.json`): typed text and titles match exactly, whatever
 * the case. Handwriting is compared by its letters and digits alone, since the
 * recogniser loses spaces, dots and accents, and when nothing on a page matches
 * exactly it may be a few letters off.
 *
 * Text in PDFs is the phone's own addition: exact like typed text, and behind
 * typed text and handwriting when a page has several.
 */
object Search {
    /** Python's `\s`, spelled out: Android's regex rejects Java's `(?U)`. */
    private const val S = """[\t\n\x0B\f\r\x1C-\x1F \x85\xA0  -     　]"""
    private val SPACE = Regex("$S+")
    private val DROP = Regex("<(style|script|head)\\b[^>]*>.*?</\\1>", setOf(RegexOption.IGNORE_CASE, RegexOption.DOT_MATCHES_ALL))
    private val BREAK = Regex("<$S*(?:br|/p|/div|/h[1-6]|/li|/tr)$S*/?>", RegexOption.IGNORE_CASE)
    private val TAG = Regex("<[^>]+>")

    /** Stands in a text box's text for an equation or a picture. */
    private const val OBJECT = '￼'

    /** What Android's PDF text has where a word was hyphenated at a line's end. */
    private const val HYPHEN = '￾'

    private fun Char.isSpace() = when (code) {
        in 0x09..0x0D, in 0x1C..0x20, 0x85, 0xA0, 0x1680, in 0x2000..0x200A, 0x2028, 0x2029, 0x202F, 0x205F, 0x3000 -> true
        else -> false
    }

    /** A text box's stored html as plain text on one line. */
    fun plain(html: String): String {
        if (html.isEmpty()) return ""
        val text = html.replace(DROP, " ").replace(BREAK, " ").replace(TAG, "")
        return QtHtml.unescape(text).replace(OBJECT.toString(), "").replace(SPACE, " ").trim { it.isSpace() }
    }

    /** [raw] text on one line, hyphenated words joined, with where each character came from. */
    private fun flat(raw: String): Pair<String, IntArray> {
        val out = StringBuilder(raw.length)
        val from = IntArray(raw.length)
        var gap = -1
        var joining = false
        for ((i, c) in raw.withIndex()) when {
            c == OBJECT -> {}
            c == HYPHEN -> { joining = true; gap = -1 }
            c.isSpace() -> if (!joining && gap < 0) gap = i
            else -> {
                if (gap >= 0 && out.isNotEmpty()) { from[out.length] = gap; out.append(' ') }
                gap = -1
                joining = false
                from[out.length] = i
                out.append(c)
            }
        }
        return out.toString() to from.copyOf(out.length)
    }

    /** A PDF page's characters as text to search. */
    fun plainPdf(raw: String): String = flat(raw).first

    /**
     * Where [query] first is in [raw], the text as it is laid out (line breaks,
     * tabs and all): the characters from the first matching to the last.
     */
    fun locate(raw: String, query: String): IntRange? = places(raw, query).firstOrNull()

    /** As [locate], every place one after another. */
    fun places(raw: String, query: String): Sequence<IntRange> {
        val needle = needle(query)
        if (needle.isEmpty()) return emptySequence()
        val (text, from) = flat(raw)
        val low = lower(text)
        return generateSequence(low.indexOf(needle)) { low.indexOf(needle, it + needle.length) }.takeWhile { it >= 0 }
            .map { from[it]..from[it + needle.length - 1] }
    }

    /** The handwritten lines [query] is in, two where it runs on to the next; with [near], a few letters off as well. */
    fun inkLines(lines: List<InkLine>, query: String, near: Boolean): List<List<InkLine>> {
        val folded = fold(needle(query)).text
        val budget = if (near) errorBudget(folded) else 0
        if (folded.isEmpty() || near && budget == 0) return emptyList()
        return searchInk(lines, folded, budget).map { listOfNotNull(it.line, it.next) }.distinct()
    }

    private fun needle(query: String) = lower(query.trim { it.isSpace() })

    /** Lower case, letter by letter so that places in it are places in [text]. */
    private fun lower(text: String): String {
        val whole = text.lowercase()
        if (whole.length == text.length) return whole
        return String(CharArray(text.length) { text[it].lowercaseChar() })
    }

    /** Letters and digits only, lower case, without accents, and where each came from. */
    class Folded(val text: String, val from: IntArray)

    fun fold(text: String): Folded {
        val out = StringBuilder(text.length)
        val from = ArrayList<Int>(text.length)
        var i = 0
        while (i < text.length) {
            val c = text.codePointAt(i)
            if (isAlnum(c)) {
                if (c < 128) {
                    out.append(c.toChar().lowercaseChar())
                    from += i
                } else {
                    // Upper then lower is Python's casefold (ß is ss, ς is σ), but for ı, which that would make an i.
                    val letter = String(Character.toChars(c))
                    val parts = Normalizer.normalize(if (letter == "ı") letter else letter.uppercase().lowercase(), Normalizer.Form.NFKD)
                    var k = 0
                    while (k < parts.length) {
                        val p = parts.codePointAt(k)
                        if (isAlnum(p)) {
                            out.appendCodePoint(p)
                            repeat(Character.charCount(p)) { from += i }
                        }
                        k += Character.charCount(p)
                    }
                }
            }
            i += Character.charCount(c)
        }
        return Folded(out.toString(), from.toIntArray())
    }

    /** Python's `str.isalnum`, which counts ² and ½ too. */
    private fun isAlnum(c: Int) = Character.isLetterOrDigit(c) ||
        Character.getType(c).let { it == Character.OTHER_NUMBER.toInt() || it == Character.LETTER_NUMBER.toInt() }

    /** Shorter than this, half the dictionary is one letter from the other half. */
    private const val FUZZY_MIN_LENGTH = 5
    private const val FUZZY_CHARS_PER_ERROR = 5
    private const val FUZZY_MAX_ERRORS = 3

    /** How many letters a folded query may be off by; 0 is exact. */
    fun errorBudget(needle: String): Int =
        if (needle.length < FUZZY_MIN_LENGTH) 0 else minOf(FUZZY_MAX_ERRORS, needle.length / FUZZY_CHARS_PER_ERROR)

    /** Cut into one piece more than there may be errors, one piece has to be there whole. Rules most lines out cheaply. */
    private fun mightMatch(haystack: String, needle: String, maxErrors: Int): Boolean {
        val pieces = maxErrors + 1
        val size = needle.length / pieces
        return (0 until pieces).any { haystack.contains(needle.substring(it * size, (it + 1) * size)) }
    }

    /** Where [haystack] comes within [maxErrors] edits of [needle], as start and end (exclusive). */
    fun approximateFind(haystack: String, needle: String, maxErrors: Int): Pair<Int, Int>? {
        if (maxErrors <= 0 || needle.isEmpty() || haystack.isEmpty()) return null
        if (haystack.length + maxErrors < needle.length) return null
        if (!mightMatch(haystack, needle, maxErrors)) return null
        // Levenshtein with a free start, each cell carrying where its match began.
        val n = haystack.length
        var distances = IntArray(n + 1)
        var starts = IntArray(n + 1) { it }
        var nextDistances = IntArray(n + 1)
        var nextStarts = IntArray(n + 1)
        for ((depth, wanted) in needle.withIndex()) {
            nextDistances[0] = depth + 1
            nextStarts[0] = 0
            for (at in 1..n) {
                var best = distances[at - 1] + if (wanted != haystack[at - 1]) 1 else 0
                var start = starts[at - 1]
                if (distances[at] + 1 < best) { best = distances[at] + 1; start = starts[at] }
                if (nextDistances[at - 1] + 1 < best) { best = nextDistances[at - 1] + 1; start = nextStarts[at - 1] }
                nextDistances[at] = best
                nextStarts[at] = start
            }
            distances = nextDistances.also { nextDistances = distances }
            starts = nextStarts.also { nextStarts = starts }
        }
        var end = 0
        for (at in 1..n) if (distances[at] < distances[end]) end = at
        return if (distances[end] > maxErrors) null else starts[end] to end
    }

    /** A line that matches, what of it does, and the line it runs on to. */
    private class InkMatch(val line: InkLine, val start: Int, val length: Int, val next: InkLine?)

    private fun searchInk(lines: List<InkLine>, needle: String, maxErrors: Int): List<InkMatch> {
        val all = mutableListOf<InkMatch>()
        fun found(line: InkLine, start: Int, end: Int, next: InkLine? = null) {
            val from = line.folded.from
            val a = from[start]
            all += InkMatch(line, a, from[minOf(end, from.size) - 1] - a + 1, next)
        }
        val entries = lines.filter { it.text.isNotEmpty() }
        for (line in entries) {
            val text = line.folded.text
            if (maxErrors > 0) {
                val (a, b) = approximateFind(text, needle, maxErrors) ?: continue
                found(line, a, b)
                continue
            }
            var at = text.indexOf(needle)
            while (at >= 0) {
                found(line, at, at + needle.length)
                at = text.indexOf(needle, at + needle.length)
            }
        }
        // A phrase that runs on to the next line: the index keeps lines in reading order.
        for ((line, after) in entries.zipWithNext()) {
            val text = line.folded.text
            val joined = text + after.folded.text
            val (a, b) = (if (maxErrors > 0) approximateFind(joined, needle, maxErrors)
                else joined.indexOf(needle, maxOf(0, text.length - needle.length + 1)).takeIf { it >= 0 }?.let { it to it + needle.length }) ?: continue
            if (!(a < text.length && text.length < b)) continue
            found(line, a, text.length, after)
        }
        return all
    }

    private const val RADIUS = 36

    private fun snippet(text: String, start: Int, length: Int): Pair<String, Int> {
        var lo = maxOf(0, start - RADIUS)
        var hi = minOf(text.length, start + length + RADIUS)
        // Never half of an emoji.
        if (lo > 0 && text[lo].isLowSurrogate()) lo--
        if (hi < text.length && text[hi].isLowSurrogate()) hi++
        val prefix = if (lo > 0) "… " else ""
        return prefix + text.substring(lo, hi) + (if (hi < text.length) " …" else "") to prefix.length + start - lo
    }

    /** The first of [words] holding [needle], where, and how often it is in all of them. */
    private fun exact(words: List<Words>, needle: String): Pair<Pair<Words, Int>?, Int> {
        var first: Pair<Words, Int>? = null
        var total = 0
        for (w in words) {
            val low = lower(w.text)
            var at = low.indexOf(needle)
            if (at >= 0 && first == null) first = w to at
            while (at >= 0) {
                total++
                at = low.indexOf(needle, at + needle.length)
            }
        }
        return first to total
    }

    /** The match to show for [page], looking only in [sources] (a title counts as typed). */
    fun page(page: SearchPage, query: String, sources: Set<SearchHit.Source> = SearchHit.Source.entries.toSet()): SearchHit? {
        val needle = needle(query)
        if (needle.isEmpty()) return null
        fun hit(source: SearchHit.Source, uid: String, text: String, start: Int, length: Int, count: Int,
                rect: DoubleArray? = null, approximate: Boolean = false): SearchHit {
            val (snippet, at) = snippet(text, start, length)
            return SearchHit(page.sectionUid, page.sectionTitle, page.uid, page.title, source, uid, snippet, at, length, count, rect?.toList(), approximate)
        }
        val typed = SearchHit.Source.TYPED in sources
        val (box, boxes) = if (typed) exact(page.boxes, needle) else null to 0
        val (pdf, pdfs) = if (SearchHit.Source.PDF in sources) exact(page.pdfs, needle) else null to 0
        val folded = if (SearchHit.Source.INK in sources && page.ink.isNotEmpty()) fold(needle).text else ""
        val (ink, lines) = if (folded.isNotEmpty()) searchInk(page.ink, folded, 0).let { it.firstOrNull() to it.size } else null to 0
        val total = boxes + lines + pdfs
        if (box != null) return hit(SearchHit.Source.TYPED, box.first.uid, box.first.text, box.second, needle.length, total)
        if (ink != null) return hit(SearchHit.Source.INK, "", ink.line.text, ink.start, ink.length, total, ink.line.rect)
        if (pdf != null) return hit(SearchHit.Source.PDF, pdf.first.uid, pdf.first.text, pdf.second, needle.length, total)
        if (folded.isNotEmpty() && errorBudget(folded) > 0) {
            val close = searchInk(page.ink, folded, errorBudget(folded))
            val near = close.firstOrNull()
            if (near != null) return hit(SearchHit.Source.INK, "", near.line.text, near.start, near.length, close.size, near.line.rect, approximate = true)
        }
        if (!typed) return null
        val at = lower(page.title).indexOf(needle)
        // A title is shown whole.
        return if (at < 0) null else SearchHit(page.sectionUid, page.sectionTitle, page.uid, page.title, SearchHit.Source.TITLE, "",
            page.title, at, needle.length, 0)
    }

    /** At most [limit] pages that match, in the notebook's order, with what is only nearly a match after the rest. */
    fun pages(pages: Sequence<SearchPage>, query: String, sources: Set<SearchHit.Source> = SearchHit.Source.entries.toSet(), limit: Int = LIMIT): List<SearchHit> =
        pages.mapNotNull { page(it, query, sources) }.take(limit).toList().sortedBy { it.approximate }

    const val LIMIT = 60
}
