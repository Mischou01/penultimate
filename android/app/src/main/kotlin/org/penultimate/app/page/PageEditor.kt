package org.penultimate.app.page

import android.os.Handler
import android.os.Looper
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.setValue
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.io.Folder
import org.penultimate.format.io.PageFile
import org.penultimate.format.model.Page
import org.penultimate.format.model.Stroke
import java.io.File
import java.util.IdentityHashMap

/**
 * A page open to be marked up: what it holds now, the steps back and
 * forward, and getting it to disk. Used on the main thread; the writes run
 * where [save] is told to run them (the sync thread), one after another,
 * and only they touch [digest] once the page is open.
 */
class PageEditor(val file: File, loaded: PageFile.Loaded) {
    var page: Page = loaded.page; private set
    @Volatile private var digest: String = loaded.digest
    private val back = ArrayList<Page>()
    private val forward = ArrayList<Page>()
    private var unsaved = false
    private var writing = 0
    private val main = Handler(Looper.getMainLooper())

    /** Bumped on every change, for Compose to follow. */
    var version by mutableIntStateOf(0); private set
    val canUndo: Boolean get() = back.isNotEmpty()
    val canRedo: Boolean get() = forward.isNotEmpty()

    /** [stroke] is drawn. */
    fun add(stroke: Stroke) = change(page.withStrokes(page.strokes + stroke))

    /** [stroke] is erased; [merge] folds it into the step before (one eraser drag is one step). */
    fun erase(stroke: Stroke, merge: Boolean) {
        val gone = IdentityHashMap<Stroke, Unit>().apply { put(stroke, Unit) }
        change(page.withStrokes(page.strokes.filter { it !in gone }), merge)
    }

    /** PDF card [uid] wears [highlights] now; nothing happens when it already did. */
    fun highlight(uid: String, highlights: List<JsonObject>) {
        val card = page.mediaItems.firstOrNull { it.uid == uid } ?: return
        if (card.highlights == highlights) return
        change(page.withMedia(page.mediaItems.map { if (it === card) it.withHighlights(highlights) else it }))
    }

    /** [mark] comes off PDF card [uid]; [merge] as for [erase]. */
    fun unmark(uid: String, mark: JsonObject, merge: Boolean) {
        val card = page.mediaItems.firstOrNull { it.uid == uid } ?: return
        val kept = card.highlights.filter { it != mark }
        if (kept.size == card.highlights.size) return
        change(page.withMedia(page.mediaItems.map { if (it === card) it.withHighlights(kept) else it }), merge)
    }

    /** Any change to the page as one step back; nothing happens when [next] leaves it as it was. */
    fun edit(next: (Page) -> Page) {
        val p = next(page)
        if (p !== page) change(p)
    }

    fun undo() {
        if (back.isEmpty()) return
        forward += page
        set(back.removeAt(back.lastIndex))
    }

    fun redo() {
        if (forward.isEmpty()) return
        back += page
        set(forward.removeAt(forward.lastIndex))
    }

    private fun change(next: Page, merge: Boolean = false) {
        if (!merge || back.isEmpty()) back += page
        forward.clear()
        set(next)
    }

    private fun set(next: Page) {
        page = next
        unsaved = true
        version++
    }

    /**
     * Hands what changed since the last save to [run] to write, stamped as
     * edited now; nothing when nothing changed, so a page only looked at is
     * never written. [done] runs on the main thread after the write.
     */
    fun save(run: (() -> Unit) -> Unit, done: () -> Unit = {}) {
        if (!unsaved) return done()
        val toWrite = page.stamped(System.currentTimeMillis() / 1000.0, org.penultimate.app.data.ThisDevice.json)
        unsaved = false
        writing++
        run {
            val ok = runCatching {
                val saved = PageFile.save(file, toWrite, digest)
                digest = saved.digest
                saved.conflict?.let { android.util.Log.i("Penultimate", "page ${toWrite.uid}: another version parked as ${it.name}") }
            }.onFailure { android.util.Log.w("Penultimate", "page ${toWrite.uid} not saved", it) }.isSuccess
            main.post {
                writing--
                if (!ok) unsaved = true
                done()
            }
        }
    }

    /**
     * The file was changed by a sync while open: read it again, unless there
     * is something of ours still to write (that then wins, and theirs is
     * parked as a conflict copy). Blocks: call off the main thread, then
     * [adopt] the result on it.
     */
    fun reread(): PageFile.Loaded? {
        if (!file.isFile || Folder.sha256(file.readBytes()) == digest) return null
        return runCatching { PageFile.load(file) }.getOrNull()
    }

    /** True when [loaded] replaced the page (its steps back go with it); false when edits of ours came first. */
    fun adopt(loaded: PageFile.Loaded): Boolean {
        if (unsaved || writing > 0) return false
        page = loaded.page
        digest = loaded.digest
        back.clear()
        forward.clear()
        version++
        return true
    }
}
