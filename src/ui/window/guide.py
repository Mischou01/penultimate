"""MainWindow's part in onboarding: the Guide (F1), and hints from the second
launch on. The first launch opens on the example pages (window/examples.py).

Copy is in ui/guide_content.py, the hint rules in ui/hints.py, the record of
what has been used in core/feature_use.py.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QGuiApplication

from ...core import feature_use
from ...core.canvas_scene import CanvasScene
from ...core.preferences import get_pref
from ...core.tools import HighlighterTool, PartialEraserTool, SelectTool, ToolType
from ..guide_practice import EXERCISES
from ..pointer_ring import PointerRing

# Try it picks up a tool for these, and a tool needs a page in front of it.
_ON_A_PAGE = frozenset({
    "shape_snap", "partial_eraser", "fill", "equations", "calculations",
    "tables", "table_numbers", "equation_colour", "spellcheck", "pdf_text",
    "pdf_highlight", "split_view", "frames", "present", "rehearse", "ruler",
    "files_links", "matrices", "links_tags", "write_on_pdf",
})
# Pointed at in the toolbar: there is nothing to open, it is done right there.
_POINTED_AT = {"figures": "toolbar.insert", "undo_list": "toolbar.undo", "tool_order": "toolbar.tools"}
_POINT_MS = 7000


class GuideMixin:
    # ── What Try it does ─────────────────────────────────────────────

    def _guide_actions(self) -> dict[str, Callable[[], None]]:
        """Try it, per feature: pick up the tool or open the place it lives.
        A feature missing here has no button: there is nothing to open."""
        tool = lambda kind: lambda: self._switch_tool(kind)  # noqa: E731
        settings = lambda page: lambda: self._open_settings_window(page)  # noqa: E731

        def sidebar() -> None:
            if not self._sidebar.isVisible():
                self._set_sidebar_visible(True, animate=True)

        # Each one sets the mode its card names, or Try it would hand over
        # a tool that does something else.
        def shape_snap() -> None:
            if self._stroke_recognition_mode == "off":
                self._on_stroke_recognition_mode_changed("auto")
            self._switch_tool(ToolType.PEN)

        def partial_eraser() -> None:
            if self._eraser_mode != "partial":
                self._on_eraser_mode_changed("partial")
            self._switch_tool(ToolType.ERASER)

        def pdf_text() -> None:
            if self._select_style != "text":
                self._on_select_style_changed("text")
            self._switch_tool(ToolType.SELECT)

        def pdf_highlight() -> None:
            if not self._highlighter_snap:
                self._on_highlighter_snap_changed(True)
            self._switch_tool(ToolType.HIGHLIGHTER)

        return {
            "shape_snap": shape_snap,
            "partial_eraser": partial_eraser,
            "fill": tool(ToolType.SELECT),
            "ruler": self._toolbar.show_ruler,
            "pen_buttons": settings("writing"),
            **{uid: (lambda u=uid: self._point_in_toolbar(u)) for uid in _POINTED_AT},
            "equations": tool(ToolType.TEXT),
            "matrices": tool(ToolType.TEXT),
            "links_tags": tool(ToolType.TEXT),
            "write_on_pdf": tool(ToolType.PEN),
            "calculations": tool(ToolType.TEXT),
            "tables": tool(ToolType.TEXT),
            "table_numbers": tool(ToolType.TEXT),
            "equation_colour": tool(ToolType.TEXT),
            "spellcheck": tool(ToolType.TEXT),
            "sidebar": sidebar,
            "nest_sections": sidebar,
            "templates": self._open_templates,
            "command_palette": self._open_command_palette,
            "split_view": self._toggle_split_view,
            "graph_view": self._open_graph_view,
            "page_history": self._open_current_page_history,
            "files_links": self._open_contents_panel,
            "start_page": self._go_to_start_page,
            "todos": self._go_to_start_page,
            "search": self._open_search,
            "pdf_text": pdf_text,
            "pdf_highlight": pdf_highlight,
            "frames": self._open_presentation_panel,
            "present": self._open_presentation_panel,
            "rehearse": self._open_presentation_panel,
            "sync": settings("saving"),
            "publish": settings("saving"),
            "export": self._export_pdf,
            "import": self._on_import_notes,
            "plotter": self._open_graph_plotter,
            "ai_studio": settings("ai"),
            "year_in_ink": self._open_year_in_ink,
            "guide": self._open_guide,
        }

    def _guide_try(self, uid: str) -> None:
        action = self._guide_actions().get(uid)
        if self._guide_panel is not None and self._guide_panel.is_open():
            self._guide_panel.close_animated()
        if uid in _ON_A_PAGE and self._scene.current_page is None:
            # A tool needs paper: leave the Start page for the last page written on.
            entry = next(iter(self._start_entries()), None)
            if entry is not None:
                self._open_from_start(entry.section_uid, entry.page_uid)
        # After the panel's close has been asked for, so a surface the action
        # opens is not closed with it.
        if action is not None:
            QTimer.singleShot(0, action)

    def _point_in_toolbar(self, uid: str) -> None:
        """Ring the control *uid* is about, for a few seconds."""

        def target() -> QRect | None:
            found = self._toolbar.hint_targets()[_POINTED_AT[uid]]
            if callable(found):
                shown = found()
                found = shown[0] if shown else None
            if found is None or not found.isVisible() or self._open_overlays():
                return None
            return QRect(found.mapTo(self, QPoint(0, 0)), found.size())

        ring = PointerRing(self, target)
        ring.set_colour(self._theme.accent)
        ring.start()
        QTimer.singleShot(_POINT_MS, ring, ring.stop)
        QTimer.singleShot(_POINT_MS + 100, ring, ring.deleteLater)

    def _try_from_hint(self, uid: str) -> None:
        """A hint's Try it: what can be practised opens in the Guide."""
        if uid in EXERCISES:
            self._open_guide(uid)
        else:
            self._guide_try(uid)

    def _practice_tool(self, kind: str, scene: CanvasScene):
        """A tool for the Guide's canvas, in the mode the feature is about
        whatever the toolbar's is set to."""
        if kind == "partial":
            return PartialEraserTool(scene, radius=self._eraser_radius)
        if kind in ("select", "pdf_text"):
            return SelectTool(scene, select_style="text" if kind == "pdf_text" else "lasso")
        if kind == "highlighter":
            return HighlighterTool(scene, self._highlighter_color, self._highlighter_width, snap_to_text=True)
        tool = self._make_tool(ToolType.TEXT if kind == "text" else ToolType.PEN, scene)
        if kind == "pen":
            tool.shape_recognition_mode = "auto"
        return tool

    # ── The Guide ────────────────────────────────────────────────────

    def _open_guide(self, uid: str = "") -> None:
        self._hide_settings_popup()
        if self._settings_window is not None and self._settings_window.is_open():
            self._settings_window.close_animated()
        self._show_canvas()
        if self._guide_panel is None:
            from ...updater import installed_version
            from ..guide_panel import GuidePanel

            panel = GuidePanel(
                installed_version(), set(self._guide_actions()), self._view.viewport(),
                make_tool=self._practice_tool, setup_canvas=self._dress_canvas,
                binding=self._shortcuts.binding,
            )
            panel.hide()
            panel.closed.connect(self._on_guide_closed)
            panel.try_requested.connect(self._guide_try)
            self._guide_panel = panel
        self._guide_panel.set_theme(self._theme)
        self._examples_guide_opened()
        if uid:
            self._guide_panel.show_feature(uid)
        self._present_overlay(self._guide_panel, self._position_guide_panel)

    def _position_guide_panel(self) -> None:
        panel = self._guide_panel
        if panel is None or not panel.isVisible():
            return
        viewport = panel.parentWidget()
        width = max(520, min(panel.CARD_W, viewport.width() - 48))
        self._center_card(panel, 420, height=min(panel.CARD_H, viewport.height() - 48), width=width)

    def _on_guide_closed(self) -> None:
        self._release_overlay_filter()
        self._return_focus_to_canvas()
        self._examples_guide_closed()

    # ── Hints ────────────────────────────────────────────────────────

    def _ensure_hints(self):
        if self._hints is None:
            from ..hints import HintEngine

            def resolve(key: str):
                targets = {**self._toolbar.hint_targets(), **self._sidebar.hint_targets()}
                return targets.get(key)

            self._hints = HintEngine(
                self,
                resolve=resolve,
                busy=self._hint_busy,
                notebook=lambda: self._notebook,
                try_it=self._try_from_hint,
                session=int(get_pref("sessions_started")),
                binding=self._shortcuts.binding,
            )
            self._hints.set_theme(self._theme)
            QGuiApplication.instance().screenAdded.connect(self._on_screen_added)
        return self._hints

    def _on_screen_added(self, _screen) -> None:
        page = self._scene.current_page
        if page is not None and getattr(page, "frames", None):
            feature_use.note("second_screen")

    def _hint_busy(self) -> bool:
        """Anything a hint would interrupt or land on top of."""
        if QGuiApplication.mouseButtons() != Qt.MouseButton.NoButton:
            return True
        if self._scene.current_page is None or self._scene.is_text_editing_active():
            return True
        if self._pointing or self._welcome is not None or self._spotlight is not None:
            return True
        if self._presentation.is_presenting() or self._open_overlays():
            return True
        for panel in (self._settings_window, self._presentation_panel):
            if panel is not None and panel.isVisible():
                return True
        if self._center_stack.currentWidget() is not self._canvas_split:
            return True
        recap = self._recap
        return recap is not None and recap.is_open()

    def _relayout_guide(self) -> None:
        if self._hints is not None:
            self._hints.relayout()
        if self._welcome is not None:
            self._welcome.setGeometry(self.rect())
        if self._spotlight is not None:
            self._spotlight.relayout()

    def _theme_guide(self, theme) -> None:
        for surface in (self._guide_panel, self._hints):
            if surface is not None:
                surface.set_theme(theme)
        for cover in (self._welcome, self._spotlight):
            if cover is not None:
                cover.set_theme(theme)
        for ring in (self._ring, self._menu_ring):
            if ring is not None:
                ring.set_colour(theme.accent)
