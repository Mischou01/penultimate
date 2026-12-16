package org.penultimate.app.data

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.RectF
import android.util.Log
import android.util.LruCache
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext
import org.penultimate.format.io.PageRef
import org.penultimate.render.PageThumbnail
import org.penultimate.render.Palette
import org.penultimate.render.text.Fonts
import java.io.File

/**
 * Page pictures for cards, drawn once per version of a page and kept in the
 * app's cache folder under the page file's digest, so an edit (or a sync)
 * draws it afresh and Android may clear them whenever it likes.
 */
class Thumbnails(context: Context, private val notebook: File, folder: String = "thumbnails") {
    private val fonts = Fonts(context.assets)
    private val dir = File(context.cacheDir, folder)
    private val memory = object : LruCache<String, Bitmap>(MEMORY_BYTES) {
        override fun sizeOf(key: String, value: Bitmap) = value.byteCount
    }
    // Two at a time: each holds a page and its decoded pictures.
    private val gate = Semaphore(2)

    fun cached(ref: PageRef, widthPx: Int, dark: Boolean): Bitmap? = memory.get(key(ref, widthPx, dark))

    /** The largest picture of [ref] already in memory, if any: for the page's opening. */
    fun best(ref: PageRef, dark: Boolean): Bitmap? {
        val prefix = "${ref.uid}-${ref.digest}-${if (dark) "d" else "l"}-"
        return memory.snapshot().entries.filter { it.key.startsWith(prefix) }.maxByOrNull { it.value.width }?.value
    }

    suspend fun get(ref: PageRef, widthPx: Int, dark: Boolean): Bitmap? {
        val key = key(ref, widthPx, dark)
        memory.get(key)?.let { return it }
        return gate.withPermit {
            withContext(Dispatchers.Default) {
                memory.get(key) ?: (fromDisk(key) ?: draw(ref, widthPx, dark, key))?.also { memory.put(key, it) }
            }
        }
    }

    /** The piece of [ref] at [rect] (page units: x, y, width, height), [widthPx] wide, see-through where nothing is drawn. */
    suspend fun piece(ref: PageRef, rect: List<Double>, widthPx: Int, dark: Boolean): Bitmap? {
        val key = key(ref, widthPx, dark) + rect
        memory.get(key)?.let { return it }
        return gate.withPermit {
            withContext(Dispatchers.Default) {
                memory.get(key) ?: runCatching {
                    PageThumbnail.draw(ref.load(), notebook, fonts, if (dark) Palette.DARK else Palette.LIGHT, widthPx, 0) {
                        RectF(rect[0].toFloat(), rect[1].toFloat(), (rect[0] + rect[2]).toFloat(), (rect[1] + rect[3]).toFloat())
                    }
                }.onFailure { Log.w("Penultimate", "piece of ${ref.uid}", it) }.getOrNull()?.also { memory.put(key, it) }
            }
        }
    }

    private fun fromDisk(key: String): Bitmap? = File(dir, "$key.webp").takeIf { it.isFile }?.let { BitmapFactory.decodeFile(it.path) }

    private fun draw(ref: PageRef, widthPx: Int, dark: Boolean, key: String): Bitmap? = try {
        val bitmap = PageThumbnail.render(ref.load(), notebook, fonts, widthPx, if (dark) Palette.DARK else Palette.LIGHT)
        save(ref, key, bitmap)
        bitmap
    } catch (e: Exception) {
        Log.w("Penultimate", "thumbnail of ${ref.uid}", e)
        null
    }

    private fun save(ref: PageRef, key: String, bitmap: Bitmap) {
        dir.mkdirs()
        // Pictures of the page's older versions go.
        dir.listFiles { f -> f.name.startsWith("${ref.uid}-") && !f.name.startsWith("${ref.uid}-${ref.digest}-") }
            ?.forEach { it.delete() }
        val tmp = File(dir, "$key.tmp")
        tmp.outputStream().use { bitmap.compress(Bitmap.CompressFormat.WEBP_LOSSY, 85, it) }
        tmp.renameTo(File(dir, "$key.webp"))
    }

    private fun key(ref: PageRef, widthPx: Int, dark: Boolean) = "${ref.uid}-${ref.digest}-${if (dark) "d" else "l"}-$widthPx"

    private companion object {
        const val MEMORY_BYTES = 24 * 1024 * 1024
    }
}
