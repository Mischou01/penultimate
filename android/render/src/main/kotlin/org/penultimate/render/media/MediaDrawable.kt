package org.penultimate.render.media

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.Point
import android.graphics.RectF
import android.graphics.pdf.PdfRenderer
import android.graphics.pdf.RenderParams
import android.graphics.pdf.component.PdfPageImageObject
import android.graphics.pdf.models.selection.SelectionBoundary
import android.os.Build
import android.os.ParcelFileDescriptor
import android.os.ext.SdkExtensions
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import org.penultimate.format.json.Py
import org.penultimate.format.model.MediaItem
import org.penultimate.render.Palette
import java.io.File
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * An image or a PDF page card. Its picture is decoded off the main thread at
 * a resolution that suits the zoom it was asked for, and redrawn sharper when
 * the zoom grows past it. Until it arrives, a plain card stands in.
 */
class MediaDrawable(
    val item: MediaItem,
    private val notebook: File,
    private val loader: MediaLoader,
    private val onReady: () -> Unit,
    /** The coarsest picture asked for, in device px per scene unit: 1 to read, less for thumbnails. */
    private val minScale: Float = 1f,
) {
    private val rect = RectF(item.x.toFloat(), item.y.toFloat(), (item.x + item.width).toFloat(), (item.y + item.height).toFloat())
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)

    @Volatile private var bitmap: Bitmap? = null
    @Volatile private var bitmapScale = 0f
    @Volatile private var bitmapDark = false
    @Volatile private var pending = false
    @Volatile private var failed = false
    @Volatile private var links: List<PdfLink> = emptyList()

    /** The card's highlights as they are now (the item is as the page was read). */
    var highlights: List<JsonObject> = item.highlights

    /** A highlight being made: its colour and lines, `[x, y, w, h]` fractions of the page. */
    var preview: Pair<String, List<DoubleArray>>? = null

    /**
     * Shows [old]'s picture while this card's own is drawn: the same file page
     * moved or resized by an edit, which would otherwise flash blank.
     */
    fun takeOver(old: MediaDrawable) {
        if (old.item.assetPath != item.assetPath || old.item.pageIndex != item.pageIndex || old.item.kind != item.kind) return
        bitmap = old.bitmap
        bitmapScale = old.bitmapScale * old.rect.width() / max(1f, rect.width())
        bitmapDark = old.bitmapDark
        links = old.links
        failed = old.failed
    }

    /** The PDF file behind this card, when it is one. */
    val pdfFile: File? get() = if (item.kind == "pdf") item.assetPath?.let { File(notebook, it) } else null

    /** Scene-space box, for culling (rotation is ignored; boxes are rarely turned far). */
    val bounds: RectF = RectF(rect).apply { inset(-rect.width() * 0.2f, -rect.height() * 0.2f) }

    fun draw(canvas: Canvas, scale: Float, palette: Palette) {
        canvas.save()
        canvas.rotate(item.rotation.toFloat(), rect.left, rect.top)
        val bmp = bitmap
        if (bmp != null) {
            canvas.drawBitmap(bmp, null, rect, paint)
        } else {
            paint.style = Paint.Style.FILL
            paint.color = if (palette.dark) 0xFF33332F.toInt() else 0xFFF1EEE4.toInt()
            canvas.drawRect(rect, paint)
        }
        drawHighlights(canvas)
        canvas.restore()
        request(scale, palette)
    }

    /** The web or mail link at scene point ([x], [y]) on this PDF page, if any. */
    fun linkAt(x: Float, y: Float): String? {
        if (links.isEmpty()) return null
        val p = floatArrayOf(x, y)
        Matrix().apply { setRotate(-item.rotation.toFloat(), rect.left, rect.top) }.mapPoints(p)
        val fx = (p[0] - rect.left) / rect.width()
        val fy = (p[1] - rect.top) / rect.height()
        // A finger is wider than a cursor: a little room round each link.
        val slackX = TAP_SLACK / rect.width()
        val slackY = TAP_SLACK / rect.height()
        return links.firstOrNull { link -> link.areas.any { fx in it.left - slackX..it.right + slackX && fy in it.top - slackY..it.bottom + slackY } }?.uri
    }

    private fun drawHighlights(canvas: Canvas) {
        paint.style = Paint.Style.FILL
        for (mark in highlights) {
            if ((Py.toInt(mark["page"]) ?: -1L).toInt() != item.pageIndex) continue
            val rects = (mark["rects"] as? JsonArray).orEmpty().mapNotNull { r ->
                (r as? JsonArray)?.mapNotNull { Py.toFloat(it) }?.takeIf { it.size >= 4 }?.toDoubleArray()
            }
            fill(canvas, Py.string(mark["color"]) ?: "#ffd34d", rects)
        }
        preview?.let { (colour, rects) -> fill(canvas, colour, rects) }
    }

    private fun fill(canvas: Canvas, colour: String, rects: List<DoubleArray>) {
        paint.color = Palette.parse(colour)
        paint.alpha = 90
        for (v in rects) {
            val l = rect.left + v[0].toFloat() * rect.width()
            val t = rect.top + v[1].toFloat() * rect.height()
            canvas.drawRect(l, t, l + v[2].toFloat() * rect.width(), t + v[3].toFloat() * rect.height(), paint)
        }
    }

    /** Ask for a picture at least as sharp as [scale] needs, if we don't have one. */
    private fun request(scale: Float, palette: Palette) {
        if (pending || failed) return
        val want = min(MAX_SCALE, max(minScale, scale))
        if (bitmap != null && bitmapDark == palette.dark && bitmapScale >= want * 0.75f) return
        val file = item.assetPath?.let { File(notebook, it) } ?: return
        if (!file.isFile) return // may arrive later with a sync; the card stands in
        pending = true
        val target = want * 1.25f
        val w = max(1, (rect.width() * target).roundToInt())
        val h = max(1, (rect.height() * target).roundToInt())
        loader.submit {
            val picture = try {
                if (item.kind == "pdf") loader.renderPdf(file, item.pageIndex, w, h) else loader.decodeImage(file, w, h)
            } catch (e: Exception) {
                null
            }
            if (picture == null) failed = true
            else {
                if (item.kind == "pdf" && bitmap == null && minScale >= 1f) links = runCatching { loader.pdfLinks(file, item.pageIndex) }.getOrDefault(emptyList())
                bitmap = if (palette.dark && item.kind == "pdf") {
                    night(picture, palette, runCatching { loader.pdfPictures(file, item.pageIndex, w, h) }.getOrNull())
                } else picture
                bitmapScale = target
                bitmapDark = palette.dark
            }
            pending = false
            onReady()
        }
    }

    companion object {
        /** Device px per scene unit a picture is never decoded beyond. */
        const val MAX_SCALE = 4f
        private const val TAP_SLACK = 6f

        /**
         * A PDF page as it reads on dark paper (desktop: `pdf_render.night_image`):
         * lightness turned over, hue kept, white becoming the paper colour.
         * Where [pictures] is set (photographs) the page keeps its colours.
         */
        fun night(src: Bitmap, palette: Palette, pictures: ByteArray? = null): Bitmap {
            val w = src.width
            val h = src.height
            val px = IntArray(w * h)
            src.getPixels(px, 0, w, 0, 0, w, h)
            val paper = palette.pageFill
            val ink = 0xFFE8E5DC.toInt()
            val ramps = Array(3) { ch ->
                val shift = 16 - 8 * ch
                val low = (paper shr shift) and 0xFF
                val high = (ink shr shift) and 0xFF
                IntArray(256) { v -> (low + (high - low) * v / 255.0).roundToInt() }
            }
            for (i in px.indices) {
                val c = px[i]
                val r = (c shr 16) and 0xFF
                val g = (c shr 8) and 0xFF
                val b = c and 0xFF
                val flip = 255 - max(r, max(g, b)) - min(r, min(g, b))
                val a = pictures?.get(i)?.toInt()?.and(0xFF) ?: 0
                px[i] = if (a == 0) Color.rgb(ramps[0][r + flip], ramps[1][g + flip], ramps[2][b + flip])
                else Color.rgb(
                    (r * a + ramps[0][r + flip] * (255 - a) + 127) / 255,
                    (g * a + ramps[1][g + flip] * (255 - a) + 127) / 255,
                    (b * a + ramps[2][b + flip] * (255 - a) + 127) / 255,
                )
            }
            return Bitmap.createBitmap(px, w, h, Bitmap.Config.ARGB_8888)
        }
    }
}

/** Decodes pictures on one background thread; keeps each PDF open once. */
class MediaLoader {
    private val executor: ExecutorService = Executors.newSingleThreadExecutor { Thread(it, "media").apply { isDaemon = true } }
    private val pdfs = ConcurrentHashMap<String, PdfRenderer>()

    fun submit(task: () -> Unit) {
        executor.execute(task)
    }

    fun decodeImage(file: File, width: Int, height: Int): Bitmap? {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(file.path, bounds)
        var sample = 1
        while (bounds.outWidth / (sample * 2) >= width && bounds.outHeight / (sample * 2) >= height) sample *= 2
        return BitmapFactory.decodeFile(file.path, BitmapFactory.Options().apply { inSampleSize = sample })
    }

    private fun renderer(file: File): PdfRenderer = pdfs.getOrPut(file.path) {
        PdfRenderer(ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY))
    }

    /** Runs on the loader thread only: PdfRenderer allows one open page at a time. */
    fun renderPdf(file: File, index: Int, width: Int, height: Int): Bitmap? {
        val renderer = renderer(file)
        if (index !in 0 until renderer.pageCount) return null
        renderer.openPage(index).use { page ->
            val bitmap = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
            bitmap.eraseColor(Color.WHITE)
            page.render(bitmap, null, null, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
            return bitmap
        }
    }

    /**
     * Where page [index]'s photographs show at [width]×[height], or null: without
     * any, or on an Android whose PDF renderer can't draw images alone (SDK
     * extension 24, from Play system updates). Loader thread only.
     */
    fun pdfPictures(file: File, index: Int, width: Int, height: Int): ByteArray? {
        if (SdkExtensions.getExtensionVersion(Build.VERSION_CODES.S) < 24) return null
        val renderer = pdfs[file.path] ?: return null
        if (index !in 0 until renderer.pageCount) return null
        renderer.openPage(index).use { page ->
            val alone = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
            val params = RenderParams.Builder(RenderParams.RENDER_MODE_FOR_DISPLAY)
                .setRenderPageObjectFlags(RenderParams.RENDER_PAGE_OBJECT_EXCLUDE_TEXT or RenderParams.RENDER_PAGE_OBJECT_EXCLUDE_PATH)
                .build()
            page.render(alone, null, null, params)
            val px = IntArray(width * height)
            alone.getPixels(px, 0, width, 0, 0, width, height)
            alone.recycle()
            return Pictures.plane(px, width, height, imageBoxes(page, width, height))
        }
    }

    /**
     * Page [index]'s links that leave the PDF for the web or mail (the desktop
     * follows no others), their areas as fractions of the page. Empty on an
     * Android whose PDF renderer can't list them. Loader thread only.
     */
    fun pdfLinks(file: File, index: Int): List<PdfLink> {
        if (SdkExtensions.getExtensionVersion(Build.VERSION_CODES.S) < 13) return emptyList()
        val renderer = pdfs[file.path] ?: return emptyList()
        if (index !in 0 until renderer.pageCount) return emptyList()
        renderer.openPage(index).use { page ->
            val w = page.width.toFloat()
            val h = page.height.toFloat()
            return page.linkContents.mapNotNull { link ->
                val uri = link.uri.toString()
                if (PdfLink.SCHEMES.none { uri.startsWith(it, ignoreCase = true) }) null
                else PdfLink(link.bounds.map { RectF(it.left / w, it.top / h, it.right / w, it.bottom / h) }, uri)
            }
        }
    }

    /** The text of [file]'s pages in order, without where it sits; null as [pdfText]. Loader thread only. */
    fun pdfWords(file: File): List<String>? = words[file.path] ?: run {
        if (!READS_PDF_TEXT || !file.isFile) return null
        val renderer = runCatching { renderer(file) }.getOrNull() ?: return null
        List(renderer.pageCount) { i ->
            runCatching { renderer.openPage(i).use { page -> page.textContents.joinToString("") { it.text } } }.getOrDefault("")
        }.also { words[file.path] = it }
    }

    private val words = HashMap<String, List<String>>()

    private val texts = HashMap<String, PdfText?>()

    /**
     * Page [index]'s characters and where each sits, read once and kept; null
     * on an Android whose PDF renderer can't select text. Loader thread only.
     */
    fun pdfText(file: File, index: Int): PdfText? = texts.getOrPut("${file.path}#$index") { readText(file, index) }

    private fun readText(file: File, index: Int): PdfText? {
        if (!READS_PDF_TEXT || !file.isFile) return null
        val renderer = runCatching { renderer(file) }.getOrNull() ?: return null
        if (index !in 0 until renderer.pageCount) return null
        return renderer.openPage(index).use { page ->
            // The page's text, generated line breaks and all, is pdfium's numbering;
            // Android gives a box for a run of characters but never a character
            // for a point, so the boxes come one character at a time.
            val text = page.textContents.joinToString("") { it.text }
            val boxes = FloatArray(text.length * 4)
            for (i in text.indices) {
                val bounds = runCatching { page.selectContent(SelectionBoundary(i), SelectionBoundary(i + 1)) }.getOrNull()
                    ?.selectedTextContents?.flatMap { it.bounds }.orEmpty()
                val box = bounds.reduceOrNull { u, r -> RectF(u).apply { union(r) } } ?: continue
                boxes[i * 4] = box.left; boxes[i * 4 + 1] = box.top; boxes[i * 4 + 2] = box.right; boxes[i * 4 + 3] = box.bottom
            }
            PdfText(text, boxes, page.width.toFloat(), page.height.toFloat())
        }
    }

    /** Each image object's bounds in a [width]×[height] drawing of [page]. */
    private fun imageBoxes(page: PdfRenderer.Page, width: Int, height: Int): List<Pictures.Box> = try {
        val sx = width.toFloat() / page.width
        val sy = height.toFloat() / page.height
        page.pageObjects.mapNotNull { pair ->
            val obj = pair.second
            if (obj !is PdfPageImageObject) return@mapNotNull null
            // The image fills the unit square its matrix places on the page, in
            // points from the top left (pdfium's own matrix counts from the bottom).
            val m = Matrix().apply { setValues(obj.matrix) }
            val corners = floatArrayOf(0f, 0f, 1f, 0f, 0f, 1f, 1f, 1f)
            m.mapPoints(corners)
            val xs = corners.filterIndexed { i, _ -> i % 2 == 0 }
            val ys = corners.filterIndexed { i, _ -> i % 2 == 1 }
            Pictures.Box(
                floor(xs.min() * sx).toInt(), floor(ys.min() * sy).toInt(),
                ceil(xs.max() * sx).toInt(), ceil(ys.max() * sy).toInt(),
            )
        }
    } catch (e: Exception) {
        emptyList() // the patches stand in
    }

    companion object {
        /** Whether this Android's PDF renderer hands out text (Android 15, or 12 and up with Play system updates). */
        val READS_PDF_TEXT: Boolean get() = SdkExtensions.getExtensionVersion(Build.VERSION_CODES.S) >= 13
    }

    fun close() {
        executor.execute {
            pdfs.values.forEach { runCatching { it.close() } }
            pdfs.clear()
        }
        executor.shutdown()
    }
}

/** A link on a PDF page: where it is, as fractions of the page, and where it goes. */
class PdfLink(val areas: List<RectF>, val uri: String) {
    companion object {
        val SCHEMES = listOf("http://", "https://", "mailto:")
    }
}
