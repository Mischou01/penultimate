package org.penultimate.app.ui

import android.text.format.DateUtils
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.awaitLongPressOrCancellation
import androidx.compose.foundation.gestures.drag
import androidx.compose.ui.input.pointer.positionChange
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.boundsInRoot
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.zIndex
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.penultimate.format.io.Notebook
import org.penultimate.format.io.PageRef
import org.penultimate.format.io.Section
import org.penultimate.format.io.Tidy
import org.penultimate.format.io.Trash
import java.io.File

/**
 * Tidying up (design §3 job 5, §5.4): pages and sections made, renamed,
 * moved, duplicated and deleted, and Recently Deleted. The writes are
 * [Tidy]'s, run on the sync thread by the app; these are only the asking.
 */

/** A card held: let go where it was for its menu, or drag it onto another card to put it there. */
internal class CardDrag {
    var uid by mutableStateOf<String?>(null)
    var offset by mutableStateOf(Offset.Zero)
    var over by mutableStateOf<String?>(null)
    val bounds = HashMap<String, Rect>()

    fun target(): String? {
        val start = bounds[uid] ?: return null
        val point = start.center + offset
        return bounds.entries.firstOrNull { (k, r) -> k != uid && r.contains(point) }?.key
    }
}

/**
 * [content] as a page's or section's card: a tap [onOpen]s it, a still hold opens [onMenu],
 * a hold then drag onto another card asks [onDrop] to put it there. One
 * detector for all three, so letting go of a hold never also opens it. While
 * cards are being [picked] (null: they are not), a tap or a hold only picks.
 */
@Composable
internal fun HoldableCard(uid: String, drag: CardDrag, onOpen: () -> Unit, onMenu: () -> Unit, onDrop: (String) -> Unit, modifier: Modifier,
                          corner: Dp = 16.dp, picked: Boolean? = null, content: @Composable () -> Unit) {
    // The detector outlives a recomposition: these are the card's as it is now.
    val open by rememberUpdatedState(onOpen)
    val menu by rememberUpdatedState(onMenu)
    val drop by rememberUpdatedState(onDrop)
    val picking by rememberUpdatedState(picked != null)
    val shape = RoundedCornerShape(corner)
    val haptics = LocalHapticFeedback.current
    val lifted = drag.uid == uid
    val target = drag.over == uid
    val accent = MaterialTheme.colorScheme.primary
    Box(
        modifier
            .onGloballyPositioned { drag.bounds[uid] = it.boundsInRoot() }
            .zIndex(if (lifted) 1f else 0f)
            .graphicsLayer {
                if (lifted) {
                    translationX = drag.offset.x
                    translationY = drag.offset.y
                    scaleX = 1.05f
                    scaleY = 1.05f
                    shadowElevation = 16.dp.toPx()
                }
            }
            .drawWithContent {
                drawContent()
                // Round the card, not on it: its title runs to the edge.
                val out = 4.dp.toPx()
                if (target || picked == true) drawRoundRect(accent, Offset(-out, -out), Size(size.width + 2 * out, size.height + 2 * out),
                    CornerRadius(corner.toPx() + out), Stroke(2.dp.toPx()))
            }
            .clip(shape)
            .then(if (picked != null) Modifier.semantics { selected = picked } else Modifier)
            .pointerInput(uid) {
                awaitEachGesture {
                    val down = awaitFirstDown(requireUnconsumed = false)
                    val held = awaitLongPressOrCancellation(down.id)
                    if (held == null) {
                        // Lifted before the hold: a tap, unless the list took the finger to scroll.
                        val up = currentEvent.changes.firstOrNull { it.id == down.id }
                        if (up != null && !up.pressed && !up.isConsumed) open()
                        return@awaitEachGesture
                    }
                    haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                    if (picking) return@awaitEachGesture open()
                    drag.uid = uid
                    drag.offset = Offset.Zero
                    val ended = drag(held.id) { change ->
                        drag.offset += change.positionChange()
                        drag.over = drag.target()
                        change.consume()
                    }
                    val still = drag.offset.getDistance() < 12.dp.toPx()
                    val over = drag.over
                    drag.uid = null; drag.over = null; drag.offset = Offset.Zero
                    if (ended) { if (still) menu() else if (over != null) drop(over) }
                }
            },
    ) { content() }
}

/** The section a section dropped onto [onto] goes ahead of, for [Tidy.moveSection]; null for last. Both are [siblings]. */
internal fun dropBefore(siblings: List<String>, moving: String, onto: String): String? =
    if (siblings.indexOf(onto) > siblings.indexOf(moving)) siblings.getOrNull(siblings.indexOf(onto) + 1) else onto

/** [sections] as tiles, [columns] abreast: held, one offers what can be done with it, or is dragged to another place among them. */
internal fun LazyListScope.sectionGrid(sections: List<Section>, book: Notebook, columns: Int, drag: CardDrag, onSection: (String) -> Unit,
                                       onMenu: (Section) -> Unit, organise: (Tidy.() -> Screen?) -> Unit) =
    gridRows(sections, columns, key = { it.uid }) { s, m ->
        HoldableCard(s.uid, drag, onOpen = { onSection(s.uid) }, onMenu = { onMenu(s) }, modifier = m, corner = 22.dp, onDrop = { onto ->
            // Hidden ones keep their place too.
            val siblings = book.sections.filter { it.parentUid == s.parentUid }.map { it.uid }
            organise { moveSection(s.uid, s.parentUid, dropBefore(siblings, s.uid, onto)); null }
        }) { SectionTile(s, book, onClick = null) }
    }

/** What can be done with the section held, and the asking that goes with it; [section] null shows nothing. */
@Composable
internal fun SectionMenu(book: Notebook, section: Section?, organise: (Tidy.() -> Screen?) -> Unit, onDone: () -> Unit) {
    var renaming by remember { mutableStateOf<Section?>(null) }
    var moving by remember { mutableStateOf<Section?>(null) }
    var deleting by remember { mutableStateOf<Section?>(null) }
    section?.let { s ->
        ActionSheet(s.title, listOf("Rename" to { renaming = s }, "Move to…" to { moving = s }, "Delete" to { deleting = s }), onDone)
    }
    renaming?.let { s ->
        NameDialog("Rename section", s.title, "Rename", onDone = { t -> organise { renameSection(s.uid, t); null } }, onDismiss = { renaming = null })
    }
    moving?.let { s ->
        val top = if (s.parentUid == null) null else { -> organise { moveSection(s.uid, null, null); null } }
        MoveSheet(book, s.parentUid, onPick = { to -> organise { moveSection(s.uid, to.uid, null); null } }, onDismiss = { moving = null }, without = s.uid, onTop = top)
    }
    deleting?.let { s ->
        ConfirmDialog("Delete “${s.title}”?", deleteSectionText(book, s), "Delete", onConfirm = { organise { deleteSection(s.uid); null } }, onDismiss = { deleting = null })
    }
}

/** Where a page dropped onto [onto] goes, as `move_page_to_section` counts. */
internal fun dropIndex(pages: List<PageRef>, moving: String, onto: String): Int {
    val from = pages.indexOfFirst { it.uid == moving }
    val to = pages.indexOfFirst { it.uid == onto }
    return if (to > from) to + 1 else to
}

@Composable
internal fun PageActions(ref: PageRef, onSelect: () -> Unit, onRename: () -> Unit, onMove: () -> Unit, onDuplicate: () -> Unit, onShare: () -> Unit, onDelete: () -> Unit, onDismiss: () -> Unit) {
    ActionSheet(ref.header.title, listOf("Select" to onSelect, "Rename" to onRename, "Move to…" to onMove, "Duplicate" to onDuplicate,
        "Share as PDF" to onShare, "Delete" to onDelete), onDismiss)
}

/** What can be done with the [count] pages picked, at the foot of their section. */
@Composable
internal fun PickedBar(count: Int, onMove: () -> Unit, onDelete: () -> Unit, onClose: () -> Unit, modifier: Modifier = Modifier) =
    Surface(shape = RoundedCornerShape(28.dp), color = MaterialTheme.colorScheme.surface, shadowElevation = 6.dp, modifier = modifier) {
        Row(Modifier.padding(start = 20.dp, end = 4.dp, top = 4.dp, bottom = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text("$count selected", fontWeight = FontWeight.SemiBold, modifier = Modifier.padding(end = 8.dp))
            TextButton(onMove) { Text("Move to…") }
            TextButton(onDelete) { Text("Delete", color = MaterialTheme.colorScheme.error) }
            TextButton(onClose) { Text("Done", color = MaterialTheme.colorScheme.onSurfaceVariant) }
        }
    }

/** [title] and what can be done with it; the last of [actions] is the one that deletes. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ActionSheet(title: String, actions: List<Pair<String, () -> Unit>>, onDismiss: () -> Unit) {
    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(Modifier.navigationBarsPadding().padding(bottom = 12.dp)) {
            Text(title, style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.SemiBold, maxLines = 2,
                overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(horizontal = 24.dp).padding(bottom = 8.dp))
            for ((label, action) in actions) {
                Text(label, style = MaterialTheme.typography.bodyLarge,
                    color = if (action === actions.last().second) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface,
                    modifier = Modifier.fillMaxWidth().clickable { onDismiss(); action() }.padding(horizontal = 24.dp, vertical = 14.dp))
            }
        }
    }
}

/** Every section to move to, nested ones indented under their parent: not [without] or what is in it, and the top level when [onTop] is given. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun MoveSheet(book: Notebook, from: String?, onPick: (Section) -> Unit, onDismiss: () -> Unit, without: String? = null, onTop: (() -> Unit)? = null) {
    val rows = remember(book, without) { nested(book, without) }
    ModalBottomSheet(onDismissRequest = onDismiss) {
        Text("Move to", style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.SemiBold,
            modifier = Modifier.padding(horizontal = 24.dp).padding(bottom = 8.dp))
        LazyColumn(Modifier.navigationBarsPadding().padding(bottom = 12.dp)) {
            if (onTop != null) item {
                Text("Top level", style = MaterialTheme.typography.bodyLarge, color = MaterialTheme.colorScheme.onSurface,
                    modifier = Modifier.fillMaxWidth().clickable { onDismiss(); onTop() }.padding(horizontal = 24.dp, vertical = 14.dp))
            }
            items(rows, key = { it.first.uid }) { (section, depth) ->
                val here = section.uid == from
                Text(section.title, style = MaterialTheme.typography.bodyLarge, maxLines = 1, overflow = TextOverflow.Ellipsis,
                    color = if (here) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface,
                    fontWeight = if (here) FontWeight.SemiBold else null,
                    modifier = Modifier.fillMaxWidth().clickable(enabled = !here) { onDismiss(); onPick(section) }
                        .padding(start = 24.dp + 20.dp * depth, end = 24.dp, top = 14.dp, bottom = 14.dp))
            }
        }
    }
}

/** Visible sections in the order the desktop's sidebar draws them, with their depth. */
internal fun nested(book: Notebook, without: String? = null): List<Pair<Section, Int>> {
    val shown = book.sections.filter { !it.hidden && it.uid != without }
    val out = mutableListOf<Pair<Section, Int>>()
    fun walk(parent: String?, depth: Int) {
        for (s in shown.filter { it.parentUid == parent }) {
            out += s to depth
            walk(s.uid, depth + 1)
        }
    }
    walk(null, 0)
    return out
}

/** A name to type, starting as [initial] with all of it selected. */
@Composable
internal fun NameDialog(title: String, initial: String, confirm: String, onDone: (String) -> Unit, onDismiss: () -> Unit) {
    var value by remember { mutableStateOf(TextFieldValue(initial, TextRange(0, initial.length))) }
    val focus = remember { FocusRequester() }
    LaunchedEffect(Unit) { focus.requestFocus() }
    val name = value.text.trim()
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title) },
        text = { OutlinedTextField(value, { value = it }, singleLine = true, modifier = Modifier.focusRequester(focus)) },
        confirmButton = { TextButton(enabled = name.isNotEmpty(), onClick = { onDismiss(); onDone(name) }) { Text(confirm) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
    )
}

@Composable
internal fun ConfirmDialog(title: String, body: String, confirm: String, onConfirm: () -> Unit, onDismiss: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title) },
        text = { Text(body) },
        confirmButton = { TextButton(onClick = { onDismiss(); onConfirm() }) { Text(confirm, color = MaterialTheme.colorScheme.error) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
    )
}

/** What deleting [section] takes with it, as the desktop says it. */
internal fun deleteSectionText(book: Notebook, section: Section): String {
    val doomed = mutableListOf(section)
    var i = 0
    while (i < doomed.size) {
        val uid = doomed[i++].uid
        book.sections.filterTo(doomed) { it.parentUid == uid && it !in doomed }
    }
    val pages = doomed.sumOf { it.pages.size }
    val nested = doomed.size - 1
    fun n(k: Int, noun: String) = if (k == 1) "1 $noun" else "$k ${noun}s"
    return if (nested > 0) "The section goes, with the ${n(nested, "subsection")} inside it and all ${n(pages, "page")}. It waits in Recently deleted."
    else "The section goes, and its ${if (pages == 1) "page goes" else "$pages pages go"} with it. It waits in Recently deleted."
}

/** Pages and sections deleted on any device, newest first, each with Restore. */
@Composable
internal fun RecentlyDeleted(folder: File, version: Int, onRestore: (String) -> Unit, onForget: (String) -> Unit, onBack: () -> Unit) {
    val entries by produceState<List<Trash.Entry>?>(null, folder, version) { value = withContext(Dispatchers.IO) { Trash.list(folder) } }
    var forgetting by remember { mutableStateOf<Trash.Entry?>(null) }
    Column(Modifier.fillMaxSize().safeDrawingPadding().padding(horizontal = 16.dp)) {
        BackButton(onBack, Modifier.padding(top = 12.dp))
        Text("Recently deleted", style = MaterialTheme.typography.headlineLarge, fontWeight = FontWeight.Bold,
            modifier = Modifier.padding(horizontal = 4.dp, vertical = 12.dp))
        val list = entries ?: return@Column
        if (list.isEmpty()) {
            Text("Nothing here. Pages and sections you delete wait here, on every device, until you restore them.",
                color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(horizontal = 4.dp))
            return@Column
        }
        LazyColumn(verticalArrangement = Arrangement.spacedBy(10.dp), modifier = Modifier.fillMaxSize()) {
            items(list, key = { it.uid }) { e ->
                Card {
                    Row {
                        Column(Modifier.weight(1f)) {
                            Text(e.title, fontWeight = FontWeight.SemiBold, maxLines = 2, overflow = TextOverflow.Ellipsis)
                            Text(listOfNotNull(
                                if (e.isSection) "Section" + (e.pageCount?.let { " · " + if (it == 1) "1 page" else "$it pages" } ?: "")
                                else e.sectionTitle?.let { "Page from $it" } ?: "Page",
                                e.deletedAt.takeIf { it > 0 }?.let {
                                    "deleted " + DateUtils.getRelativeTimeSpanString((it * 1000).toLong(), System.currentTimeMillis(),
                                        DateUtils.MINUTE_IN_MILLIS, DateUtils.FORMAT_ABBREV_RELATIVE)
                                },
                            ).joinToString(" · "), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    }
                    Row(Modifier.padding(top = 4.dp).offset(x = (-12).dp)) {
                        TextButton(onClick = { onRestore(e.uid) }) { Text("Restore") }
                        Spacer(Modifier.weight(1f))
                        TextButton(onClick = { forgetting = e }) { Text("Delete now", color = MaterialTheme.colorScheme.error) }
                    }
                }
            }
            item { Spacer(Modifier.height(24.dp)) }
        }
    }
    forgetting?.let { e ->
        ConfirmDialog("Delete “${e.title}” now?", "It can't be restored afterwards, on any device.", "Delete",
            onConfirm = { onForget(e.uid) }, onDismiss = { forgetting = null })
    }
}

/** The line after a grid that makes a new one of what it holds. */
@Composable
internal fun NewTile(label: String, modifier: Modifier = Modifier, height: androidx.compose.ui.unit.Dp = 64.dp, onClick: () -> Unit) {
    val shape = RoundedCornerShape(22.dp)
    Row(
        modifier.height(height).clip(shape)
            .border(1.5.dp, MaterialTheme.colorScheme.outlineVariant, shape)
            .clickable(onClick = onClick),
        horizontalArrangement = Arrangement.Center,
        verticalAlignment = androidx.compose.ui.Alignment.CenterVertically,
    ) {
        Text("+", style = MaterialTheme.typography.titleLarge, color = MaterialTheme.colorScheme.primary)
        Text(label, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(start = 10.dp))
    }
}
