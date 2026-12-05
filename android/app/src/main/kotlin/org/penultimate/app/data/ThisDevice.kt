package org.penultimate.app.data

import android.content.Context
import android.os.Build
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.json.Py

/**
 * Which device this is, as a page records who last edited it (`edited_on`,
 * desktop `src/core/device.py`): `{"kind": "phone" | "tablet", "name": ...}`.
 */
object ThisDevice {
    @Volatile
    var json: JsonObject? = null
        private set

    fun init(context: Context) {
        if (json != null) return
        val tablet = context.resources.configuration.smallestScreenWidthDp >= 600
        // The name the user gave the phone in its settings, else its model.
        val name = runCatching { android.provider.Settings.Global.getString(context.contentResolver, "device_name") }
            .getOrNull()?.takeIf { it.isNotBlank() } ?: Build.MODEL
        json = JsonObject(mapOf("kind" to Py.str(if (tablet) "tablet" else "phone"), "name" to Py.str(name)))
    }
}
