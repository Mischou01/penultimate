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
    /** When rounds run: [AUTO], [OPEN] or [HAND], the laptop's three choices. */
    var syncWhen by mutableStateOf(prefs.getString(SYNC_WHEN, AUTO)!!.let { if (it == "background") AUTO else it }); private set
    /** Minutes between automatic rounds, one of [INTERVALS]. */
    var interval by mutableStateOf(prefs.getInt(INTERVAL, 5).takeIf { it in INTERVALS } ?: 5); private set
    var wifiOnly by mutableStateOf(prefs.getBoolean(WIFI_ONLY, false)); private set
    /** Base widths in scene px, as the desktop's width slider sets them. */
    var penWidth by mutableStateOf(prefs.getFloat(PEN_WIDTH, 2.5f).toDouble()); private set
    var markerWidth by mutableStateOf(prefs.getFloat(MARKER_WIDTH, 14f).toDouble()); private set
    /** One finger draws in Mark up; off, only a stylus does and fingers always move the page. */
    var fingerDraws by mutableStateOf(prefs.getBoolean(FINGER_DRAWS, true)); private set
    /** The schedule opens on the week rather than the day: whichever was picked there last. */
    var scheduleWeek by mutableStateOf(prefs.getBoolean(SCHEDULE_WEEK, false)); private set
    /** Snapshots of the notebook on this phone, for a page's history. */
    var keepHistory by mutableStateOf(prefs.getBoolean(KEEP_HISTORY, true)); private set
    /** A notification [remindLead] minutes before each event of the schedule ([Reminders]). */
    var remind by mutableStateOf(prefs.getBoolean(REMIND, false)); private set
    var remindLead by mutableStateOf(prefs.getInt(REMIND_LEAD, 10)); private set
    /** One notification a day, at [remindTodosAt] (minutes after midnight), about to-dos over a week old. */
    var remindTodos by mutableStateOf(prefs.getBoolean(REMIND_TODOS, false)); private set
    var remindTodosAt by mutableStateOf(prefs.getInt(REMIND_TODOS_AT, 18 * 60)); private set
    /** A notification when a page waits for a choice between two versions ([TwoVersions]). */
    var tellTwoVersions by mutableStateOf(prefs.getBoolean(TELL_TWO_VERSIONS, true)); private set
    /** The section captures went into last: the one offered next time. */
    var captureSection by mutableStateOf(prefs.getString(CAPTURE_SECTION, "")!!); private set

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

    fun updateFingerDraws(value: Boolean) {
        fingerDraws = value
        prefs.edit().putBoolean(FINGER_DRAWS, value).apply()
    }

    fun updateScheduleWeek(value: Boolean) {
        scheduleWeek = value
        prefs.edit().putBoolean(SCHEDULE_WEEK, value).apply()
    }

    fun updateKeepHistory(value: Boolean) {
        keepHistory = value
        prefs.edit().putBoolean(KEEP_HISTORY, value).apply()
    }

    fun updateReminders(on: Boolean = remind, lead: Int = remindLead) {
        remind = on
        remindLead = lead
        prefs.edit().putBoolean(REMIND, on).putInt(REMIND_LEAD, lead).apply()
        Reminders.updateSoon(context)
    }

    fun updateTodoReminders(on: Boolean = remindTodos, at: Int = remindTodosAt) {
        remindTodos = on
        remindTodosAt = at
        prefs.edit().putBoolean(REMIND_TODOS, on).putInt(REMIND_TODOS_AT, at).apply()
        Reminders.updateSoon(context)
    }

    fun updateTellTwoVersions(value: Boolean) {
        tellTwoVersions = value
        prefs.edit().putBoolean(TELL_TWO_VERSIONS, value).apply()
        kotlin.concurrent.thread { TwoVersions.update(context, away = false) }
    }

    fun updateCaptureSection(uid: String) {
        captureSection = uid
        prefs.edit().putString(CAPTURE_SECTION, uid).apply()
    }

    fun updateWidth(highlighter: Boolean, value: Double) {
        if (highlighter) markerWidth = value else penWidth = value
        prefs.edit().putFloat(if (highlighter) MARKER_WIDTH else PEN_WIDTH, value.toFloat()).apply()
    }

    companion object {
        /** The desktop's slider ranges (`window/tools.py`), in its half-pixel steps. */
        val PEN_WIDTHS = 0.5..15.0
        val MARKER_WIDTHS = 4.0..48.0
        const val AUTO = "auto"
        const val OPEN = "open"
        const val HAND = "hand"
        /** The laptop's stops. With the app closed Android runs no more often than [CLOSED_MIN]. */
        val INTERVALS = listOf(2, 5, 10, 15, 30, 60)
        const val CLOSED_MIN = 15
        /** With the app away, rounds come this many intervals apart, as on the laptop in the background. */
        const val BACKGROUND_FACTOR = 3

        /** Minutes between rounds while the app is closed. */
        fun closedInterval(interval: Int) = maxOf(CLOSED_MIN, BACKGROUND_FACTOR * interval)

        private const val THEME = "theme"
        private const val ACCENT = "accent"
        private const val SYNC_WHEN = "sync_when"
        private const val INTERVAL = "sync_every"
        private const val WIFI_ONLY = "wifi_only"
        private const val PEN_WIDTH = "pen_width"
        private const val MARKER_WIDTH = "marker_width"
        private const val FINGER_DRAWS = "finger_draws"
        private const val SCHEDULE_WEEK = "schedule_week"
        private const val KEEP_HISTORY = "keep_history"
        private const val REMIND = "remind"
        private const val REMIND_LEAD = "remind_lead"
        private const val REMIND_TODOS = "remind_todos"
        private const val REMIND_TODOS_AT = "remind_todos_at"
        private const val TELL_TWO_VERSIONS = "tell_two_versions"
        private const val CAPTURE_SECTION = "capture_section"

        @Volatile private var instance: Settings? = null

        fun get(context: Context): Settings =
            instance ?: synchronized(this) { instance ?: Settings(context.applicationContext).also { instance = it } }
    }
}
