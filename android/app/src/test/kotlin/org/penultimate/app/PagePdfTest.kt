package org.penultimate.app

import android.graphics.Bitmap
import android.graphics.Canvas
import androidx.test.core.app.ApplicationProvider
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.penultimate.app.ui.pdfName
import org.penultimate.format.io.NotebookReader
import org.penultimate.format.model.PageGeometry
import org.penultimate.render.PagePdf
import org.penultimate.render.text.Fonts
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File

/** The sheets of a shared PDF, drawn on bitmaps: Robolectric has no PDF writer. They are left in build/pdf-sheets to look at. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [35])
class PagePdfTest {
    @Test
    fun `every page comes out on its own paper`() {
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        val folder = File(System.getProperty("fixtures"), "notebook")
        val out = File("build/pdf-sheets").apply { deleteRecursively(); mkdirs() }
        for (ref in NotebookReader.read(folder).sections.flatMap { it.pages }) {
            val page = ref.load()
            var n = 0
            PagePdf.sheets(page, folder, Fonts(context.assets)) { sheet, draw ->
                val picture = Bitmap.createBitmap(sheet.width().toInt(), sheet.height().toInt(), Bitmap.Config.ARGB_8888)
                draw(Canvas(picture), 1f)
                File(out, "${ref.uid}-${++n}.png").outputStream().use { picture.compress(Bitmap.CompressFormat.PNG, 100, it) }
                val px = IntArray(picture.width * picture.height).also { picture.getPixels(it, 0, picture.width, 0, 0, picture.width, picture.height) }
                assertTrue("${page.title}, sheet $n is all paper", n > 1 || px.any { it and 0xFF < 0x70 })
                assertTrue("${page.title}, sheet $n has a hole", px.none { it ushr 24 < 0xFF })
            }
            val stacked = PageGeometry.sheetRects(page).size
            if (stacked > 0) assertEquals(page.title, stacked, n) else assertTrue(n > 0)
        }
    }

    @Test
    fun `the file is named after the page`() {
        assertEquals("Übung 3.pdf", pdfName("Übung 3"))
        assertEquals("a b c.pdf", pdfName(" a/b:\nc. "))
        assertEquals("Page.pdf", pdfName("../"))
    }
}
