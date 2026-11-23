package org.penultimate.render.text

import org.penultimate.format.html.TableFormat
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.min

/**
 * Where Qt puts a table's columns and rows: a port of the column part of
 * `QTextDocumentLayoutPrivate::layoutTable` (qtextdocumentlayout.cpp, Qt 6.10),
 * without column spans, which the desktop never writes. Plain Kotlin, so the
 * numbers can be checked on the JVM.
 */
class QtTable(private val format: TableFormat, private val columns: Int, private val rows: Int) {
    /** A frame border; collapsed, the table's own lines. */
    private val border = format.border.toFloat()
    private val collapse = format.collapse
    private val grid = collapse && format.border >= 1
    private val borderCell = if (collapse) 0f else border
    private val spacing = if (collapse) 0f else qtRound(format.cellSpacing.toFloat())
    private val pad = format.cellPadding.toFloat()

    // Collapsed, the outer lines are half inside the table.
    private val outer = if (collapse) qtRound(edge(true) / 2f) else border

    /** Width of one grid line where cells meet, or along the outside. */
    private fun edge(outermost: Boolean): Float = when {
        !grid -> 0f
        outermost && border > 1f -> border
        else -> 1f
    }

    /** A cell's padding on one side, with its half of a collapsed line. */
    fun padLeft(column: Int) = pad + if (collapse) edge(column == 0) / 2f else 0f
    fun padRight(column: Int) = pad + if (collapse) edge(column == columns - 1) / 2f else 0f
    fun padTop(row: Int) = pad + if (collapse) edge(row == 0) / 2f else 0f
    fun padBottom(row: Int) = pad + if (collapse) edge(row == rows - 1) / 2f else 0f

    /** The table's outer width when [available] is what its parent offers. */
    fun outerWidth(available: Float): Float = when {
        format.width == null -> available
        format.width!!.percent -> available * format.width!!.value.toFloat() / 100f
        else -> format.width!!.value.toFloat()
    }

    /**
     * Column widths. [minContent] and [maxContent] are per column, the widest
     * cell content (text only, padding not included): its widest letter, and
     * its longest line unwrapped.
     */
    fun widths(available: Float, minContent: FloatArray, maxContent: FloatArray): FloatArray {
        val contents = outerWidth(available) - 2 * border
        var remaining = contents - columns * 2 * borderCell - (columns - 1) * spacing - 2 * spacing
        if (collapse) remaining -= 2 * outer
        val initialTotal = remaining

        val widths = FloatArray(columns)
        val mins = FloatArray(columns) { c -> max(1f, ceil(minContent[c] + padLeft(c) + padRight(c))) }
        val maxs = FloatArray(columns) { c -> max(mins[c], ceil(maxContent[c] + padLeft(c) + padRight(c))) }
        val constraints = List(columns) { format.columns.getOrNull(it) }

        var totalPercentage = 0f
        var variableCols = 0
        var totalMin = 0f
        for (c in 0 until columns) {
            val length = constraints[c]
            when {
                length == null -> {
                    variableCols++
                    widths[c] = mins[c]
                    remaining -= mins[c]
                }
                length.percent -> totalPercentage += length.value.toFloat()
                else -> {
                    mins[c] = max(length.value.toFloat(), mins[c])
                    widths[c] = mins[c]
                    remaining -= widths[c]
                }
            }
            totalMin += mins[c]
        }

        val totalPercented = initialTotal * totalPercentage / 100f
        var remainingMins = totalMin
        for (c in 0 until columns) {
            remainingMins -= mins[c]
            val length = constraints[c] ?: continue
            if (!length.percent) continue
            val percentWidth = totalPercented * length.value.toFloat() / totalPercentage
            val most = remaining - remainingMins
            widths[c] = if (percentWidth >= mins[c] && most > mins[c]) percentWidth.coerceIn(mins[c], most) else mins[c]
            remaining -= widths[c]
        }

        if (variableCols > 0 && remaining > 0) {
            val sized = (0 until columns).filter { constraints[it] == null }
            var last = remaining
            while (remaining > 0) {
                sized.forEachIndexed { k, c ->
                    val w = min(maxs[c] - widths[c], remaining / (sized.size - k))
                    widths[c] += w
                    remaining -= w
                }
                if (remaining == last) break
                last = remaining
            }
            // A table that only fits its content stops there.
            if (remaining > 0 && format.width != null) {
                val each = remaining / variableCols
                for (c in sized) widths[c] += each
            }
        }

        // Whole pixels, each column carrying the last one's rounding on.
        var error = 0f
        for (c in 0 until columns) {
            val orig = widths[c]
            widths[c] = qtRound(widths[c] - error)
            error = widths[c] - orig
        }
        return widths
    }

    /** x of each column's left edge, its padding not included. */
    fun columnPositions(widths: FloatArray): FloatArray {
        val pos = FloatArray(columns)
        if (columns > 0) pos[0] = outer + spacing + border
        for (c in 1 until columns) pos[c] = pos[c - 1] + widths[c - 1] + 2 * borderCell + spacing
        return pos
    }

    /** A row's height from its tallest cell's content: Qt rounds it to whole pixels. */
    fun rowHeight(row: Int, content: Float): Float = qtRound(padTop(row) + content + padBottom(row))

    /** y of each row's top edge, from [rowHeight]s. */
    fun rowPositions(heights: FloatArray): FloatArray {
        val pos = FloatArray(rows)
        // Unlike the sides, the top keeps a whole border's width even when collapsed.
        if (rows > 0) pos[0] = border + spacing + border
        for (r in 1 until rows) pos[r] = pos[r - 1] + heights[r - 1] + 2 * borderCell + spacing
        return pos
    }

    /** The table's full width from its left edge. */
    fun width(columnPositions: FloatArray, widths: FloatArray): Float =
        if (columns == 0) 2 * outer else columnPositions[columns - 1] + widths[columns - 1] + borderCell + spacing + outer + if (collapse) border else 0f

    /** The table's full height below its top edge. */
    fun height(rowPositions: FloatArray, heights: FloatArray): Float =
        if (rows == 0) 2 * outer else rowPositions[rows - 1] + heights[rows - 1] + borderCell + spacing + outer + if (collapse) border else 0f

    /** Lines: collapsed, the grid sits a border's width before each cell edge. */
    val gridShift: Float get() = if (collapse) border else 0f
    val drawsGrid: Boolean get() = grid
    val drawsCells: Boolean get() = !collapse && border > 0f
    val cellBorder: Float get() = borderCell

    private companion object {
        /** QFixed::round: halves go up. */
        fun qtRound(v: Float): Float = floor(v + 0.5f)
    }
}
