"""MainWindow's part in the first launch: the welcome after setup, the example
pages a new notebook opens on with their labels, and the ring that leads from
them to the Guide and to the user's own page.

The pages are made in io/example_pages, the labels in core/example_tips.
"""

from __future__ import annotations

import time
from dataclasses import replace

from PySide6.QtCore import QRect, QTimer

from ...core import example_tips, feature_use, motion
from ...core.preferences import add_to_pref_set, get_pref
from ...core.tools import ToolType
from ..pointer_ring import PointerRing
from ..welcome import WelcomeView

_TOOLS = {
    "write": ToolType.PEN,
    "type": ToolType.TEXT,
    "shape": ToolType.PEN,
    "rub": ToolType.ERASER,
    "sum": ToolType.TEXT,
    "formula": ToolType.TEXT,
    "latex": ToolType.TEXT,
    "link": ToolType.TEXT,
    "picture": ToolType.SELECT,
}
_SIDEBAR_FITS = 1100  # px: a window this wide shows it beside a page's column


class ExamplesMixin:
    def _init_examples(self) -> None:
        self._tips = example_tips.load()
        self._pointing = ""  # what the ring is around: "undo", "menu", "own", "add" or nothing
        self._welcome: WelcomeView | None = None
        self._last_example_edit = self._welcome_over_at = 0.0
        self._ring: PointerRing | None = None
        self._menu_ring: PointerRing | None = None
        # The page is read once the edit has settled, not on every sample of it.
        self._tips_timer = QTimer(self)
        self._tips_timer.setSingleShot(True)
        self._tips_timer.setInterval(250)
        self._tips_timer.timeout.connect(self._check_tips)
        stop_listening = feature_use.listen(self._on_formula_used)
        self.destroyed.connect(lambda: stop_listening())

    # ── The welcome ──────────────────────────────────────────────────

    def _cover_for_welcome(self) -> None:
        """Before the window is first shown, so it opens empty."""
        if motion.factor() <= 0.0:
            return
        self._welcome = WelcomeView(self, "Your notebook is ready")
        self._welcome.set_theme(self._theme)
        self._welcome.setGeometry(self.rect())
        self._welcome.finished.connect(self._on_welcome_over)

    def _on_welcome_over(self) -> None:
        self._welcome.deleteLater()
        self._welcome = None
        self._welcome_over_at = time.monotonic()
        self._view.setFocus()

    # ── The labels ───────────────────────────────────────────────────

    def _wire_examples(self, pane) -> None:
        scene = pane.scene
        scene.page_loaded.connect(lambda p=pane: self._on_examples_page_loaded(p))
        scene.tip_pressed.connect(self._on_tip_pressed)
        for signal in (
            scene.stroke_added, scene.media_changed, scene.content_changed,
            scene.undo_availability_changed,
        ):
            signal.connect(self._note_example_edit)

    def _note_example_edit(self) -> None:
        self._last_example_edit = time.monotonic()
        if self._tips:
            self._tips_timer.start()

    def _tip(self, kind: str) -> example_tips.Tip | None:
        return next((tip for tip in self._tips if tip.kind == kind), None)

    def _set_tips(self, tips: list[example_tips.Tip]) -> None:
        if tips != self._tips:
            self._tips = tips
            example_tips.save(tips)
        for pane in self._panes:
            page = pane.scene.current_page
            if page is not None:
                pane.scene.show_tips([tip for tip in tips if tip.page == page.uid])

    def _drop_tip(self, kind: str) -> None:
        self._set_tips([tip for tip in self._tips if tip.kind != kind])

    def _check_tips(self) -> None:
        """Take away the label of anything the open pages show as done."""
        tips = self._tips
        for pane in self._panes:
            page = pane.scene.current_page
            if page is None or not any(tip.page == page.uid for tip in tips):
                continue
            pane.scene.sync_text_items_to_model()
            looked = [example_tips.after(t, page) if t.page == page.uid else t for t in tips]
            tips = [tip for tip in looked if tip is not None]
        self._set_tips(tips)
        if self._pointing in ("undo", "add") and self._tip(self._pointing) is None:
            self._point_at("")
        self._look_for_guide_tip()

    def _on_formula_used(self, event: str, _value: object) -> None:
        """The formula was opened, then its LaTeX: neither is seen on the page."""
        if event not in ("formula_opened", "formula_as_latex"):
            return
        tip = self._tip("formula") or self._tip("latex")
        page = self._scene.current_page
        if tip is None or page is None or page.uid != tip.page:
            return
        if event == "formula_as_latex":
            self._drop_tip(tip.kind)
        elif tip.kind == "formula":
            self._set_tips([replace(t, kind="latex") if t is tip else t for t in self._tips])

    def _on_examples_page_loaded(self, pane) -> None:
        if not self._tips:
            return
        page = pane.scene.current_page
        uid = page.uid if page is not None else ""
        lines = self._tip("lines")
        if lines is not None and uid != lines.page:
            self._drop_tip("lines")  # nothing to do for it, so it has been read
        own = self._tip("add")
        if own is not None and uid == own.page:
            self._drop_tip("own")
            if self._pointing == "own":
                self._point_at("add")
        elif self._pointing in ("undo", "menu", "add"):
            self._point_at("")
        self._set_tips(self._tips)

    def _on_tip_pressed(self, kind: str) -> None:
        if kind in _TOOLS:
            self._switch_tool(_TOOLS[kind])
        elif kind == "lines":
            self._drop_tip("lines")
            self._open_settings_window()
            self._settings_window.point_at("canvas", "Alignment guides")
        else:
            self._point_at("menu" if kind == "guide" else kind)

    # ── The ring ─────────────────────────────────────────────────────

    def _look_for_guide_tip(self) -> None:
        """Start the ring once the reader is down at the Guide's label, or has
        done the rest of its page where all of it is on screen at once."""
        guide = self._tip("guide")
        if self._pointing or guide is None:
            return
        rect = self._scene.tip_rect("guide")
        if rect is None:
            return
        scrolled = self._view.mapToScene(0, 0).y() > 100.0
        if not scrolled and any(t.page == guide.page and t.kind in _TOOLS for t in self._tips):
            return
        at = self._view.mapFromScene(rect.center())
        if self._view.viewport().rect().contains(at):
            self._point_at("menu")

    def _point_at(self, what: str) -> None:
        self._pointing = what
        if not what:
            for ring in (self._ring, self._menu_ring):
                if ring is not None:
                    ring.stop()
            return
        if what in ("own", "add"):
            if not self._sidebar.isVisible():
                self._set_sidebar_visible(True, persist=False, animate=True)
            own = self._tip("add")
            if own is not None:
                self._sidebar.reveal_page(own.page)
        if self._ring is None:
            self._ring = PointerRing(self, self._ring_target)
        self._ring.set_colour(self._theme.accent)
        self._ring.start()

    def _ring_target(self) -> QRect | None:
        popup = self._settings_popup
        if self._welcome is not None or self._open_overlays():
            return None
        if popup is not None and popup.isVisible():
            return None
        settings = self._settings_window
        if settings is not None and settings.isVisible():
            return None
        if self._pointing == "own":
            own = self._tip("add")
            row = self._sidebar.page_row_rect(own.page) if own is not None else None
            if row is None or not self._sidebar.isVisible():
                return None
            return QRect(self._sidebar.mapTo(self, row.topLeft()), row.size())
        if self._pointing == "undo":
            # The ⋯ button stands in for it on a narrow toolbar.
            shown = self._toolbar.hint_targets()["toolbar.undo"]()
            if not shown:
                return None
            button = shown[0]
        elif self._pointing == "menu":
            button = self._toolbar.hint_targets()["toolbar.settings"]
        else:
            button = self._sidebar.hint_targets()["sidebar.add_page"]
        if not button.isVisible():
            return None
        return QRect(button.mapTo(self, button.rect().topLeft()), button.size())

    def _ring_in_menu(self, popup) -> None:
        """The menu is up: the ring goes on to Guide… inside it."""
        if self._pointing != "menu":
            if self._menu_ring is not None:
                self._menu_ring.stop()
            return
        if self._menu_ring is None:
            button = popup.guide_button
            self._menu_ring = PointerRing(
                popup, lambda: QRect(button.mapTo(popup, button.rect().topLeft()), button.size())
            )
        self._menu_ring.set_colour(self._theme.accent)
        self._menu_ring.start()

    def _examples_guide_opened(self) -> None:
        if self._tip("guide") is not None:
            self._drop_tip("guide")
            self._point_at("")

    def _examples_guide_closed(self) -> None:
        own, page = self._tip("own"), self._scene.current_page
        if own is not None and page is not None and page.uid == own.page:
            self._point_at("own")

    def _examples_page_added(self, section) -> None:
        own = self._tip("add")
        if own is not None and any(page.uid == own.page for page in section.pages):
            self._drop_tip("add")
            self._point_at("")

    # ── Opening and adding them ──────────────────────────────────────

    def _open_example_pages(self) -> bool:
        """The first of them, with the pen in hand. False if there are none."""
        where = self._workspace.locate_page(self._tips[0].page) if self._tips else None
        if where is None:
            return False
        # For this launch only, and where it doesn't lie over the page's text.
        if self.width() >= _SIDEBAR_FITS:
            self._set_sidebar_visible(True, persist=False)
        self._sidebar.select_page(*where)
        self._switch_tool(ToolType.PEN)
        return True

    def _add_example_pages(self) -> None:
        """Settings ▸ Example pages: the two of them again, in this notebook."""
        from ...io.example_pages import add_example_pages
        from ...io.file_io import save_page, save_workspace_metadata_checkpoint

        if self._settings_window is not None and self._settings_window.is_open():
            self._settings_window.close_animated()
        tips, sections = add_example_pages(
            self._notebook, pen=get_pref("writes_with") != "mouse"
        )
        for section in sections:
            add_to_pref_set("example_sections", section.uid)
        if self.current_workspace_path:
            save_workspace_metadata_checkpoint(self.current_workspace_path, self._notebook)
            for section in sections:
                for page in section.pages:
                    save_page(self.current_workspace_path, section.title, page, section.uid)
        self._point_at("")
        self._set_tips(tips)
        self._sidebar.refresh()
        self._open_example_pages()
