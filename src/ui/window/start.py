"""MainWindow's Start page: what the canvas shows while no page is open."""

from __future__ import annotations

from PySide6.QtCore import QPoint
from PySide6.QtGui import QKeySequence

from ...core.page_dates import edited_at
from ...core.page_export import build_export_scene, page_thumbnail
from ...ui.start_page import THUMB, StartAction, StartEntry, StartPage

_RECENT = 7  # the Continue card and two rows of three


class StartPageMixin:
    def _build_start_page(self) -> None:
        self._start_page = StartPage(self._view.viewport())
        self._start_page.hide()
        self._start_thumb_scene = None
        self._start_page.page_requested.connect(self._open_from_start)
        self._start_page.action_requested.connect(self._on_start_action)
        self._start_page.notebook_menu_requested.connect(self._open_start_notebook_menu)

    def _sync_start_page(self) -> None:
        """Show the Start page over the active canvas exactly when it has no page."""
        start = self._start_page
        viewport = self._view.viewport()
        if (
            self._scene.current_page is not None
            or self._center_stack.currentWidget() is not self._canvas_split
        ):
            start.hide()
            self._start_thumb_scene = None
            return
        if start.parent() is not viewport:
            start.setParent(viewport)
        start.setGeometry(viewport.rect())
        start.set_content(
            self._notebook.title,
            str(self.current_workspace_path or "") or None,
            self._start_entries(),
            self._start_actions(),
            self._render_start_thumb,
        )
        # Under the glass panels, which are its siblings on the viewport.
        start.lower()
        start.show()

    def _position_start_page(self) -> None:
        if self._start_page.isVisible():
            self._start_page.setGeometry(self._start_page.parentWidget().rect())

    def _start_entries(self) -> list[StartEntry]:
        pages = [
            (edited_at(page), section, page)
            for section in self._notebook.sections
            for page in section.pages
        ]
        pages.sort(key=lambda item: item[0], reverse=True)
        return [
            StartEntry(
                section.uid,
                page.uid,
                page.title or "Untitled",
                section.title,
                stamp,
                str(page.file_path or ""),
            )
            for stamp, section, page in pages[:_RECENT]
        ]

    def _start_actions(self) -> list[StartAction]:
        def keys(action_id: str) -> str:
            binding = self._shortcuts.binding(action_id)
            return QKeySequence(binding).toString(QKeySequence.SequenceFormat.NativeText)

        target = self._new_page_target()
        where = f"in {target.title}" if target is not None else "in a new section"
        return [
            StartAction("new_page", "New page", keys("new_page"), where),
            StartAction("find", "Search", keys("find")),
        ]

    def _render_start_thumb(self, entry: StartEntry, dark: bool):
        if not entry.file or not self.current_workspace_path:
            return None
        if self._start_thumb_scene is None:
            self._start_thumb_scene = build_export_scene(dark=dark, include_header=False)
        return page_thumbnail(
            self._start_thumb_scene, entry.file, str(self.current_workspace_path),
            THUMB, dark, self.devicePixelRatioF(),
        )

    def _open_from_start(self, section_uid: str, page_uid: str) -> None:
        section = self._notebook.find_section(section_uid)
        if section is not None and section.hidden:
            # A daily page: its section is not in the sidebar's tree to select.
            self._on_page_selected(section_uid, page_uid)
        else:
            self._sidebar.select_page(section_uid, page_uid)

    def _on_start_action(self, action_id: str) -> None:
        if action_id == "new_page":
            self._new_page_from_start()
        else:
            self._shortcuts.trigger(action_id)

    def _new_page_target(self):
        """The section a new page goes in: where you last wrote, else the first."""
        for entry in self._start_entries():
            section = self._notebook.find_section(entry.section_uid)
            if section is not None and not section.hidden:
                return section
        return next((s for s in self._notebook.sections if not s.hidden), None)

    def _new_page_from_start(self) -> None:
        target = self._new_page_target()
        if target is None:
            self._on_new_section()
            target = self._new_page_target()
            if target is None:
                return
        self._on_new_page(target.uid)

    def _open_start_notebook_menu(self, at: QPoint) -> None:
        self._sidebar.open_notebook_menu(at)
