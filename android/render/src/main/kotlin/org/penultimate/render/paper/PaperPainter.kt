package org.penultimate.render.paper

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import org.penultimate.format.model.Background
import org.penultimate.format.model.Page
import org.penultimate.format.model.PageGeometry
import org.penultimate.format.model.PageGeometry.isColumn
import org.penultimate.render.Palette
import kotlin.math.ceil
import kotlin.math.floor

/**
 * Paper under a page (desktop: `core/paper_background.py`): the desk around
 * fixed sheets or an A4 column, the sheets themselves, and the ruling, thinned
 * out when zoomed far enough that it would turn to mush.
 */
class PaperPainter {
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val points = FloatArrayBuilder()
    private val imagePaint = Paint(Paint.FILTER_BITMAP_FLAG)

    /**
     * Paint the [visible] scene rect of [page]; [scale] is device px per scene unit.
     * A custom paper [image] is stretched over [imageRect], as the desktop does.
     */
    fun draw(canvas: Canvas, page: Page, visible: RectF, scale: Float, palette: Palette, image: Bitmap? = null, imageRect: RectF? = null) {
        val sheets = PageGeometry.sheetRects(page)
        val clipped: RectF
        if (sheets.isNotEmpty()) {
            fill(canvas, visible, palette.fixedWorkspace)
            val clip = Path()
            for (s in sheets) {
                val r = RectF(s.x.toFloat(), s.y.toFloat(), s.right.toFloat(), s.bottom.toFloat())
                if (!RectF.intersects(r, visible)) continue
                fill(canvas, RectF(r).apply { offset(2f, 3f) }, palette.fixedShadow)
                fill(canvas, r, palette.pageFill)
                stroke(palette.fixedBorder, 1.2f)
                canvas.drawRect(r, paint)
                clip.addRect(r, Path.Direction.CW)
            }
            val bounds = RectF(0f, 0f, sheets.maxOf { it.right }.toFloat(), sheets.maxOf { it.bottom }.toFloat())
            clipped = RectF(visible)
            if (!clipped.intersect(bounds)) return
            canvas.save()
            canvas.clipPath(clip)
        } else if (page.layout.isColumn) {
            val width = PageGeometry.templateSize(page)!!.first.toFloat()
            fill(canvas, visible, palette.templateSurround)
            val strip = RectF(0f, visible.top, width, visible.bottom)
            clipped = RectF(visible)
            if (clipped.intersect(strip)) fill(canvas, clipped, palette.templateStrip)
            stroke(palette.templateBorder, 1f)
            canvas.drawLine(0f, visible.top, 0f, visible.bottom, paint)
            canvas.drawLine(width, visible.top, width, visible.bottom, paint)
            canvas.save()
            canvas.clipRect(strip)
        } else {
            fill(canvas, visible, palette.pageFill)
            clipped = RectF(visible)
            canvas.save()
        }

        when (page.background) {
            Background.GRID -> grid(canvas, clipped, scale, palette)
            Background.DOT_GRID -> dots(canvas, clipped, scale, palette)
            Background.LINED -> lined(canvas, clipped, scale, palette)
            Background.CORNELL -> cornell(canvas, clipped, sheets.firstOrNull()?.let {
                RectF(0f, 0f, sheets.maxOf { s -> s.right }.toFloat(), sheets.maxOf { s -> s.bottom }.toFloat())
            }, palette)
            Background.SQUARES -> squares(canvas, clipped, scale, palette)
            Background.MUSIC_LINES -> music(canvas, clipped, palette)
            Background.CUSTOM -> if (image != null && imageRect != null) {
                canvas.drawBitmap(image, null, imageRect, imagePaint)
            }
            Background.BLANK -> Unit
        }
        canvas.restore()
    }

    private fun grid(canvas: Canvas, r: RectF, scale: Float, palette: Palette) {
        val sp = lodSpacing(GRID_SPACING, scale, 8f)
        stroke(palette.grid, 0.5f)
        points.clear()
        var x = floor(r.left / sp) * sp
        while (x <= r.right) { points.add(x, r.top, x, r.bottom); x += sp }
        var y = floor(r.top / sp) * sp
        while (y <= r.bottom) { points.add(r.left, y, r.right, y); y += sp }
        canvas.drawLines(points.array, 0, points.size, paint)
    }

    private fun dots(canvas: Canvas, r: RectF, scale: Float, palette: Palette) {
        val sp = lodSpacing(GRID_SPACING, scale, 9f)
        stroke(palette.dotGrid, 2f)
        paint.strokeCap = Paint.Cap.ROUND
        points.clear()
        var y = floor(r.top / sp) * sp
        while (y <= r.bottom) {
            var x = floor(r.left / sp) * sp
            while (x <= r.right) { points.add(x, y); x += sp }
            y += sp
        }
        canvas.drawPoints(points.array, 0, points.size, paint)
    }

    private fun squares(canvas: Canvas, r: RectF, scale: Float, palette: Palette) {
        val sp = lodSpacing(GRID_SPACING, scale, 9f)
        val half = 1.2f
        paint.style = Paint.Style.FILL
        paint.color = palette.dotGrid
        var y = floor(r.top / sp) * sp
        while (y <= r.bottom) {
            var x = floor(r.left / sp) * sp
            while (x <= r.right) { canvas.drawRect(x - half, y - half, x + half, y + half, paint); x += sp }
            y += sp
        }
    }

    private fun lined(canvas: Canvas, r: RectF, scale: Float, palette: Palette) {
        val sp = lodSpacing(GRID_SPACING * 1.2f, scale, 6f)
        stroke(palette.lined, 0.8f)
        points.clear()
        var y = floor(r.top / sp) * sp
        while (y <= r.bottom) { points.add(r.left, y, r.right, y); y += sp }
        canvas.drawLines(points.array, 0, points.size, paint)
    }

    private fun cornell(canvas: Canvas, r: RectF, bounds: RectF?, palette: Palette) {
        val titleY = 120f
        val cueWidth = 170f
        val left = bounds?.left ?: r.left
        val right = bounds?.right ?: r.right
        val top = bounds?.top ?: r.top
        val bottomY = bounds?.let { it.bottom - 150f } ?: maxOf(r.bottom, titleY + 1000f)
        stroke(palette.rule, 1.2f)
        canvas.drawLine(left, top + titleY, right, top + titleY, paint)
        if (bounds != null) canvas.drawLine(left, bottomY, right, bottomY, paint)
        canvas.drawLine(left + cueWidth, top + titleY, left + cueWidth, bottomY, paint)
        val notes = RectF(left + cueWidth, top + titleY, right, bottomY)
        if (!notes.intersect(r)) return
        stroke(palette.lined, 0.8f)
        val sp = GRID_SPACING * 1.2f
        var y = ceil((top + titleY) / sp) * sp
        while (y <= bottomY) {
            if (y >= notes.top && y <= notes.bottom) canvas.drawLine(left + cueWidth, y, right, y, paint)
            y += sp
        }
    }

    private fun music(canvas: Canvas, r: RectF, palette: Palette) {
        stroke(palette.music, 0.8f)
        val gap = 12f
        val pitch = gap * 4 + 28f
        points.clear()
        var y = floor(r.top / pitch) * pitch
        while (y <= r.bottom) {
            for (i in 0 until 5) points.add(r.left, y + i * gap, r.right, y + i * gap)
            y += pitch
        }
        canvas.drawLines(points.array, 0, points.size, paint)
    }

    private fun fill(canvas: Canvas, r: RectF, color: Int) {
        paint.style = Paint.Style.FILL
        paint.color = color
        canvas.drawRect(r, paint)
    }

    private fun stroke(color: Int, width: Float) {
        paint.style = Paint.Style.STROKE
        paint.color = color
        paint.strokeWidth = width
        paint.strokeCap = Paint.Cap.BUTT
    }

    /** Double the spacing until neighbours sit at least [minPx] device px apart. */
    private fun lodSpacing(base: Float, scale: Float, minPx: Float): Float {
        var sp = base
        if (scale > 1e-6f) while (sp * scale < minPx) sp *= 2f
        return sp
    }

    companion object {
        const val GRID_SPACING = 25f
    }
}

/** A growable float buffer, reused between frames. */
internal class FloatArrayBuilder {
    var array = FloatArray(1024)
        private set
    var size = 0
        private set

    fun clear() { size = 0 }

    fun add(x: Float, y: Float) {
        room(2)
        array[size++] = x; array[size++] = y
    }

    fun add(x0: Float, y0: Float, x1: Float, y1: Float) {
        room(4)
        array[size++] = x0; array[size++] = y0; array[size++] = x1; array[size++] = y1
    }

    private fun room(n: Int) {
        if (size + n > array.size) array = array.copyOf(array.size * 2)
    }
}
