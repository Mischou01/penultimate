"""A QMenu that actually looks rounded.

A plain ``QMenu`` styled with ``border-radius`` in its stylesheet still paints
an opaque rectangular window background. The corners *outside* the rounded
border keep the menu's background colour, which reads as a faint square outline
around the popup — most visible over a light page.

The fix is ``WA_TranslucentBackground``: the corners become genuinely
transparent and the compositor antialiases the rounded border (set by QSS)
smoothly — the same approach the settings popup uses. We deliberately do **not**
clip with a window mask: a mask is 1-bit, so it can only cut at hard pixel
boundaries and re-introduces stair-stepped, jagged corners.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QMenu, QWidget


class RoundedMenu(QMenu):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # Must be set before the native window is created (i.e. pre-show) for
        # the translucency to take effect.
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)


def add_rounded_submenu(parent: QMenu, title: str) -> RoundedMenu:
    """Like ``parent.addMenu(title)`` but the submenu is a :class:`RoundedMenu`.

    ``QMenu.addMenu(title)`` returns a plain ``QMenu``, which would keep the
    square-cornered background; this returns a rounded one instead.
    """
    sub = RoundedMenu(parent)
    sub.setTitle(title)
    parent.addMenu(sub)
    return sub
