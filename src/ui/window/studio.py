"""MainWindow's side of the AI Studio.

The panel (ui/studio) knows nothing about scenes; this is where the page, the
selection and a snipped area become material for it, and where what it asks
for — an answer on the page, a cited page opened, the page tagged — happens.

Opt-in: while the Studio is off nothing under core/ai or ui/studio is
imported, the shortcuts are stood down, and the panel is never built.
"""

from __future__ import annotations

from ...core import feature_use

import re
from pathlib import Path

from PySide6.QtCore import QRectF, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QFileDialog

from ...core.preferences import get_pref, set_pref
from ...core.qt_compat import is_deleted
from ...core.undo import TEXT, AddItems, Entry

_STUDIO_SHORTCUTS = ("studio_toggle", "studio_fullscreen", "studio_review", "studio_explain", "studio_flashcards", "studio_summarize")


class StudioMixin:
    # ── Switching it on and off ──────────────────────────────────────

    def _apply_studio_availability(self) -> None:
        for sid in _STUDIO_SHORTCUTS:
            self._shortcuts.set_available(sid, self._studio_enabled)
        extras = self._studio_pdf_extras if self._studio_enabled else None
        ask = self._studio_ask_about_selection if self._studio_enabled else None
        for pane in self._panes:
            pane.scene.context_extras = extras
            pane.scene.ask_about_selection = ask
        self._sync_studio_button()

    def _sync_studio_button(self) -> None:
        shown = self._studio is not None and not self._studio.isHidden()
        self._toolbar.set_studio_state(self._studio_enabled, shown)

    def _studio_pdf_extras(self, card, selected_text: str) -> list:
        """Right-click on a PDF card: study this page, with your marks on it."""
        media = card.media_item
        page = card.scene().current_page if card.scene() is not None else None
        if page is None:
            return []

        def items():
            from ...core.ai import context

            card.scene().sync_text_items_to_model()
            return [
                i
                for i in context.gather_page(
                    page,
                    self.current_workspace_path,
                    ink_images=bool(get_pref("ai_send_ink_images")),
                    pdf_images=bool(get_pref("ai_send_pdf_images")),
                )
                if i.media_uid == media.uid
            ]

        def run(action_id: str, passage: str = "") -> None:
            from ...core.ai import context

            panel = self._open_studio()
            if panel is None:
                return
            extra = [context.passage(passage, page)] if passage else []
            panel.run_action(action_id, items() + extra, only=True)

        entries = []
        if selected_text:
            entries.append(("Explain the Selected Text", lambda: run("explain", selected_text)))
        entries += [
            ("Explain This Page", lambda: run("explain")),
            ("Summarize This Page", lambda: run("summarize")),
            ("Flashcards From This Page", lambda: run("flashcards")),
        ]
        return entries

    def _on_ai_studio_toggled(self, enabled: bool, *, open_panel: bool = True) -> None:
        self._studio_enabled = bool(enabled)
        set_pref("experimental_ai_studio", self._studio_enabled)
        self._apply_studio_availability()
        if not self._studio_enabled and self._studio is not None:
            self._set_studio_expanded(False)
            self._studio.shutdown()
            self._studio.hide()
            set_pref("studio_open", False)
            self._sync_studio_button()
        elif self._studio_enabled and open_panel:
            self._open_studio()

    def _on_ai_studio_switch(self, enabled: bool) -> None:
        # From the settings page: switch it on without covering the page they
        # are still reading.
        self._on_ai_studio_toggled(enabled, open_panel=False)
        self._push_ai_state()

    def _push_ai_state(self) -> None:
        window = self._settings_window
        if window is None:
            return
        rows = []
        if self._studio_enabled:
            from ...core.ai import providers, secrets

            words = {
                "keyring": "key in the system keyring",
                "file": "key in an unencrypted file",
                "env": "key from the environment",
                "none-needed": "runs on this computer",
                None: "no key — connect again to add one",
            }
            for p in providers.load(str(get_pref("ai_providers"))):
                rows.append((p.id, p.label, words[secrets.key_source(p)]))
        window.set_ai_state(
            enabled=self._studio_enabled,
            providers=rows,
            ink_images=bool(get_pref("ai_send_ink_images")),
            pdf_images=bool(get_pref("ai_send_pdf_images")),
            language=str(get_pref("ai_answer_language")),
        )

    def _studio_setup_from_settings(self) -> None:
        if self._settings_window is not None:
            self._settings_window.close_animated()
        panel = self._open_studio()
        if panel is not None:
            panel.show_setup()

    def _studio_remove_provider(self, provider_id: str) -> None:
        from ...core.ai import providers, secrets

        kept = [p for p in providers.load(str(get_pref("ai_providers"))) if p.id != provider_id]
        gone = providers.preset(provider_id) or next(
            (p for p in providers.load(str(get_pref("ai_providers"))) if p.id == provider_id), None
        )
        if gone is not None:
            secrets.set_key(gone, "")
        set_pref("ai_providers", providers.dump(kept))
        if str(get_pref("ai_model")).partition("/")[0] == provider_id:
            set_pref("ai_model", "")
        if self._studio is not None:
            self._studio.reload_providers()
        self._push_ai_state()

    # ── The panel ────────────────────────────────────────────────────

    def _ensure_studio(self):
        if self._studio is not None:
            return self._studio
        from ..studio.panel import StudioPanel

        panel = StudioPanel(self._central)
        panel.hide()
        panel.closed.connect(self._close_studio)
        panel.settings_requested.connect(lambda: self._open_settings_window("ai"))
        panel.insert_requested.connect(self._studio_insert)
        panel.cite_requested.connect(self._studio_cite)
        panel.open_page_requested.connect(lambda uid: self._studio_cite(uid, "", ""))
        panel.add_requested.connect(self._studio_add)
        panel.tags_requested.connect(self._studio_tag_page)
        panel.export_deck_requested.connect(self._studio_export_deck)
        panel.expand_requested.connect(self._set_studio_expanded)
        panel.set_theme(self._theme)
        self._studio = panel
        self._apply_sidebar_side()
        panel.set_workspace(self.current_workspace_path or "")
        return panel

    def _toggle_studio(self) -> None:
        feature_use.mark("ai_studio")
        if not self._studio_enabled:
            return
        if self._studio is not None and not self._studio.isHidden():
            self._close_studio()
        else:
            self._open_studio()

    def _open_studio(self, tab: str = "ask"):
        if not self._studio_enabled:
            return None
        panel = self._ensure_studio()
        panel.show()
        set_pref("studio_open", True)
        self._sync_studio_button()
        self._studio_follow_page()
        if tab == "ask":
            panel.focus_input()
        else:
            panel.show_tab(tab)
        return panel

    def _close_studio(self) -> None:
        self._set_studio_expanded(False)
        if self._studio is not None:
            self._studio.hide()
        set_pref("studio_open", False)
        self._sync_studio_button()

    def _toggle_studio_expanded(self) -> None:
        if not self._studio_expanded and self._open_studio() is None:
            return
        self._set_studio_expanded(not self._studio_expanded)

    def _set_studio_expanded(self, expanded: bool) -> None:
        """The Studio fills the window, the canvas set aside, or docks again."""
        panel = self._studio
        expanded = bool(expanded) and panel is not None and not panel.isHidden()
        if expanded == self._studio_expanded:
            return
        self._studio_expanded = expanded
        self._center_stack.setVisible(not expanded)
        self._body.setStretchFactor(panel, 1 if expanded else 0)
        panel.set_expanded(expanded)
        if not expanded:
            self._return_focus_to_canvas()

    def _studio_follow_page(self) -> None:
        """The open page changed, or the other half of the split became active."""
        # A quick ask belongs to a selection on the page it was opened over.
        if getattr(self, "_quick_ask", None) is not None:
            self._close_quick_ask()
        panel = self._studio
        if panel is None or panel.isHidden():
            return
        page = self._scene.current_page
        if page is None:
            panel.set_page("", "", None)
            return
        panel.set_page(page.uid, page.title, self._studio_page_source(page, auto=True))

    def _studio_workspace_changed(self) -> None:
        if self._studio is not None:
            self._studio.set_workspace(self.current_workspace_path or "")
            self._studio_follow_page()

    # ── Material ─────────────────────────────────────────────────────

    def _studio_page_source(self, page, *, auto: bool = False):
        from ...core.ai import context
        from ..studio.panel import Source

        workspace = self.current_workspace_path

        def build():
            if page is self._scene.current_page:
                self._scene.sync_text_items_to_model()
            return context.gather_page(
                page,
                workspace,
                ink_images=bool(get_pref("ai_send_ink_images")),
                pdf_images=bool(get_pref("ai_send_pdf_images")),
            )

        pdfs = sum(1 for m in page.media_items if m.kind == "pdf") if page.is_loaded else 0
        bits = [f"{len(page.text_boxes)} text boxes"] if page.is_loaded else []
        if page.is_loaded and page.strokes:
            bits.append("handwriting → screenshot")
        if pdfs:
            bits.append(f"{pdfs} PDF page{'s' if pdfs > 1 else ''} — annotated ones as screenshots")
        return Source("page", page.title or "Untitled page", ", ".join(bits), build, auto=auto)

    def _studio_add(self, kind: str) -> None:
        page = self._scene.current_page
        handlers = {
            "page": self._studio_add_page,
            "selection": self._studio_add_selection,
            "snip": self._studio_start_snip,
            "pdf": self._studio_add_whole_pdf,
            "section": self._studio_add_section,
            "file": self._studio_add_file,
        }
        if page is None and kind != "file":
            return
        handlers[kind]()

    def _studio_add_page(self) -> None:
        page = self._scene.current_page
        if page is not None and self._studio is not None:
            self._studio.add_source(self._studio_page_source(page))

    def _studio_selection_items(self) -> list:
        """What's selected, as a snip of its bounds, plus any selected PDF text."""
        from ...core.ai import context

        page = self._scene.current_page
        if page is None:
            return []
        self._scene.sync_text_items_to_model()
        items = []
        text = self._selected_pdf_passage()
        if text:
            items.append(context.passage(text, page))
        bounds = QRectF()
        for item in self._scene.selectedItems():
            bounds = bounds.united(item.sceneBoundingRect())
        if not bounds.isEmpty():
            items.append(context.snip(page, self.current_workspace_path, bounds, "Selection"))
        return items

    def _selected_pdf_passage(self) -> str:
        getter = getattr(self._view.current_tool(), "selected_pdf_text", None)
        try:
            return getter() if callable(getter) else ""
        except Exception:
            return ""

    def _studio_add_selection(self) -> None:
        from ..studio.panel import Source

        items = self._studio_selection_items()
        if not items:
            self._studio_hint("Select something on the canvas first — or use Snip to drag over an area.")
            return
        label = items[0].label if len(items) == 1 else "Selection"
        detail = " + ".join(i.detail for i in items if i.detail)
        self._studio.add_source(Source(items[0].kind, label, detail, lambda i=items: i))

    def _studio_ask_about_selection(self) -> None:
        """The selection pill's Ask: a small Studio beside the selection,
        waiting for the question. Nothing is sent until one is asked."""
        from ..studio.quick_ask import QuickAsk

        items = self._studio_selection_items()
        if not items or not self._studio_enabled:
            return
        panel = self._ensure_studio()
        if not panel.ready():
            self._open_studio()  # its connect face
            return
        self._close_quick_ask()
        card = QuickAsk(self._view.viewport(), panel, items, self._theme)
        card.closed.connect(lambda c=card: self._forget_quick_ask(c))
        card.open_studio.connect(self._open_studio)
        card.insert_requested.connect(self._studio_insert)
        card.cite_requested.connect(self._studio_cite)
        card.setup_needed.connect(lambda: self._open_studio())
        card.cards_requested.connect(self._studio_cards_from_answer)
        self._quick_ask = card
        bounds = QRectF()
        for item in self._scene.selectedItems():
            bounds = bounds.united(item.sceneBoundingRect())
        card.show()
        card.place_beside(QRectF(self._view.mapFromScene(bounds).boundingRect()))
        card.raise_()
        card.focus_input()

    def _studio_cards_from_answer(self, text: str) -> None:
        from ...core.ai.context import ContextItem

        panel = self._open_studio()
        if panel is not None and text:
            panel.run_action("flashcards", [ContextItem("page", "The answer above", text)], only=True)

    def _close_quick_ask(self) -> None:
        card, self._quick_ask = self._quick_ask, None
        if card is not None and not is_deleted(card):
            card.dismiss()

    def _forget_quick_ask(self, card) -> None:
        if self._quick_ask is card:
            self._quick_ask = None
            self._return_focus_to_canvas()

    def _studio_start_snip(self) -> None:
        from ..studio.snip import SnipOverlay

        self._set_studio_expanded(False)
        viewport = self._view.viewport()
        overlay = SnipOverlay(viewport, QColor(self._theme.accent))
        view = self._view
        overlay.snipped.connect(lambda rect, v=view: self._studio_snipped(v, rect))

    def _studio_snipped(self, view, rect) -> None:
        from ...core.ai import context
        from ..studio.panel import Source

        page = view.scene().current_page if view.scene() is not None else None
        if page is None or self._studio is None:
            return
        view.scene().sync_text_items_to_model()
        scene_rect = view.mapToScene(rect).boundingRect()
        item = context.snip(page, self.current_workspace_path, scene_rect)
        self._studio.add_source(Source("snip", f"Snip · {page.title}", "screenshot", lambda i=item: [i]))
        self._studio.focus_input()

    def _studio_add_whole_pdf(self) -> None:
        from ...core.ai import context
        from ..studio.panel import Source

        page = self._scene.current_page
        selected = [
            getattr(item, "media_item", None) for item in self._scene.selectedItems()
        ]
        cards = [m for m in selected if m is not None and m.kind == "pdf"] or [
            m for m in page.media_items if m.kind == "pdf"
        ]
        if not cards:
            self._studio_hint("There's no PDF on this page.")
            return
        media = cards[0]
        name = context._pdf_name(media)
        self._studio.add_source(
            Source(
                "pdf",
                f"{name} · all {media.pdf_page_count} pages",
                "the whole text, every page",
                lambda m=media: [context.whole_pdf(m)],
            )
        )

    def _studio_add_section(self) -> None:
        from ...core.ai import context
        from ..studio.panel import Source

        page = self._scene.current_page
        where = self._workspace.locate_page(page.uid)
        section = self._workspace.find_section(where[0]) if where else None
        if section is None:
            return
        workspace = self.current_workspace_path

        def build(s=section):
            self._scene.sync_text_items_to_model()
            return [context.section_item(s.title, list(s.pages), workspace)]

        self._studio.add_source(
            Source("section", section.title, f"{len(section.pages)} pages, as text", build)
        )

    def _studio_add_file(self) -> None:
        from ...core.ai import context
        from ..studio.panel import Source

        path, _ = QFileDialog.getOpenFileName(
            self,
            "Add a file to the Studio",
            str(get_pref("media_dialog_dir") or Path.home()),
            "Documents and images (*.pdf *.png *.jpg *.jpeg *.webp *.txt *.md *.tex)",
        )
        if not path:
            return
        item = context.file_item(path)
        if item is None:
            self._studio_hint("That file couldn't be read.")
            return
        self._studio.add_source(Source("file", item.label, item.detail, lambda i=item: [i]))

    def _studio_hint(self, text: str) -> None:
        if self._studio is not None:
            self._studio._set_status(text)

    # ── Actions from the palette and the keyboard ────────────────────

    def _studio_run(self, action_id: str, *, selection: bool = False) -> None:
        panel = self._open_studio()
        if panel is None:
            return
        extra = self._studio_selection_items() if selection else None
        if selection and not extra:
            self._studio_hint("Nothing is selected — using the whole page.")
        panel.run_action(action_id, extra or None, only=bool(extra))

    def _studio_review(self) -> None:
        panel = self._open_studio("cards")
        if panel is not None:
            panel.review_due()

    # ── What the panel asks for ──────────────────────────────────────

    def _studio_insert(self, markdown: str) -> None:
        """Put an answer on the page, as a text box beside what's in view."""
        from ...core.ai.insert import answer_box

        page = self._scene.current_page
        if page is None or not markdown.strip():
            return
        self._set_studio_expanded(False)
        visible = self._view.mapToScene(self._view.viewport().rect()).boundingRect()
        width = min(520.0, max(280.0, visible.width() * 0.45))
        x = visible.left() + max(24.0, (visible.width() - width) / 2)
        y = visible.top() + visible.height() * 0.18
        size = page.size_px
        if size is not None:
            x = max(24.0, min(x, size[0] - width - 24.0))
        box = answer_box(markdown, x, y, width)
        index = len(page.text_boxes)
        self._scene.insert_model(page, TEXT, box, index)
        self._scene.push_command(AddItems([Entry(TEXT, box, index)], text="Insert answer"))
        self._mark_dirty_for(self._pane, edited=True)

    def _studio_cite(self, page_uid: str, media_uid: str, quote: str = "") -> None:
        """Open the cited page on the passage the answer quoted, and flash it."""
        if not page_uid:
            return
        self._set_studio_expanded(False)
        page = self._scene.current_page
        if page is None or page.uid != page_uid:
            self._on_navigation_requested("page_uid", page_uid)
            page = self._scene.current_page
        if page is None or page.uid != page_uid:
            return
        # A tick later, so a page that just opened has its items laid out.
        QTimer.singleShot(0, lambda: self._studio_reveal(page_uid, media_uid, quote))

    def _studio_reveal(self, page_uid: str, media_uid: str, quote: str) -> None:
        from ...core.ai.study import find_quote
        from ...core.text_box_item import TextBoxItem
        from ...core.undo import MEDIA
        from ...io import ink_index

        page = self._scene.current_page
        if page is None or page.uid != page_uid:
            return
        if quote:
            for item in self._scene.items():
                if isinstance(item, TextBoxItem):
                    span = find_quote(item.toPlainText(), quote)
                    rect = item.search_match_rect(*span) if span is not None else None
                    if rect is not None:
                        self._view.ensureVisible(item.mapRectToScene(rect), 90, 90)
                        item.flash_search_match(*span)
                        return
            workspace = self.current_workspace_path
            lines = ink_index.lines_of(ink_index.read_entry(workspace, page_uid)) if workspace else []
            for line in lines:
                rect = line.get("rect")
                if rect and find_quote(str(line.get("text") or ""), quote) is not None:
                    self._focus_ink_match(QRectF(*(float(v) for v in rect)))
                    return
        media = next((m for m in page.media_items if m.uid == media_uid), None) if media_uid else None
        item = self._scene.item_for(MEDIA, media) if media is not None else None
        if item is not None:
            self._view.centerOn(item)

    def _studio_tag_page(self, terms: list) -> None:
        page = self._scene.current_page
        if page is None:
            return
        for term in terms:
            tag = re.sub(r"[\s,#]+", "-", str(term).strip().lower()).strip("-")
            if tag:
                self._scene.add_page_connection("tag", tag)
        self._mark_dirty()

    def _studio_export_deck(self, deck_uid: str, how: str) -> None:
        from ...io import study_decks as sd
        from ..studio import cards

        workspace = self.current_workspace_path
        deck = sd.load_deck(workspace, deck_uid) if workspace else None
        if deck is None:
            return
        if how == "anki":
            path, _ = QFileDialog.getSaveFileName(
                self, "Export for Anki", str(cards.anki_path(deck)), "Text (*.txt)"
            )
            if path:
                Path(path).write_text(sd.to_anki_tsv(deck), encoding="utf-8")
                self._studio_hint(f"Exported {len(deck.cards)} cards. In Anki: File › Import.")
            return
        self._studio_deck_to_page(deck, cards.deck_as_markdown(deck))

    def _studio_deck_to_page(self, deck, markdown: str) -> None:
        from ...core.ai.insert import answer_box
        from ...io.file_io import save_page
        from ...model.page import Page

        current = self._scene.current_page
        where = self._workspace.locate_page(current.uid) if current is not None else None
        section = self._workspace.find_section(where[0]) if where else None
        if section is None:
            return
        page = self._notebook.add_page(Page(title=f"{deck.title} — flashcards"), section_uid=section.uid)
        page.is_loaded = True
        x, _ = page.content_anchor_x()
        page.text_boxes.append(answer_box(markdown, x + 24, page.content_top_y() + 24, 560))
        if self.current_workspace_path:
            save_page(self.current_workspace_path, section.title, page, section.uid)
        self._sidebar.refresh()
        self._sidebar.select_page(section.uid, page.uid)
