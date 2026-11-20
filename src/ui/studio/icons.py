"""The Studio's line icons, drawn from small SVG paths in the theme's colours.

Text glyphs (✦ ⤢ ✕ ↻) took whatever the font had, at whatever weight; these
are one stroke family, sharp at any screen scale.
"""

from __future__ import annotations

from functools import cache

from PySide6.QtCore import QByteArray, QRectF, QSize
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QAbstractButton

from ...core.hidpi import blank_pixmap

# 16-unit boxes, stroked in currentColor.
_PATHS = {
    "spark": '<path d="M8 1.6c.4 3.3 2 4.9 5.4 5.4-3.4.5-5 2.1-5.4 5.4-.4-3.3-2-4.9-5.4-5.4C6 6.5 7.6 4.9 8 1.6z" stroke-linejoin="round"/>',
    "new": '<path d="M8 2.7H4A1.3 1.3 0 0 0 2.7 4v8A1.3 1.3 0 0 0 4 13.3h8A1.3 1.3 0 0 0 13.3 12V8"/><path d="M11.7 2.5a1.25 1.25 0 0 1 1.8 1.8L8.4 9.4l-2.2.5.5-2.2z"/>',
    "expand": '<path d="M9.3 2.7h4v4M6.7 13.3h-4v-4M13.3 2.7 8.9 7.1M2.7 13.3l4.4-4.4"/>',
    "collapse": '<path d="M13.3 6.7h-4v-4M2.7 9.3h4v4M9.3 6.7l4.4-4.4M6.7 9.3l-4.4 4.4"/>',
    "close": '<path d="m4.3 4.3 7.4 7.4m0-7.4-7.4 7.4"/>',
    "copy": '<rect x="5.5" y="5.5" width="8" height="8" rx="1.5"/><path d="M10.5 5.5V4A1.5 1.5 0 0 0 9 2.5H4A1.5 1.5 0 0 0 2.5 4v5A1.5 1.5 0 0 0 4 10.5h1.5"/>',
    "insert": '<path d="M8 2.5v7M5 6.5l3 3 3-3M3 10.5v2a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1v-2"/>',
    "cards": '<rect x="2.5" y="4.5" width="9" height="9" rx="1.5"/><path d="M5.5 2.5h7a1 1 0 0 1 1 1v7"/>',
    "retry": '<path d="M13 8a5 5 0 1 1-1.5-3.6M13 2.5v3h-3"/>',
    "send": '<path d="M8 13V3M3.5 7.5 8 3l4.5 4.5"/>',
    "plus": '<path d="M8 3v10M3 8h10"/>',
    "chevron": '<path d="m4.5 6.3 3.5 3.5 3.5-3.5"/>',
    "right": '<path d="m6.3 4.5 3.5 3.5-3.5 3.5"/>',
    "out": '<path d="M6 3.5h6.5V10M12.5 3.5 4 12"/>',
    "tag": '<path d="M2.5 3.5v4.1l6.3 6.3 5.1-5.1-6.3-6.3H3.5a1 1 0 0 0-1 1z" stroke-linejoin="round"/><circle cx="5.5" cy="5.5" r="1" fill="currentColor" stroke="none"/>',
    "more": '<circle cx="3.5" cy="8" r="1.2" fill="currentColor" stroke="none"/><circle cx="8" cy="8" r="1.2" fill="currentColor" stroke="none"/><circle cx="12.5" cy="8" r="1.2" fill="currentColor" stroke="none"/>',
    # The starter tiles
    "summarize": '<path d="M3 4h10M3 7h10M3 10h6M3 13h4"/>',
    "explain": '<path d="M6 12.5h4M6.5 14.5h3M8 1.8a4.2 4.2 0 0 0-2.6 7.5c.4.3.6.8.6 1.3v.4h4v-.4c0-.5.2-1 .6-1.3A4.2 4.2 0 0 0 8 1.8z"/>',
    "flashcards": '<rect x="2.5" y="4.5" width="9" height="9" rx="1.5"/><path d="M5.5 2.5h7a1 1 0 0 1 1 1v7"/>',
    "quiz": '<circle cx="8" cy="8" r="5.8"/><path d="m5.6 8.2 1.7 1.7 3.2-3.4"/>',
    "terms": '<path d="M2.5 3.5v4.1l6.3 6.3 5.1-5.1-6.3-6.3H3.5a1 1 0 0 0-1 1z" stroke-linejoin="round"/><circle cx="5.5" cy="5.5" r="1" fill="currentColor" stroke="none"/>',
    "check": '<circle cx="7" cy="7" r="4.5"/><path d="m10.4 10.4 3.4 3.4"/>',
    "stop": '<rect x="4.5" y="4.5" width="7" height="7" rx="1.5" fill="currentColor" stroke="none"/>',
}


@cache
def pixmap(name: str, color: str, size: int = 16, width: float = 1.5) -> QPixmap:
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="none" '
        f'stroke="{color}" stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round" '
        f'color="{color}">{_PATHS[name].replace("currentColor", color)}</svg>'
    )
    out = blank_pixmap(size)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(QByteArray(svg.encode())).render(painter, QRectF(0, 0, size, size))
    painter.end()
    return out


def icon(name: str, color: str, size: int = 16, width: float = 1.5) -> QIcon:
    return QIcon(pixmap(name, color, size, width))


def tone_color(theme, tone: str = "") -> str:
    """muted (the default), "accent", "ink" (the text colour), or "on_accent"
    (what sits on a solid accent button)."""
    if tone == "accent":
        return theme.accent
    if tone == "ink":
        return theme.text
    if tone == "on_accent":
        return theme.window if theme.dark else "#ffffff"
    return theme.muted


def put(button: QAbstractButton, name: str, theme, tone: str = "", size: int = 16, width: float = 1.5) -> None:
    button.setIcon(icon(name, tone_color(theme, tone), size, width))
    button.setIconSize(QSize(size, size))
    button.setProperty("studio_icon", f"{name}|{tone}|{size}|{width}")


def recolor(root, theme) -> None:
    """Redraw every icon put() set under *root*, for a new theme."""
    for button in root.findChildren(QAbstractButton):
        spec = button.property("studio_icon")
        if spec:
            name, tone, size, width = str(spec).split("|")
            button.setIcon(icon(name, tone_color(theme, tone), int(size), float(width)))
