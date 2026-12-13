package org.penultimate.app.widget

import android.content.Context
import android.content.Intent
import android.content.res.Configuration
import android.graphics.Bitmap
import android.os.Build
import android.text.format.DateUtils
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.Image
import androidx.glance.ImageProvider
import androidx.glance.LocalContext
import androidx.glance.LocalSize
import androidx.glance.action.ActionParameters
import androidx.glance.action.actionParametersOf
import androidx.glance.action.clickable
import androidx.glance.appwidget.CheckBox
import androidx.glance.appwidget.CheckboxDefaults
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.SizeMode
import androidx.glance.appwidget.action.ToggleableStateKey
import androidx.glance.appwidget.action.ActionCallback
import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.lazy.LazyColumn
import androidx.glance.appwidget.lazy.items
import androidx.glance.appwidget.provideContent
import androidx.glance.appwidget.updateAll
import androidx.glance.background
import androidx.glance.color.ColorProvider
import androidx.glance.layout.Alignment
import androidx.glance.layout.Box
import androidx.glance.layout.Column
import androidx.glance.layout.ContentScale
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxHeight
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.layout.width
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextDecoration
import androidx.glance.text.TextStyle
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import org.penultimate.app.MainActivity
import org.penultimate.app.data.NotebookStore
import org.penultimate.app.data.Settings
import org.penultimate.app.data.Sync
import org.penultimate.app.data.Thumbnails
import org.penultimate.format.json.Py
import org.penultimate.app.data.OutsideCalendars
import org.penultimate.app.data.json
import org.penultimate.format.model.Agenda
import java.time.LocalDate

/**
 * The home-screen widgets: Today (events and tickable to-dos), Next up (the
 * next event), Continue (the page edited last), Recent (the last few pages)
 * and New to-do (one tap to the add line). What they show lives here, read from the notebook
 * folder; [refresh] reads it again and redraws them, and runs after every
 * agenda edit and every sync round that brought something.
 */
object Widgets {
    /** Opens the app ready to type a new to-do. */
    const val EXTRA_ADD_TODO = "add_todo"
    /** Opens the app on this page. */
    const val EXTRA_PAGE = "page_uid"
    /** Opens the capture sheet; SCAN, PHOTO or FILE goes straight there, anything else shows the sheet. */
    const val EXTRA_CAPTURE = "capture"

    internal val agenda = MutableStateFlow<Agenda?>(null)
    /** Other calendars' events, once [load] has read which there are. */
    @Volatile internal var outside: OutsideCalendars? = null
    internal val last = MutableStateFlow<LastPage?>(null)
    internal val recent = MutableStateFlow<List<LastPage>>(emptyList())
    /** The accent chosen in Settings, read on each [load]. */
    @Volatile internal var accent = org.penultimate.render.Accent.DEFAULT

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    fun refresh(context: Context) {
        val app = context.applicationContext
        scope.launch {
            runCatching { load(app) }
            runCatching { TodayWidget().updateAll(app) }
            runCatching { NextUpWidget().updateAll(app) }
            runCatching { ContinueWidget().updateAll(app) }
            runCatching { RecentWidget().updateAll(app) }
            previews(app)
        }
    }

    /** Draws the widget picker's pictures from the notebook (Android 15+); call once the app is up. */
    fun publishPreviews(context: Context) {
        val app = context.applicationContext
        scope.launch {
            if (agenda.value == null) runCatching { load(app) }
            previews(app)
        }
    }

    /**
     * The system rate-limits previews, so they're redrawn at most hourly. An
     * update of the app drops them, so one is redrawn soon after; so is one
     * the system turned away.
     */
    private suspend fun previews(app: Context) {
        if (Build.VERSION.SDK_INT < 35) return
        val prefs = app.getSharedPreferences("widgets", Context.MODE_PRIVATE)
        val now = System.currentTimeMillis()
        val build = runCatching { app.packageManager.getPackageInfo(app.packageName, 0).lastUpdateTime }.getOrDefault(0L)
        val drawn = prefs.getLong("previews_for", -1) == build
        if (now - prefs.getLong("previews_at", 0) < if (drawn) PREVIEW_EVERY_MS else PREVIEW_RETRY_MS) return
        prefs.edit().putLong("previews_at", now).apply()
        val manager = GlanceAppWidgetManager(app)
        val all = listOf(TodayWidgetReceiver::class, NextUpWidgetReceiver::class, ContinueWidgetReceiver::class,
            RecentWidgetReceiver::class, NewTodoWidgetReceiver::class, CaptureWidgetReceiver::class).map { receiver ->
            runCatching { manager.setWidgetPreviews(receiver) }.getOrNull() == GlanceAppWidgetManager.SET_WIDGET_PREVIEWS_RESULT_SUCCESS
        }.all { it }
        prefs.edit().putLong("previews_for", if (all) build else -1).apply()
    }

    /** What the picker shows on a day with nothing on it, so the widget's look still comes across. */
    internal fun sample(today: LocalDate): Agenda {
        fun event(start: Long, end: Long, title: String, place: String) = JsonObject(mapOf(
            "day" to Py.str(today.toString()), "start" to Py.int(start), "end" to Py.int(end),
            "title" to Py.str(title), "location" to Py.str(place)))
        fun todo(text: String, done: Boolean, rank: Double) = JsonObject(mapOf(
            "text" to Py.str(text), "done_at" to Py.float(if (done) System.currentTimeMillis() / 1000.0 else 0.0), "rank" to Py.float(rank)))
        return Agenda.read(JsonObject(mapOf(
            "events" to JsonArray(listOf(event(9 * 60L, 10 * 60 + 30L, "Lecture", "Room 2"), event(14 * 60L, 15 * 60L, "Study group", ""))),
            "todos" to JsonArray(listOf(todo("Read chapter 4", false, 1.0), todo("Hand in the exercise sheet", false, 2.0), todo("Buy groceries", true, 3.0))),
        )))
    }

    internal suspend fun load(context: Context) = withContext(Dispatchers.IO) {
        accent = Settings.get(context).accent
        val store = NotebookStore(context)
        if (!store.exists()) return@withContext
        agenda.value = store.agenda()
        outside = OutsideCalendars.get(context).also { it.reload(store) }
        val book = store.read()
        val pages = book.sections.filter { !it.hidden }.flatMap { s -> s.pages.map { it to s } }
            .sortedByDescending { (ref, _) -> ref.header.modifiedAt }.take(RECENT)
        val dark = (context.resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES
        val thumbs = Thumbnails(context, store.folder)
        val found = pages.map { (ref, section) ->
            val picture = runCatching { thumbs.get(ref, THUMB_PX, dark) }.getOrNull()
            LastPage(ref.uid, ref.header.title, section.title, ref.header.modifiedAt, picture)
        }
        recent.value = found
        last.value = found.firstOrNull()
        Shortcuts.update(context, found.firstOrNull())
    }

    private const val THUMB_PX = 320
    private const val RECENT = 4
    private const val PREVIEW_EVERY_MS = 60 * 60 * 1000L
    private const val PREVIEW_RETRY_MS = 5 * 60 * 1000L
}

internal data class LastPage(val uid: String, val title: String, val section: String, val modifiedAt: Double, val picture: Bitmap?)

// The app's warm palette (ui/Theme.kt), day and night, and the accent chosen in Settings.
private val Surface = ColorProvider(day = Color(0xFFFAF9F5), night = Color(0xFF262624))
private val Ink = ColorProvider(day = Color(0xFF3D3929), night = Color(0xFFE8E5DC))
private val Quiet = ColorProvider(day = Color(0xFF6B6A64), night = Color(0xFFB7B5A9))
private val Accent: androidx.glance.unit.ColorProvider get() = org.penultimate.render.Accent.let { a ->
    ColorProvider(day = Color(0xFF000000.toInt() or a.derive(Widgets.accent, false).border),
        night = Color(0xFF000000.toInt() or a.derive(Widgets.accent, true).border))
}
/** A quiet fill for the buttons beside the accent one. */
private val Wash = ColorProvider(day = Color(0xFFEFEBE2), night = Color(0xFF34332F))
private val OnAccent = ColorProvider(day = Color(0xFFFDFCF8), night = Color(0xFF1F1E1D))

private fun open(context: Context, extra: Pair<String, Any>? = null) = actionStartActivity(
    Intent(context, MainActivity::class.java).apply {
        when (val value = extra?.second) {
            is String -> putExtra(extra.first, value)
            is Boolean -> putExtra(extra.first, value)
        }
    },
)

// ── Today ────────────────────────────────────────────────────────────

class TodayWidget : GlanceAppWidget() {
    override val sizeMode = SizeMode.Exact

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        if (Widgets.agenda.value == null) Widgets.load(context)
        provideContent {
            val agenda by Widgets.agenda.collectAsState()
            Today(agenda)
        }
    }

    override val previewSizeMode = SizeMode.Responsive(setOf(DpSize(260.dp, 190.dp)))

    override suspend fun providePreview(context: Context, widgetCategory: Int) {
        val today = LocalDate.now()
        val agenda = Widgets.agenda.value?.takeIf { it.eventsOn(today).isNotEmpty() || it.visibleTodos(today).isNotEmpty() }
        provideContent { Today(agenda ?: Widgets.sample(today)) }
    }
}

class TodayWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = TodayWidget()
}

private val UidKey = ActionParameters.Key<String>("uid")

@Composable
private fun Today(agenda: Agenda?) {
    val context = LocalContext.current
    val today = LocalDate.now()
    val events = eventsOn(agenda, today)
    // What is left first, the ticked ones under it, as in the app.
    val todos = agenda?.visibleTodos(today).orEmpty().sortedBy { (Py.toFloat(it["done_at"]) ?: 0.0) > 0.0 }
    val left = todos.count { (Py.toFloat(it["done_at"]) ?: 0.0) == 0.0 }
    Column(GlanceModifier.fillMaxSize().cornerRadius(24.dp).background(Surface).padding(horizontal = 16.dp, vertical = 12.dp)) {
        Row(GlanceModifier.fillMaxWidth().clickable(open(context)), verticalAlignment = Alignment.CenterVertically) {
            Text("Today", style = TextStyle(color = Ink, fontSize = 16.sp, fontWeight = FontWeight.Bold), modifier = GlanceModifier.defaultWeight())
            Text(if (left > 0) "$left left" else if (todos.isNotEmpty()) "All done" else "", style = TextStyle(color = Quiet, fontSize = 12.sp))
            Spacer(GlanceModifier.width(10.dp))
            Box(
                GlanceModifier.size(30.dp).cornerRadius(15.dp).background(Accent).clickable(open(context, Widgets.EXTRA_ADD_TODO to true)),
                contentAlignment = Alignment.Center,
            ) { Text("+", style = TextStyle(color = OnAccent, fontSize = 18.sp, fontWeight = FontWeight.Bold)) }
        }
        Spacer(GlanceModifier.height(6.dp))
        if (agenda == null) {
            Text("Open Penultimate once to set up its notebook.", style = TextStyle(color = Quiet, fontSize = 13.sp))
            return@Column
        }
        if (events.isEmpty() && todos.isEmpty()) {
            Text("Nothing on today.", style = TextStyle(color = Quiet, fontSize = 13.sp))
            return@Column
        }
        LazyColumn {
            items(events, itemId = { (Py.string(it["uid"]) ?: "").hashCode().toLong() }) { e ->
                val start = Py.toInt(e["start"]) ?: 0L
                Row(GlanceModifier.fillMaxWidth().padding(vertical = 4.dp).clickable(open(context)), verticalAlignment = Alignment.CenterVertically) {
                    Text("%02d:%02d".format(start / 60, start % 60), style = TextStyle(color = Accent, fontSize = 13.sp, fontWeight = FontWeight.Bold),
                        modifier = GlanceModifier.width(48.dp))
                    Text(Py.string(e["title"]) ?: "", style = TextStyle(color = Ink, fontSize = 14.sp), maxLines = 1)
                }
            }
            items(todos, itemId = { (Py.string(it["uid"]) ?: "").hashCode().toLong() + 1 }) { t ->
                val uid = Py.string(t["uid"]) ?: ""
                val done = (Py.toFloat(t["done_at"]) ?: 0.0) > 0.0
                CheckBox(
                    checked = done,
                    onCheckedChange = actionRunCallback<ToggleTodo>(actionParametersOf(UidKey to uid)),
                    text = Py.string(t["text"]) ?: "",
                    style = TextStyle(color = if (done) Quiet else Ink, fontSize = 14.sp,
                        textDecoration = if (done) TextDecoration.LineThrough else TextDecoration.None),
                    colors = CheckboxDefaults.colors(checkedColor = Accent, uncheckedColor = Quiet),
                    maxLines = 2,
                    modifier = GlanceModifier.fillMaxWidth(),
                )
            }
        }
    }
}

/** A tick on the home screen: written like one in the app (on the sync thread), then synced. */
class ToggleTodo : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        val uid = parameters[UidKey] ?: return
        val done = parameters[ToggleableStateKey] ?: return
        val at = System.currentTimeMillis() / 1000.0
        // Shown ticked at once; the file and the app follow.
        Widgets.agenda.value = Widgets.agenda.value?.setDone(uid, done, at)
        val store = NotebookStore(context.applicationContext)
        Sync.get(context, store).edit(fromOutside = true) { store.editAgenda { it.setDone(uid, done, at) } }
    }
}

// ── Continue ─────────────────────────────────────────────────────────

class ContinueWidget : GlanceAppWidget() {
    override val sizeMode = SizeMode.Exact

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        if (Widgets.last.value == null) Widgets.load(context)
        provideContent {
            val last by Widgets.last.collectAsState()
            Continue(last)
        }
    }

    override val previewSizeMode = SizeMode.Responsive(setOf(DpSize(260.dp, 90.dp)))

    override suspend fun providePreview(context: Context, widgetCategory: Int) {
        provideContent { Continue(Widgets.last.value) }
    }
}

class ContinueWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = ContinueWidget()
}

@Composable
private fun Continue(last: LastPage?) {
    val context = LocalContext.current
    val tap = if (last != null) open(context, Widgets.EXTRA_PAGE to last.uid) else open(context)
    Row(
        GlanceModifier.fillMaxSize().cornerRadius(24.dp).background(Surface).padding(12.dp).clickable(tap),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (last == null) {
            Text("Open Penultimate once to set up its notebook.", style = TextStyle(color = Quiet, fontSize = 13.sp))
            return@Row
        }
        last.picture?.let {
            Image(ImageProvider(it), contentDescription = null, contentScale = ContentScale.Crop,
                modifier = GlanceModifier.width(72.dp).fillMaxHeight().cornerRadius(12.dp))
            Spacer(GlanceModifier.width(14.dp))
        }
        Column(GlanceModifier.defaultWeight()) {
            Text("CONTINUE", style = TextStyle(color = Quiet, fontSize = 11.sp, fontWeight = FontWeight.Medium))
            Text(last.title.ifEmpty { "Untitled" }, style = TextStyle(color = Ink, fontSize = 17.sp, fontWeight = FontWeight.Bold), maxLines = 2)
            val edited = if (last.modifiedAt > 0) " · " + DateUtils.getRelativeTimeSpanString(
                (last.modifiedAt * 1000).toLong(), System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS,
            ) else ""
            Text(last.section + edited, style = TextStyle(color = Quiet, fontSize = 13.sp), maxLines = 1)
        }
    }
}

// ── Next up ──────────────────────────────────────────────────────────

class NextUpWidget : GlanceAppWidget() {
    override val sizeMode = SizeMode.Exact

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        if (Widgets.agenda.value == null) Widgets.load(context)
        provideContent {
            val agenda by Widgets.agenda.collectAsState()
            NextUp(agenda, minuteNow())
        }
    }

    override val previewSizeMode = SizeMode.Responsive(setOf(DpSize(180.dp, 90.dp)))

    override suspend fun providePreview(context: Context, widgetCategory: Int) {
        val real = Widgets.agenda.value
        provideContent { if (next(real, minuteNow()) != null) NextUp(real, minuteNow()) else NextUp(Widgets.sample(LocalDate.now()), 0) }
    }
}

private fun minuteNow() = java.time.LocalTime.now().let { it.hour * 60 + it.minute }

/** The day's timed events, the notebook's own and other calendars', by start. */
private fun eventsOn(agenda: Agenda?, day: LocalDate): List<JsonObject> =
    (agenda?.eventsOn(day).orEmpty() + Widgets.outside?.eventsOn(day).orEmpty().filter { !it.allDay }.map { it.json() })
        .sortedBy { Py.toInt(it["start"]) ?: 0L }

/** The event on now or next today, with its label; past today's last one, tomorrow's first. */
private fun next(agenda: Agenda?, now: Int): Pair<JsonObject, String>? {
    val today = LocalDate.now()
    val todays = eventsOn(agenda, today).firstOrNull { (Py.toInt(it["end"]) ?: 0L) > now }
    if (todays != null) return todays to if ((Py.toInt(todays["start"]) ?: 0L) <= now) "NOW" else "NEXT UP"
    return eventsOn(agenda, today.plusDays(1)).firstOrNull()?.let { it to "TOMORROW" }
}

class NextUpWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = NextUpWidget()
}

@Composable
private fun NextUp(agenda: Agenda?, now: Int) {
    val context = LocalContext.current
    val (event, label) = next(agenda, now) ?: (null to "")
    Column(
        GlanceModifier.fillMaxSize().cornerRadius(24.dp).background(Surface).padding(horizontal = 16.dp, vertical = 12.dp).clickable(open(context)),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (event == null) {
            Text("NEXT UP", style = TextStyle(color = Quiet, fontSize = 11.sp, fontWeight = FontWeight.Medium))
            Text("Nothing else on today.", style = TextStyle(color = Ink, fontSize = 15.sp))
            return@Column
        }
        val start = Py.toInt(event["start"]) ?: 0L
        val end = Py.toInt(event["end"]) ?: start
        Text(label, style = TextStyle(color = Accent, fontSize = 11.sp, fontWeight = FontWeight.Bold))
        Text(Py.string(event["title"]) ?: "", style = TextStyle(color = Ink, fontSize = 17.sp, fontWeight = FontWeight.Bold), maxLines = 2)
        val place = Py.string(event["location"])?.takeIf { it.isNotBlank() }?.let { " · $it" } ?: ""
        Text("%02d:%02d–%02d:%02d".format(start / 60, start % 60, end / 60, end % 60) + place,
            style = TextStyle(color = Quiet, fontSize = 13.sp), maxLines = 1)
    }
}

// ── Recent ───────────────────────────────────────────────────────────

class RecentWidget : GlanceAppWidget() {
    override val sizeMode = SizeMode.Exact

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        if (Widgets.recent.value.isEmpty()) Widgets.load(context)
        provideContent {
            val pages by Widgets.recent.collectAsState()
            Recent(pages)
        }
    }

    override val previewSizeMode = SizeMode.Responsive(setOf(DpSize(350.dp, 190.dp)))

    override suspend fun providePreview(context: Context, widgetCategory: Int) {
        provideContent { Recent(Widgets.recent.value) }
    }
}

class RecentWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = RecentWidget()
}

@Composable
private fun Recent(pages: List<LastPage>) {
    val context = LocalContext.current
    Column(GlanceModifier.fillMaxSize().cornerRadius(24.dp).background(Surface).padding(12.dp)) {
        Text("RECENT", style = TextStyle(color = Quiet, fontSize = 11.sp, fontWeight = FontWeight.Medium),
            modifier = GlanceModifier.padding(start = 4.dp, bottom = 6.dp).clickable(open(context)))
        if (pages.isEmpty()) {
            Text("Open Penultimate once to set up its notebook.", style = TextStyle(color = Quiet, fontSize = 13.sp))
            return@Column
        }
        Row(GlanceModifier.fillMaxSize()) {
            for ((i, page) in pages.withIndex()) {
                if (i > 0) Spacer(GlanceModifier.width(8.dp))
                Column(GlanceModifier.defaultWeight().fillMaxHeight().clickable(open(context, Widgets.EXTRA_PAGE to page.uid))) {
                    page.picture?.let {
                        Image(ImageProvider(it), contentDescription = page.title, contentScale = ContentScale.Crop,
                            modifier = GlanceModifier.fillMaxWidth().defaultWeight().cornerRadius(10.dp))
                    } ?: Spacer(GlanceModifier.defaultWeight())
                    Text(page.title.ifEmpty { "Untitled" }, style = TextStyle(color = Ink, fontSize = 12.sp, fontWeight = FontWeight.Medium),
                        maxLines = 1, modifier = GlanceModifier.padding(top = 4.dp))
                }
            }
        }
    }
}

// ── New to-do ────────────────────────────────────────────────────────

class NewTodoWidget : GlanceAppWidget() {
    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent { NewTodo() }
    }

    override val previewSizeMode = SizeMode.Responsive(setOf(DpSize(80.dp, 80.dp)))

    override suspend fun providePreview(context: Context, widgetCategory: Int) {
        provideContent { NewTodo() }
    }
}

class NewTodoWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = NewTodoWidget()
}

@Composable
private fun NewTodo() {
    val context = LocalContext.current
    Box(
        GlanceModifier.fillMaxSize().cornerRadius(24.dp).background(Surface).clickable(open(context, Widgets.EXTRA_ADD_TODO to true)),
        contentAlignment = Alignment.Center,
    ) {
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Box(GlanceModifier.size(40.dp).cornerRadius(20.dp).background(Accent), contentAlignment = Alignment.Center) {
                Text("+", style = TextStyle(color = OnAccent, fontSize = 24.sp, fontWeight = FontWeight.Bold))
            }
            Text("To-do", style = TextStyle(color = Ink, fontSize = 12.sp, fontWeight = FontWeight.Medium), modifier = GlanceModifier.padding(top = 4.dp))
        }
    }
}

// ── Capture ──────────────────────────────────────────────────────────

/** One tap to the capture sheet; laid out wide, Scan, Photo, File and To-do each one tap away. */
class CaptureWidget : GlanceAppWidget() {
    override val sizeMode = SizeMode.Responsive(setOf(SMALL, WIDE))
    override val previewSizeMode = SizeMode.Responsive(setOf(SMALL, WIDE))

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent { CaptureContent() }
    }

    override suspend fun providePreview(context: Context, widgetCategory: Int) {
        provideContent { CaptureContent() }
    }

    companion object {
        private val SMALL = DpSize(80.dp, 80.dp)
        private val WIDE = DpSize(250.dp, 80.dp)
    }
}

class CaptureWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = CaptureWidget()
}

private fun capture(context: Context, kind: String) = actionStartActivity(
    Intent(context, MainActivity::class.java).apply {
        // Told apart by their data: the system keeps one launch per distinct intent.
        data = android.net.Uri.parse("penultimate-capture:$kind")
        putExtra(Widgets.EXTRA_CAPTURE, kind)
    },
)

@Composable
private fun CaptureContent() {
    val context = LocalContext.current
    val wide = LocalSize.current.width >= 250.dp
    if (!wide) {
        Box(GlanceModifier.fillMaxSize().cornerRadius(24.dp).background(Surface).clickable(capture(context, "SHEET")),
            contentAlignment = Alignment.Center) {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Box(GlanceModifier.size(40.dp).cornerRadius(20.dp).background(Accent), contentAlignment = Alignment.Center) {
                    Text("+", style = TextStyle(color = OnAccent, fontSize = 24.sp, fontWeight = FontWeight.Bold))
                }
                Text("Capture", style = TextStyle(color = Ink, fontSize = 12.sp, fontWeight = FontWeight.Medium), modifier = GlanceModifier.padding(top = 4.dp))
            }
        }
        return
    }
    Row(GlanceModifier.fillMaxSize().cornerRadius(24.dp).background(Surface).padding(8.dp), verticalAlignment = Alignment.CenterVertically) {
        val actions = listOf("Scan" to capture(context, "SCAN"), "Photo" to capture(context, "PHOTO"), "File" to capture(context, "FILES"),
            "To-do" to open(context, Widgets.EXTRA_ADD_TODO to true))
        actions.forEachIndexed { i, (label, action) ->
            if (i > 0) Spacer(GlanceModifier.width(6.dp))
            Box(GlanceModifier.defaultWeight().fillMaxHeight().cornerRadius(18.dp).background(if (i == 0) Accent else Wash).clickable(action),
                contentAlignment = Alignment.Center) {
                Text(label, style = TextStyle(color = if (i == 0) OnAccent else Ink, fontSize = 14.sp, fontWeight = FontWeight.Medium))
            }
        }
    }
}
