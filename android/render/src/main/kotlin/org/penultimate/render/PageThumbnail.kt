package org.penultimate.render

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.RectF
import org.penultimate.format.model.Page
import org.penultimate.render.media.MediaLoader
import org.penultimate.render.text.Fonts
import java.io.File
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.math.max
import kotlin.math.roundToInt

/** The top of a page as a small portrait picture, for page cards. */
object PageThumbnail {
    /** Height over width: A4 portrait, which most pages are. */
    const val ASPECT = 1.4142f

    /**
     * Draw [page]'s top window [widthPx] wide. Blocks until its pictures are
     * decoded, so call it off the main thread.
     */
    fun render(page: Page, notebook: File, fonts: Fonts, widthPx: Int, palette: Palette): Bitmap =
        draw(page, notebook, fonts, palette, widthPx, palette.empty) { window(it) }

    /**
     * Draw the part [area] picks of [page], [widthPx] wide, over [background]
     * (0 leaves it see-through). Blocks until its pictures are decoded. Given
     * [heightPx] too, the area is fitted into that size keeping its shape and
     * centred, as Qt's `QGraphicsScene::render` does.
     */
    fun draw(page: Page, notebook: File, fonts: Fonts, palette: Palette, widthPx: Int, background: Int,
             heightPx: Int? = null, area: (PageScene) -> RectF): Bitmap {
        val loader = MediaLoader()
        try {
            val scene = PageScene(page, notebook, fonts, loader, onChanged = {}, mediaMinScale = 0f)
            val window = area(scene)
            val scale = if (heightPx == null) widthPx / window.width() else minOf(widthPx / window.width(), heightPx / window.height())
            val height = heightPx ?: max(1, (window.height() * scale).roundToInt())
            val dx = (widthPx - window.width() * scale) / 2f
            val dy = (height - window.height() * scale) / 2f
            val bitmap = Bitmap.createBitmap(widthPx, height, Bitmap.Config.ARGB_8888)
            val canvas = Canvas(bitmap)
            fun paint() {
                bitmap.eraseColor(background)
                canvas.save()
                canvas.translate(dx, dy)
                canvas.scale(scale, scale)
                canvas.translate(-window.left, -window.top)
                scene.draw(canvas, window, scale, palette)
                canvas.restore()
            }
            // The first pass asks for the pictures; the loader works in order,
            // so once a task queued after them runs, they are all in.
            paint()
            val drained = CountDownLatch(1)
            loader.submit { drained.countDown() }
            if (drained.await(MEDIA_WAIT_S, TimeUnit.SECONDS)) paint()
            return bitmap
        } finally {
            loader.close()
        }
    }

    /**
     * The paper's width where it has edges, else what is written; from the top,
     * A4-shaped. An opened page starts on the same window, so its card's picture
     * lands on it.
     */
    fun window(scene: PageScene): RectF {
        val bounds = scene.contentBounds
        var (left, right) = scene.paperSpan ?: (bounds.left - MARGIN to bounds.right + MARGIN)
        if (right - left < MIN_WIDTH) {
            val mid = (left + right) / 2f
            left = mid - MIN_WIDTH / 2f
            right = mid + MIN_WIDTH / 2f
        }
        val top = if (scene.paperSpan != null) 0f else minOf(0f, bounds.top - MARGIN)
        return RectF(left, top, right, top + (right - left) * ASPECT)
    }

    private const val MARGIN = 24f
    private const val MIN_WIDTH = 480f
    private const val MEDIA_WAIT_S = 20L
}
