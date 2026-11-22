package org.penultimate.app.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

// The desktop's warm palette (core/theme.py, core/accent.py): no blue, no harsh white or black.
private val Light = lightColorScheme(
    primary = Color(0xFFC96442),
    onPrimary = Color(0xFFFDFCF8),
    background = Color(0xFFECE9DF),
    onBackground = Color(0xFF3D3929),
    surface = Color(0xFFFAF9F5),
    onSurface = Color(0xFF3D3929),
    onSurfaceVariant = Color(0xFF6B6A64),
)

private val Dark = darkColorScheme(
    primary = Color(0xFFD97757),
    onPrimary = Color(0xFF1F1E1D),
    background = Color(0xFF1F1E1D),
    onBackground = Color(0xFFE8E5DC),
    surface = Color(0xFF262624),
    onSurface = Color(0xFFE8E5DC),
    onSurfaceVariant = Color(0xFFB7B5A9),
)

@Composable
fun PenultimateTheme(dark: Boolean = isSystemInDarkTheme(), content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = if (dark) Dark else Light, content = content)
}
