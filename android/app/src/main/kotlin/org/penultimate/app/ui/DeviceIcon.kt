package org.penultimate.app.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.size
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp

/**
 * A phone, tablet, laptop or desktop in line art: the device a version came
 * from. Drawn on a 16-unit box, the same shapes as the desktop's
 * `palette_glyphs._device_*`.
 */
@Composable
fun DeviceIcon(kind: String, color: Color, modifier: Modifier = Modifier, size: Dp = 14.dp) {
    Canvas(modifier.size(size)) {
        val u = this.size.width / 16f
        val stroke = Stroke(width = 1.45f * u, cap = StrokeCap.Round)
        fun box(x: Float, y: Float, w: Float, h: Float, r: Float) =
            drawRoundRect(color, Offset(x * u, y * u), Size(w * u, h * u), CornerRadius(r * u), style = stroke)
        fun line(x0: Float, y0: Float, x1: Float, y1: Float) =
            drawLine(color, Offset(x0 * u, y0 * u), Offset(x1 * u, y1 * u), 1.45f * u, StrokeCap.Round)
        when (kind) {
            "phone" -> { box(4.8f, 1.6f, 6.4f, 12.8f, 1.6f); line(7.2f, 12.1f, 8.8f, 12.1f) }
            "tablet" -> { box(2.4f, 1.8f, 11.2f, 12.4f, 1.6f); line(7.2f, 12.0f, 8.8f, 12.0f) }
            "laptop" -> { box(3.2f, 3.4f, 9.6f, 7.0f, 1.0f); line(1.4f, 12.8f, 14.6f, 12.8f) }
            "desktop" -> { box(1.8f, 2.2f, 12.4f, 8.6f, 1.2f); line(8f, 10.8f, 8f, 13.6f); line(5.4f, 13.6f, 10.6f, 13.6f) }
        }
    }
}
