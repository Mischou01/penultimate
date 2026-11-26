package org.penultimate.app.page

import android.os.Handler
import android.os.Looper
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.setValue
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
    private val back = ArrayList<List<Stroke>>()
    private val forward = ArrayList<List<Stroke>>()
    private var unsaved = false
    private var writing = 0
    private val main = Handler(Looper.getMainLooper())

    /** Bumped on every change, for Compose to follow. */
    var version by mutableIntStateOf(0); private set
    val canUndo: Boolean get() = back.isNotEmpty()
    val canRedo: Boolean get() = forward.isNotEmpty()

    /** [stroke] is drawn. */
    fun add(stroke: Stroke) = change(page.strokes + stroke)

    /** [stroke] is erased; [merge] folds it into the step before (one eraser drag is one step). */
    fun erase(stroke: Stroke, merge: Boolean) {
        val gone = IdentityHashMap<Stroke, Unit>().apply { put(stroke, Unit) }
        change(page.strokes.filter { it !in gone }, merge)
    }

    fun undo() {
        if (back.isEmpty()) return
        forward += page.strokes
        set(back.removeAt(back.lastIndex))
    }

    fun redo() {
        if (forward.isEmpty()) return
        back += page.strokes
        set(forward.removeAt(forward.lastIndex))
    }

    private fun change(strokes: List<Stroke>, merge: Boolean = false) {
        if (!merge || back.isEmpty()) back += page.strokes
        forward.clear()
        set(strokes)
    }

    private fun set(strokes: List<Stroke>) {
        page = page.withStrokes(strokes)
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
        val toWrite = page.stamped(System.currentTimeMillis() / 1000.0)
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
