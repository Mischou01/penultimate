package org.penultimate.render


/**
 * The desktop's accent colourway (`core/accent.py`): one seed colour, four
 * roles per theme. HSL goes through Qt's own steps (16-bit channels, float
 * maths, hue in hundredths of a degree) so the phone lands on the laptop's
 * exact colours; `spec/render/accent.json` pins them.
 */
object Accent {
    /** id → (label, seed). */
    val PRESETS = linkedMapOf(
        "clay" to ("Clay" to "#c96442"),
        "sage" to ("Sage" to "#6f8f68"),
        "indigo" to ("Indigo" to "#6366a1"),
        "plum" to ("Plum" to "#8f5f86"),
        "amber" to ("Amber" to "#b8863a"),
        "slate" to ("Slate" to "#5f7684"),
    )
    const val DEFAULT = "clay"

    /** The four roles, as 0xRRGGBB. */
    data class Roles(val border: Int, val text: Int, val bg: Int, val selection: Int)

    private val DARK = listOf(1.135f to 0.596f, 1.326f to 0.776f, 0.268f to 0.198f, 0.383f to 0.239f)
    private val LIGHT = listOf(1.0f to 0.524f, 1.0f to 0.388f, 1.167f to 0.888f, 1.167f to 0.888f)
    private const val SAT_LOW = 0.30f
    private const val SAT_HIGH = 0.75f
    private const val MAX = 65535f

    /** A preset id or a "#rrggbb" seed; anything else is the default. */
    fun seedFor(value: String): Int =
        parse(PRESETS[value]?.second ?: value) ?: parse(PRESETS.getValue(DEFAULT).second)!!

    fun derive(value: String, dark: Boolean): Roles {
        val (hue0, sat0) = hueSat(seedFor(value))
        // A grey has no hue to build on: the default's then.
        val hue = if (hue0 < 0f) hueSat(seedFor(DEFAULT)).first else hue0
        val saturation = minOf(SAT_HIGH, maxOf(SAT_LOW, sat0))
        val roles = (if (dark) DARK else LIGHT).map { (factor, lightness) -> fromHsl(hue, minOf(1f, saturation * factor), lightness) }
        return Roles(roles[0], roles[1], roles[2], roles[3])
    }

    private fun parse(hex: String): Int? =
        hex.removePrefix("#").takeIf { it.length == 6 }?.toIntOrNull(16)

    private fun qRound(f: Float): Int = if (f >= 0f) (f + 0.5f).toInt() else (f - 0.5f).toInt()

    /** QColor's `hslHueF` (-1 for a grey) and `hslSaturationF`. */
    private fun hueSat(rgb: Int): Pair<Float, Float> {
        val r = ((rgb shr 16 and 0xFF) * 0x101) / MAX
        val g = ((rgb shr 8 and 0xFF) * 0x101) / MAX
        val b = ((rgb and 0xFF) * 0x101) / MAX
        val max = maxOf(r, g, b)
        val min = minOf(r, g, b)
        val delta = max - min
        val delta2 = max + min
        val lightness = 0.5f * delta2
        if (delta == 0f) return -1f to 0f
        val sat = if (lightness < 0.5f) delta / delta2 else delta / (2f - delta2)
        var hue = when (max) {
            r -> (g - b) / delta
            g -> 2f + (b - r) / delta
            else -> 4f + (r - g) / delta
        }
        hue *= 60f
        if (hue < 0f) hue += 360f
        return qRound(hue * 100f) / 36000f to qRound(sat * MAX) / MAX
    }

    /** `QColor.fromHslF(...).name()`, as 0xRRGGBB. */
    private fun fromHsl(hueF: Float, satF: Float, lightF: Float): Int {
        val hue = qRound(hueF * 36000f)
        val s = qRound(satF * MAX) / MAX
        val l = qRound(lightF * MAX) / MAX
        val channels = IntArray(3)
        if (s == 0f) channels.fill(qRound(l * MAX))
        else {
            val h = if (hue == 36000) 0f else hue / 36000f
            val temp2 = if (l < 0.5f) l * (1f + s) else l + s - l * s
            val temp1 = 2f * l - temp2
            val temp3 = floatArrayOf(h + 1f / 3f, h, h - 1f / 3f)
            for (i in 0 until 3) {
                var t = temp3[i]
                if (t < 0f) t += 1f else if (t > 1f) t -= 1f
                val six = t * 6f
                channels[i] = qRound(MAX * when {
                    six < 1f -> temp1 + (temp2 - temp1) * six
                    t * 2f < 1f -> temp2
                    t * 3f < 2f -> temp1 + (temp2 - temp1) * (2f / 3f - t) * 6f
                    else -> temp1
                })
            }
        }
        // QColor reads a 16-bit channel back to 8 bits rounding (qt_div_257), not truncating.
        return channels.fold(0) { acc, c -> acc shl 8 or ((c - (c shr 8) + 0x80) shr 8) }
    }
}
