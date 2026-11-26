package org.penultimate.app.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.graphics.Color
import org.penultimate.render.Accent

private fun rgb(value: Int) = Color(0xFF000000.toInt() or value)

/**
 * The desktop's warm palette (core/theme.py): no blue, no harsh white or
 * black; the accent from the one seed the desktop builds its colourway from
 * (core/accent.py). Chips, outlines, switches and sheets stay warm, never Material's lilac.
 */
@Composable
fun PenultimateTheme(accent: String = Accent.DEFAULT, dark: Boolean = isSystemInDarkTheme(), content: @Composable () -> Unit) {
    val scheme = remember(accent, dark) {
        val a = Accent.derive(accent, dark)
        if (dark) darkColorScheme(
            primary = rgb(a.border),
            onPrimary = Color(0xFF1F1E1D),
            primaryContainer = rgb(a.selection),
            onPrimaryContainer = rgb(a.text),
            secondaryContainer = rgb(a.selection),
            onSecondaryContainer = rgb(a.text),
            background = Color(0xFF1F1E1D),
            onBackground = Color(0xFFE8E5DC),
            surface = Color(0xFF262624),
            onSurface = Color(0xFFE8E5DC),
            onSurfaceVariant = Color(0xFFB7B5A9),
            surfaceContainerLow = Color(0xFF2A2927),
            surfaceContainer = Color(0xFF2E2D2A),
            surfaceContainerHigh = Color(0xFF33322F),
            surfaceContainerHighest = Color(0xFF3A3936),
            surfaceVariant = Color(0xFF3A3936),
            outline = Color(0xFF7A776E),
            outlineVariant = Color(0xFF45433E),
        ) else lightColorScheme(
            primary = rgb(a.border),
            onPrimary = Color(0xFFFDFCF8),
            primaryContainer = rgb(a.bg),
            onPrimaryContainer = rgb(a.text),
            secondaryContainer = rgb(a.bg),
            onSecondaryContainer = rgb(a.text),
            background = Color(0xFFECE9DF),
            onBackground = Color(0xFF3D3929),
            surface = Color(0xFFFAF9F5),
            onSurface = Color(0xFF3D3929),
            onSurfaceVariant = Color(0xFF6B6A64),
            surfaceContainerLow = Color(0xFFF5F3EC),
            surfaceContainer = Color(0xFFF1EEE6),
            surfaceContainerHigh = Color(0xFFEDEAE1),
            surfaceContainerHighest = Color(0xFFE8E4DA),
            surfaceVariant = Color(0xFFE8E4DA),
            outline = Color(0xFFA8A598),
            outlineVariant = Color(0xFFD9D5CA),
        )
    }
    MaterialTheme(colorScheme = scheme, content = content)
}
