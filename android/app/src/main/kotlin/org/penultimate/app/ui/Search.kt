package org.penultimate.app.ui

import android.graphics.RectF
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.asPaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilterChip
import androidx.compose.material3.LocalTextStyle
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
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.suspendCancellableCoroutine
import org.penultimate.app.data.SearchIndex
import org.penultimate.app.data.Thumbnails
import org.penultimate.format.io.Notebook
import org.penultimate.format.io.PageRef
import org.penultimate.format.io.Section
import org.penultimate.format.search.SearchHit
import org.penultimate.render.PageScene
import kotlin.coroutines.resume

/** The search as it stands, kept while a result is looked at so that going back finds it as it was. */
class Searching(val index: SearchIndex) {
    var query by mutableStateOf("")
    internal var looking by mutableStateOf(Looking.ALL)
    /** The one section looked in, with those inside it; null for the whole notebook. */
    internal var section by mutableStateOf<String?>(null)
    /** Null before anything is typed. */
    var hits by mutableStateOf<List<SearchHit>?>(null)
    val list = LazyListState()
    /** The list was moved by hand since the search last changed: results still arriving leave it where it is. */
    internal var browsing = false

    /** Another search: its results are read from the top. */
    internal fun anew() {
        browsing = false
        list.requestScrollToItem(0)
    }
}

/** Where to look. */
internal enum class Looking(val label: String, val sources: Set<SearchHit.Source>) {
    ALL("All", SearchHit.Source.entries.toSet()),
    TYPED("Typed", setOf(SearchHit.Source.TYPED, SearchHit.Source.TITLE)),
    INK("Handwriting", setOf(SearchHit.Source.INK)),
    PDF("PDFs", setOf(SearchHit.Source.PDF)),
}

/** A match to go to on the page it is on. */
class Find(val hit: SearchHit, private val query: String) {
    /** Where it is on [scene], in page units; null when there is no one place, or it has gone. */
    suspend fun on(scene: PageScene): List<RectF>? = when (hit.source) {
        SearchHit.Source.TYPED -> scene.textMatch(hit.uid, query)
        SearchHit.Source.INK -> hit.rect?.let { (x, y, w, h) -> listOf(RectF(x.toFloat(), y.toFloat(), (x + w).toFloat(), (y + h).toFloat())) }
        SearchHit.Source.PDF -> suspendCancellableCoroutine { wait -> scene.pdfMatch(hit.uid, query) { wait.resume(it) } }
        SearchHit.Source.TITLE -> null
    }
}

/** The way to search from Home, beside Settings' gear. */
@Composable
internal fun SearchButton(onClick: () -> Unit) {
    Box(Modifier.size(48.dp).clip(CircleShape).clickable(onClick = onClick).semantics { contentDescription = "Search" },
        contentAlignment = Alignment.Center) { Lens(Modifier.size(21.dp)) }
}

/** A magnifying glass, drawn, as the app carries no icon set. */
@Composable
private fun Lens(modifier: Modifier) {
    val ink = MaterialTheme.colorScheme.onSurfaceVariant
    Canvas(modifier) {
        val w = 1.8.dp.toPx()
        val r = size.minDimension * 0.36f
        val c = Offset(r + w / 2, r + w / 2)
        drawCircle(ink, r, c, style = Stroke(w))
        val rim = c + Offset(r, r) * 0.7071f
        drawLine(ink, rim, Offset(size.width - w / 2, size.height - w / 2), w, StrokeCap.Round)
    }
}

@Composable
internal fun SearchScreen(book: Notebook, searching: Searching, thumbs: Thumbnails, onBack: () -> Unit, onOpen: (SearchHit) -> Unit) {
    val index = searching.index
    val keyboard = LocalSoftwareKeyboardController.current
    val focus = remember { FocusRequester() }
    val refs = remember(book) { book.sections.flatMap { it.pages }.associateBy { it.uid } }

    val section = book.sections.firstOrNull { it.uid == searching.section }

    LaunchedEffect(book) { index.load(book) }
    LaunchedEffect(book, searching.query, searching.looking, section?.uid, index.version) {
        searching.hits = if (searching.query.isBlank()) null else index.search(book, searching.query, searching.looking.sources, section?.uid)
        // A list keeps its first row in place when others arrive above it, which would hide them.
        if (!searching.browsing) searching.list.requestScrollToItem(0)
    }
    // Coming back from a result, the list matters more than the keyboard.
    LaunchedEffect(Unit) { if (searching.query.isEmpty()) focus.requestFocus() }
    LaunchedEffect(searching.list.isScrollInProgress) {
        if (searching.list.isScrollInProgress) {
            searching.browsing = true
            keyboard?.hide()
        }
    }

    Column(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing.only(WindowInsetsSides.Top + WindowInsetsSides.Horizontal))) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
            modifier = Modifier.padding(start = 16.dp, end = 16.dp, top = 12.dp)) {
            BackButton(onBack)
            Surface(shape = CircleShape, color = MaterialTheme.colorScheme.surface, modifier = Modifier.weight(1f)) {
                Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(start = 18.dp)) {
                    BasicTextField(
                        searching.query, { searching.query = it; searching.anew() },
                        singleLine = true,
                        textStyle = LocalTextStyle.current.merge(MaterialTheme.typography.bodyLarge).copy(color = MaterialTheme.colorScheme.onSurface),
                        cursorBrush = SolidColor(MaterialTheme.colorScheme.primary),
                        keyboardOptions = KeyboardOptions(autoCorrectEnabled = false, imeAction = ImeAction.Search),
                        keyboardActions = KeyboardActions(onSearch = { keyboard?.hide() }),
                        modifier = Modifier.weight(1f).focusRequester(focus).semantics { contentDescription = "Search" },
                        decorationBox = { field ->
                            Box(Modifier.padding(vertical = 13.dp)) {
                                if (searching.query.isEmpty()) Text("Search", style = MaterialTheme.typography.bodyLarge, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                field()
                            }
                        },
                    )
                    if (searching.query.isNotEmpty()) Box(
                        Modifier.size(48.dp).clip(CircleShape).clickable { searching.query = ""; focus.requestFocus(); keyboard?.show() }
                            .semantics { contentDescription = "Clear" },
                        contentAlignment = Alignment.Center,
                    ) { Text("×", style = MaterialTheme.typography.titleLarge, color = MaterialTheme.colorScheme.onSurfaceVariant) }
                }
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp)) {
            SectionChip(book, section) { searching.section = it; searching.anew() }
            for (choice in Looking.entries) if (choice != Looking.PDF || index.readsPdfs) FilterChip(
                selected = choice == searching.looking,
                onClick = { searching.looking = choice; searching.anew() },
                label = { Text(choice.label) },
            )
        }
        val hits = searching.hits
        val reading = index.progress
        LazyColumn(
            state = searching.list,
            contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 4.dp, bottom = 24.dp + WindowInsets.safeDrawing.asPaddingValues().calculateBottomPadding()),
            verticalArrangement = Arrangement.spacedBy(10.dp),
            modifier = Modifier.fillMaxSize(),
        ) {
            items(hits.orEmpty(), key = { it.pageUid }) { hit ->
                refs[hit.pageUid]?.let { ref -> Result(hit, ref, thumbs) { keyboard?.hide(); onOpen(hit) } }
            }
            val note = when {
                reading != null && searching.query.isNotBlank() -> "Still reading · ${reading.first} of ${reading.second}"
                hits == null -> null
                searching.looking == Looking.INK && !index.hasInk && reading == null ->
                    "Handwriting is read on your computer. Turn on Handwriting search there, in Settings under Features, and it can be found here too."
                hits.isEmpty() -> if (section == null) "Nothing found" else "Nothing found in ${section.title}"
                hits.size >= org.penultimate.format.search.Search.LIMIT -> "More pages match. Type more to narrow it down."
                else -> null
            }
            if (note != null) item(key = "note") {
                Text(note, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(8.dp))
            }
        }
    }
}

/** Which section to look in: the whole notebook until one is picked. */
@Composable
private fun SectionChip(book: Notebook, section: Section?, onPick: (String?) -> Unit) = Box {
    var open by remember { mutableStateOf(false) }
    FilterChip(section != null, { open = true }, label = { Text((section?.title ?: "All sections") + "  ▾", maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 200.dp)) })
    DropdownMenu(open, { open = false }) {
        DropdownMenuItem({ Text("All sections") }, { open = false; onPick(null) })
        for ((s, depth) in remember(book) { nested(book) })
            DropdownMenuItem({ Text(s.title, modifier = Modifier.padding(start = 16.dp * depth)) }, { open = false; onPick(s.uid) })
    }
}

/**
 * Looking for words on the open page, in place of its title: the field, which
 * match is shown out of how many ([at] and [count], null while looking), and
 * the way to the one before and after.
 */
@Composable
internal fun FindBar(query: String, onQuery: (String) -> Unit, at: Int, count: Int?, onStep: (Int) -> Unit, onClose: () -> Unit, modifier: Modifier = Modifier) {
    val keyboard = LocalSoftwareKeyboardController.current
    val focus = remember { FocusRequester() }
    LaunchedEffect(Unit) { focus.requestFocus() }
    Surface(shape = CircleShape, color = MaterialTheme.colorScheme.surface.copy(alpha = 0.96f), shadowElevation = 4.dp, modifier = modifier) {
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(start = 18.dp, end = 4.dp)) {
            BasicTextField(
                query, onQuery, singleLine = true,
                textStyle = LocalTextStyle.current.merge(MaterialTheme.typography.bodyLarge).copy(color = MaterialTheme.colorScheme.onSurface),
                cursorBrush = SolidColor(MaterialTheme.colorScheme.primary),
                keyboardOptions = KeyboardOptions(autoCorrectEnabled = false, imeAction = ImeAction.Search),
                keyboardActions = KeyboardActions(onSearch = { keyboard?.hide(); onStep(1) }),
                modifier = Modifier.weight(1f).focusRequester(focus).semantics { contentDescription = "Find in page" },
                decorationBox = { field ->
                    Box(Modifier.padding(vertical = 11.dp)) {
                        if (query.isEmpty()) Text("Find in page", style = MaterialTheme.typography.bodyLarge, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1)
                        field()
                    }
                },
            )
            if (count != null) {
                Text(if (count == 0) "None" else "${at + 1} of $count", style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(horizontal = 6.dp))
                if (count > 1) {
                    BarButton("Previous", { keyboard?.hide(); onStep(-1) }) { Chevron(up = true) }
                    BarButton("Next", { keyboard?.hide(); onStep(1) }) { Chevron(up = false) }
                }
            }
            BarButton("Close", onClose) { Text("×", style = MaterialTheme.typography.titleLarge, color = MaterialTheme.colorScheme.onSurfaceVariant) }
        }
    }
}

@Composable
private fun BarButton(label: String, onClick: () -> Unit, content: @Composable () -> Unit) =
    Box(Modifier.size(44.dp).clip(CircleShape).clickable(onClick = onClick).semantics { contentDescription = label }, contentAlignment = Alignment.Center) { content() }

@Composable
private fun Chevron(up: Boolean) {
    val ink = MaterialTheme.colorScheme.onSurface
    Canvas(Modifier.size(14.dp, 8.dp)) {
        val tip = if (up) 1.dp.toPx() else size.height - 1.dp.toPx()
        val foot = size.height - tip
        for (x in listOf(0f, size.width)) drawLine(ink, Offset(x, foot), Offset(center.x, tip), 1.8.dp.toPx(), StrokeCap.Round)
    }
}

/** A page that matches: its picture, and the words found or, for handwriting, the line itself cut out of the page. */
@Composable
private fun Result(hit: SearchHit, ref: PageRef, thumbs: Thumbnails, onClick: () -> Unit) {
    Surface(shape = RoundedCornerShape(20.dp), color = MaterialTheme.colorScheme.surface,
        modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(20.dp)).clickable(onClick = onClick)) {
        Row(Modifier.padding(12.dp)) {
            PageThumb(ref, thumbs, Modifier.width(60.dp), corner = 10.dp, shared = true)
            Column(Modifier.padding(start = 14.dp).weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                val accent = MaterialTheme.colorScheme.primary
                fun marked(text: String) = buildAnnotatedString {
                    append(text.substring(0, hit.matchStart))
                    withStyle(SpanStyle(color = accent, fontWeight = FontWeight.SemiBold)) { append(text.substring(hit.matchStart, hit.matchStart + hit.matchLength)) }
                    append(text.substring(hit.matchStart + hit.matchLength))
                }
                val title = hit.source == SearchHit.Source.TITLE
                Text(if (title) marked(hit.pageTitle) else buildAnnotatedString { append(hit.pageTitle) }, fontWeight = FontWeight.SemiBold,
                    maxLines = 1, overflow = TextOverflow.Ellipsis)
                val kind = when (hit.source) {
                    SearchHit.Source.INK -> if (hit.approximate) "handwriting, roughly" else "handwriting"
                    SearchHit.Source.PDF -> "PDF"
                    else -> null
                }
                Text(listOfNotNull(hit.sectionTitle, kind, "${hit.count} matches".takeIf { hit.count > 1 }).joinToString(" · "),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (hit.source == SearchHit.Source.INK && hit.rect != null) InkPiece(hit.rect!!, ref, thumbs)
                else if (!title) Text(marked(hit.snippet), style = MaterialTheme.typography.bodyMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
        }
    }
}

/** The line of handwriting at [rect], as it is on the page. */
@Composable
private fun InkPiece(rect: List<Double>, ref: PageRef, thumbs: Thumbnails) = BoxWithConstraints(Modifier.padding(top = 4.dp)) {
    val dark = isSystemInDarkTheme()
    val area = remember(rect) { rect.let { (x, y, w, h) -> listOf(x - PIECE_PAD, y - PIECE_PAD, w + 2 * PIECE_PAD, h + 2 * PIECE_PAD) } }
    val scale = minOf(maxWidth / area[2].toFloat(), PIECE_HEIGHT / area[3].toFloat(), 1.2.dp)
    val width: Dp = scale * area[2].toFloat()
    val px = with(LocalDensity.current) { width.roundToPx() }.coerceAtLeast(1)
    val picture by produceState<android.graphics.Bitmap?>(null, ref.digest, area, px, dark) { value = thumbs.piece(ref, area, px, dark) }
    Box(Modifier.size(width, scale * area[3].toFloat()).clip(RoundedCornerShape(6.dp))) {
        picture?.let { Image(it.asImageBitmap(), contentDescription = null, modifier = Modifier.fillMaxSize()) }
    }
}

private const val PIECE_PAD = 8.0
private val PIECE_HEIGHT = 56.dp
