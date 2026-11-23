package org.penultimate.app.ui

import android.text.format.DateUtils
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
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.LazyRow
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
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import org.penultimate.app.data.NotebookStore
import org.penultimate.app.data.Thumbnails
import org.penultimate.app.page.PageView
import org.penultimate.format.io.Notebook
import org.penultimate.format.io.PageRef
import org.penultimate.format.io.Section
import org.penultimate.format.json.Py
import org.penultimate.format.model.Agenda
import org.penultimate.render.PageScene
import org.penultimate.render.PageThumbnail
import org.penultimate.render.Palette
import org.penultimate.render.media.MediaLoader
import org.penultimate.render.text.Fonts
import java.time.LocalDate

private sealed interface Screen {
    data object Home : Screen
    data class OfSection(val uid: String) : Screen
    data class OfPage(val ref: PageRef, val from: Screen) : Screen
}

@Composable
fun App(store: NotebookStore) {
    var book by remember { mutableStateOf<Notebook?>(null) }
    var agenda by remember { mutableStateOf<Agenda?>(null) }
    var missing by remember { mutableStateOf(false) }
    var screen by remember { mutableStateOf<Screen>(Screen.Home) }
    val context = LocalContext.current
    val thumbs = remember(store) { Thumbnails(context, store.folder) }

    LaunchedEffect(Unit) {
        withContext(Dispatchers.IO) {
            if (!store.exists()) missing = true
            else {
                book = store.read()
                agenda = store.agenda()
            }
        }
    }

    val current = screen
    BackHandler(enabled = current != Screen.Home) {
        screen = when (current) {
            is Screen.OfPage -> current.from
            else -> Screen.Home
        }
    }

    // Kept here so a list is where it was when you come back to it.
    val homeList = rememberLazyListState()
    val sectionLists = remember { HashMap<String, LazyListState>() }

    Surface(color = MaterialTheme.colorScheme.background, modifier = Modifier.fillMaxSize()) {
        val nb = book
        when {
            missing -> NoNotebook(store)
            nb == null -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
            else -> SharedTransitionLayout {
                AnimatedContent(
                    targetState = current,
                    transitionSpec = {
                        (fadeIn(spring(stiffness = Spring.StiffnessMediumLow)) + scaleIn(spring(stiffness = Spring.StiffnessMediumLow), initialScale = 0.97f))
                            .togetherWith(fadeOut(spring(stiffness = Spring.StiffnessMedium)))
                    },
                    label = "screen",
                ) { target ->
                    CompositionLocalProvider(LocalShared provides this@SharedTransitionLayout, LocalScreen provides this) {
                        when (target) {
                            is Screen.Home -> Home(nb, agenda, thumbs, homeList, onSection = { screen = Screen.OfSection(it) },
                                onPage = { screen = Screen.OfPage(it, Screen.Home) })
                            is Screen.OfSection -> nb.sections.firstOrNull { it.uid == target.uid }?.let { s ->
                                SectionScreen(nb, s, thumbs, sectionLists.getOrPut(s.uid) { LazyListState() },
                                    onBack = { screen = Screen.Home }, onSection = { screen = Screen.OfSection(it) },
                                    onPage = { screen = Screen.OfPage(it, target) })
                            }
                            is Screen.OfPage -> PageScreen(store, thumbs, target.ref, onBack = { screen = target.from })
                        }
                    }
                }
            }
        }
    }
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
private fun NoNotebook(store: NotebookStore) {
    Column(Modifier.safeDrawingPadding().padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text("Penultimate", style = MaterialTheme.typography.displaySmall, fontWeight = FontWeight.Bold)
        Text("No notebook on this phone yet. Sync comes next; until then, copy one in:", color = MaterialTheme.colorScheme.onSurfaceVariant)
        Text("android/tools/push_notebook.sh <notebook>", style = MaterialTheme.typography.bodySmall)
    }
}

// ── Home ─────────────────────────────────────────────────────────────

@Composable
private fun Home(book: Notebook, agenda: Agenda?, thumbs: Thumbnails, list: LazyListState, onSection: (String) -> Unit, onPage: (PageRef) -> Unit) {
    val today = LocalDate.now()
    val recent = remember(book) {
        book.sections.filter { !it.hidden }.flatMap { s -> s.pages.map { it to s } }
            .sortedByDescending { (ref, _) -> ref.header.modifiedAt }.take(9)
    }
    LazyColumn(
        state = list,
        contentPadding = PaddingValues(start = 20.dp, end = 20.dp, bottom = 32.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
        modifier = Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing),
    ) {
        item {
            Text(book.title, style = MaterialTheme.typography.headlineLarge, fontWeight = FontWeight.Bold, modifier = Modifier.padding(top = 20.dp))
        }
        if (agenda != null) item { Today(agenda, today) }
        recent.firstOrNull()?.let { (ref, section) ->
            item { Label("Continue") }
            item { ContinueCard(ref, section.title, thumbs) { onPage(ref) } }
        }
        if (recent.size > 1) {
            item { Label("Recent") }
            item {
                LazyRow(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    items(recent.drop(1)) { (ref, _) -> PageCard(ref, thumbs, Modifier.width(112.dp)) { onPage(ref) } }
                }
            }
        }
        item { Label("Sections") }
        sectionGrid(book.sections.filter { !it.hidden && it.parentUid == null }, book, thumbs, onSection)
    }
}

@Composable
private fun Today(agenda: Agenda, today: LocalDate) {
    val events = agenda.eventsOn(today)
    val todos = agenda.visibleTodos(today)
    if (events.isEmpty() && todos.isEmpty()) return
    Card {
        Text("Today", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
        for (e in events) {
            val start = Py.toInt(e["start"]) ?: 0L
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 8.dp)) {
                Text("%02d:%02d".format(start / 60, start % 60), fontWeight = FontWeight.Bold, color = MaterialTheme.colorScheme.primary,
                    modifier = Modifier.width(56.dp))
                Column {
                    Text(Py.string(e["title"]) ?: "", fontWeight = FontWeight.Medium)
                    Py.string(e["location"])?.takeIf { it.isNotBlank() }?.let {
                        Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
            }
        }
        for (t in todos) TodoLine(t)
    }
}

@Composable
private fun TodoLine(todo: JsonObject) {
    val done = (Py.toFloat(todo["done_at"]) ?: 0.0) > 0.0
    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 8.dp)) {
        Box(
            Modifier.size(18.dp).clip(RoundedCornerShape(5.dp))
                .background(if (done) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.25f)),
        )
        Spacer(Modifier.width(12.dp))
        Text(Py.string(todo["text"]) ?: "", color = if (done) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface)
    }
}

// ── Section ──────────────────────────────────────────────────────────

@Composable
private fun SectionScreen(book: Notebook, section: Section, thumbs: Thumbnails, list: LazyListState,
                          onBack: () -> Unit, onSection: (String) -> Unit, onPage: (PageRef) -> Unit) {
    val children = book.sections.filter { it.parentUid == section.uid && !it.hidden }
    LazyColumn(
        state = list,
        contentPadding = PaddingValues(start = 20.dp, end = 20.dp, bottom = 32.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
        modifier = Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing),
    ) {
        item { BackButton(onBack, Modifier.padding(top = 12.dp)) }
        item {
            Column {
                Box(Modifier.size(32.dp, 4.dp).clip(RoundedCornerShape(2.dp)).background(MaterialTheme.colorScheme.primary))
                Text(section.title, style = MaterialTheme.typography.headlineLarge, fontWeight = FontWeight.Bold, modifier = Modifier.padding(top = 6.dp))
                Text(contents(section.pages.size, children.size),
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
        sectionGrid(children, book, thumbs, onSection)
        // Pages are mostly A4, so they read best as portrait cards, two abreast.
        items(section.pages.chunked(2)) { pair ->
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp), modifier = Modifier.padding(top = 4.dp)) {
                for (ref in pair) PageCard(ref, thumbs, Modifier.weight(1f)) { onPage(ref) }
                if (pair.size == 1) Spacer(Modifier.weight(1f))
            }
        }
    }
}

// ── Page ─────────────────────────────────────────────────────────────

@Composable
private fun PageScreen(store: NotebookStore, thumbs: Thumbnails, ref: PageRef, onBack: () -> Unit) {
    val context = LocalContext.current
    val dark = isSystemInDarkTheme()
    // The page's top window sits just under the bar, a little behind it.
    val topInset = with(LocalDensity.current) { (WindowInsets.safeDrawing.getTop(this) + 64.dp.roundToPx() - COVER_LIFT.toPx()).coerceAtLeast(0f) }
    var scene by remember(ref) { mutableStateOf<PageScene?>(null) }
    var view by remember { mutableStateOf<PageView?>(null) }
    var chrome by remember(ref) { mutableStateOf(true) }
    val loader = remember(ref) { MediaLoader() }
    val fonts = remember { Fonts(context.assets) }

    LaunchedEffect(ref) {
        scene = withContext(Dispatchers.Default) {
            val t0 = System.nanoTime()
            val page = ref.load()
            val t1 = System.nanoTime()
            PageScene(page, store.folder, fonts, loader) { view?.postInvalidate() }.also {
                android.util.Log.d("Penultimate", "page ${ref.uid}: read ${(t1 - t0) / 1_000_000} ms, scene ${(System.nanoTime() - t1) / 1_000_000} ms")
            }
        }
    }
    androidx.compose.runtime.DisposableEffect(ref) { onDispose { loader.close() } }

    Box(Modifier.fillMaxSize()) {
        AndroidView(factory = { PageView(it).also { v -> view = v; v.onChrome = { show -> chrome = show } } }, modifier = Modifier.fillMaxSize()) { v ->
            v.palette = if (dark) Palette.DARK else Palette.LIGHT
            scene?.let { s -> if (v.tag !== s) { v.tag = s; v.show(s, topInset) } }
        }
        PageCover(ref, thumbs, scene != null, topInset)
        AnimatedVisibility(
            visible = chrome,
            enter = fadeIn(spring(stiffness = Spring.StiffnessMediumLow)) +
                slideInVertically(spring(dampingRatio = 0.8f, stiffness = Spring.StiffnessMediumLow)) { -it },
            exit = fadeOut(spring(stiffness = Spring.StiffnessMedium)) +
                slideOutVertically(spring(stiffness = Spring.StiffnessMedium)) { -it },
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier.statusBarsPadding().padding(12.dp),
            ) {
                BackButton(onBack)
                Spacer(Modifier.width(8.dp))
                Surface(shape = RoundedCornerShape(22.dp), color = MaterialTheme.colorScheme.surface.copy(alpha = 0.96f), shadowElevation = 4.dp) {
                    Text(ref.header.title, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.padding(horizontal = 16.dp, vertical = 11.dp))
                }
            }
        }
        if (scene == null) CircularProgressIndicator(Modifier.align(Alignment.Center))
    }
}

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
private fun Card(content: @Composable () -> Unit) {
    Surface(shape = RoundedCornerShape(24.dp), color = MaterialTheme.colorScheme.surface, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(18.dp)) { content() }
    }
}

@Composable
private fun Label(text: String) {
    Text(text.uppercase(), style = MaterialTheme.typography.labelMedium, fontWeight = FontWeight.SemiBold,
        color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 8.dp))
}

/** "3 hours ago", "Yesterday", or a date: when the page last changed. */
private fun edited(ref: PageRef): String? = ref.header.modifiedAt.takeIf { it > 0 }?.let {
    DateUtils.getRelativeTimeSpanString((it * 1000).toLong(), System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS).toString()
}

/** A page's top, drawn in the background and faded in when it arrives. */
@Composable
private fun PageThumb(ref: PageRef, thumbs: Thumbnails, modifier: Modifier = Modifier,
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
private fun PageCard(ref: PageRef, thumbs: Thumbnails, modifier: Modifier = Modifier, onClick: () -> Unit) {
    Column(modifier.clip(RoundedCornerShape(16.dp)).clickable(onClick = onClick)) {
        PageThumb(ref, thumbs, Modifier.fillMaxWidth(), shared = true)
        Text(ref.header.title, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(start = 2.dp, top = 6.dp))
        edited(ref)?.let {
            Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1, modifier = Modifier.padding(start = 2.dp))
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

/** Sections as tiles, two abreast. */
private fun LazyListScope.sectionGrid(sections: List<Section>, book: Notebook, thumbs: Thumbnails, onSection: (String) -> Unit) {
    items(sections.chunked(2), key = { pair -> pair.first().uid }) { pair ->
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            for (s in pair) SectionTile(s, book, thumbs, Modifier.weight(1f)) { onSection(s.uid) }
            if (pair.size == 1) Spacer(Modifier.weight(1f))
        }
    }
}

/** A section: the tops of its four latest pages, its title, and how much is in it. */
@Composable
private fun SectionTile(section: Section, book: Notebook, thumbs: Thumbnails, modifier: Modifier = Modifier, onClick: () -> Unit) {
    val subsections = remember(book, section) { book.sections.count { it.parentUid == section.uid && !it.hidden } }
    val latest = remember(book, section) {
        descendants(book, section).flatMap { it.pages }.sortedByDescending { it.header.modifiedAt }.take(4)
    }
    Surface(shape = RoundedCornerShape(20.dp), color = MaterialTheme.colorScheme.surface,
        modifier = modifier.clip(RoundedCornerShape(20.dp)).clickable(onClick = onClick)) {
        Column(Modifier.padding(10.dp)) {
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                for (r in 0 until 2) Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    for (c in 0 until 2) {
                        val cell = Modifier.weight(1f)
                        latest.getOrNull(r * 2 + c)?.let { PageThumb(it, thumbs, cell, aspect = COLLAGE_ASPECT, corner = 8.dp) }
                            ?: Box(cell.aspectRatio(COLLAGE_ASPECT).clip(RoundedCornerShape(8.dp))
                                .background(MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.05f)))
                    }
                }
            }
            Box(Modifier.padding(start = 4.dp, top = 10.dp).size(20.dp, 3.dp).clip(RoundedCornerShape(2.dp)).background(MaterialTheme.colorScheme.primary))
            Text(section.title, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis,
                modifier = Modifier.padding(start = 4.dp, top = 4.dp))
            Text(contents(section.pages.size, subsections),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1, modifier = Modifier.padding(start = 4.dp, bottom = 2.dp))
        }
    }
}

/** "3 pages · 1 section"; a section that only holds sections doesn't say "0 pages". */
private fun contents(pages: Int, sections: Int) =
    listOfNotNull(count(pages, "page").takeIf { pages > 0 || sections == 0 }, count(sections, "section").takeIf { sections > 0 }).joinToString(" · ")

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

/** Collage cells show the top of each page, where its title is. */
private const val COLLAGE_ASPECT = 4f / 3f

@Composable
private fun BackButton(onBack: () -> Unit, modifier: Modifier = Modifier) {
    Surface(shape = CircleShape, color = MaterialTheme.colorScheme.surface.copy(alpha = 0.96f), shadowElevation = 4.dp,
        modifier = modifier.size(44.dp).clip(CircleShape).clickable(onClick = onBack)) {
        Box(contentAlignment = Alignment.Center) { Text("‹", style = MaterialTheme.typography.headlineSmall, color = Color.Unspecified) }
    }
}
