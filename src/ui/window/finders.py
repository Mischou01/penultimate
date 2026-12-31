"""MainWindow's finders: the command palette and notebook search.

The palette (Ctrl+K) lists every command in the shortcut registry plus a few
extras. Search (Ctrl+F) runs through SearchController
(core/search_controller.py) over typed text, PDFs (core/pdf_words.py) and, when
handwriting search is on, ink.
"""

from __future__ import annotations

from ...core import feature_use

from typing import Callable

from PySide6.QtCore import QRectF, QTimer

from ...core.text_search import SearchHit
from ...core.tools import ToolType
from ...core.undo import MEDIA
from ..command_palette import Command, CommandPalette, key_note

# Commands that act on the text box being typed in. The palette leaves that box
# open behind it so these have something to work on; anything else picked
# closes it first, as a click on the canvas would.
_TEXT_COMMANDS = {"bullet_list", "numbered_list", "checklist", "highlight_text", "undo", "redo"}

_TOOL_COMMANDS = {
    "tool_pen": ToolType.PEN,
    "tool_highlighter": ToolType.HIGHLIGHTER,
    "tool_eraser": ToolType.ERASER,
    "tool_select": ToolType.SELECT,
    "tool_text": ToolType.TEXT,
    "tool_laser": ToolType.LASER,
}


class FindersMixin:
    def _palette_extras(self) -> dict[str, tuple[str, str, Callable[[], None]]]:
        """The things worth reaching by name that have no shortcut of their own.

        Kept small on purpose: everything in the shortcut registry is already
        in the palette, so this is only for doors that are otherwise behind a
        menu — id → (label, the dim right-hand note, what it does).
        """
        return {
            "shortcuts": ("Keyboard shortcuts", "Settings", self._open_shortcuts_dialog),
            "templates": ("Templates", "Notebook", self._open_templates),
            "save_template": ("Save this page as a template", "Page", self._save_current_page_as_template),
            "trash": ("Recently Deleted", "Trash", self._open_trash_panel),
            "history": ("Page history", "Notebook", self._open_current_page_history),
            "contents": ("Files & links", "Page", self._open_contents_panel),
            "snapshot": ("Snapshot the notebook now", "Notebook", self._on_snapshot_now),
            "publish": ("Publish to the web", "Notebook", self._publish_to_web),
            "export_copy": ("Export a copy of the notebook", "Notebook", self._export_workspace_copy),
            "import": ("Import notes from another app", "Notebook", self._on_import_notes),
            "year_in_ink": ("Your year in ink", "Notebook", self._open_year_in_ink),
        }

    def _palette_fits(self, action_id: str) -> bool:
        """Whether a command would do anything from where the user is now.

        A row that would be a silent no-op (a list with no box to put it in,
        the tool already in hand, a next tab with one tab open) is noise here.
        """
        scene = self._scene
        editing = scene.is_text_editing_active()
        if action_id in ("bullet_list", "numbered_list", "checklist"):
            return editing
        if action_id in _TOOL_COMMANDS:
            return self._current_tool_type != _TOOL_COMMANDS[action_id]
        if action_id == "redo_alt":
            return False  # the same as Redo, under a second key
        if action_id == "undo":
            return scene.can_undo()
        if action_id == "redo":
            return scene.can_redo()
        if action_id == "highlight_text":
            from ...core.restyle import text_boxes

            return editing or bool(text_boxes(self._selection_held()))
        if action_id == "copy_ink_as_text":
            from ...core.stroke_item import StrokeItem

            return any(isinstance(i, StrokeItem) for i in scene.selectedItems())
        if action_id in ("studio_explain", "studio_flashcards"):
            return bool(scene.selectedItems()) or bool(self._selected_pdf_passage())
        if action_id == "studio_summarize":
            return scene.current_page is not None
        if action_id in ("next_page", "prev_page"):
            return len(self._sidebar.open_pages_state()) > 1
        if action_id == "close_tab":
            return bool(self._sidebar.open_pages_state())
        if action_id in ("present_start", "present_here", "present_rehearse"):
            return self._presentation.can_present()
        return True

    def _palette_label(self, action_id: str, label: str) -> str:
        """A toggle named for what it will do now, not for both directions."""
        if action_id == "split_view" and self._is_split():
            return "Back to one canvas"
        if action_id == "toggle_sidebar":
            return f"{'Hide' if self._sidebar.isVisible() else 'Show'} the notebook sidebar"
        if action_id == "toggle_fullscreen":
            return "Leave fullscreen" if self._is_fullscreen else "Enter fullscreen"
        return label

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
            if not self._palette_fits(definition.id):
                continue
            label = self._palette_label(definition.id, definition.label)
            commands.append(
                Command(
                    "command",
                    definition.id,
                    label,
                    key_note(self._shortcuts.binding(definition.id)),
                    # The registry's own wording still finds a renamed toggle.
                    (definition.category,) + ((definition.label,) if label != definition.label else ()),
                    definition.id,
                    definition.category,
                )
            )

        commands += [
            Command("action", uid, label, note, (), uid, note)
            for uid, (label, note, _run) in self._palette_extras().items()
            if uid not in ("history", "contents", "save_template") or self._scene.current_page is not None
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
        feature_use.mark("command_palette")
        self._dismiss_settings()
        if self._command_palette is None:
            self._command_palette = CommandPalette(self)
            self._command_palette.chosen.connect(self._on_palette_chosen)
        self._command_palette.set_theme(self._theme)
        self._command_palette.open_over(self, self._palette_commands())

    def _on_palette_chosen(self, kind: str, value: str) -> None:
        if value not in _TEXT_COMMANDS and self._scene.is_text_editing_active():
            self._scene.finalize_active_text_item()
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
        feature_use.mark("search")
        self._dismiss_settings()
        self._show_canvas()
        self._search_panel.set_theme(self._theme)
        self._present_overlay(self._search_panel, self._position_search_panel)
        self._search_panel.focus_input()
        self._search_loader.start()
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
        hits = self._search.search(
            query,
            ink=self._ink_lookup() if query else None,
            pdf=self._pdf_words.of,
            load=False,
        )
        self._search_panel.set_results(hits)
        self._position_search_panel()

    def _load_search_slice(self) -> None:
        """Read a few unopened pages, then let the event loop breathe.

        Queries meanwhile search what is already loaded; once the last page is
        in, the current query runs again so nothing is left out. The PDFs on
        them are read after that, and tell when there is more to find.
        """
        if self._search.load_some():
            return
        self._search_loader.stop()
        self._on_search_query(self._search_panel.query())
        self._pdf_words.read(self._search.pdf_cards())

    def _on_pdf_words_found(self) -> None:
        if self._search_panel.is_open():
            self._on_search_query(self._search_panel.query())

    def _on_search_activated(self, hit: SearchHit) -> None:
        query = self._search_panel.query()
        self._close_search()
        self._sidebar.select_page(hit.section_uid, hit.page_uid)
        self._show_canvas()
        # Defer so the new page's items exist and are laid out.
        if hit.text_box_uid and query:
            QTimer.singleShot(0, lambda: self._focus_search_match(hit.text_box_uid, query))
        elif hit.media_uid and query:
            QTimer.singleShot(0, lambda: self._focus_pdf_match(hit.media_uid, query))
        elif hit.ink_rect:
            rect = QRectF(*(float(v) for v in hit.ink_rect))
            QTimer.singleShot(0, lambda: self._focus_region(rect))

    def _focus_pdf_match(self, media_uid: str, query: str) -> None:
        page = self._scene.current_page
        cards = page.media_items if page is not None else []
        media = next((m for m in cards if m.uid == media_uid), None)
        item = self._scene.item_for(MEDIA, media) if media is not None else None
        if item is None:
            return
        rect = item.pdf_match_rect(query)
        if rect is None:
            self._view.ensureVisible(item, 80, 80)
        else:
            self._focus_region(item.mapRectToScene(rect))

    def _focus_region(self, rect: QRectF) -> None:
        """Scroll to *rect*, recognised handwriting or words in a PDF, and flash it.

        Ink has no item to ask, the way a text box can be asked for the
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
        self._search_loader.stop()
        self._release_overlay_filter()
        self._return_focus_to_canvas()
