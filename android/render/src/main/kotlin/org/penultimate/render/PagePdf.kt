package org.penultimate.render

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.RectF
import android.graphics.pdf.PdfDocument
import org.penultimate.format.model.Page
import org.penultimate.format.model.PaperSheets
import org.penultimate.format.model.Rect
import org.penultimate.render.media.MediaLoader
import org.penultimate.render.text.Fonts
import java.io.File
import java.io.IOException
import java.io.OutputStream
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.math.ceil
import kotlin.math.min
import kotlin.math.sqrt

/** A page as a PDF, each piece of its paper a page of it ([PaperSheets]), on light paper. */
object PagePdf {
    /** Points per scene unit: 72 to the inch against 96. */
    private const val PT = 0.75f
    /** Device px per scene unit pictures are asked for, as far as [PICTURE_PX] goes. */
    private const val DETAIL = 2f
    /** The document holds every picture until it is written, 4 bytes a pixel. */
    private const val PICTURE_PX = 60e6f
    private const val MEDIA_WAIT_S = 120L

    /** Blocks: call it off the main thread. */
    fun write(page: Page, notebook: File, fonts: Fonts, out: OutputStream) {
        val document = PdfDocument()
        try {
            var number = 0
            sheets(page, notebook, fonts) { sheet, draw ->
                val info = PdfDocument.PageInfo.Builder(ceil(sheet.width() * PT).toInt(), ceil(sheet.height() * PT).toInt(), ++number).create()
                val paper = document.startPage(info)
                draw(paper.canvas, PT)
                document.finishPage(paper)
            }
            document.writeTo(out)
        } finally {
            document.close()
        }
    }

    /** Hands [each] every sheet and what draws it on a canvas, its corner at the origin, at a scale. */
    fun sheets(page: Page, notebook: File, fonts: Fonts, each: (RectF, (Canvas, Float) -> Unit) -> Unit) {
        val area = page.mediaItems.sumOf { it.width * it.height }.toFloat()
        // Pictures come a quarter sharper than asked for ([MediaDrawable]).
        val detail = if (area > 0f) min(DETAIL, sqrt(PICTURE_PX / area) / 1.25f) else DETAIL
        val loader = MediaLoader()
        try {
            val scene = PageScene(page, notebook, fonts, loader, mediaMinScale = 0f, onChanged = {})
            val held = scene.extent
            // Drawn once for nothing, which asks for the pictures; once a task queued after them runs, they are all in.
            scene.draw(Canvas(Bitmap.createBitmap(1, 1, Bitmap.Config.ARGB_8888)), scene.contentBounds, detail, Palette.LIGHT)
            val drained = CountDownLatch(1)
            loader.submit { drained.countDown() }
            if (!drained.await(MEDIA_WAIT_S, TimeUnit.SECONDS)) throw IOException("The page's pictures took too long")
            val content = Rect(held.left.toDouble(), held.top.toDouble(), held.width().toDouble(), held.height().toDouble())
            for (s in PaperSheets.of(page, content)) {
                val sheet = RectF(s.x.toFloat(), s.y.toFloat(), s.right.toFloat(), s.bottom.toFloat())
                each(sheet) { canvas, scale ->
                    canvas.save()
                    canvas.scale(scale, scale)
                    canvas.clipRect(0f, 0f, sheet.width(), sheet.height())
                    canvas.translate(-sheet.left, -sheet.top)
                    scene.draw(canvas, sheet, detail, Palette.LIGHT)
                    canvas.restore()
                }
            }
        } finally {
            loader.close()
        }
    }
}
