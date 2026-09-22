"""MainWindow's finders: the command palette and notebook search.

The palette (Ctrl+K) lists every command in the shortcut registry plus a few
extras. Search (Ctrl+F) runs through SearchController
(core/search_controller.py) over typed text and, when handwriting search is on,
ink.
"""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QRectF, QTimer

from ..command_palette import Command, CommandPalette, key_note


class FindersMixin:
    def _palette_extras(self) -> dict[str, tuple[str, str, Callable[[], None]]]:
        """The things worth reaching by name that have no shortcut of their own.

        Kept small on purpose: everything in the shortcut registry is already
        in the palette, so this is only for doors that are otherwise behind a
        menu — id → (label, the dim right-hand note, what it does).
        """
        return {
            "shortcuts": ("Keyboard shortcuts", "Settings", self._open_shortcuts_dialog),
            "trash": ("Trash", "Notebook", self._open_trash_panel),
            "history": ("Page history", "Notebook", self._open_current_page_history),
            "snapshot": ("Snapshot the notebook now", "Notebook", self._on_snapshot_now),
            "publish": ("Publish to the web", "Notebook", self._publish_to_web),
            "export_copy": ("Export a copy of the notebook", "Notebook", self._export_workspace_copy),
            "import": ("Import notes from another app", "Notebook", self._on_import_notes),
            "year_in_ink": ("Your year in ink", "Notebook", self._open_year_in_ink),
            "tour": ("Take the guided tour", "Help", lambda: self.start_tour_chapter("core")),
        }

    def _palette_commands(self) -> list[Command]:
        """Everything the palette can offer, in the order the registry spells it.

        That order is what an empty field shows, family by family — the palette
        groups them out of this list, so a row filed under a family it does not
        sit next to here still lands with its own kind.

        Things to do, and nothing else: no pages. The sidebar and Ctrl+F are
        both better at finding one, and in a notebook of any size the pages
        outnumber the commands badly enough to bury them.
        """
        from ...ui.settings_window import CATEGORIES

        commands: list[Command] = []
        for definition in self._shortcuts.definitions():
            if definition.id == "command_palette":
                continue  # you are looking at it
            if not self._shortcuts.is_available(definition.id):
                continue  # the feature it belongs to is switched off
            commands.append(
                Command(
                    "command",
                    definition.id,
                    definition.label,
                    key_note(self._shortcuts.binding(definition.id)),
                    (definition.category,),
                    definition.id,
                    definition.category,
                )
            )

        commands += [
            Command("action", uid, label, note, (), uid, note)
            for uid, (label, note, _run) in self._palette_extras().items()
        ]
        commands += [
            Command(
                "settings",
                uid,
                f"Settings: {label}",
                "settings",
                ("preferences",),
                uid,
                "settings",
            )
            for uid, label in CATEGORIES
        ]
        return commands

    def _open_command_palette(self) -> None:
        if self._scene.is_text_editing_active():
            self._scene.finalize_active_text_item()
        self._dismiss_settings()
        if self._command_palette is None:
            self._command_palette = CommandPalette(self)
            self._command_palette.chosen.connect(self._on_palette_chosen)
        self._command_palette.set_theme(self._theme)
        self._command_palette.open_over(self, self._palette_commands())

    def _on_palette_chosen(self, kind: str, value: str) -> None:
        if kind == "settings":
            self._open_settings_window(value)
            return
        if kind == "action":
            entry = self._palette_extras().get(value)
            if entry is not None:
                entry[2]()
            return
        if kind == "command":
            self._shortcuts.trigger(value)

    # ── Notebook search (Ctrl+F) ─────────────────────────────────────
    def _open_search(self) -> None:
        self._dismiss_settings()
        self._show_canvas()
        self._search_panel.set_theme(self._theme)
        self._present_overlay(self._search_panel, self._position_search_panel)
        self._search_panel.focus_input()
        self._on_search_query(self._search_panel.query())

    def _position_search_panel(self) -> None:
        if not self._search_panel.isVisible():
            return
        view_w = self._view.viewport().width()
        x = max(12, (view_w - self._search_panel.CARD_W) // 2)
        self._search_panel.move_card(x, 14)
        self._refresh_overlay_backdrop(self._search_panel)

    def _on_search_query(self, query: str) -> None:
        if not self._search_panel.isVisible():
            return
        hits = self._search.search(query, ink=self._ink_lookup() if query else None)
        self._search_panel.set_results(hits)
        self._position_search_panel()

    def _on_search_activated(
        self, section_uid: str, page_uid: str, text_box_uid: str, ink_rect
    ) -> None:
        query = self._search_panel.query()
        self._close_search()
        self._sidebar.select_page(section_uid, page_uid)
        self._show_canvas()
        # Defer so the new page's items exist and are laid out.
        if text_box_uid and query:
            QTimer.singleShot(0, lambda: self._focus_search_match(text_box_uid, query))
        elif ink_rect:
            rect = QRectF(*(float(v) for v in ink_rect))
            QTimer.singleShot(0, lambda: self._focus_ink_match(rect))

    def _focus_ink_match(self, rect: QRectF) -> None:
        """Scroll to recognised handwriting and flash where it sits.

        There is no item to ask, the way a text box can be asked for the
        rectangle of a run: what the index holds is a rectangle in page
        coordinates and nothing else. So the flash is painted by the scene
        rather than by an item — which is also where every other transient
        overlay in this app is drawn.
        """
        self._view.ensureVisible(rect, 90, 90)
        self._scene.flash_region(rect)

    def _focus_search_match(self, text_box_uid: str, query: str) -> None:
        from ...core.text_box_item import TextBoxItem

        for item in self._scene.items():
            if isinstance(item, TextBoxItem) and item.text_box.uid == text_box_uid:
                span = self._search.match_span(item.toPlainText(), query)
                rect = item.search_match_rect(*span) if span is not None else None
                if rect is not None:
                    self._view.ensureVisible(item.mapRectToScene(rect), 90, 90)
                    item.flash_search_match(*span)
                else:
                    self._view.ensureVisible(item, 80, 80)
                return

    def _close_search(self) -> None:
        """Start the exit animation; `_on_search_closed` finishes the job."""
        if self._search_panel.is_open():
            self._search_panel.close_animated()

    def _on_search_closed(self) -> None:
        self._release_overlay_filter()
        self._return_focus_to_canvas()
