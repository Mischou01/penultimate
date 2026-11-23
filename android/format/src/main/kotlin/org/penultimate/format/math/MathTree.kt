package org.penultimate.format.math

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.json.Py

/**
 * An equation tree (spec/format.md §8), read the way the desktop's
 * `MathNode.from_dict` reads it. Every slot is a [Row].
 */
sealed interface MathNode {
    data class Atom(val text: String, val latex: String? = null) : MathNode
    data class Row(val children: List<MathNode> = emptyList()) : MathNode
    data class Fraction(val num: Row, val den: Row) : MathNode
    data class Root(val radicand: Row, val index: Row?) : MathNode
    data class Script(val base: Row, val sup: Row?, val sub: Row?) : MathNode
    data class BigOp(val op: String, val lower: Row?, val upper: Row?) : MathNode {
        val glyph: String get() = MathSymbols.BIG_OPS[op] ?: op
    }
    data class Limit(val variable: Row, val to: Row?, val op: String) : MathNode {
        val name: String get() = MathSymbols.FUNCTIONS[op] ?: op.trimStart('\\')
    }
    data class Stack(val base: Row, val over: Row?, val under: Row?) : MathNode
    data class Brace(val body: Row, val label: Row?, val over: Boolean) : MathNode
    data class ExtArrow(val above: Row, val below: Row?, val left: Boolean) : MathNode
    data class Wrap(val body: Row, val kind: String) : MathNode
    data class Accent(val nucleus: Row, val kind: String) : MathNode
    data class Matrix(val rows: List<List<Row>>, val delim: String) : MathNode {
        val nRows: Int get() = rows.size
        val nCols: Int get() = rows.maxOfOrNull { it.size } ?: 0
    }

    companion object {
        /**
         * The tree in [json], or null where the desktop's reader would raise
         * (an unknown node type, a required slot missing): the desktop then
         * draws nothing for that equation, and so does the phone.
         */
        fun read(json: JsonElement?): MathNode? = try {
            node(json.obj())
        } catch (_: Malformed) {
            null
        }

        private class Malformed : Exception()

        private fun JsonElement?.obj(): JsonObject = this as? JsonObject ?: throw Malformed()

        private fun node(d: JsonObject): MathNode = when (Py.string(d["type"])) {
            "atom" -> Atom(Py.string(d["text"] ?: throw Malformed()) ?: throw Malformed(), d["latex"].optString())
            "row" -> row(d)
            "frac" -> Fraction(row(d["num"].obj()), row(d["den"].obj()))
            "root" -> Root(row(d["radicand"].obj()), d.optRow("index"))
            "script" -> Script(row(d["base"].obj()), d.optRow("sup"), d.optRow("sub"))
            "bigop" -> BigOp(d["op"].optString() ?: "\\sum", d.optRow("lower"), d.optRow("upper"))
            "limit" -> Limit(d.rowOrEmpty("var"), d.optRow("to"), d["op"].optString() ?: "\\lim")
            "stack" -> Stack(d.rowOrEmpty("base"), d.optRow("over"), d.optRow("under"))
            "brace" -> Brace(d.rowOrEmpty("body"), d.optRow("label"), d["over"]?.let { Py.truthy(it) } ?: true)
            "xarrow" -> ExtArrow(d.rowOrEmpty("above"), d.optRow("below"), Py.truthy(d["left"]))
            "wrap" -> Wrap(d.rowOrEmpty("body"), d["kind"].optString() ?: "boxed")
            "accent" -> Accent(row(d["nucleus"].obj()), d["kind"].optString() ?: "hat")
            "matrix" -> Matrix(
                (d["rows"] as? JsonArray ?: JsonArray(emptyList())).map { r ->
                    (r as? JsonArray ?: throw Malformed()).map { row(it.obj()) }
                },
                d["delim"].optString() ?: "pmatrix",
            )
            else -> throw Malformed()
        }

        /** `Row.from_dict`: reads `children` whatever the node says it is. */
        private fun row(d: JsonObject): Row {
            val kids = d["children"] ?: return Row()
            return Row((kids as? JsonArray ?: throw Malformed()).map { node(it.obj()) })
        }

        private fun JsonObject.optRow(key: String): Row? = this[key]?.takeIf { it !is JsonNull }?.let { row(it.obj()) }

        // `Row.from_dict(data.get(key, {}))`: absent is empty, null is an error.
        private fun JsonObject.rowOrEmpty(key: String): Row = this[key]?.let { row(it.obj()) } ?: Row()

        private fun JsonElement?.optString(): String? = if (this == null || this is JsonNull) null else Py.string(this)
    }
}

/** The symbol tables of the desktop's `math_model.py` that layout depends on. */
object MathSymbols {
    val RELATIONS: Map<String, String> = mapOf(
        "\\neq" to "≠", "\\leq" to "≤", "\\geq" to "≥", "\\approx" to "≈", "\\equiv" to "≡",
        "\\sim" to "∼", "\\propto" to "∝", "\\in" to "∈", "\\notin" to "∉", "\\subset" to "⊂",
        "\\subseteq" to "⊆", "\\cup" to "∪", "\\cap" to "∩", "\\supset" to "⊃", "\\supseteq" to "⊇",
        "\\ni" to "∋", "\\ll" to "≪", "\\gg" to "≫", "\\cong" to "≅", "\\simeq" to "≃",
        "\\perp" to "⊥", "\\parallel" to "∥", "\\mid" to "∣", "\\nmid" to "∤", "\\leqslant" to "⩽",
        "\\geqslant" to "⩾", "\\lesssim" to "≲", "\\gtrsim" to "≳", "\\lll" to "⋘", "\\ggg" to "⋙",
        "\\doteq" to "≐", "\\asymp" to "≍", "\\triangleq" to "≜", "\\coloneqq" to "≔",
        "\\subsetneq" to "⊊", "\\supsetneq" to "⊋", "\\sqsubseteq" to "⊑", "\\models" to "⊨",
        "\\vdash" to "⊢", "\\dashv" to "⊣",
    )

    val ARROWS: Map<String, String> = mapOf(
        "\\rightarrow" to "→", "\\leftarrow" to "←", "\\leftrightarrow" to "↔", "\\Rightarrow" to "⇒",
        "\\Leftarrow" to "⇐", "\\Leftrightarrow" to "⇔", "\\to" to "→", "\\mapsto" to "↦",
        "\\longrightarrow" to "⟶", "\\implies" to "⟹", "\\iff" to "⟺", "\\uparrow" to "↑",
        "\\downarrow" to "↓", "\\updownarrow" to "↕", "\\nearrow" to "↗", "\\searrow" to "↘",
        "\\longleftarrow" to "⟵", "\\longmapsto" to "⟼", "\\impliedby" to "⟸", "\\hookrightarrow" to "↪",
        "\\rightleftharpoons" to "⇌", "\\leadsto" to "⇝",
    )

    /** Operator names, set upright with a thin space around them. */
    val FUNCTIONS: Map<String, String> =
        ("sin cos tan cot sec csc arcsin arccos arctan sinh cosh tanh coth " +
            "log ln exp lim max min sup inf det gcd arg deg dim ker Pr").split(" ")
            .associate { "\\$it" to it } +
            mapOf("\\bmod" to "mod", "\\mod" to "mod", "\\liminf" to "lim inf", "\\limsup" to "lim sup")

    val BIG_OPS: Map<String, String> = mapOf(
        "\\sum" to "∑", "\\prod" to "∏", "\\int" to "∫", "\\iint" to "∬", "\\iiint" to "∭",
        "\\oint" to "∮", "\\bigcup" to "⋃", "\\bigcap" to "⋂", "\\bigoplus" to "⨁",
        "\\bigotimes" to "⨂", "\\bigodot" to "⨀", "\\bigsqcup" to "⨆", "\\biguplus" to "⨄",
        "\\bigwedge" to "⋀", "\\bigvee" to "⋁", "\\coprod" to "∐", "\\oiint" to "∯",
    )

    /** Matrix environment → (opening, closing) delimiter. */
    val MATRIX_DELIMS: Map<String, Pair<String, String>> = mapOf(
        "matrix" to ("" to ""), "pmatrix" to ("(" to ")"), "bmatrix" to ("[" to "]"),
        "vmatrix" to ("|" to "|"), "Bmatrix" to ("{" to "}"), "cases" to ("{" to ""),
    )

    val WRAP_FRAME = setOf("boxed")
    val WRAP_LETTERS = setOf("mathcal", "mathscr", "mathfrak", "mathbb", "mathbf", "boldsymbol")
    val WRAP_WORDS = setOf("pmod")

    private fun letters(capital: Int, small: Int, holes: Map<Char, String>): Map<Char, String> {
        val table = HashMap<Char, String>()
        for (i in 0 until 26) {
            table['A' + i] = String(Character.toChars(capital + i))
            table['a' + i] = String(Character.toChars(small + i))
        }
        table.putAll(holes)
        return table
    }

    private val SCRIPT = letters(0x1D49C, 0x1D4B6, mapOf(
        'B' to "ℬ", 'E' to "ℰ", 'F' to "ℱ", 'H' to "ℋ", 'I' to "ℐ", 'L' to "ℒ", 'M' to "ℳ",
        'R' to "ℛ", 'e' to "ℯ", 'g' to "ℊ", 'o' to "ℴ",
    ))

    /** Unicode's mathematical alphabets, per letter-style wrap. */
    val LETTER_STYLES: Map<String, Map<Char, String>> = mapOf(
        "mathcal" to SCRIPT,
        "mathscr" to SCRIPT,
        "mathfrak" to letters(0x1D504, 0x1D51E, mapOf('C' to "ℭ", 'H' to "ℌ", 'I' to "ℑ", 'R' to "ℜ", 'Z' to "ℨ")),
        "mathbb" to letters(0x1D538, 0x1D552, mapOf(
            'C' to "ℂ", 'H' to "ℍ", 'N' to "ℕ", 'P' to "ℙ", 'Q' to "ℚ", 'R' to "ℝ", 'Z' to "ℤ",
        )) + (0..9).associate { '0' + it to String(Character.toChars(0x1D7D8 + it)) },
    )
}
