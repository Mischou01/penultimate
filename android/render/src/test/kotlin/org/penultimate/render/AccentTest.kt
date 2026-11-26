package org.penultimate.render

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.jupiter.api.Test
import org.penultimate.format.json.PyJson
import java.io.File
import kotlin.test.assertEquals

/** The phone's accent colours are the desktop's, to the bit (spec/make_accent_golden.py). */
class AccentTest {
    @Test
    fun `every role in both themes matches the desktop`() {
        val golden = PyJson.parse(File(System.getProperty("golden") ?: "../../spec/render", "accent.json").readText()) as JsonObject
        for ((value, themes) in golden) {
            for (dark in listOf(false, true)) {
                val want = themes.jsonObject[if (dark) "dark" else "light"]!!.jsonObject
                val got = Accent.derive(value, dark)
                val roles = mapOf("border" to got.border, "text" to got.text, "bg" to got.bg, "selection" to got.selection)
                for ((role, rgb) in roles) {
                    assertEquals(want[role]!!.jsonPrimitive.content, "#%06x".format(rgb), "$value $role dark=$dark")
                }
            }
        }
    }
}
