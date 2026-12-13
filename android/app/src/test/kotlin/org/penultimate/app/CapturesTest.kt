package org.penultimate.app

import android.graphics.Bitmap
import android.graphics.Color
import android.media.ExifInterface
import android.net.Uri
import androidx.test.core.app.ApplicationProvider
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.penultimate.app.data.Captures
import org.penultimate.format.io.Folder
import org.penultimate.format.io.NotebookReader
import org.penultimate.format.io.Tidy
import org.penultimate.format.model.Capture
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File

/** Pictures caught on the phone go into the notebook upright, and land on a new page. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class CapturesTest {
    private val context = ApplicationProvider.getApplicationContext<android.content.Context>()
    private val folder = File(context.filesDir, "captures-test").apply {
        deleteRecursively()
        File(System.getProperty("fixtures"), "notebook").copyRecursively(this)
    }
    private var n = 0
    private val uid = { "cafe%08d".format(++n) }

    @Test
    fun aPngGoesInAsItIs() {
        val png = File(folder, "assets").listFiles()!!.first { it.name.endsWith(".png") }
        val part = Captures.parts(context, folder, listOf(Uri.fromFile(png)), uid).single() as Capture.Image
        assertEquals(png.name, part.sha256 + part.ext)
        assertEquals(16 to 12, part.widthPx to part.heightPx)
    }

    @Test
    fun aTurnedPhotoComesOutUpright() {
        val photo = File(context.cacheDir, "turned.jpg")
        val bitmap = Bitmap.createBitmap(40, 20, Bitmap.Config.ARGB_8888).apply { eraseColor(Color.RED) }
        photo.outputStream().use { bitmap.compress(Bitmap.CompressFormat.JPEG, 90, it) }
        ExifInterface(photo.path).apply {
            setAttribute(ExifInterface.TAG_ORIENTATION, ExifInterface.ORIENTATION_ROTATE_90.toString())
            saveAttributes()
        }
        val part = Captures.parts(context, folder, listOf(Uri.fromFile(photo)), uid).single() as Capture.Image
        assertEquals(".jpg", part.ext)
        assertEquals(20 to 40, part.widthPx to part.heightPx)
        assertTrue(File(folder, "assets/${part.sha256}.jpg").isFile)
    }

    @Test
    fun landsOnANewPageLastInTheSection() {
        val png = File(folder, "assets").listFiles()!!.first { it.name.endsWith(".png") }
        val tidy = Tidy(folder, 1795100000.0, null) { uid() }
        val parts = Captures.parts(context, folder, listOf(Uri.fromFile(png)), uid)
        val page = tidy.capture("c809705f1c94", Captures.title(context, listOf(Uri.fromFile(png)), Captures.Kind.PHOTO), parts)
        val papier = NotebookReader.read(folder).sections.first { it.uid == "c809705f1c94" }
        assertEquals(page, papier.pages.last().uid)
        val media = papier.pages.last().load().mediaItems.single()
        assertEquals("assets/${png.name}", org.penultimate.format.json.Py.string(media.json["asset_path"]))
        assertTrue(papier.pages.last().header.title.startsWith("Photo · "))
        assertTrue(File(papier.dir, Folder.SECTION).readText().contains(page))
    }

    @Test
    fun aScanIsPulledFlatAndBecomesAPdfPage() {
        val photo = File(File(context.cacheDir, "captures").apply { mkdirs() }, "scan.jpg")
        Bitmap.createBitmap(800, 600, Bitmap.Config.ARGB_8888).apply { eraseColor(Color.WHITE) }
            .let { b -> photo.outputStream().use { b.compress(Bitmap.CompressFormat.JPEG, 90, it) } }
        // A sheet seen at a slant: wider at the bottom than at the top.
        val page = Captures.straighten(photo, listOf(0.3f to 0.1f, 0.7f to 0.1f, 0.9f to 0.9f, 0.1f to 0.9f))
        val b = android.graphics.BitmapFactory.decodeFile(page.path)
        assertEquals((320 + 640) / 2, b.width, 2)
        assertTrue(b.height in 480..520)
        val pdf = Captures.scan(folder, listOf(page), uid)
        assertEquals(1, pdf.sizesPt.size)
        assertEquals(595.0, pdf.sizesPt[0].first, 0.0)
        assertTrue(File(folder, "assets/${pdf.sha256}.pdf").readBytes().decodeToString(0, 8).startsWith("%PDF-1.4"))
        Captures.forget(context, listOf(photo, page))
        assertTrue(!photo.exists() && !page.exists())
    }

    private fun assertEquals(expected: Int, actual: Int, slack: Int) =
        assertTrue("$actual is not within $slack of $expected", kotlin.math.abs(expected - actual) <= slack)
}
