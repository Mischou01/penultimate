package org.penultimate.app

import android.content.Intent
import android.os.Bundle
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import org.penultimate.app.widget.Widgets
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import org.penultimate.app.data.NotebookStore
import org.penultimate.app.data.Settings
import org.penultimate.app.data.Sync
import org.penultimate.app.data.SyncWorker
import org.penultimate.app.ui.App
import org.penultimate.app.ui.PenultimateTheme

class MainActivity : ComponentActivity() {
    private val sync by lazy { Sync.get(this, NotebookStore(applicationContext)) }
    /** What a widget asked for when it opened the app, until the app has done it. */
    private var request by mutableStateOf<Launch?>(null)

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        Launch.from(intent)?.let { request = it }
    }

    override fun onStart() {
        super.onStart()
        sync.start()
    }

    override fun onStop() {
        sync.stop()
        super.onStop()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        org.penultimate.app.data.ThisDevice.init(this)
        enableEdgeToEdge()
        val store = NotebookStore(applicationContext)
        if (savedInstanceState == null) request = Launch.from(intent)
        Widgets.publishPreviews(this)
        SyncWorker.schedule(this, Settings.get(this), sync.source != null, network = !sync.onPhone)
        sync.opened()
        setContent {
            PenultimateTheme(accent = Settings.get(this).accent) {
                App(store, request) { request = null }
            }
        }
    }
}

/** Where a widget or a reminder sends the app. */
sealed interface Launch {
    data object AddTodo : Launch
    data object Search : Launch
    /** The top of Home: the to-dos, and pages waiting for a choice. */
    data object Home : Launch
    data class OpenPage(val uid: String) : Launch
    /** A day of the schedule, from an event's reminder. */
    data class OpenDay(val day: String) : Launch
    /** Pictures or PDFs shared from another app, to become a page. */
    data class Shared(val uris: List<android.net.Uri>) : Launch
    /** The capture sheet, going straight to [start] (Scan, Photo or File) when a widget names one. */
    data class Capture(val start: org.penultimate.app.data.Captures.Kind?) : Launch

    companion object {
        /** The app icon's Search shortcut (res/xml/shortcuts.xml). */
        private const val EXTRA_SEARCH = "search"

        fun from(intent: Intent?): Launch? = when {
            intent == null -> null
            intent.action == Intent.ACTION_SEND ->
                androidx.core.content.IntentCompat.getParcelableExtra(intent, Intent.EXTRA_STREAM, android.net.Uri::class.java)?.let { Shared(listOf(it)) }
            intent.action == Intent.ACTION_SEND_MULTIPLE ->
                androidx.core.content.IntentCompat.getParcelableArrayListExtra(intent, Intent.EXTRA_STREAM, android.net.Uri::class.java)
                    ?.takeIf { it.isNotEmpty() }?.let { Shared(it) }
            intent.hasExtra(Widgets.EXTRA_CAPTURE) -> Capture(
                org.penultimate.app.data.Captures.Kind.entries.firstOrNull { it.name == intent.getStringExtra(Widgets.EXTRA_CAPTURE) })
            intent.getBooleanExtra(Widgets.EXTRA_ADD_TODO, false) -> AddTodo
            intent.getBooleanExtra(EXTRA_SEARCH, false) -> Search
            intent.getBooleanExtra(org.penultimate.app.data.Reminders.EXTRA_HOME, false) -> Home
            else -> intent.getStringExtra(org.penultimate.app.data.Reminders.EXTRA_DAY)?.let(::OpenDay)
                ?: intent.getStringExtra(Widgets.EXTRA_PAGE)?.let(::OpenPage)
        }
    }
}
