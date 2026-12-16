package org.penultimate.render

import android.graphics.Color

/** The canvas colours of one theme (desktop: `canvas_scene._SCENE_THEME_LIGHT/DARK`). */
class Palette private constructor(
    val dark: Boolean,
    val empty: Int,
    val fixedWorkspace: Int,
    val fixedShadow: Int,
    val pageFill: Int,
    val fixedBorder: Int,
    val templateSurround: Int,
    val templateStrip: Int,
    val templateBorder: Int,
    val grid: Int,
    val dotGrid: Int,
    val lined: Int,
    val rule: Int,
    val music: Int,
    val text: Int,
) {
    /**
     * What ink stored as [stored] is drawn in. Pure black and white are the
     * default pen and follow the theme; anything else was picked on purpose.
     */
    fun ink(stored: String): Int {
        val color = parse(stored)
        val rgb = color and 0xFFFFFF
        if (rgb == 0x000000 || rgb == 0xFFFFFF) return if (dark) Color.WHITE else Color.BLACK
        return color or (0xFF shl 24)
    }

    companion object {
        val LIGHT = Palette(
            dark = false,
            empty = 0xFFECE9DF.toInt(),
            fixedWorkspace = 0xFFE6E2D6.toInt(),
            fixedShadow = Color.argb(28, 60, 50, 40),
            pageFill = 0xFFFBFAF4.toInt(),
            fixedBorder = 0xFFDAD9D4.toInt(),
            templateSurround = 0xFFECE9DF.toInt(),
            templateStrip = 0xFFFBFAF4.toInt(),
            templateBorder = 0xFFE1DED2.toInt(),
            grid = 0xFFE6E2D5.toInt(),
            dotGrid = 0xFFCDC9BB.toInt(),
            lined = 0xFFDDD9C9.toInt(),
            rule = 0xFFD0CCBB.toInt(),
            music = 0xFFD4CFBD.toInt(),
            text = 0xFF3D3929.toInt(),
        )
        val DARK = Palette(
            dark = true,
            empty = 0xFF1F1E1D.toInt(),
            fixedWorkspace = 0xFF1B1B19.toInt(),
            fixedShadow = Color.argb(50, 0, 0, 0),
            pageFill = 0xFF2A2A27.toInt(),
            fixedBorder = 0xFF3E3E38.toInt(),
            templateSurround = 0xFF1B1B19.toInt(),
            templateStrip = 0xFF2A2A27.toInt(),
            templateBorder = 0xFF3E3E38.toInt(),
            grid = 0xFF34332E.toInt(),
            dotGrid = 0xFF45443D.toInt(),
            lined = 0xFF3A3933.toInt(),
            rule = 0xFF454339.toInt(),
            music = 0xFF45443D.toInt(),
            text = 0xFFE8E5DC.toInt(),
        )

        /**
         * Qt's QColor reading: #rgb, #rrggbb, #aarrggbb, a name, or the html's
         * `rgb(r,g,b)` / `rgba(r,g,b,a)` (a text highlight is written as rgba); unreadable is black.
         */
        fun parse(value: String): Int {
            val v = value.trim()
            if (v.startsWith("rgb", ignoreCase = true)) return parseCssRgb(v) ?: Color.BLACK
            if (v.startsWith("#") && v.length == 4) {
                val r = v[1].digitToIntOrNull(16) ?: return Color.BLACK
                val g = v[2].digitToIntOrNull(16) ?: return Color.BLACK
                val b = v[3].digitToIntOrNull(16) ?: return Color.BLACK
                return Color.rgb(r * 17, g * 17, b * 17)
            }
            return try { Color.parseColor(v) } catch (e: IllegalArgumentException) { Color.BLACK }
        }
    }
}

internal fun parseCssRgb(v: String): Int? = org.penultimate.format.html.QtHtml.rgb(v)
