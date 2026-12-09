"""MainWindow's full-window tool pages: the link graph and the graph plotter.

Each is built on first use and swapped into the centre stack in place of the
canvas, under a floating island that leads back to the notes. The plotter can
drop its plot onto a page, chosen here.
"""

from __future__ import annotations

from ...core import feature_use

import contextlib

from PySide6.QtCore import QPoint, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap, QRegion
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...core import motion
from ...core.glass_dialog import glass_choose, glass_info
from ...core.island import paint_island
from ...core.preferences import set_pref
from ...core.morph_overlay import finish_running


class ToolHeader(QWidget):
    """The 'back to notes' strip above an embedded tool (graph, plotter).

    Drawn as one floating island hugging its own contents, the way the toolbar
    and the sidebar are: a full-width bar with a hairline under it reads as
    another program's chrome dropped into the window, and the tools already
    open into the same window background the island floats on.
    """

    PAD = 8  # room around the island for the shadow it sheds
    RADIUS = 15.0

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.setObjectName("embeddedToolHeader")
        self._island_tint = QColor(250, 249, 245)
        self._island_dark = False

        outer = QHBoxLayout(self)
        outer.setContentsMargins(2, 0, 2, 0)
        outer.setSpacing(0)

        chrome = QWidget(self)
        chrome.setObjectName("embeddedToolChrome")
        self._chrome = chrome
        row = QHBoxLayout(chrome)
        row.setContentsMargins(self.PAD + 4, self.PAD + 4, self.PAD + 12, self.PAD + 4)
        row.setSpacing(10)

        self.back = QPushButton("←  Notes", chrome)
        self.back.setObjectName("embeddedToolBack")
        self.back.setCursor(Qt.CursorShape.PointingHandCursor)
        row.addWidget(self.back)

        separator = QFrame(chrome)
        separator.setObjectName("embeddedToolSep")
        separator.setFixedSize(1, 16)
        row.addWidget(separator)

        label = QLabel(title, chrome)
        label.setObjectName("embeddedToolTitle")
        row.addWidget(label)

        outer.addWidget(chrome)
        outer.addStretch(1)

    def set_island_theme(self, tint: QColor, dark: bool) -> None:
        self._island_tint = QColor(tint)
        self._island_dark = dark
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        rect = QRectF(self._chrome.geometry()).adjusted(
            self.PAD + 0.5, self.PAD + 0.5, -self.PAD - 0.5, -self.PAD - 0.5
        )
        paint_island(p, rect, self._island_tint, self._island_dark, self.RADIUS)
        p.end()


class ToolPagesMixin:
    def _make_tool_page(self, widget: QWidget, title: str) -> QWidget:
        """Wrap an embedded tool in a page with a floating 'back to notes' island."""
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        header = ToolHeader(title)
        header.back.clicked.connect(self._show_canvas)
        header.set_island_theme(QColor(self._theme.toolbar), self._theme.dark)
        self._tool_headers.append(header)
        lay.addWidget(header)
        lay.addWidget(widget, 1)
        return page

    def _open_graph_view(self) -> None:
        feature_use.mark("graph_view")
        self._dismiss_settings()
        if self._graph_window is None:
            from ...ui.graph_view import GraphWindow

            self._graph_window = GraphWindow()
            self._graph_window.request_navigation.connect(
                self._on_graph_navigation_requested
            )
            self._graph_view_page = self._make_tool_page(
                self._graph_window, "Notebook Graph"
            )
            self._center_stack.addWidget(self._graph_view_page)

        self._graph_window.set_theme(self._theme)
        self._graph_window.build_graph(self._notebook, self.current_workspace_path or "")
        before = self._center_snapshot()
        self._center_stack.setCurrentWidget(self._graph_view_page)
        self._play_center_transition(before, opening=True)

    def _center_snapshot(self) -> QPixmap | None:
        """What the centre shows now, if a tool page is about to replace it
        (or be replaced) on screen; None when there is nothing to animate."""
        finish_running(self, "_center_transition")
        if not self.isVisible() or motion.factor() <= 0.0:
            return None
        return self._center_grab()

    def _center_grab(self) -> QPixmap:
        # The window's stylesheet paints the background a tool page leaves
        # see-through; grab() fills it with the palette colour instead (light
        # on most desktops), which flashed over a dark theme.
        stack = self._center_stack
        dpr = stack.devicePixelRatioF()
        picture = QPixmap(round(stack.width() * dpr), round(stack.height() * dpr))
        picture.setDevicePixelRatio(dpr)
        picture.fill(QColor(self._theme.window))
        stack.render(picture, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
        return picture

    def _play_center_transition(self, before: QPixmap | None, *, opening: bool) -> None:
        """A tool page grows in from just under full size over what was there,
        and shrinks back away from the notes the same way."""
        if before is None:
            return
        from ...core.morph_overlay import Layer, MorphOverlay

        stack = self._center_stack
        if stack.currentWidget().layout() is not None:
            stack.currentWidget().layout().activate()
        after = self._center_grab()
        full = QRectF(stack.geometry())
        inset = full.adjusted(
            full.width() * 0.01, full.height() * 0.01, -full.width() * 0.01, -full.height() * 0.01
        )

        def done() -> None:
            self._center_transition = None

        overlay = MorphOverlay(self._central, stack.geometry(), response=0.34, on_done=done)
        if opening:
            overlay.add(Layer(before, full, full))
            overlay.add(Layer(after, inset, full, (0.0, 1.0), (0.0, 0.7)))
        else:
            overlay.add(Layer(after, full, full))
            overlay.add(Layer(before, full, inset, (1.0, 0.0), (0.0, 0.6)))
        self._center_transition = overlay
        overlay.start()

    def _on_graph_navigation_requested(self, section_uid: str, page_uid: str) -> None:
        self._sidebar.select_page(section_uid, page_uid)
        self._show_canvas()

    def _open_graph_plotter(self) -> None:
        feature_use.mark("plotter")
        self._dismiss_settings()
        if self._graph_plotter is None:
            from ...ui.graph_plotter import GraphPlotterWindow

            self._graph_plotter = GraphPlotterWindow()
            self._graph_plotter.setMinimumSize(0, 0)  # don't constrain the main window
            self._graph_plotter.insert_image_requested.connect(
                self._on_plot_insert_requested
            )
            self._plotter_page = self._make_tool_page(
                self._graph_plotter, "Graph Plotter"
            )
            self._center_stack.addWidget(self._plotter_page)

        self._graph_plotter.set_theme(self._theme)
        before = self._center_snapshot()
        self._center_stack.setCurrentWidget(self._plotter_page)
        self._play_center_transition(before, opening=True)

    def _plot_table(self, data) -> None:
        self._open_graph_plotter()
        self._graph_plotter.show_table_data(data)

    def _on_plot_insert_requested(self, path: str) -> None:
        import os

        target = self._pick_insert_target_page()
        if target is None:
            with contextlib.suppress(OSError):
                os.unlink(path)
            return
        try:
            self._sidebar.select_page(*target)
            if self._scene.current_page is None:
                glass_info(self, "Insert Plot", "Could not open the selected page.")
                return
            self._insert_media_file("image", path)
            self._show_canvas()
        finally:
            with contextlib.suppress(OSError):
                os.unlink(path)

    def _pick_insert_target_page(self) -> tuple[str, str] | None:
        """Ask which page to insert into. Graph/plotter windows aren't pages,
        so they never appear as targets."""
        entries = self._navigation.page_choices()  # label, section_uid, page_uid
        if not entries:
            glass_info(
                self, "Insert Plot", "Create a page first to insert the plot into."
            )
            return None

        current = self._scene.current_page
        default_index = 0
        if current is not None:
            location = self._workspace.locate_page(current.uid)
            if location is not None:
                for index, entry in enumerate(entries):
                    if (entry[1], entry[2]) == location:
                        default_index = index
                        break

        return glass_choose(
            self,
            "Insert Plot",
            "Insert into page:",
            [
                (label, (section_uid, page_uid))
                for label, section_uid, page_uid in entries
            ],
            default=default_index,
        )

    def _on_plots_3d_toggled(self, enabled: bool) -> None:
        self._plots_3d_enabled = bool(enabled)
        set_pref("experimental_3d_plots", self._plots_3d_enabled)
        # The plotter reads the preference when it opens, but one already open
        # would go on offering a plot type that has just been switched off.
        if self._graph_plotter is not None:
            self._graph_plotter.set_experimental_3d(self._plots_3d_enabled)
