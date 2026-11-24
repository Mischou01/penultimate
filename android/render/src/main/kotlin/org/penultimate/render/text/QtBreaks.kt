package org.penultimate.render.text

/**
 * Where Qt lets a line break, and which characters it treats as spaces and
 * as letter boundaries: a port of `getLineBreaks` in Qt 6.11's
 * qunicodetools.cpp (Unicode 17, UAX #14), so the phone wraps text where the
 * desktop does rather than where Android would.
 *
 * Left out, as no note needs them: Hangul tailoring and the Brahmic syllable
 * rule (LB28a), and LB30b (emoji modifiers after unassigned pictographs).
 */
object QtBreaks {
    /** Per UTF-16 index (and one past the end): may a line start here, must it, is this a space, a letter's start. */
    class Attributes(val lineBreak: BooleanArray, val mandatory: BooleanArray, val whiteSpace: BooleanArray, val grapheme: BooleanArray)

    fun analyse(s: CharSequence): Attributes {
        val len = s.length
        val lineBreak = BooleanArray(len + 1)
        val mandatory = BooleanArray(len + 1)
        val whiteSpace = BooleanArray(len + 1)
        val grapheme = BooleanArray(len + 1)
        lineBreaks(s, lineBreak, mandatory)
        var i = 0
        var previous = -1
        while (i < len) {
            val cp = Character.codePointAt(s, i)
            whiteSpace[i] = isSpace(cp)
            grapheme[i] = previous < 0 || !(isExtend(cp) || previous == ZWJ_CHAR || (previous == '\r'.code && cp == '\n'.code))
            previous = cp
            i += Character.charCount(cp)
        }
        grapheme[len] = true
        return Attributes(lineBreak, mandatory, whiteSpace, grapheme)
    }

    /** `QChar::isSpace`. */
    fun isSpace(cp: Int): Boolean = cp == 0x20 || cp in 0x09..0x0d ||
        (cp > 127 && (cp == 0x85 || cp == 0xa0 || Character.getType(cp).let {
            it == Character.SPACE_SEPARATOR.toInt() || it == Character.LINE_SEPARATOR.toInt() || it == Character.PARAGRAPH_SEPARATOR.toInt()
        }))

    /** A space Qt's layout won't break at: those with a `<noBreak>` decomposition. */
    fun isNoBreakSpace(c: Char): Boolean = c == '\u00a0' || c == '\u2007' || c == '\u202f' || c == '\u0f0c' || c == '\u2011'

    private const val ZWJ_CHAR = 0x200d

    private fun isExtend(cp: Int): Boolean {
        val type = Character.getType(cp)
        return type == Character.NON_SPACING_MARK.toInt() || type == Character.ENCLOSING_MARK.toInt() ||
            type == Character.COMBINING_SPACING_MARK.toInt() || cp == ZWJ_CHAR || cp in 0xfe00..0xfe0f || cp in 0x1f3fb..0x1f3ff
    }

    // Qt's QUnicodeTables::LineBreakClass, in its order: the rules compare them.
    private const val OP = 0; private const val CL = 1; private const val CP = 2; private const val QU = 3
    private const val QU_PI = 4; private const val QU_PF = 5; private const val QU_19 = 6; private const val GL = 7
    private const val NS = 8; private const val EX = 9; private const val SY = 10; private const val IS = 11
    private const val PR = 12; private const val PO = 13; private const val NU = 14; private const val AL = 15
    private const val HL = 16; private const val ID = 17; private const val IN = 18; private const val HY = 19
    private const val WS_HY = 20; private const val HH = 21; private const val BA = 22; private const val WS_BA = 23
    private const val HYBA = 24; private const val BB = 25; private const val B2 = 26; private const val ZW = 27
    private const val CM = 28; private const val WJ = 29; private const val H2 = 30; private const val H3 = 31
    private const val JL = 32; private const val JV = 33; private const val JT = 34; private const val RI = 35
    private const val CB = 36; private const val EB = 37; private const val EM = 38; private const val AK = 39
    private const val AP = 40; private const val AS = 41; private const val VI = 42; private const val VF = 43
    private const val ZWJ = 44; private const val SA = 45; private const val SG = 46; private const val SP = 47
    private const val CR = 48; private const val LF = 49; private const val BK = 50

    private val NAMES = listOf(
        "OP", "CL", "CP", "QU", "", "", "", "GL", "NS", "EX", "SY", "IS", "PR", "PO", "NU", "AL", "HL", "ID", "IN", "HY", "",
        "HH", "BA", "", "", "BB", "B2", "ZW", "CM", "WJ", "H2", "H3", "JL", "JV", "JT", "RI", "CB", "EB", "EM", "AK", "AP",
        "AS", "VI", "VF", "ZWJ", "SA", "SG", "SP", "CR", "LF", "BK",
    )

    /** Unicode's classes as runs: [starts] ascending, each run's class in [kinds]. */
    private val starts: IntArray
    private val kinds: ByteArray

    init {
        val ids = NAMES.withIndex().filter { it.value.isNotEmpty() }.associate { it.value to it.index } + ("NL" to BK)
        val s = ArrayList<Int>()
        val k = ArrayList<Byte>()
        val stream = QtBreaks::class.java.getResourceAsStream("linebreak.txt") ?: error("linebreak.txt missing")
        stream.bufferedReader().useLines { lines ->
            for (line in lines) {
                if (line.isEmpty() || line[0] == '#') continue
                val space = line.indexOf(' ')
                s += line.substring(0, space).toInt(16)
                k += (ids[line.substring(space + 1)] ?: AL).toByte()
            }
        }
        starts = s.toIntArray()
        kinds = k.toByteArray()
    }

    private fun classOf(cp: Int): Int {
        var lo = 0
        var hi = starts.size - 1
        while (lo < hi) {
            val mid = (lo + hi + 1) ushr 1
            if (starts[mid] <= cp) lo = mid else hi = mid - 1
        }
        return kinds[lo].toInt()
    }

    /** Wide, fullwidth or halfwidth (East Asian), near enough for the rules that ask. */
    private fun eastAsian(cp: Int): Boolean = cp in 0x1100..0x115f || cp in 0x2e80..0x303e || cp in 0x3041..0xa4cf ||
        cp in 0xac00..0xd7a3 || cp in 0xf900..0xfaff || cp in 0xfe30..0xfe4f || cp in 0xff00..0xffee ||
        cp in 0x1f300..0x1f64f || cp in 0x1f900..0x1f9ff || cp in 0x20000..0x3fffd

    private fun category(cp: Int) = Character.getType(cp)
    private val PI = Character.INITIAL_QUOTE_PUNCTUATION.toInt()
    private val PF = Character.FINAL_QUOTE_PUNCTUATION.toInt()

    // Actions of the pair table (tr14-37's example table, as Qt extends it).
    private const val PB = 0; private const val DB = 1; private const val IB = 2; private const val CI = 3
    private const val CPB = 4; private const val HHB = 5; private const val INB = 6; private const val DN = 7

    /** Qt's breakTable, [before][after] over the classes up to VF. */
    private val TABLE = arrayOf(
        "00000000000000000000000000004000000000000000", // OP
        "10022022000011111122222221103011111111111111", // CL
        "10022022000011222122222221103011111111111111", // CP
        "20022022200022222122222222203022222222222222", // QU
        "00000000000000000000000000004000000000000000", // +Pi
        "20022022200022222222222222203022222222222222", // +Pf
        "20022022200022222222222222203022222222222222", // +19
        "20022022200022222222222222203022222222222222", // GL
        "10012022200011111122222221103011111111111111", // NS
        "10022022200011111122222221103011111111111111", // EX
        "10022022200011112122222221103011111111111111", // SY
        "10022022200071222122222221103011111111111111", // IS
        "10022022200011222222222221103022222112211111", // PR
        "10022022200011222122222221103011111111111111", // PO
        "60022022200022222122222221103011111111111111", // NU
        "60022022200022222122222221103011111111111111", // AL
        "60022022200022222122332331103011111111111111", // HL
        "10012022200012111122222221103011111111111111", // ID
        "10022022200011111122222221103011111111111111", // IN
        "50022025200055255522222225503055555511155555", // HY
        "50022025200055222522222225503055555511155555", // +WS
        "50022025200055255522222225503055555511155555", // HH
        "50022025200055555522222225503055555511155555", // BA
        "50022025200055522522222225503055555511155555", // +WS
        "00000000000000001000000000000000000000000000", // HYBA
        "20022022200022222222222222203022222212222222", // BB
        "10022022200011111122222221003011111111111111", // B2
        "11111111111111111111111111101111111111111111", // ZW
        "20022022200011222122222221103011111111111111", // CM
        "20022022200022222222222222203022222222222222", // WJ
        "10022022200012111122222221103011122111111111", // H2
        "10022022200012111122222221103011112111111111", // H3
        "10022022200012111122222221103022221111111111", // JL
        "10022022200012111122222221103011122111111111", // JV
        "10022022200012111122222221103011112111111111", // JT
        "10022022200011111122222221103011111211111111", // RI
        "10022022100011111111111111103011111111111111", // CB
        "10022022200012111122222221103011111111211111", // EB
        "10022022200012111122222221103011111111111111", // EM
        "10022022200011111122222221101011111111111122", // AK
        "10022022200011111122222221101011111111121211", // AP
        "10022022200011111122222221101011111111111122", // AS
        "10022022200011111122222221101011111111111111", // VI
        "10022022200011111122222221101011111111111111", // VF
    )

    // LB25, numbers: Qt's NS classes and actions.
    private const val N_XX = 0; private const val N_PRPO = 1; private const val N_OP = 2; private const val N_HY = 3
    private const val N_NU = 4; private const val N_SY = 5; private const val N_IS = 6; private const val N_CLCP = 7
    private const val A_NONE = 0; private const val A_START = 1; private const val A_CONTINUE = 2; private const val A_BREAK = 3
    private const val A_NEED_OPNU = 4; private const val A_CNEED_NU = 5; private const val A_CNEED_ISNU = 6
    private val ACTIONS = arrayOf("04101000", "04231000", "01132020", "00012000", "33332222", "33332222", "33332222", "32333333")

    private fun numberClass(c: Int) = when (c) {
        PR, PO -> N_PRPO; OP -> N_OP; HY -> N_HY; NU -> N_NU; SY -> N_SY; IS -> N_IS; CL, CP -> N_CLCP; else -> N_XX
    }

    private fun codeAt(s: CharSequence, i: Int): Int = if (i >= s.length) -1 else Character.codePointAt(s, i)

    private fun lineBreaks(s: CharSequence, lineBreak: BooleanArray, mandatory: BooleanArray) {
        val len = s.length
        var nestart = 0
        var nelast = N_XX
        var neactlast = A_NONE
        var lcls = LF
        var cls = lcls
        var lastCp = '\n'.code
        var i = 0
        while (i < len) {
            val pos = i
            var ucs4 = Character.codePointAt(s, i)
            if (ucs4 > 0xffff) i++
            var ncls = classOf(ucs4)
            var next = true // false: Qt's `next_no_cls_update`
            run step@{
                if (ncls == SA) {
                    val t = category(ucs4)
                    if (t == Character.NON_SPACING_MARK.toInt() || t == Character.COMBINING_SPACING_MARK.toInt()) ncls = CM
                }
                if (ncls == QU) {
                    val t = category(ucs4)
                    if (t == PI) {
                        // LB15a
                        if (lcls == BK || lcls == CR || lcls == LF || lcls == OP || lcls == QU || lcls == QU_PI ||
                            lcls == QU_PF || lcls == GL || lcls == SP || lcls == ZW) ncls = QU_PI
                    } else if (t == PF) {
                        // LB15b
                        val n = codeAt(s, i + 1)
                        val nncls = if (n < 0) LF else classOf(n)
                        if (nncls == SP || nncls == GL || nncls == WJ || nncls == CL || nncls == QU || nncls == QU_PI ||
                            nncls == QU_PF || nncls == CP || nncls == EX || nncls == IS || nncls == SY || nncls == BK ||
                            nncls == CR || nncls == LF || nncls == ZW) ncls = QU_PF
                    }
                }
                // LB20a: no break after a word-initial hyphen.
                if ((lcls >= SP || lcls == ZW || lcls == GL || lcls == CB) && (ncls == HY || ncls == HH)) {
                    ncls = if (ncls == HH) WS_BA else WS_HY
                }
                // LB15c: break before a decimal mark after a space, as in "subtract .5".
                if (ncls == IS && lcls == SP) {
                    val n = codeAt(s, i + 1)
                    if (n >= 0 && classOf(n) == NU) {
                        lineBreak[pos] = true
                        return@step
                    }
                }
                // LB21a
                if (lcls == HL && (ncls == HY || ncls == HH)) {
                    ncls = HYBA
                    return@step
                }
                // LB25: no breaks inside numbers.
                run {
                    val necur = numberClass(ncls)
                    var neact = ACTIONS[nelast][necur].digitToInt()
                    if (neactlast == A_CNEED_NU && necur != N_NU) neact = A_NONE
                    else if (neactlast == A_NEED_OPNU) neact = when (necur) { N_OP -> A_CNEED_ISNU; N_NU -> A_CONTINUE; else -> A_NONE }
                    else if (neactlast == A_CNEED_ISNU) neact = when (necur) { N_IS -> A_CNEED_NU; N_NU -> A_CONTINUE; else -> A_NONE }
                    when (neact) {
                        A_BREAK -> {
                            for (j in nestart + 1 until pos) lineBreak[j] = false
                            nelast = N_XX
                        }
                        A_NONE -> nelast = N_XX
                        A_NEED_OPNU, A_START -> {
                            if (neactlast == A_START || neactlast == A_CONTINUE) for (j in nestart + 1 until pos) lineBreak[j] = false
                            nestart = i
                            nelast = necur
                        }
                        else -> nelast = necur
                    }
                    neactlast = neact
                }
                // LB19a
                if (ncls == QU && lcls != SP && lcls != ZW) {
                    val n = codeAt(s, i + 1)
                    val nextNonEastAsian = n < 0 || classOf(n).let { it != CM && it <= SP } && !eastAsian(n)
                    if (!eastAsian(lastCp) || nextNonEastAsian) ncls = QU_19
                }
                if (lcls >= CR) {
                    // LB4, LB5
                    if (lcls > CR || ncls != LF) { lineBreak[pos] = true; mandatory[pos] = true }
                    return@step
                }
                if (ncls >= SP) {
                    if (ncls > SP) return@step // LB6
                    next = false // LB7
                    return@step
                }
                // LB19
                if (((ncls == QU || ncls == QU_19) && category(ucs4) != PI) || (cls == QU && category(lastCp) != PF)) {
                    if (lcls != SP && lcls != ZW && ncls != CM) return@step
                }
                if (ncls == CM || ncls == ZWJ) {
                    // LB9
                    if (lcls != ZW && lcls < SP) { next = false; return@step }
                }
                if (lcls == ZWJ) return@step // LB8a
                if (ncls == RI && lcls == RI) { ncls = SP; return@step } // LB30a
                if (cls >= SA) cls = AL
                var tcls = cls
                // LB10: a remaining combining mark or ZWJ is a letter A.
                if (tcls == CM || tcls == ZWJ) { tcls = AL; lastCp = 'A'.code }
                if (ncls == CM || ncls == ZWJ) { ncls = AL; ucs4 = 'A'.code }
                when (TABLE[tcls][if (ncls < ZWJ) ncls else AL].digitToInt()) {
                    DB -> lineBreak[pos] = true
                    IB -> if (lcls == SP) lineBreak[pos] = true
                    CI -> if (lcls != SP) { next = false; return@step } else lineBreak[pos] = true
                    CPB -> if (lcls != SP) { next = false; return@step }
                    HHB -> if (lcls != HL) lineBreak[pos] = true
                    INB -> if (eastAsian(ucs4) || lcls == SP) lineBreak[pos] = true
                    DN -> if (neactlast == A_NONE || neactlast > A_BREAK) lineBreak[pos] = true
                }
            }
            if (next && ncls != CM && ncls != ZWJ) {
                cls = ncls
                lastCp = ucs4
            }
            lcls = ncls
            i++
        }
        if (ACTIONS[nelast][N_XX].digitToInt() == A_BREAK) for (j in nestart + 1 until len) lineBreak[j] = false
        lineBreak[0] = false
        mandatory[0] = false
        lineBreak[len] = true
        mandatory[len] = true
    }
}
