package org.penultimate.app.data

import android.content.Context
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonArray
import org.penultimate.format.io.Folder
import org.penultimate.format.io.Notebook
import org.penultimate.format.io.PageRef
import org.penultimate.format.io.Section
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import org.penultimate.format.search.InkLine
import org.penultimate.format.search.Search
import org.penultimate.format.search.SearchHit
import org.penultimate.format.search.SearchPage
import org.penultimate.format.search.SearchReader
import org.penultimate.format.search.Words
import org.penultimate.render.media.MediaLoader
import java.io.File
import java.util.concurrent.ConcurrentHashMap
import kotlin.coroutines.coroutineContext

/**
 * What there is to search in the open notebook, in memory: each page's typed
 * text and handwriting, read when search is first opened and again only where
 * a page changed. PDFs take Android a while to read, so their text comes after
 * the rest and is kept in the app's cache folder.
 */
class SearchIndex(context: Context, private val notebook: File, private val readPdf: ((File) -> List<String>?)? = null) {
    private class Entry(val digest: String, val content: SearchReader.Content, val inkStamp: Long, val ink: List<InkLine>)

    private val pages = ConcurrentHashMap<String, Entry>()
    private val pdfs = ConcurrentHashMap<String, List<String>>()
    private val dir = File(context.cacheDir, "pdf-text")

    /** Goes up as more can be found: a search run before is worth running again. */
    var version by mutableIntStateOf(0); private set
    /** Pages or PDFs read so far and in all while reading, else null. */
    var progress by mutableStateOf<Pair<Int, Int>?>(null); private set
    /** The computer has read handwriting in this notebook. */
    var hasInk by mutableStateOf(false); private set
    val readsPdfs: Boolean get() = readPdf != null || MediaLoader.READS_PDF_TEXT

    /** Reads what is new or changed in [book]; what is read already can be searched meanwhile. */
    suspend fun load(book: Notebook) = withContext(Dispatchers.IO) {
        try {
            val refs = searchable(book).flatMap { it.pages }
            pages.keys.retainAll(refs.mapTo(HashSet()) { it.uid })
            report(refs) { ref -> read(ref) }
            hasInk = pages.values.any { it.ink.isNotEmpty() }
            if (readsPdfs) {
                val assets = refs.flatMap { pages[it.uid]?.content?.pdfs.orEmpty() }.map { it.asset }.distinct().filterNot(pdfs::containsKey)
                val loader = MediaLoader()
                try { report(assets) { asset -> readPdf(asset, loader) } } finally { loader.close() }
            }
        } finally {
            progress = null
        }
    }

    /** Runs [read] over [items], which says whether it found something new, and tells of it now and then. */
    private suspend fun <T> report(items: List<T>, read: (T) -> Boolean) {
        var told = System.nanoTime()
        var news = false
        for ((i, item) in items.withIndex()) {
            coroutineContext.ensureActive()
            news = read(item) || news
            if (System.nanoTime() - told < TELL_NS) continue
            told = System.nanoTime()
            progress = i + 1 to items.size
            if (news) version++
            news = false
        }
        if (news) version++
    }

    private fun read(ref: PageRef): Boolean {
        val old = pages[ref.uid]
        val file = SearchReader.inkFile(notebook, ref.uid)
        val stamp = file.lastModified() * 31 + file.length()
        if (old != null && old.digest == ref.digest && old.inkStamp == stamp) return false
        val content = old?.content?.takeIf { old.digest == ref.digest } ?: SearchReader.content(ref.file) ?: return false
        pages[ref.uid] = Entry(ref.digest, content, stamp, if (stamp == 0L) emptyList() else SearchReader.ink(notebook, ref.uid))
        return true
    }

    /** A file in `assets/` never changes, so its text is read once for good. */
    private fun readPdf(asset: String, loader: MediaLoader): Boolean {
        val file = File(notebook, asset)
        if (!file.isFile) return false // may still come with a sync
        val kept = File(dir, "${file.name}-${file.length()}.json")
        val text = runCatching { (PyJson.parse(kept.readText()) as JsonArray).map { Py.string(it) ?: "" } }.getOrNull()
            ?: (readPdf?.invoke(file) ?: loader.pdfWords(file))?.map(Search::plainPdf)?.also { words ->
                runCatching { dir.mkdirs(); Folder.writeAtomic(kept, PyJson.compact(JsonArray(words.map { Py.str(it) }))) }
            }
        pdfs[asset] = text ?: emptyList()
        return !text.isNullOrEmpty()
    }

    /** The pages of [book] that match, as far as they are read; only in [section] and the ones in it, when given. */
    suspend fun search(book: Notebook, query: String, sources: Set<SearchHit.Source>, section: String? = null): List<SearchHit> = withContext(Dispatchers.Default) {
        Search.pages(searchable(book, section).asSequence().flatMap { s -> s.pages.asSequence().map { s to it } }.map { (section, ref) ->
            ensureActive()
            val entry = pages[ref.uid]
            SearchPage(section.uid, section.title, ref.uid, ref.header.title, entry?.content?.boxes.orEmpty(), entry?.ink.orEmpty(),
                entry?.content?.pdfs.orEmpty().mapNotNull { card -> pdfs[card.asset]?.getOrNull(card.index)?.let { Words(card.uid, it) } })
        }, query, sources)
    }

    companion object {
        private const val TELL_NS = 150_000_000L

        /** The sections the phone shows, or those of them [within] one: a hidden one is left out with all that is in it. */
        fun searchable(book: Notebook, within: String? = null): List<Section> {
            val byUid = book.sections.associateBy { it.uid }
            return book.sections.filter { s ->
                val up = generateSequence(s) { byUid[it.parentUid] }
                up.none { it.hidden } && (within == null || up.any { it.uid == within })
            }
        }
    }
}
