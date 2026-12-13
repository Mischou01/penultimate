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

    /** One file: its name. A photo: "Photo · 13 Dec". Several: "Capture · 13 Dec". */
    fun title(context: Context, uris: List<Uri>, photo: Boolean, today: LocalDate = LocalDate.now()): String {
        val day = today.format(DateTimeFormatter.ofPattern("d MMM", Locale.getDefault()))
        if (photo) return "Photo · $day"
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
