"""MainWindow: the page map, in the sidebar and floating over the canvas."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QTimer
from PySide6.QtGui import QColor

from ...core.preferences import get_pref, set_pref
from ..page_map import CORNERS, FloatingPageMap, PageMapSource, PageMapWidget

PAGE_MAP_MODES = ("off", "sidebar", "auto", "always")

_CORNER_GAP = 8  # the floating card already keeps 10px of room for its shadow


class PageMapMixin:
    def _build_page_map(self) -> None:
        self._page_map_mode = "auto"
        self._page_map_source = PageMapSource(self)
        self._sidebar_map = PageMapWidget(self._page_map_source)
        self._sidebar.set_page_map(self._sidebar_map)
        self._floating_map = FloatingPageMap(self._page_map_source, self)
        self._floating_map.set_allowed(self._floating_map_allowed)
        self._floating_map.corner_chosen.connect(
            lambda corner: set_pref("page_map_corner", corner)
        )
        # A pinned map has to come back when whatever hid it goes away — a
        # card closing, a talk ending — and those have no single exit to hang
        # this on. Asking twice a second costs nothing.
        self._page_map_watch = QTimer(self)
        self._page_map_watch.setInterval(500)
        self._page_map_watch.timeout.connect(self._sync_page_map)
        self._apply_page_map_mode(str(get_pref("page_map")))

    def _on_page_map_mode_changed(self, mode: str) -> None:
        if mode not in PAGE_MAP_MODES:
            return
        set_pref("page_map", mode)
        self._apply_page_map_mode(mode)

    def _apply_page_map_mode(self, mode: str) -> None:
        self._page_map_mode = mode if mode in PAGE_MAP_MODES else "auto"
        pinned = self._page_map_mode == "always"
        self._floating_map.set_pinned(pinned)
        if pinned:
            self._page_map_watch.start()
        else:
            self._page_map_watch.stop()
        if self._settings_window is not None:
            self._settings_window.set_page_map_mode(self._page_map_mode)
        self._sync_page_map()

    def _floating_map_allowed(self) -> bool:
        return (
            self._page_map_mode in ("auto", "always")
            and not self._sidebar.isVisible()
            and self._scene.current_page is not None
            and self._center_stack.currentWidget() is self._canvas_split
            and not self._presentation.is_presenting()
            and not self._canvas_held()
        )

    def _sync_page_map(self) -> None:
        """Point the maps at the active canvas and show the ones that belong."""
        if getattr(self, "_page_map_source", None) is None:
            return  # a resize while the window is still being built
        self._page_map_source.set_view(self._view)
        self._sidebar_map.setVisible(
            self._page_map_mode != "off" and self._scene.current_page is not None
        )
        self._position_page_map()
        self._floating_map.sync()

    def _position_page_map(self) -> None:
        viewport = self._view.viewport()
        bounds = QRect(viewport.mapTo(self, QPoint()), viewport.size()).adjusted(
            _CORNER_GAP, _CORNER_GAP, -_CORNER_GAP, -_CORNER_GAP
        )
        corner = str(get_pref("page_map_corner"))
        if corner not in CORNERS:
            # Until it is put somewhere, on the sidebar's side: that is where
            # the map lives when the sidebar is out, so where the eye looks.
            corner = "br" if self._sidebar_side == "right" else "bl"
        self._floating_map.set_corner(bounds, corner)

    def _apply_page_map_theme(self, theme) -> None:
        card = QColor(theme.toolbar)
        card.setAlphaF(0.96)
        edge = QColor(theme.border)
        self._floating_map.set_theme(theme.dark, card, edge)
        self._sidebar_map.set_theme(theme.dark, QColor(theme.toolbar), edge)
