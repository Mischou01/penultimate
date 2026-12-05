package org.penultimate.render.text

import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow

/**
 * Typed colours as they are shown, so they stay readable on either paper
 * (desktop: `core/readable_ink.py`, same rules). Only the drawing changes:
 * the file keeps the colours it was given.
 *
 * - Pure black and white are theme ink, as for the pen.
 * - Any other colour too faint against the paper has its lightness turned
 *   over, hue kept.
 * - An opaque background the text can't be read on becomes a highlight's tint.
 *   A colour and a background given together that read well on each other are
 *   left alone, whatever the paper.
 */
object Readable {
    /** WCAG's floor for large text. */
    const val MIN_CONTRAST = 3.0
    /** A text highlight's alpha. */
    const val TINT_ALPHA = 90

    private fun channel(v: Int): Double {
        val c = v / 255.0
        return if (c <= 0.04045) c / 12.92 else ((c + 0.055) / 1.055).pow(2.4)
    }

    fun luminance(argb: Int): Double =
        0.2126 * channel(argb shr 16 and 0xFF) + 0.7152 * channel(argb shr 8 and 0xFF) + 0.0722 * channel(argb and 0xFF)

    fun contrast(a: Int, b: Int): Double {
        val la = luminance(a)
        val lb = luminance(b)
        return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)
    }

    /** What text stored as [argb] is drawn in on [paper]. */
    fun text(argb: Int, dark: Boolean, paper: Int, ink: Int): Int {
        val rgb = argb and 0xFFFFFF
        if (rgb == 0x000000 || rgb == 0xFFFFFF) return ink
        if (contrast(argb, paper) >= MIN_CONTRAST) return argb
        val (h, s, l0) = hsl(argb)
        var l = if (dark) max(l0, 1 - l0) else min(l0, 1 - l0)
        val step = if (dark) 0.04 else -0.04
        while (l in 0.0..1.0) {
            val shown = fromHsl(h, s, l, argb ushr 24)
            if (contrast(shown, paper) >= MIN_CONTRAST) return shown
            l += step
        }
        return ink
    }

    /** (text, background) to draw a run in; null where the run has none (text: theme ink). */
    fun run(foreground: Int?, background: Int?, dark: Boolean, paper: Int, ink: Int): Pair<Int?, Int?> {
        val opaque = background != null && background ushr 24 == 0xFF
        if (foreground != null && opaque && contrast(foreground, background!!) >= MIN_CONTRAST) return foreground to background
        val shown = foreground?.let { text(it, dark, paper, ink) }
        val back = if (opaque && contrast(shown ?: ink, background!!) < MIN_CONTRAST) {
            (TINT_ALPHA shl 24) or (background and 0xFFFFFF)
        } else background
        return shown to back
    }

    private fun hsl(argb: Int): Triple<Double, Double, Double> {
        val r = (argb shr 16 and 0xFF) / 255.0
        val g = (argb shr 8 and 0xFF) / 255.0
        val b = (argb and 0xFF) / 255.0
        val hi = max(r, max(g, b))
        val lo = min(r, min(g, b))
        val l = (hi + lo) / 2
        if (hi == lo) return Triple(0.0, 0.0, l)
        val d = hi - lo
        val s = if (l > 0.5) d / (2 - hi - lo) else d / (hi + lo)
        val h = when (hi) {
            r -> (g - b) / d + (if (g < b) 6 else 0)
            g -> (b - r) / d + 2
            else -> (r - g) / d + 4
        } / 6
        return Triple(h, s, l)
    }

    private fun fromHsl(h: Double, s: Double, l: Double, alpha: Int): Int {
        fun hue(p: Double, q: Double, t0: Double): Double {
            val t = (t0 + 1) % 1
            return when {
                t < 1.0 / 6 -> p + (q - p) * 6 * t
                t < 0.5 -> q
                t < 2.0 / 3 -> p + (q - p) * (2.0 / 3 - t) * 6
                else -> p
            }
        }
        val (r, g, b) = if (s == 0.0) Triple(l, l, l) else {
            val q = if (l < 0.5) l * (1 + s) else l + s - l * s
            val p = 2 * l - q
            Triple(hue(p, q, h + 1.0 / 3), hue(p, q, h), hue(p, q, h - 1.0 / 3))
        }
        fun byte(v: Double) = (v * 255 + 0.5).toInt().coerceIn(0, 255)
        return (alpha shl 24) or (byte(r) shl 16) or (byte(g) shl 8) or byte(b)
    }
}
