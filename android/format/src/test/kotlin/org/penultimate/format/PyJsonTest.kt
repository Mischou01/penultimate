package org.penultimate.format

import kotlinx.serialization.json.JsonPrimitive
import org.junit.jupiter.api.Test
import org.penultimate.format.json.PyJson
import org.penultimate.format.json.pyRepr
import kotlin.test.assertEquals

/** Spelling checked against Python itself: the expected strings came from `repr()` and `json.dumps`. */
class PyJsonTest {
    private val reprs = listOf(
        "0x0.0p+0" to "0.0",
        "-0x0.0p+0" to "-0.0",
        "0x1.0000000000000p+0" to "1.0",
        "0x1.999999999999ap-4" to "0.1",
        "0x1.3333333333334p-2" to "0.30000000000000004",
        "0x1.4f8b588e368f1p-17" to "1e-05",
        "0x1.a36e2eb1c432dp-16" to "2.5e-05",
        "0x1.ad7f29abcaf48p-24" to "1e-07",
        "0x1.a36e2eb1c432dp-14" to "0.0001",
        "0x1.437c5692b3cc5p-10" to "0.001234",
        "0x1.1c37937e08000p+53" to "1e+16",
        "0x1.c6bf526340000p+49" to "1000000000000000.0",
        "0x1.d6f34547e6b75p+26" to "123456789.12345679",
        "0x1.abf61b007e6b4p+30" to "1795000000.123456",
        "0x0.0000000000001p-1022" to "5e-324",
        "0x1.fffffffffffffp+1023" to "1.7976931348623157e+308",
        "0x1.0f0cf064dd592p+73" to "1e+22",
        "0x1.52d02c7e14af6p+76" to "1e+23",
        "0x1.0000000000000p+53" to "9007199254740992.0",
        "0x1.e000000000000p+6" to "120.0",
        "-0x1.c000000000000p+1" to "-3.5",
        "0x0.0000000000003p-1022" to "1.5e-323",
        "0x1.1111111111111p-6" to "0.016666666666666666",
        "0x1.5555555555555p-2" to "0.3333333333333333",
        "0x1.5555555555555p-1" to "0.6666666666666666",
        "0x1.9000000000000p+6" to "100.0",
        "0x1.aa535d3d0c000p+53" to "1.5e+16",
        "0x1.56a95319d63e1p+63" to "1.2345678901234567e+19",
        "0x1.1666666666666p+2" to "4.35",
        "0x1.9999999999999p-1" to "0.7999999999999999",
        "-0x1.06090e32eb7dbp+10" to "-1048.1414916324345",
        "0x1.61d574126c3c0p+7" to "176.91690118380757",
        "-0x1.0416f46903886p+9" to "-520.179333807683",
        "0x1.9fae1e9906da0p+8" to "415.6801543847778",
        "0x1.f6e197666d110p+8" to "502.8812164322162",
        "-0x1.b2789cae4cd0cp+10" to "-1737.8845630407477",
        "-0x1.e6d4fe8165cfbp+10" to "-1947.3280337805033",
        "0x1.517815c3a76f4p+10" to "1349.8763283858398",
        "-0x1.e14abea24dc8ap+9" to "-962.5839426879695",
        "-0x1.09ab462308307p+10" to "-1062.6761558132146",
        "0x1.efa513f0a4bccp+10" to "1982.5793420418513",
        "-0x1.dbc8ac560d610p+6" to "-118.9459699102083",
        "0x1.7376a842f090ap+59" to "8.364614512743887e+17",
        "0x1.a06d0053c3917p-12" to "0.00039713457702896096",
        "0x1.e6602db4c2cb0p-13" to "0.00023192200537667162",
        "0x1.9437107a0e97fp+39" to "868045307143.2968",
        "0x1.fd6267d571c47p-28" to "7.412518562014903e-09",
        "0x1.186b59d6a7bd4p-36" to "1.5939993976228117e-11",
        "0x1.a7ff1d1059115p-39" to "3.012676595157123e-12",
        "0x1.41b50d166b172p+16" to "82357.05112332644",
        "0x1.b8482a7e65de1p+38" to "472749088665.46686",
        "0x1.44bf9d18de214p+49" to "714129483611202.5",
        "0x1.c1057abe5161ep+51" to "3949634040007439.0",
        "0x1.945ec741d864ep-14" to "9.640937517254556e-05",
    )

    @Test
    fun `floats are spelled as Python's repr spells them`() {
        for ((hex, repr) in reprs) {
            val value = java.lang.Double.parseDouble(hexToJava(hex))
            assertEquals(repr, pyRepr(value), hex)
        }
    }

    @Test
    fun `strings are escaped as json dumps escapes them`() {
        val text = "\u00dc\ud83c\udf89\n\t\"\\/\u007f\u0001\u00e9"
        assertEquals("\"\\u00dc\\ud83c\\udf89\\n\\t\\\"\\\\/\\u007f\\u0001\\u00e9\"", PyJson.compact(JsonPrimitive(text)))
    }

    @Test
    fun `indented output matches json dumps with indent`() {
        val value = PyJson.parse("""{"a":[1,{"b":[]},{}],"c":"x"}""")
        assertEquals("{\n  \"a\": [\n    1,\n    {\n      \"b\": []\n    },\n    {}\n  ],\n  \"c\": \"x\"\n}", PyJson.indented(value, 2))
    }

    /** Python's float.hex() to a Java hex float literal. */
    private fun hexToJava(hex: String): String = when (hex) {
        "inf" -> "Infinity"
        "-inf" -> "-Infinity"
        else -> hex
    }
}
