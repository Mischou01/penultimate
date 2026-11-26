package org.penultimate.app.data

import android.app.UiModeManager
import android.content.Context
import android.content.SharedPreferences
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import org.penultimate.app.widget.Widgets
import org.penultimate.render.Accent

/**
 * The phone's own preferences (design §5.9). They stay on the phone: the
 * laptop keeps its own, as it does for its theme and accent.
 */
class Settings private constructor(private val context: Context) {
    private val prefs: SharedPreferences = context.getSharedPreferences("settings", Context.MODE_PRIVATE)
    private val uiMode = context.getSystemService(UiModeManager::class.java)

    /** "system", "light" or "dark". */
    var theme by mutableStateOf(prefs.getString(THEME, "system")!!); private set
    /** One of [Accent.PRESETS]' ids, as on the desktop. */
    var accent by mutableStateOf(prefs.getString(ACCENT, Accent.DEFAULT)!!); private set
    /** When rounds run: [BACKGROUND], [OPEN] or [HAND]. */
    var syncWhen by mutableStateOf(prefs.getString(SYNC_WHEN, BACKGROUND)!!); private set
    /** Minutes between background rounds. */
    var interval by mutableStateOf(prefs.getInt(INTERVAL, 30)); private set
    var wifiOnly by mutableStateOf(prefs.getBoolean(WIFI_ONLY, false)); private set

    /** Android keeps the app's night mode itself, so the canvas, thumbnails and widgets all follow it. */
    fun updateTheme(value: String) {
        theme = value
        prefs.edit().putString(THEME, value).apply()
        uiMode.setApplicationNightMode(
            when (value) {
                "light" -> UiModeManager.MODE_NIGHT_NO
                "dark" -> UiModeManager.MODE_NIGHT_YES
                else -> UiModeManager.MODE_NIGHT_AUTO
            },
        )
    }

    fun updateAccent(value: String) {
        accent = value
        prefs.edit().putString(ACCENT, value).apply()
        Widgets.refresh(context)
    }

    fun updateSync(`when`: String = syncWhen, minutes: Int = interval, wifi: Boolean = wifiOnly) {
        syncWhen = `when`
        interval = minutes
        wifiOnly = wifi
        prefs.edit().putString(SYNC_WHEN, `when`).putInt(INTERVAL, minutes).putBoolean(WIFI_ONLY, wifi).apply()
    }

    companion object {
        const val BACKGROUND = "background"
        const val OPEN = "open"
        const val HAND = "hand"
        /** Android runs periodic work at most every 15 minutes. */
        val INTERVALS = listOf(15, 30, 60, 180)

        private const val THEME = "theme"
        private const val ACCENT = "accent"
        private const val SYNC_WHEN = "sync_when"
        private const val INTERVAL = "sync_interval"
        private const val WIFI_ONLY = "wifi_only"

        @Volatile private var instance: Settings? = null

        fun get(context: Context): Settings =
            instance ?: synchronized(this) { instance ?: Settings(context.applicationContext).also { instance = it } }
    }
}
