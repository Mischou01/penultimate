package org.penultimate.format.json

import java.math.BigDecimal
import java.math.MathContext
import java.math.RoundingMode

/**
 * [value] spelled as Python's `repr()` spells a float, which is what every file
 * the desktop writes holds: the shortest decimal that reads back to the same
 * double, in fixed notation for decimal exponents -4..15 and as `1e-05` /
 * `1.5e+16` outside them. `Double.toString` differs (`1.0E-5`), and on older
 * Android runtimes is not always the shortest either.
 */
fun pyRepr(value: Double): String {
    if (value.isNaN()) return "NaN"
    if (value.isInfinite()) return if (value > 0) "Infinity" else "-Infinity"
    if (value == 0.0) return if (1.0 / value < 0) "-0.0" else "0.0"

    val shortest = shortestDecimal(Math.abs(value))
    val digits = shortest.unscaledValue().toString()
    val exponent = digits.length - 1 - shortest.scale()
    val sign = if (value < 0) "-" else ""

    if (exponent in -4..15) {
        val text = when {
            exponent < 0 -> "0." + "0".repeat(-exponent - 1) + digits
            digits.length > exponent + 1 -> digits.substring(0, exponent + 1) + "." + digits.substring(exponent + 1)
            else -> digits + "0".repeat(exponent + 1 - digits.length) + ".0"
        }
        return sign + text
    }
    val mantissa = if (digits.length == 1) digits else digits[0] + "." + digits.substring(1)
    val exp = Math.abs(exponent).toString().padStart(2, '0')
    return sign + mantissa + "e" + (if (exponent < 0) "-" else "+") + exp
}

/** The correctly rounded decimal with the fewest digits that reads back as [positive]. */
private fun shortestDecimal(positive: Double): BigDecimal {
    val exact = BigDecimal(positive)
    var low = 1
    var high = 17 // 17 significant digits always round-trip a double
    while (low < high) {
        val mid = (low + high) / 2
        if (exact.round(MathContext(mid, RoundingMode.HALF_EVEN)).toDouble() == positive) high = mid else low = mid + 1
    }
    return exact.round(MathContext(low, RoundingMode.HALF_EVEN)).stripTrailingZeros()
}
