package org.penultimate.app.data

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import android.graphics.pdf.PdfRenderer
import android.media.ExifInterface
import android.net.Uri
import android.os.ParcelFileDescriptor
import android.provider.OpenableColumns
import org.penultimate.format.io.Folder
import org.penultimate.format.io.ScanPdf
import org.penultimate.format.model.Capture
import java.io.ByteArrayOutputStream
import java.io.File
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale

/**
 * Files caught on the phone (a photo, PDFs and pictures picked or shared in)
 * turned into [Capture] parts: each copied into the notebook's `assets/` as
 * the desktop stores media. Run on the sync thread, inside [Sync.edit].
 */
object Captures {
    /** A picture's longer side is brought down to this; a worksheet stays sharp. */
    private const val LONG_SIDE = 3000

    fun parts(context: Context, notebook: File, uris: List<Uri>, newUid: () -> String): List<Capture.Part> =
        uris.mapNotNull { uri ->
            runCatching { if (isPdf(context, uri)) pdf(context, notebook, uri, newUid) else image(context, notebook, uri, newUid()) }.getOrNull()
        }

    enum class Kind { PHOTO, SCAN, FILES }

    /** One file: its name. A photo: "Photo · 13 Dec", a scan "Scan · 13 Dec". Several files: "Capture · 13 Dec". */
    fun title(context: Context, uris: List<Uri>, kind: Kind, today: LocalDate = LocalDate.now()): String {
        val day = today.format(DateTimeFormatter.ofPattern("d MMM", Locale.getDefault()))
        if (kind == Kind.PHOTO) return "Photo · $day"
        if (kind == Kind.SCAN) return "Scan · $day"
        val name = uris.singleOrNull()?.let { displayName(context, it) }?.substringBeforeLast('.')?.takeIf { it.isNotBlank() }
        return name ?: "Capture · $day"
    }

    private fun isPdf(context: Context, uri: Uri): Boolean =
        context.contentResolver.getType(uri) == "application/pdf" || displayName(context, uri)?.endsWith(".pdf", ignoreCase = true) == true

    private fun pdf(context: Context, notebook: File, uri: Uri, newUid: () -> String): Capture.Pdf {
        val sha = context.contentResolver.openInputStream(uri)!!.let { Capture.store(notebook, it, ".pdf") }
        val file = File(File(notebook, Folder.ASSETS), "$sha.pdf")
        val sizes = ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY).use { fd ->
            PdfRenderer(fd).use { r -> (0 until r.pageCount).map { i -> r.openPage(i).use { it.width.toDouble() to it.height.toDouble() } } }
        }
        val source = newUid()
        return Capture.Pdf(sha, sizes, source, sizes.map { newUid() })
    }

    /**
     * A PNG or JPEG the right way up and no bigger than [LONG_SIDE] goes in as
     * it is; anything else is turned upright (the camera's EXIF turn, which
     * neither app reads), brought down to size and stored as a JPEG.
     */
    private fun image(context: Context, notebook: File, uri: Uri, uid: String): Capture.Image {
        val resolver = context.contentResolver
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        resolver.openInputStream(uri)!!.use { BitmapFactory.decodeStream(it, null, bounds) }
        require(bounds.outWidth > 0 && bounds.outHeight > 0) { "not a picture" }
        val turn = runCatching {
            resolver.openInputStream(uri)!!.use { ExifInterface(it).rotationDegrees() }
        }.getOrDefault(0)
        val ext = when (bounds.outMimeType) { "image/jpeg" -> ".jpg"; "image/png" -> ".png"; else -> null }
        if (ext != null && turn == 0 && maxOf(bounds.outWidth, bounds.outHeight) <= LONG_SIDE) {
            val sha = resolver.openInputStream(uri)!!.let { Capture.store(notebook, it, ext) }
            return Capture.Image(sha, ext, bounds.outWidth, bounds.outHeight, uid)
        }
        var sample = 1
        while (maxOf(bounds.outWidth, bounds.outHeight) / (sample * 2) >= LONG_SIDE) sample *= 2
        var bitmap = resolver.openInputStream(uri)!!.use { BitmapFactory.decodeStream(it, null, BitmapFactory.Options().apply { inSampleSize = sample }) }!!
        val scale = minOf(1f, LONG_SIDE.toFloat() / maxOf(bitmap.width, bitmap.height))
        if (turn != 0 || scale < 1f) {
            val m = Matrix().apply { postScale(scale, scale); postRotate(turn.toFloat()) }
            bitmap = Bitmap.createBitmap(bitmap, 0, 0, bitmap.width, bitmap.height, m, true)
        }
        val bytes = ByteArrayOutputStream().also { bitmap.compress(Bitmap.CompressFormat.JPEG, 90, it) }.toByteArray()
        val sha = Capture.store(notebook, bytes.inputStream(), ".jpg")
        return Capture.Image(sha, ".jpg", bitmap.width, bitmap.height, uid)
    }

    /** Scanned pages (made by [straighten]) as one PDF in the notebook. */
    fun scan(notebook: File, pages: List<File>, newUid: () -> String): Capture.Pdf {
        val sheets = pages.map { f ->
            val b = BitmapFactory.Options().apply { inJustDecodeBounds = true }.also { BitmapFactory.decodeFile(f.path, it) }
            ScanPdf.Sheet(f.readBytes(), b.outWidth, b.outHeight)
        }
        val sha = Capture.store(notebook, ScanPdf.write(sheets).inputStream(), ".pdf")
        val source = newUid()
        return Capture.Pdf(sha, sheets.map { ScanPdf.WIDTH_PT to ScanPdf.heightPt(it) }, source, sheets.map { newUid() })
    }

    /** [photo] upright, its longer side at most [maxPx]. */
    fun upright(photo: File, maxPx: Int): Bitmap {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }.also { BitmapFactory.decodeFile(photo.path, it) }
        var sample = 1
        while (maxOf(bounds.outWidth, bounds.outHeight) / (sample * 2) >= maxPx) sample *= 2
        val bitmap = BitmapFactory.decodeFile(photo.path, BitmapFactory.Options().apply { inSampleSize = sample })!!
        val turn = runCatching { ExifInterface(photo.path).rotationDegrees() }.getOrDefault(0)
        val scale = minOf(1f, maxPx.toFloat() / maxOf(bitmap.width, bitmap.height))
        if (turn == 0 && scale == 1f) return bitmap
        val m = Matrix().apply { postScale(scale, scale); postRotate(turn.toFloat()) }
        return Bitmap.createBitmap(bitmap, 0, 0, bitmap.width, bitmap.height, m, true)
    }

    /** A scanned page's longer side: about 250 dpi on A4, sharp enough for small print. */
    private const val SCAN_PX = 2900

    /**
     * The sheet inside [corners] of [photo] (top-left, top-right,
     * bottom-right, bottom-left, as fractions of the upright photo), pulled
     * flat into a rectangle and written as a JPEG beside the photo.
     */
    fun straighten(photo: File, corners: List<Pair<Float, Float>>): File {
        val src = upright(photo, 4000)
        val pts = corners.flatMap { (x, y) -> listOf(x * src.width, y * src.height) }.toFloatArray()
        fun dist(a: Int, b: Int) = Math.hypot((pts[2 * a] - pts[2 * b]).toDouble(), (pts[2 * a + 1] - pts[2 * b + 1]).toDouble())
        var w = (dist(0, 1) + dist(3, 2)) / 2
        var h = (dist(0, 3) + dist(1, 2)) / 2
        val k = minOf(1.0, SCAN_PX / maxOf(w, h))
        w *= k; h *= k
        val out = Bitmap.createBitmap(maxOf(1, w.toInt()), maxOf(1, h.toInt()), Bitmap.Config.ARGB_8888)
        val dst = floatArrayOf(0f, 0f, out.width.toFloat(), 0f, out.width.toFloat(), out.height.toFloat(), 0f, out.height.toFloat())
        val m = Matrix().apply { setPolyToPoly(pts, 0, dst, 0, 4) }
        android.graphics.Canvas(out).apply {
            drawColor(android.graphics.Color.WHITE)
            drawBitmap(src, m, android.graphics.Paint(android.graphics.Paint.FILTER_BITMAP_FLAG or android.graphics.Paint.ANTI_ALIAS_FLAG))
        }
        val file = File(photo.parentFile, photo.nameWithoutExtension + "-page.jpg")
        file.outputStream().use { out.compress(Bitmap.CompressFormat.JPEG, 85, it) }
        return file
    }

    /** Our own files in the cache (a photo, scanned pages) once they are in the notebook. */
    fun forget(context: Context, files: List<File>) {
        val dir = File(context.cacheDir, "captures").canonicalPath
        for (f in files) if (f.canonicalPath.startsWith(dir)) f.delete()
    }

    private fun ExifInterface.rotationDegrees(): Int = when (getAttributeInt(ExifInterface.TAG_ORIENTATION, ExifInterface.ORIENTATION_NORMAL)) {
        ExifInterface.ORIENTATION_ROTATE_90 -> 90
        ExifInterface.ORIENTATION_ROTATE_180 -> 180
        ExifInterface.ORIENTATION_ROTATE_270 -> 270
        else -> 0
    }

    private fun displayName(context: Context, uri: Uri): String? = runCatching {
        context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
            if (c.moveToFirst()) c.getString(0) else null
        }
    }.getOrNull() ?: uri.lastPathSegment

    /** Where the camera writes a photo before it goes into the notebook. */
    fun photoFile(context: Context): File =
        File(File(context.cacheDir, "captures").apply { mkdirs() }, "photo-${System.currentTimeMillis()}.jpg")

    fun photoUri(context: Context, file: File): Uri =
        androidx.core.content.FileProvider.getUriForFile(context, context.packageName + ".captures", file)
}
