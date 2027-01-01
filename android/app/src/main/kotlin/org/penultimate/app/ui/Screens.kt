package org.penultimate.app.ui

import android.text.format.DateUtils
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.runtime.snapshotFlow
import android.widget.Toast
import androidx.compose.runtime.DisposableEffect
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import org.penultimate.app.data.SearchIndex
import org.penultimate.app.page.PageEditor
import org.penultimate.format.io.PageFile
import org.penultimate.format.model.Page
import org.penultimate.format.model.Arrange
import org.penultimate.format.model.Selection
import androidx.compose.ui.graphics.toArgb
import androidx.activity.compose.BackHandler
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.AnimatedVisibilityScope
import androidx.compose.animation.EnterExitState
import androidx.compose.animation.SharedTransitionLayout
import androidx.compose.animation.SharedTransitionScope
import androidx.compose.animation.scaleIn
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.spring
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.Canvas
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.only
import androidx.compose.runtime.saveable.Saver
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.asPaddingValues
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.mutableIntStateOf
import android.os.Handler
import android.os.Looper
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.Color
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.height
import androidx.compose.ui.unit.sp
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.layout
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlin.coroutines.resume
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import org.penultimate.app.Launch
import org.penultimate.app.data.NotebookStore
import org.penultimate.app.data.Settings
import org.penultimate.format.io.History
import org.penultimate.app.data.Sync
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import org.penultimate.app.data.Thumbnails
import org.penultimate.app.page.PageView
import org.penultimate.app.page.TextLook
import org.penultimate.format.io.Notebook
import org.penultimate.format.io.Conflicts
import org.penultimate.format.io.PageRef
import org.penultimate.format.io.Section
import org.penultimate.format.io.Tidy
import org.penultimate.app.data.ThisDevice
import org.penultimate.app.data.Captures
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import org.penultimate.format.json.Py
import org.penultimate.format.model.Agenda
import org.penultimate.app.data.OutsideCalendars
import org.penultimate.app.data.json
import org.penultimate.render.PageScene
import org.penultimate.render.PageThumbnail
import org.penultimate.render.Palette
import org.penultimate.render.media.MediaLoader
import org.penultimate.render.text.Fonts
import java.time.LocalDate

internal sealed interface Screen {
    data object Home : Screen
    data object Settings : Screen
    data object Deleted : Screen
    data object Search : Screen
    data object Graph : Screen
    data class Day(val day: String, val week: Boolean = false) : Screen
    data class OfSection(val uid: String, val from: Screen = Home) : Screen
    data class OfPage(val uid: String, val from: Screen) : Screen
}

/** A screen as text, so the place you were survives Android recreating the app. */
private val ScreenSaver = Saver<Screen, String>(
    save = { encode(it) },
    restore = { decode(it) },
)

private fun encode(screen: Screen): String = when (screen) {
    Screen.Home -> "h"
    Screen.Settings -> "g"
    Screen.Deleted -> "x"
    Screen.Search -> "f"
    Screen.Graph -> "n"
    is Screen.Day -> (if (screen.week) "w:" else "d:") + screen.day
    is Screen.OfSection -> "s:${screen.uid}/${encode(screen.from)}"
    is Screen.OfPage -> "p:${screen.uid}/${encode(screen.from)}"
}

private fun decode(text: String): Screen = when {
    text == "g" -> Screen.Settings
    text == "x" -> Screen.Deleted
    text == "f" -> Screen.Search
    text == "n" -> Screen.Graph
    text.startsWith("d:") -> Screen.Day(text.substring(2))
    text.startsWith("w:") -> Screen.Day(text.substring(2), week = true)
    text.startsWith("s:") -> text.substring(2).split('/', limit = 2).let { Screen.OfSection(it[0], decode(it.getOrElse(1) { "h" })) }
    text.startsWith("p:") -> text.substring(2).split('/', limit = 2).let { Screen.OfPage(it[0], decode(it.getOrElse(1) { "h" })) }
    else -> Screen.Home
}

/**
 * A window wide and tall enough for two panes side by side: a tablet, an
 * unfolded foldable. A phone on its side is wide but too short, and keeps the
 * phone's screens.
 */
private val LocalWide = staticCompositionLocalOf { false }

@Composable
fun App(store: NotebookStore, request: Launch? = null, onHandled: () -> Unit = {}) {
    var book by remember { mutableStateOf<Notebook?>(null) }
    var agenda by remember { mutableStateOf<Agenda?>(null) }
    var missing by remember { mutableStateOf(false) }
    var conflicts by remember { mutableStateOf<List<Waiting>>(emptyList()) }
    var decided by remember { mutableIntStateOf(0) }
    // Bumped when a marked-up page was written, so Home shows it as it now is.
    var written by remember { mutableIntStateOf(0) }
    var screen by rememberSaveable(stateSaver = ScreenSaver) { mutableStateOf<Screen>(Screen.Home) }
    val context = LocalContext.current
    val thumbs = remember(store) { Thumbnails(context, store.folder) }
    val sync = remember(store) { Sync.get(context, store) }
    var sheet by remember { mutableStateOf(false) }
    // Other calendars' events, beside the agenda's own (read-only).
    val outside = remember { OutsideCalendars.get(context) }
    val outsideVersion = outside.version
    val outsideOn: (LocalDate) -> List<JsonObject> = remember(outsideVersion) { { day -> outside.eventsOn(day).map { it.json() } } }

    // A to-do edit shows at once; the file is changed on the sync thread, and
    // what it then holds (with anything synced in meanwhile) is shown once no
    // other edit is on its way.
    var pending by remember { mutableIntStateOf(0) }
    val editAgenda: (AgendaEdit) -> Unit = { edit ->
        agenda = (agenda ?: Agenda.read(null)).edit()
        pending++
        sync.edit {
            val written = store.editAgenda(edit)
            Handler(Looper.getMainLooper()).post {
                pending--
                if (written != null && pending == 0) agenda = written
            }
        }
    }

    // Pages and sections made, moved or deleted: written on the sync thread, read
    // back there too, so a new page is in the notebook before it is opened.
    var trashVersion by remember { mutableIntStateOf(0) }
    val share = rememberPdfShare(store.folder)
    val organise: (Tidy.() -> Screen?) -> Unit = { op ->
        sync.edit {
            val next = Tidy(store.folder, System.currentTimeMillis() / 1000.0, ThisDevice.json).op()
            val fresh = store.read()
            Handler(Looper.getMainLooper()).post {
                book = fresh
                trashVersion++
                next?.let { screen = it }
            }
        }
    }

    // Something to capture: from Home's button, a page's, a widget, or shared from another app.
    var capturing by remember { mutableStateOf<CaptureRequest?>(null) }
    val settings = remember { org.penultimate.app.data.Settings.get(context) }
    val openPage = remember { OpenPage() }
    val main = remember { Handler(Looper.getMainLooper()) }
    val captureInto: (List<android.net.Uri>, List<java.io.File>, Captures.Kind, Target) -> Unit = { uris, ours, kind, target ->
        if (target is Target.NewPage) settings.updateCaptureSection(target.section)
        sync.edit {
            val now = System.currentTimeMillis() / 1000.0
            val tidy = Tidy(store.folder, now, ThisDevice.json)
            val parts = runCatching {
                if (kind == Captures.Kind.SCAN) listOf(Captures.scan(store.folder, ours.filter { it.name.endsWith("-page.jpg") }, tidy::uid))
                else Captures.parts(context, store.folder, uris, tidy::uid)
            }.getOrDefault(emptyList())
            Captures.forget(context, ours)
            if (parts.isEmpty()) {
                main.post { android.widget.Toast.makeText(context, "That file couldn't be read.", android.widget.Toast.LENGTH_LONG).show() }
                return@edit
            }
            val uid = when (target) {
                is Target.NewPage -> tidy.capture(target.section, Captures.title(context, uris, kind), parts)
                is Target.ToPage -> {
                    // The page open on screen takes it as a step of its own (it can be undone); any other is written here.
                    if (openPage.uid == target.uid) { main.post { openPage.append?.invoke(parts) }; return@edit }
                    val ref = store.read().sections.flatMap { it.pages }.firstOrNull { it.uid == target.uid } ?: return@edit
                    val loaded = org.penultimate.format.io.PageFile.load(ref.file)
                    val page = org.penultimate.format.model.Capture.appendTo(loaded.page, parts, now).stamped(now, ThisDevice.json)
                    org.penultimate.format.io.PageFile.save(ref.file, page, loaded.digest)
                    target.uid
                }
            }
            val fresh = store.read()
            main.post {
                book = fresh
                screen = Screen.OfPage(uid, Screen.Home)
            }
        }
    }

    // Read again after each round that brought something, after a conflict was decided, and after a page was written.
    LaunchedEffect(sync.generation, decided, written) {
        withContext(Dispatchers.IO) {
            if (!store.exists()) missing = true
            else {
                book = store.read()
                agenda = store.agenda()
                outside.settle(store, sync)
                outside.refresh(store, sync)
                conflicts = waiting(store.folder)
                missing = false
            }
        }
    }
    val decide: (Conflicts.Copy, Boolean) -> Unit = { copy, keepOther ->
        conflicts = conflicts.filter { it.copy != copy }
        sync.edit {
            if (keepOther) Conflicts.keep(store.folder, copy, System.currentTimeMillis() / 1000.0) else Conflicts.discard(copy)
            Handler(Looper.getMainLooper()).post { decided++ }
        }
    }
    // Ticked on the home screen while the app was open.
    LaunchedEffect(sync.agendaVersion) {
        if (sync.agendaVersion > 0 && pending == 0) agenda = withContext(Dispatchers.IO) { store.agenda() }
    }

    // Kept here so a list is where it was when you come back to it.
    val homeLists = remember { List(2) { LazyListState() } }

    val searching = remember(store) { Searching(SearchIndex(context, store.folder)) }
    val graphing = remember(store) { Graphing() }
    // The match a page was opened on, until the page has shown it.
    var find by remember { mutableStateOf<Find?>(null) }

    // A widget opened the app: on a page, or ready for a new to-do.
    var addFocus by remember { mutableIntStateOf(0) }
    LaunchedEffect(request, book) {
        val nb = book ?: return@LaunchedEffect
        when (val r = request ?: return@LaunchedEffect) {
            is Launch.OpenPage -> if (pageAndSection(nb, r.uid) != null) screen = Screen.OfPage(r.uid, Screen.Home)
            is Launch.OpenDay -> screen = Screen.Day(r.day)
            is Launch.Shared -> capturing = CaptureRequest(shared = r.uris, page = openTitle(nb, screen))
            is Launch.Capture -> capturing = CaptureRequest(start = r.start)
            Launch.Search -> screen = Screen.Search
            Launch.Home -> {
                screen = Screen.Home
                homeLists[0].scrollToItem(0)
            }
            Launch.AddTodo -> {
                screen = Screen.Home
                homeLists[0].scrollToItem(0)
                addFocus++
            }
        }
        onHandled()
    }

    val current = screen
    BackHandler(enabled = current != Screen.Home) {
        screen = when (current) {
            is Screen.OfPage -> current.from
            is Screen.OfSection -> current.from
            Screen.Deleted -> Screen.Settings
            else -> Screen.Home
        }
    }

    // Kept here so a list is where it was when you come back to it.
    val sectionLists = remember { HashMap<String, LazyListState>() }

    Surface(color = MaterialTheme.colorScheme.background, modifier = Modifier.fillMaxSize()) {
        val nb = book
        BoxWithConstraints {
            val wide = maxWidth >= 840.dp && maxHeight >= 480.dp
            CompositionLocalProvider(LocalWide provides wide, LocalOutside provides outsideOn) {
                when {
                    missing -> NoNotebook(sync) { sheet = true }
                    nb == null -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
                    else -> SharedTransitionLayout {
                        AnimatedContent(
                            targetState = current,
                            transitionSpec = {
                                (fadeIn(spring(stiffness = Spring.StiffnessMediumLow)) + scaleIn(spring(stiffness = Spring.StiffnessMediumLow), initialScale = 0.97f))
                                    .togetherWith(fadeOut(spring(stiffness = Spring.StiffnessMedium)))
                            },
                            // Two panes: another page from the list replaces the open one in place.
                            contentKey = { if (wide && it is Screen.OfPage) "page" else it },
                            label = "screen",
                        ) { target ->
                            CompositionLocalProvider(LocalShared provides this@SharedTransitionLayout, LocalScreen provides this) {
                                when (target) {
                                    is Screen.Home -> Home(nb, agenda, thumbs, homeLists, sync, onSync = { sheet = true }, onAgenda = editAgenda, addFocus = addFocus, conflicts = conflicts, onDecide = decide, onSection = { screen = Screen.OfSection(it) },
                                        onNewSection = { organise { Screen.OfSection(newSection(null)) } },
                                        onPage = { screen = Screen.OfPage(it.uid, Screen.Home) }, onSettings = { screen = Screen.Settings },
                                        onDay = { screen = Screen.Day(LocalDate.now().toString(), settings.scheduleWeek) }, onSearch = { screen = Screen.Search }, onGraph = { screen = Screen.Graph }, organise = organise)
                                    is Screen.Search -> SearchScreen(nb, searching, thumbs, onBack = { screen = Screen.Home },
                                        onOpen = { hit -> find = Find(hit, searching.query); screen = Screen.OfPage(hit.pageUid, Screen.Search) })
                                    is Screen.Graph -> GraphScreen(nb, graphing, thumbs, onBack = { screen = Screen.Home },
                                        onPage = { screen = Screen.OfPage(it.uid, Screen.Graph) }, onSection = { screen = Screen.OfSection(it, Screen.Graph) })
                                    is Screen.Day -> agenda?.let { a ->
                                        val first = runCatching { LocalDate.parse(target.day) }.getOrNull() ?: LocalDate.now()
                                        DayScreen(a, first, editAgenda, onBack = { screen = Screen.Home },
                                            startWithWeek = target.week, onWeek = settings::updateScheduleWeek)
                                    }
                                    is Screen.Settings -> SettingsScreen(sync, store, nb.title, onSyncSheet = { sheet = true },
                                        onDeleted = { screen = Screen.Deleted }, onBack = { screen = Screen.Home })
                                    is Screen.Deleted -> RecentlyDeleted(store.folder, trashVersion,
                                        onRestore = { uid -> organise { restore(uid); null } },
                                        onForget = { uid -> organise { discard(uid); null } },
                                        onBack = { screen = Screen.Settings })
                                    is Screen.OfSection -> nb.sections.firstOrNull { it.uid == target.uid }?.let { s ->
                                        SectionScreen(nb, s, thumbs, sectionLists.getOrPut(s.uid) { LazyListState() },
                                            onBack = { screen = target.from }, onSection = { screen = Screen.OfSection(it) },
                                            onPage = { screen = Screen.OfPage(it.uid, target) }, organise = organise,
                                            onCapture = { capturing = CaptureRequest(section = s.uid to s.title) }, onShare = { ref -> share { ref.load() } })
                                    }
                                    is Screen.OfPage -> pageAndSection(nb, target.uid)?.let { (ref, section) ->
                                        val open: (PageRef) -> Unit = { screen = Screen.OfPage(it.uid, target.from) }
                                        if (wide) Row(Modifier.fillMaxSize()) {
                                            PageRail(section, ref, thumbs, open)
                                            // A view of its own per page: what is drawn and typed goes to the page it was made for.
                                            androidx.compose.runtime.key(ref.uid) { Box(Modifier.weight(1f)) { PageScreen(store, thumbs, ref, sync, openPage, onAdd = { capturing = CaptureRequest(page = ref.uid to ref.header.title, onPage = true) }, onWritten = { written++ }, onBack = { screen = target.from }, find = find, onFound = { find = null }) } }
                                        } else PageScreen(store, thumbs, ref, sync, openPage, onAdd = { capturing = CaptureRequest(page = ref.uid to ref.header.title, onPage = true) }, onWritten = { written++ }, onBack = { screen = target.from }, find = find, onFound = { find = null })
                                    } ?: LaunchedEffect(target) { screen = target.from }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    if (sheet) SyncSheet(sync) { sheet = false }
    val nbNow = book
    capturing?.let { request ->
        if (nbNow != null) CaptureSheet(nbNow, settings.captureSection, request, captureInto) { capturing = null }
    }
}

private fun pageAndSection(book: Notebook, uid: String): Pair<PageRef, Section>? {
    for (s in book.sections) s.pages.firstOrNull { it.uid == uid }?.let { return it to s }
    return null
}

private val LocalShared = staticCompositionLocalOf<SharedTransitionScope?> { null }
private val LocalScreen = compositionLocalOf<AnimatedVisibilityScope?> { null }

/** One page's picture, the same on its card and at the top of the open page, so it flies between them. */
@Composable
private fun Modifier.sharedPage(ref: PageRef): Modifier {
    val shared = LocalShared.current ?: return this
    val screen = LocalScreen.current ?: return this
    return with(shared) {
        this@sharedPage.sharedElement(
            rememberSharedContentState("page-${ref.uid}"), screen,
            boundsTransform = { _, _ -> spring(dampingRatio = 0.86f, stiffness = 420f) },
        )
    }
}

@Composable
private fun NoNotebook(sync: Sync, onConnect: () -> Unit) {
    Column(Modifier.safeDrawingPadding().padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text("Penultimate", style = MaterialTheme.typography.displaySmall, fontWeight = FontWeight.Bold)
        if (sync.source == null) {
            Text("No notebook on this phone yet. Connect the drive your computer syncs to, or a folder a sync app like Syncthing keeps here, and it arrives.",
                color = MaterialTheme.colorScheme.onSurfaceVariant)
            Button(onClick = onConnect) { Text("Connect") }
        } else {
            Text("Bringing ${sync.source} over. The notebook opens once all of it is here.", color = MaterialTheme.colorScheme.onSurfaceVariant)
            SyncStatus(sync, onConnect)
        }
    }
}

// ── Home ─────────────────────────────────────────────────────────────

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun Home(book: Notebook, agenda: Agenda?, thumbs: Thumbnails, lists: List<LazyListState>, sync: Sync, onSync: () -> Unit,
                 onAgenda: (AgendaEdit) -> Unit, addFocus: Int, conflicts: List<Waiting>, onDecide: (Conflicts.Copy, Boolean) -> Unit, onSection: (String) -> Unit, onNewSection: () -> Unit, onPage: (PageRef) -> Unit, onSettings: () -> Unit, onDay: () -> Unit, onSearch: () -> Unit, onGraph: () -> Unit, organise: (Tidy.() -> Screen?) -> Unit) {
    val today = LocalDate.now()
    val recent = remember(book) {
        book.sections.filter { !it.hidden }.flatMap { s -> s.pages.map { it to s } }
            .sortedByDescending { (ref, _) -> ref.header.modifiedAt }.take(RECENT + 1)
    }
    val top = remember(book) { book.sections.filter { !it.hidden && it.parentUid == null } }
    val now: LazyListScope.() -> Unit = {
        item {
            Row(Modifier.padding(top = 20.dp), verticalAlignment = Alignment.Top) {
                Column(Modifier.weight(1f)) {
                    Text(book.title, style = MaterialTheme.typography.headlineLarge, fontWeight = FontWeight.Bold)
                    SyncStatus(sync, onSync)
                }
                SearchButton(onSearch)
                GraphButton(onGraph)
                Gear(onSettings)
            }
        }
        if (conflicts.isNotEmpty()) item { ConflictCard(conflicts, thumbs, onDecide) }
        if (agenda != null) item { Today(agenda, today, onAgenda, onDay, addFocus) }
        recent.firstOrNull()?.let { (ref, section) ->
            item { Label("Continue") }
            item { ContinueCard(ref, section.title, thumbs) { onPage(ref) } }
        }
        if (recent.size > 1) {
            item { Label("Recent") }
            item { RecentFlow(recent.drop(1), thumbs, onPage) }
        }
    }
    // Pull down = sync now. The spinner only answers a pull, not the rounds that run by themselves.
    var pulled by remember { mutableStateOf(false) }
    LaunchedEffect(sync.running) { if (!sync.running) pulled = false }
    PullToRefreshBox(isRefreshing = pulled && sync.running, onRefresh = {
        if (sync.source == null) onSync() else { pulled = true; sync.now() }
    }) {
        HomeBody(book, top, lists, now, onSection, onNewSection, organise)
    }
}

@Composable
private fun HomeBody(book: Notebook, top: List<Section>, lists: List<LazyListState>,
                     now: LazyListScope.() -> Unit, onSection: (String) -> Unit, onNewSection: () -> Unit, organise: (Tidy.() -> Screen?) -> Unit) {
    val drag = remember { CardDrag() }
    var held by remember { mutableStateOf<Section?>(null) }
    SectionMenu(book, held, organise) { held = null }
    if (LocalWide.current) {
        // What is on today and what was open last | the library.
        Row(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing.only(ABOVE_AND_BESIDE)), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            HomeColumn(lists[0], Modifier.weight(1f), now)
            BoxWithConstraints(Modifier.weight(1.3f)) {
                val columns = columnsFor(maxWidth, 220.dp)
                HomeColumn(lists[1], Modifier) {
                    item { Spacer(Modifier.padding(top = 60.dp)) }
                    item { Label("Sections") }
                    sectionGrid(top, book, columns, drag, onSection, onMenu = { held = it }, organise)
                    item { NewTile("New section", Modifier.fillMaxWidth(), 64.dp, onNewSection) }
                }
            }
        }
    } else BoxWithConstraints(Modifier.windowInsetsPadding(WindowInsets.safeDrawing.only(ABOVE_AND_BESIDE))) {
        val columns = columnsFor(maxWidth, 200.dp)
        HomeColumn(lists[0], Modifier) {
            now()
            item { Label("Sections") }
            sectionGrid(top, book, columns, drag, onSection, onMenu = { held = it }, organise)
            item { NewTile("New section", Modifier.fillMaxWidth(), 64.dp, onNewSection) }
        }
    }
}

@Composable
private fun HomeColumn(list: LazyListState, modifier: Modifier, content: LazyListScope.() -> Unit) {
    LazyColumn(
        state = list,
        contentPadding = PaddingValues(start = 20.dp, end = 20.dp, bottom = 32.dp + belowContent()),
        verticalArrangement = Arrangement.spacedBy(14.dp),
        modifier = modifier.fillMaxSize(),
        content = content,
    )
}

/**
 * Lists run on under the gesture bar rather than stopping short of it (a
 * plain band there, with the last card cut flat): the containers keep clear
 * of the top and sides only, and a list ends this far further down instead.
 */
private val ABOVE_AND_BESIDE = WindowInsetsSides.Top + WindowInsetsSides.Horizontal

@Composable
private fun belowContent(): Dp = WindowInsets.safeDrawing.asPaddingValues().calculateBottomPadding()

/** As many columns of at least [min] as fit [width], two at the fewest. */
private fun columnsFor(width: Dp, min: Dp): Int = ((width - 40.dp) / min).toInt().coerceIn(2, 6)

// ── Section ──────────────────────────────────────────────────────────

@Composable
internal fun SectionScreen(book: Notebook, section: Section, thumbs: Thumbnails, list: LazyListState,
                          onBack: () -> Unit, onSection: (String) -> Unit, onPage: (PageRef) -> Unit, organise: (Tidy.() -> Screen?) -> Unit,
                          onCapture: () -> Unit = {}, onShare: (PageRef) -> Unit = {}) {
    val children = book.sections.filter { it.parentUid == section.uid && !it.hidden }
    val here = Screen.OfSection(section.uid)
    val drag = remember(section.uid) { CardDrag() }
    val sectionDrag = remember(section.uid) { CardDrag() }
    var heldSection by remember { mutableStateOf<Section?>(null) }
    /** The pages picked to be moved or deleted together; null when picking isn't on. */
    var picking by remember(section.uid) { mutableStateOf<Set<String>?>(null) }
    val picked = picking?.let { p -> section.pages.filter { it.uid in p } }?.ifEmpty { null }
    fun pick(uid: String) { picking = picking.orEmpty().let { if (uid in it) it - uid else it + uid }.ifEmpty { null } }
    var movingPicked by remember { mutableStateOf(false) }
    var deletingPicked by remember { mutableStateOf(false) }
    BackHandler(enabled = picked != null) { picking = null }
    var menuFor by remember { mutableStateOf<PageRef?>(null) }
    var renaming by remember { mutableStateOf<PageRef?>(null) }
    var moving by remember { mutableStateOf<PageRef?>(null) }
    var deleting by remember { mutableStateOf<PageRef?>(null) }
    var sectionMenu by remember { mutableStateOf(false) }
    var renamingSection by remember { mutableStateOf(false) }
    var deletingSection by remember { mutableStateOf(false) }
    BoxWithConstraints(Modifier.windowInsetsPadding(WindowInsets.safeDrawing.only(ABOVE_AND_BESIDE))) {
        val tiles = columnsFor(maxWidth, 200.dp)
        // Pages are mostly A4, so they read best as portrait cards, two abreast on a phone.
        val cards = columnsFor(maxWidth, 160.dp)
        LazyColumn(
            state = list,
            contentPadding = PaddingValues(start = 20.dp, end = 20.dp, bottom = 32.dp + (if (picked != null) 72.dp else 0.dp) + belowContent()),
            verticalArrangement = Arrangement.spacedBy(12.dp),
            modifier = Modifier.fillMaxSize(),
        ) {
            item { BackButton(onBack, Modifier.padding(top = 12.dp)) }
            item {
                Column {
                    Box(Modifier.size(32.dp, 4.dp).clip(RoundedCornerShape(2.dp)).background(MaterialTheme.colorScheme.primary))
                    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 6.dp)) {
                        Text(section.title, style = MaterialTheme.typography.headlineLarge, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
                        Box {
                            Box(Modifier.size(44.dp).clip(CircleShape).clickable { sectionMenu = true }.semantics { contentDescription = "Section options" },
                                contentAlignment = Alignment.Center) { Text("⋯", style = MaterialTheme.typography.headlineSmall) }
                            DropdownMenu(sectionMenu, { sectionMenu = false }) {
                                DropdownMenuItem({ Text("New subsection") }, { sectionMenu = false; organise { Screen.OfSection(newSection(section.uid)) } })
                                DropdownMenuItem({ Text("Rename") }, { sectionMenu = false; renamingSection = true })
                                DropdownMenuItem({ Text("Delete", color = MaterialTheme.colorScheme.error) }, { sectionMenu = false; deletingSection = true })
                            }
                        }
                    }
                    Text(contents(section.pages.size, children.size),
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
            sectionGrid(children, book, tiles, sectionDrag, onSection, onMenu = { heldSection = it }, organise)
            gridRows(section.pages, cards, key = { it.uid }) { ref, m ->
                HoldableCard(ref.uid, drag, onOpen = { if (picked != null) pick(ref.uid) else onPage(ref) }, onMenu = { menuFor = ref },
                    picked = picked?.let { p -> ref in p },
                    onDrop = { onto -> organise { movePage(ref.uid, section.uid, dropIndex(section.pages, ref.uid, onto)); null } }, modifier = m) {
                    PageCard(ref, thumbs, Modifier.fillMaxWidth(), onClick = null)
                }
            }
            item {
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    NewTile("New page", Modifier.weight(1f), 64.dp) {
                        organise { Screen.OfPage(newPage(section.uid, LocalDate.now()), here) }
                    }
                    // A scan, photo or file onto a new page here.
                    NewTile("Capture", Modifier.weight(1f), 64.dp, onCapture)
                }
            }
            if (section.pages.size > 1) item {
                Text("Hold a page for its options, or drag it onto another to put it there.", style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(horizontal = 4.dp))
            }
        }
        if (picked != null) PickedBar(picked.size, onMove = { movingPicked = true }, onDelete = { deletingPicked = true }, onClose = { picking = null },
            modifier = Modifier.align(Alignment.BottomCenter).navigationBarsPadding().padding(bottom = 16.dp))
    }
    menuFor?.let { ref ->
        PageActions(ref, onSelect = { pick(ref.uid) }, onRename = { renaming = ref }, onMove = { moving = ref },
            onDuplicate = { organise { duplicatePage(ref.uid); null } }, onShare = { onShare(ref) }, onDelete = { deleting = ref }, onDismiss = { menuFor = null })
    }
    renaming?.let { ref ->
        NameDialog("Rename page", ref.header.title, "Rename", onDone = { t -> organise { renamePage(ref.uid, t); null } }, onDismiss = { renaming = null })
    }
    moving?.let { ref ->
        MoveSheet(book, section.uid, onPick = { to -> organise { movePage(ref.uid, to.uid, -1); null } }, onDismiss = { moving = null })
    }
    deleting?.let { ref ->
        ConfirmDialog("Delete “${ref.header.title}”?", "It waits in Recently deleted, under Settings, on every device.", "Delete",
            onConfirm = { organise { deletePage(ref.uid); null } }, onDismiss = { deleting = null })
    }
    if (movingPicked && picked != null) MoveSheet(book, section.uid, onDismiss = { movingPicked = false },
        onPick = { to -> picking = null; organise { for (ref in picked) movePage(ref.uid, to.uid, -1); null } })
    if (deletingPicked && picked != null) ConfirmDialog(if (picked.size == 1) "Delete “${picked[0].header.title}”?" else "Delete ${picked.size} pages?",
        if (picked.size == 1) "It waits in Recently deleted, under Settings, on every device." else "They wait in Recently deleted, under Settings, on every device.",
        "Delete", onConfirm = { picking = null; organise { for (ref in picked) deletePage(ref.uid); null } }, onDismiss = { deletingPicked = false })
    SectionMenu(book, heldSection, organise) { heldSection = null }
    if (renamingSection) NameDialog("Rename section", section.title, "Rename",
        onDone = { t -> organise { renameSection(section.uid, t); null } }, onDismiss = { renamingSection = false })
    if (deletingSection) ConfirmDialog("Delete “${section.title}”?", deleteSectionText(book, section), "Delete",
        onConfirm = { organise { deleteSection(section.uid); Screen.Home } }, onDismiss = { deletingSection = false })
}

/**
 * Two panes: the open page's section down the side, the open page marked;
 * another one opens in its place.
 */
@Composable
private fun PageRail(section: Section, open: PageRef, thumbs: Thumbnails, onPage: (PageRef) -> Unit) {
    val list = rememberLazyListState(initialFirstVisibleItemIndex = section.pages.indexOfFirst { it.uid == open.uid }.coerceAtLeast(0))
    val accent = MaterialTheme.colorScheme.primary
    LazyColumn(
        state = list,
        contentPadding = PaddingValues(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
        modifier = Modifier.width(RAIL_WIDTH).fillMaxHeight().windowInsetsPadding(WindowInsets.safeDrawing.only(WindowInsetsSides.Vertical + WindowInsetsSides.Start)),
    ) {
        item {
            Text(section.title, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold, maxLines = 1,
                overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(start = 4.dp, top = 64.dp, bottom = 4.dp))
        }
        items(section.pages, key = { it.uid }) { ref ->
            val here = ref.uid == open.uid
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp))
                    .then(if (here) Modifier.background(accent.copy(alpha = 0.10f)).border(1.dp, accent.copy(alpha = 0.6f), RoundedCornerShape(14.dp)) else Modifier)
                    .clickable { if (!here) onPage(ref) }.padding(6.dp),
            ) {
                PageThumb(ref, thumbs, Modifier.width(56.dp), corner = 8.dp)
                Column(Modifier.padding(start = 10.dp)) {
                    Text(ref.header.title, fontWeight = FontWeight.SemiBold, maxLines = 2, overflow = TextOverflow.Ellipsis,
                        color = if (here) accent else Color.Unspecified, style = MaterialTheme.typography.bodyMedium)
                    edited(ref)?.let {
                        Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1)
                    }
                }
            }
        }
    }
}

private val RAIL_WIDTH = 280.dp

// ── Page ─────────────────────────────────────────────────────────────

@Composable
private fun PageScreen(store: NotebookStore, thumbs: Thumbnails, ref: PageRef, sync: Sync, openPage: OpenPage, onAdd: () -> Unit,
                       onWritten: () -> Unit, onBack: () -> Unit, find: Find? = null, onFound: () -> Unit = {}) {
    val context = LocalContext.current
    val dark = isSystemInDarkTheme()
    val palette = if (dark) Palette.DARK else Palette.LIGHT
    // The page's top window sits just under the bar, a little behind it.
    val topInset = with(LocalDensity.current) { (WindowInsets.safeDrawing.getTop(this) + 64.dp.roundToPx() - COVER_LIFT.toPx()).coerceAtLeast(0f) }
    // Keyed on the uid, not the ref: a sync round lists the notebook again,
    // and that must not throw away the strokes being drawn or the steps back.
    var editor by remember(ref.uid) { mutableStateOf<PageEditor?>(null) }
    var scene by remember(ref.uid) { mutableStateOf<PageScene?>(null) }
    var view by remember { mutableStateOf<PageView?>(null) }
    var chrome by remember(ref.uid) { mutableStateOf(true) }
    var resting by remember(ref.uid) { mutableStateOf(true) }
    var tool by remember(ref.uid) { mutableStateOf<PageView.Tool?>(null) }
    var selection by remember(ref.uid) { mutableStateOf(Selection()) }
    val accent = MaterialTheme.colorScheme.primary.toArgb()
    var colour by remember { mutableStateOf("#000000") }
    var marker by remember { mutableStateOf("#ffdd00") }
    var options by remember { mutableStateOf(false) }
    var look by remember(ref.uid) { mutableStateOf<TextLook?>(null) }
    var history by remember(ref.uid) { mutableStateOf(false) }
    /** What is looked for on this page; null when nothing is. */
    var finding by remember(ref.uid) { mutableStateOf<String?>(null) }
    var matches by remember(ref.uid) { mutableStateOf<List<PageScene.Match>?>(null) }
    var matchAt by remember(ref.uid) { mutableIntStateOf(0) }
    val settings = Settings.get(context)
    val loader = remember(ref.uid) { MediaLoader() }
    val fonts = remember { Fonts(context.assets) }
    val share = rememberPdfShare(store.folder)
    fun build(page: Page) = PageScene(page, store.folder, fonts, loader) { view?.postInvalidate() }
    fun save(done: () -> Unit = {}) {
        view?.commitText()
        editor?.save({ work -> sync.edit(work = work) }, done)
    }
    fun changed() {
        editor?.let { e -> scene?.update(e.page) }
        view?.pageChanged()
        view?.invalidate()
    }
    fun edit(next: (Page) -> Page) {
        editor?.edit(next)
        changed()
    }

    /** A step back, or forward; what the lasso held may be gone or back after it, so it is let go. */
    fun step(redo: Boolean) {
        val e = editor ?: return
        view?.commitText()
        selection = Selection()
        if (redo) e.redo() else e.undo()
        changed()
    }

    LaunchedEffect(ref.uid) {
        val (e, s) = withContext(Dispatchers.Default) {
            val t0 = System.nanoTime()
            val loaded = PageFile.load(ref.file)
            val t1 = System.nanoTime()
            PageEditor(ref.file, loaded, sync::keepOverruled) to build(loaded.page).also {
                android.util.Log.d("Penultimate", "page ${ref.uid}: read ${(t1 - t0) / 1_000_000} ms, scene ${(System.nanoTime() - t1) / 1_000_000} ms")
            }
        }
        editor = e
        scene = s
    }
    // A sync brought another version of the open page: shown, at once or when ours is saved and merged with it.
    LaunchedEffect(ref.digest, editor?.merged) {
        val e = editor ?: return@LaunchedEffect
        val loaded = withContext(Dispatchers.IO) { e.reread() } ?: return@LaunchedEffect
        view?.commitText()
        if (e.adopt(loaded)) {
            selection = Selection()
            val next = withContext(Dispatchers.Default) { build(e.page) }
            // What was typed or drawn while it was being built belongs on it.
            view?.commitText()
            next.update(e.page)
            scene = next
        }
    }
    // Written a moment after the last change, when the app goes away, and on the way out.
    LaunchedEffect(editor, editor?.version) {
        if ((editor?.version ?: 0) == 0) return@LaunchedEffect
        delay(AUTOSAVE_MS)
        save()
    }
    // What was captured for this page goes in through its editor, as a step back like any other.
    DisposableEffect(ref.uid, editor) {
        val e = editor
        if (e != null) {
            openPage.uid = ref.uid
            openPage.append = { parts ->
                val before = e.page.mediaItems.size
                edit { p -> org.penultimate.format.model.Capture.appendTo(p, parts, System.currentTimeMillis() / 1000.0) }
                save()
                e.page.mediaItems.getOrNull(before)?.let { view?.reveal(it.y) }
            }
        }
        onDispose { if (openPage.uid == ref.uid) { openPage.uid = null; openPage.append = null } }
    }
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    DisposableEffect(ref.uid, lifecycle) {
        val observer = LifecycleEventObserver { _, event -> if (event == Lifecycle.Event.ON_STOP) save() }
        lifecycle.addObserver(observer)
        onDispose {
            lifecycle.removeObserver(observer)
            view?.endText(goBack = false)
            save(onWritten)
            loader.close()
        }
    }
    // Opened from a search: once the page has settled in, it goes to the match.
    val arriving = LocalScreen.current?.transition
    LaunchedEffect(scene, find) {
        val s = scene ?: return@LaunchedEffect
        val f = find?.takeIf { it.hit.pageUid == ref.uid } ?: return@LaunchedEffect
        if (arriving != null) snapshotFlow { arriving.currentState }.first { it == EnterExitState.Visible }
        f.on(s)?.let { view?.seek(it) }
        onFound()
    }
    LaunchedEffect(scene, finding) {
        val query = finding
        matches = null
        matchAt = 0
        val s = scene ?: return@LaunchedEffect
        if (query.isNullOrBlank()) { view?.unlight(); return@LaunchedEffect }
        delay(FIND_DELAY_MS) // the next letter is often on its way
        val ink = withContext(Dispatchers.IO) { org.penultimate.format.search.SearchReader.ink(store.folder, ref.uid) }
        matches = suspendCancellableCoroutine { wait -> s.matches(query, ink) { wait.resume(it) } }
    }
    LaunchedEffect(matches, matchAt) {
        val m = matches?.let { it.getOrNull(matchAt) ?: run { view?.unlight(); null } } ?: return@LaunchedEffect
        val rects = m.rects ?: suspendCancellableCoroutine<List<android.graphics.RectF>?> { wait -> scene?.pdfMatch(m.card, finding.orEmpty(), m.nth) { wait.resume(it) } ?: wait.resume(null) }
        rects?.let { view?.seek(it, hold = true) }
    }
    LaunchedEffect(tool) { if (tool != null) finding = null }
    LaunchedEffect(tool) { if (tool != PageView.Tool.LASSO) selection = Selection() }
    BackHandler(enabled = finding != null) { finding = null }
    BackHandler(enabled = tool != null) { if (look != null) view?.endText() else if (!selection.isEmpty) selection = Selection() else tool = null }

    Box(Modifier.fillMaxSize()) {
        val links = LocalUriHandler.current
        AndroidView(factory = {
            PageView(it).also { v ->
                view = v
                v.onChrome = { show -> chrome = show }
                v.onRest = { still -> resting = still }
                v.onLink = { uri -> runCatching { links.openUri(uri) } }
                v.onStroke = { stroke -> editor?.add(stroke); changed() }
                v.onErase = { stroke, first -> editor?.erase(stroke, merge = !first); changed() }
                v.onHighlight = { uid, marks -> editor?.highlight(uid, marks); changed() }
                v.onUnmark = { uid, mark, first -> editor?.unmark(uid, mark, merge = !first); changed() }
                v.onStylus = { if (tool == null) tool = PageView.Tool.PEN }
                v.onSelect = { selection = it }
                v.onText = { box -> edit { p -> p.withTextBox(box) } }
                v.onTextGone = { uid -> edit { p -> p.withoutTextBox(uid) } }
                v.onTextLook = { look = it }
                v.onTextOpen = { tool = PageView.Tool.TEXT }
                v.onTextUndo = { redo -> step(redo) }
                v.onTextLocked = { Toast.makeText(context, "This text box can only be edited on the computer", Toast.LENGTH_SHORT).show() }
                v.onArrange = { sel, sx, sy, tx, ty ->
                    val now = System.currentTimeMillis() / 1000.0
                    edit { p -> Arrange.move(Arrange.scale(p, sel, 0.0, 0.0, sx, sy, now), sel, tx, ty, now) }
                }
            }
        }, modifier = Modifier.fillMaxSize()) { v ->
            v.palette = palette
            v.tool = tool
            v.penColor = colour
            v.markerColor = marker
            v.penWidth = settings.penWidth
            v.fingerDraws = settings.fingerDraws
            v.markerWidth = settings.markerWidth
            v.selection = selection
            v.accent = accent
            scene?.let { s -> if (v.tag !== s) { v.tag = s; v.show(s, topInset) } }
        }
        PageCover(ref, thumbs, scene != null, topInset)
        val marking = tool != null
        AnimatedVisibility(
            visible = marking || finding != null || chrome && resting,
            enter = fadeIn(spring(stiffness = Spring.StiffnessMediumLow)) +
                slideInVertically(spring(dampingRatio = 0.8f, stiffness = Spring.StiffnessMediumLow)) { -it },
            exit = fadeOut(spring(stiffness = Spring.StiffnessMedium)) +
                slideOutVertically(spring(stiffness = Spring.StiffnessMedium)) { -it },
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier.statusBarsPadding().padding(12.dp),
            ) {
                val query = finding
                if (query != null) {
                    FindBar(query, { finding = it }, matchAt, matches?.size, { by -> matches?.size?.takeIf { it > 0 }?.let { matchAt = (matchAt + by).mod(it) } },
                        onClose = { finding = null }, modifier = Modifier.weight(1f))
                    return@Row
                }
                BackButton(onBack)
                Spacer(Modifier.width(8.dp))
                editor?.takeIf { marking }?.let { e ->
                    e.version // read, so the pill follows each change
                    UndoPill(e.canUndo, e.canRedo, onUndo = { step(redo = false) }, onRedo = { step(redo = true) })
                    Spacer(Modifier.width(8.dp))
                }
                Surface(shape = RoundedCornerShape(22.dp), color = MaterialTheme.colorScheme.surface.copy(alpha = 0.96f), shadowElevation = 4.dp,
                    modifier = Modifier.weight(1f, fill = false)) {
                    Text(ref.header.title, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.padding(horizontal = 16.dp, vertical = 11.dp))
                }
                if (!marking && editor != null) {
                    Spacer(Modifier.width(8.dp))
                    AddButton(onAdd)
                    Spacer(Modifier.width(8.dp))
                    MoreButton(onFind = { finding = "" }, onShare = { view?.commitText(); editor?.let { e -> e.page.let { p -> share { p } } } }, onHistory = { history = true })
                }
            }
        }
        val e = editor
        val typing = look
        if (typing != null) {
            TextTools(typing, palette, { how -> view?.format(how) }, onDone = { view?.endText() }, Modifier.align(Alignment.BottomCenter))
            // What the keyboard and the row on it cover, for the page to keep the caret above.
            val density = LocalDensity.current
            val ime = WindowInsets.ime
            val navigation = WindowInsets.navigationBars
            LaunchedEffect(view) {
                snapshotFlow { maxOf(ime.getBottom(density), navigation.getBottom(density)) + with(density) { TEXT_TOOLS_ROOM.toPx() } }
                    .collect { view?.footInset = it }
            }
        } else if (e != null) AnimatedContent(
            targetState = marking,
            transitionSpec = {
                (fadeIn(spring(stiffness = Spring.StiffnessMediumLow)) + scaleIn(spring(dampingRatio = 0.75f, stiffness = Spring.StiffnessMediumLow), initialScale = 0.85f))
                    .togetherWith(fadeOut(spring(stiffness = Spring.StiffnessMedium)))
            },
            modifier = Modifier.align(Alignment.BottomCenter).navigationBarsPadding().padding(bottom = 16.dp - SHADOW_ROOM),
            label = "tools",
        ) { markingNow ->
            if (markingNow) {
                val colours = remember(e) { recentColours(e.page) }
                val markers = remember(e) { recentMarkers(e.page) }
                val now = tool ?: PageView.Tool.PEN
                val highlighting = now == PageView.Tool.HIGHLIGHTER
                val recolourable = selection.strokes.isNotEmpty() || selection.marks.isNotEmpty()
                Column(horizontalAlignment = Alignment.CenterHorizontally) {
                    AnimatedVisibility(now == PageView.Tool.LASSO && !selection.isEmpty, enter = fadeIn() + scaleIn(initialScale = 0.85f), exit = fadeOut()) {
                        SelectionActions(
                            canDuplicate = selection.holdsItems,
                            onDuplicate = {
                                var copy = Selection()
                                edit { p -> Arrange.duplicate(p, selection).also { copy = it.second }.first }
                                selection = copy
                            },
                            onDelete = {
                                edit { p -> Arrange.delete(p, selection) }
                                selection = Selection()
                            },
                            modifier = Modifier.padding(SHADOW_ROOM),
                        )
                    }
                    ToolIsland(now, { t -> if (t == now && t in OPTIONED) options = true else tool = t },
                        if (highlighting) dots(markers, marker, themeInkFirst = false) else dots(colours, colour, themeInkFirst = true),
                        if (highlighting) marker else colour,
                        { c ->
                            when {
                                highlighting -> marker = c
                                now == PageView.Tool.LASSO && !selection.isEmpty -> edit { p -> Arrange.recolour(p, selection, c) }
                                else -> { colour = c; tool = PageView.Tool.PEN }
                            }
                        }, showColours = now in OPTIONED || now == PageView.Tool.LASSO && recolourable, palette = palette,
                        onDone = { tool = null; save() }, modifier = Modifier.padding(SHADOW_ROOM))
                    if (options) ToolOptions(
                        highlighting, if (highlighting) settings.markerWidth else settings.penWidth, { settings.updateWidth(highlighting, it) },
                        if (highlighting) markers else colours, if (highlighting) marker else colour,
                        { c -> if (highlighting) marker = c else colour = c },
                        palette, view?.zoom ?: 1f, onDismiss = { options = false },
                    )
                }
            } else AnimatedVisibility(chrome && resting && finding == null, enter = fadeIn(), exit = fadeOut()) {
                MarkUpButton({ tool = PageView.Tool.PEN }, Modifier.padding(SHADOW_ROOM))
            }
        }
        if (scene == null) CircularProgressIndicator(Modifier.align(Alignment.Center))
    }
    if (history) PageHistorySheet(ref, store.folder, settings.keepHistory, onDismiss = { history = false }, onRestore = { v ->
        history = false
        // What is still to be written goes first, so it is what the restore saves to history.
        save()
        sync.edit {
            val ok = History.restore(store.folder, ref.file, ref.uid, v.hash, System.currentTimeMillis() / 1000.0)
            // The notebook is read again, and the open page follows its new digest.
            if (ok) Handler(Looper.getMainLooper()).post(onWritten)
        }
    })
}

/** Adds a scan, a photo or a file at the end of the page: a plus, drawn. */
@Composable
private fun AddButton(onClick: () -> Unit) {
    val ink = MaterialTheme.colorScheme.onSurface
    Surface(shape = CircleShape, color = MaterialTheme.colorScheme.surface.copy(alpha = 0.96f), shadowElevation = 4.dp,
        modifier = Modifier.size(44.dp).clip(CircleShape).clickable(onClick = onClick).semantics { contentDescription = "Add a scan, photo or file" }) {
        Box(contentAlignment = Alignment.Center) {
            Canvas(Modifier.size(18.dp)) {
                val w = 1.8.dp.toPx()
                drawLine(ink, Offset(center.x, 0f), Offset(center.x, size.height), w, StrokeCap.Round)
                drawLine(ink, Offset(0f, center.y), Offset(size.width, center.y), w, StrokeCap.Round)
            }
        }
    }
}

/** The page open on screen, for a capture meant for it to go in through its editor. Main thread only. */
internal class OpenPage {
    var uid: String? = null
    var append: ((List<org.penultimate.format.model.Capture.Part>) -> Unit)? = null
}

/** The page on screen as (uid, title), offered as a place for what is shared in. */
private fun openTitle(book: Notebook, screen: Screen): Pair<String, String>? =
    (screen as? Screen.OfPage)?.let { s -> pageAndSection(book, s.uid)?.let { (ref, _) -> ref.uid to ref.header.title } }

private const val FIND_DELAY_MS = 150L

/** What else can be done with the open page. */
@Composable
private fun MoreButton(onFind: () -> Unit, onShare: () -> Unit, onHistory: () -> Unit) {
    var open by remember { mutableStateOf(false) }
    val ink = MaterialTheme.colorScheme.onSurface
    Box {
        Surface(shape = CircleShape, color = MaterialTheme.colorScheme.surface.copy(alpha = 0.96f), shadowElevation = 4.dp,
            modifier = Modifier.size(44.dp).clip(CircleShape).clickable { open = true }.semantics { contentDescription = "Page options" }) {
            Box(contentAlignment = Alignment.Center) {
                Canvas(Modifier.size(18.dp)) {
                    for (i in -1..1) drawCircle(ink, 1.7.dp.toPx(), center + Offset(i * 6.5.dp.toPx(), 0f))
                }
            }
        }
        DropdownMenu(open, { open = false }) {
            DropdownMenuItem({ Text("Find in page") }, { open = false; onFind() })
            DropdownMenuItem({ Text("Share as PDF") }, { open = false; onShare() })
            DropdownMenuItem({ Text("Page history") }, { open = false; onHistory() })
        }
    }
}

/**
 * Room round a floating island inside something that fades: a fade draws its
 * content into a layer cut to the content's bounds, which squared off the
 * island's shadow until the fade was over.
 */
private val SHADOW_ROOM = 8.dp

/** The tools with an options sheet (tap them again), and colour dots. */
private val OPTIONED = setOf(PageView.Tool.PEN, PageView.Tool.HIGHLIGHTER)

/** Long enough after the last stroke that a run of them is one write, short enough to lose little. */
private const val AUTOSAVE_MS = 1500L

/**
 * The page's card picture laid over its top while the page opens, so the card
 * seems to become the page; it fades once the page is drawn and the move is
 * over, and stays in place to fly back into its card on the way out.
 */
@Composable
private fun PageCover(ref: PageRef, thumbs: Thumbnails, ready: Boolean, topInsetPx: Float) {
    val dark = isSystemInDarkTheme()
    val cover = remember(ref, dark) { thumbs.best(ref, dark) } ?: return
    val settled = LocalScreen.current?.transition?.currentState?.let { it == EnterExitState.Visible } ?: true
    val alpha by animateFloatAsState(if (ready && settled) 0f else 1f, spring(stiffness = Spring.StiffnessMediumLow), label = "cover")
    val top = with(LocalDensity.current) { topInsetPx.toDp() }
    Image(cover.asImageBitmap(), contentDescription = null, contentScale = ContentScale.Crop, alignment = Alignment.TopCenter,
        modifier = Modifier.padding(top = top).fillMaxWidth().sharedPage(ref).aspectRatio(1f / PageThumbnail.ASPECT)
            .graphicsLayer { this.alpha = alpha })
}

/** The picture's window starts a little above what is written; the page opens with that at the inset. */
private val COVER_LIFT = 16.dp

// ── Pieces ───────────────────────────────────────────────────────────

@Composable
internal fun Card(content: @Composable () -> Unit) {
    Surface(shape = RoundedCornerShape(24.dp), color = MaterialTheme.colorScheme.surface, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(18.dp)) { content() }
    }
}

@Composable
internal fun Label(text: String) {
    Text(text.uppercase(), style = MaterialTheme.typography.labelMedium, fontWeight = FontWeight.SemiBold,
        color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 8.dp))
}

/** "3 hours ago", "Yesterday", or a date: when the page last changed. */
private fun edited(ref: PageRef): String? = ref.header.modifiedAt.takeIf { it > 0 }?.let {
    DateUtils.getRelativeTimeSpanString((it * 1000).toLong(), System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS).toString()
}

/** A page's top, drawn in the background and faded in when it arrives. */
@Composable
internal fun PageThumb(ref: PageRef, thumbs: Thumbnails, modifier: Modifier = Modifier,
                      aspect: Float = 1f / PageThumbnail.ASPECT, corner: Dp = 14.dp, shared: Boolean = false) {
    val dark = isSystemInDarkTheme()
    BoxWithConstraints(
        modifier.let { if (shared) it.sharedPage(ref) else it }.aspectRatio(aspect).clip(RoundedCornerShape(corner))
            .background(MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.08f)),
    ) {
        // Widths in steps, so cards of nearly one size share a picture.
        val px = with(LocalDensity.current) { maxWidth.roundToPx() }.let { (it + 63) / 64 * 64 }
        val bitmap by produceState(thumbs.cached(ref, px, dark), ref.uid, ref.digest, px, dark) {
            value = thumbs.get(ref, px, dark)
        }
        val shown by animateFloatAsState(if (bitmap != null) 1f else 0f, label = "thumbnail")
        bitmap?.let {
            Image(it.asImageBitmap(), contentDescription = null, contentScale = ContentScale.Crop, alignment = Alignment.TopCenter,
                modifier = Modifier.fillMaxSize().graphicsLayer { alpha = shown })
        }
    }
}

/** A page as a card: its picture, title and when it changed. */
@Composable
private fun PageCard(ref: PageRef, thumbs: Thumbnails, modifier: Modifier = Modifier, onClick: (() -> Unit)?) {
    Column(modifier.clip(RoundedCornerShape(16.dp)).then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier)) {
        PageThumb(ref, thumbs, Modifier.fillMaxWidth(), shared = true)
        Text(ref.header.title, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(start = 2.dp, top = 6.dp))
        edited(ref)?.let {
            Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1, modifier = Modifier.padding(start = 2.dp))
        }
    }
}

/** Pages changed lately, as a cover flow, with the middle one's title under it. */
@Composable
private fun RecentFlow(pages: List<Pair<PageRef, Section>>, thumbs: Thumbnails, onPage: (PageRef) -> Unit) {
    var centre by remember { mutableStateOf(0) }
    Column(Modifier.bleed(20.dp)) {
        CoverFlow(pages, key = { it.first.uid }, itemWidth = 150.dp, onOpen = { onPage(it.first) }, onCentre = { centre = it }) { (ref, _) ->
            PageThumb(ref, thumbs, Modifier.fillMaxWidth().shadow(10.dp, RoundedCornerShape(14.dp)), shared = true)
        }
        AnimatedContent(pages.getOrNull(centre), transitionSpec = { fadeIn() togetherWith fadeOut() }, label = "recent title",
            modifier = Modifier.fillMaxWidth().padding(top = 12.dp)) { shown ->
            if (shown != null) Column(horizontalAlignment = Alignment.CenterHorizontally, modifier = Modifier.fillMaxWidth().padding(horizontal = 40.dp)) {
                Text(shown.first.header.title, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(listOfNotNull(shown.second.title, edited(shown.first)).joinToString(" · "), style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
        }
    }
}

/** The page most likely opened next: the one changed last. */
@Composable
private fun ContinueCard(ref: PageRef, sectionTitle: String, thumbs: Thumbnails, onClick: () -> Unit) {
    Surface(shape = RoundedCornerShape(24.dp), color = MaterialTheme.colorScheme.surface,
        modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(24.dp)).clickable(onClick = onClick)) {
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(14.dp)) {
            PageThumb(ref, thumbs, Modifier.width(96.dp), shared = true)
            Column(Modifier.padding(start = 16.dp).weight(1f)) {
                Text(ref.header.title, style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.SemiBold,
                    maxLines = 2, overflow = TextOverflow.Ellipsis)
                Text(listOfNotNull(sectionTitle, edited(ref)).joinToString(" · "),
                    color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 4.dp))
            }
        }
    }
}

/** [items] as rows of [columns] equal cells; the last row keeps the cells' width. */
internal fun <T> LazyListScope.gridRows(items: List<T>, columns: Int, key: (T) -> Any, cell: @Composable (T, Modifier) -> Unit) {
    items(items.chunked(columns), key = { row -> key(row.first()) }) { row ->
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            for (item in row) cell(item, Modifier.weight(1f))
            repeat(columns - row.size) { Spacer(Modifier.weight(1f)) }
        }
    }
}

/**
 * A section as type rather than pictures (the pages have enough of those):
 * a wash of its own colour, its initial set large and faint in the corner,
 * its title, and how much is in it and when it last changed.
 */
@Composable
internal fun SectionTile(section: Section, book: Notebook, modifier: Modifier = Modifier, onClick: (() -> Unit)? = null) {
    val dark = isSystemInDarkTheme()
    val hue = remember(section.uid, dark) { sectionHue(section.uid, dark) }
    val subsections = remember(book, section) { book.sections.count { it.parentUid == section.uid && !it.hidden } }
    val lastEdit = remember(book, section) { descendants(book, section).flatMap { it.pages }.maxOfOrNull { it.header.modifiedAt } ?: 0.0 }
    val initial = remember(section.title) { section.title.trim().firstOrNull { it.isLetterOrDigit() }?.uppercase() ?: "·" }
    val shape = RoundedCornerShape(22.dp)
    Surface(shape = shape, color = MaterialTheme.colorScheme.surface, modifier = modifier.fillMaxWidth().height(128.dp).clip(shape).then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier)) {
        Box(Modifier.fillMaxSize().background(Brush.linearGradient(listOf(hue.copy(alpha = if (dark) 0.22f else 0.16f), hue.copy(alpha = 0f)),
            start = Offset.Zero, end = Offset(Float.POSITIVE_INFINITY, Float.POSITIVE_INFINITY)))) {
            Text(initial, fontSize = 112.sp, fontWeight = FontWeight.Black, color = hue.copy(alpha = if (dark) 0.20f else 0.14f),
                maxLines = 1, softWrap = false,
                modifier = Modifier.align(Alignment.BottomEnd).offset(x = 6.dp, y = 34.dp))
            Column(Modifier.fillMaxSize().padding(start = 16.dp, end = 14.dp, top = 14.dp, bottom = 14.dp)) {
                Box(Modifier.size(9.dp).clip(CircleShape).background(hue))
                Spacer(Modifier.weight(1f))
                Text(section.title, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold,
                    maxLines = 2, overflow = TextOverflow.Ellipsis, lineHeight = 20.sp)
                Text(listOfNotNull(contents(section.pages.size, subsections).takeIf { section.pages.isNotEmpty() || subsections > 0 }, ago(lastEdit)).joinToString(" · "),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1,
                    modifier = Modifier.padding(top = 2.dp))
            }
        }
    }
}

/** A section's own colour, the same every time: warm and earthy, like the rest of the app. */
private fun sectionHue(uid: String, dark: Boolean): Color {
    val light = longArrayOf(0xFFC96442, 0xFF6F8455, 0xFFB9822A, 0xFF8A5A78, 0xFFB5596A, 0xFF8A8338, 0xFF9A6A4A)
    val night = longArrayOf(0xFFD97757, 0xFF9DB07F, 0xFFD9A24A, 0xFFB887A6, 0xFFD98694, 0xFFB5AD5E, 0xFFC49372)
    val i = Math.floorMod(uid.hashCode(), light.size)
    return Color(if (dark) night[i] else light[i])
}

/** "3 h ago" for a page time in seconds; null for never. */
private fun ago(seconds: Double): String? = seconds.takeIf { it > 0 }?.let {
    DateUtils.getRelativeTimeSpanString((it * 1000).toLong(), System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS,
        DateUtils.FORMAT_ABBREV_RELATIVE).toString()
}

/** "3 pages · 1 subsection"; a section that only holds sections doesn't say "0 pages". */
internal fun contents(pages: Int, sections: Int) =
    listOfNotNull(count(pages, "page").takeIf { pages > 0 || sections == 0 }, count(sections, "subsection").takeIf { sections > 0 }).joinToString(" · ")

private fun count(n: Int, noun: String) = if (n == 1) "1 $noun" else "$n ${noun}s"

/** [section] and every visible section nested in it. */
private fun descendants(book: Notebook, section: Section): List<Section> {
    val out = mutableListOf(section)
    var i = 0
    while (i < out.size) {
        val uid = out[i++].uid
        book.sections.filterTo(out) { it.parentUid == uid && !it.hidden && it !in out }
    }
    return out
}

/** Reaches [by] past each side of the padding it sits in, to the screen's edges. */
private fun Modifier.bleed(by: Dp) = layout { measurable, constraints ->
    val extra = (by * 2).roundToPx()
    val placeable = measurable.measure(constraints.copy(minWidth = constraints.minWidth + extra, maxWidth = constraints.maxWidth + extra))
    layout(placeable.width - extra, placeable.height) { placeable.place(-extra / 2, 0) }
}

/** How many pages the Recent cover flow holds. */
private const val RECENT = 8


@Composable
internal fun BackButton(onBack: () -> Unit, modifier: Modifier = Modifier) {
    Surface(shape = CircleShape, color = MaterialTheme.colorScheme.surface.copy(alpha = 0.96f), shadowElevation = 4.dp,
        modifier = modifier.size(44.dp).clip(CircleShape).clickable(onClick = onBack)) {
        Box(contentAlignment = Alignment.Center) { Text("‹", style = MaterialTheme.typography.headlineSmall, color = Color.Unspecified) }
    }
}

/** The way to Settings: a gear, drawn, as the app carries no icon set. */
@Composable
private fun Gear(onClick: () -> Unit) {
    val ink = MaterialTheme.colorScheme.onSurfaceVariant
    Box(Modifier.size(48.dp).clip(CircleShape).clickable(onClick = onClick).semantics { contentDescription = "Settings" },
        contentAlignment = Alignment.Center) {
        Canvas(Modifier.size(22.dp)) {
            val w = 1.8.dp.toPx()
            val c = center
            val r = size.minDimension / 2
            for (i in 0 until 8) {
                val a = i * Math.PI / 4
                val dir = Offset(kotlin.math.cos(a).toFloat(), kotlin.math.sin(a).toFloat())
                drawLine(ink, c + dir * (r * 0.62f), c + dir * (r - w / 2), w * 1.6f, StrokeCap.Round)
            }
            drawCircle(ink, r * 0.62f, c, style = Stroke(w))
            drawCircle(ink, r * 0.24f, c, style = Stroke(w))
        }
    }
}
