"""MainWindow's page templates: saving one, starting a page from one or adding
one to the open page, the template a section starts its new pages from, and
the gallery of them all.

The files themselves are ``io/templates.py``; this is only the doors to it.
Editing one is ``template_editor.py``, starting by themselves is
``template_rules.py``.
"""

from __future__ import annotations

from ...core import feature_use

import re
from dataclasses import asdict, replace
from datetime import date

from PySide6.QtCore import QPointF, QTimer

from ...core.glass_dialog import glass_confirm, glass_info, glass_text, glass_warn
from ...core.preferences import get_pref, set_pref
from ...core.qt_compat import is_deleted
from ...io.file_io import save_page, save_workspace_metadata_checkpoint
from ...io.templates import (
    BLANK,
    NO_TEMPLATE,
    FillIns,
    PageTemplate,
    delete_template,
    duplicate_template,
    fill_page,
    find_template,
    is_blank,
    list_templates,
    name_for,
    page_from_template,
    remove_template,
    rename_template,
    save_template,
    template_page,
    title_pattern,
)
from ...io.template_rules import delete_rule
from ...model.page import NEW_PAGE_LAYOUT, Page
from ...model.section import Section

# A title the app gave, which a template's own may replace.
_GIVEN_TITLE = re.compile(r"Page \d+|Untitled")


class TemplatesMixin:
    _template_strip = None  # ui/template_strip.TemplateStrip
    _saved_template = None  # ui/template_strip.SavedTemplateCard
    _strip_page: Page | None = None  # the new page the strip is offered on
    _strip_title = ""  # what it was called before a template named it
    _filling_page = False
    _just_saved: tuple[Page, PageTemplate] | None = None

    def _templates(self) -> list[PageTemplate]:
        return list_templates(self.current_workspace_path)

    def _fill_ins_for(self, section: Section, *, when: date | None = None) -> FillIns:
        """What a template's changing parts read on a page about to join *section*."""
        return FillIns(when=when or date.today(), section=section.title, n=len(section.pages) + 1)

    def _home_section_of(self, template_uid: str) -> Section | None:
        """The section to picture a template in: one that uses it, else the first."""
        sections = [s for s in self._notebook.sections if not s.hidden]
        using = (s for s in sections if s.default_template == template_uid)
        return next(using, sections[0] if sections else None)

    def _page_from_section_template(self, section: Section, title: str) -> Page | None:
        """A new page for *section* shaped by its template; None for a plain one."""
        template = find_template(
            self.current_workspace_path, self._notebook.template_for_section(section.uid)
        )
        if template is None:
            return None
        return page_from_template(template, title, self._fill_ins_for(section))

    def _on_save_template_requested(self, section_uid: str, page_uid: str) -> None:
        feature_use.mark("templates")
        page = self._notebook.find_page(section_uid, page_uid)
        if page is None:
            return
        if not self.current_workspace_path:
            glass_info(
                self,
                "Save as Template",
                "Save the notebook first — templates are kept inside its folder.",
            )
            return
        self._scene.sync_text_items_to_model()
        if not page.is_loaded:
            page.load_content(self.current_workspace_path)

        section = self._notebook.find_section(section_uid)
        written = date.fromtimestamp(page.created_at) if page.created_at else date.today()
        pattern = title_pattern(page.title, written, section.title)
        taken = {t.name for t in self._templates()}
        wanted = name = name_for(page.title, pattern)
        n = 2
        while name in taken:
            name, n = f"{wanted} {n}", n + 1
        try:
            template = save_template(
                self.current_workspace_path, page, name, ink=False, title=pattern
            )
        except OSError as exc:
            glass_warn(self, "Save as Template", f"Could not save the template:\n{exc}")
            return
        self._refresh_templates_panel()
        self._show_saved_template(page, template)

    def _save_current_page_as_template(self) -> None:
        if self._template_edit is not None:
            glass_info(self, "Save as Template", "This page is already a template.")
            return
        page = self._scene.current_page
        location = self._workspace.locate_page(page.uid) if page is not None else None
        if location is None:
            glass_info(self, "Save as Template", "Select a page first.")
            return
        self._on_save_template_requested(*location)

    def _on_new_page_from_template_requested(
        self, section_uid: str, after_page_uid: str, template_uid: str
    ) -> None:
        feature_use.mark("templates")
        section = self._notebook.find_section(section_uid)
        template = find_template(self.current_workspace_path, template_uid)
        if section is None or (template is None and template_uid != NO_TEMPLATE):
            return
        title = f"Page {len(section.pages) + 1}"
        page = (
            page_from_template(template, title, self._fill_ins_for(section))
            if template is not None
            else Page(title=title, layout=NEW_PAGE_LAYOUT)
        )
        index = next(
            (i + 1 for i, p in enumerate(section.pages) if p.uid == after_page_uid),
            len(section.pages),
        )
        section.pages.insert(index, page)
        section.touch()
        self._notebook.touch()
        if self.current_workspace_path:
            save_page(self.current_workspace_path, section.title, page, section.uid)
        self._sidebar.refresh()
        self._sidebar.select_page(section_uid, page.uid)
        self._start_in_title_blank(page)

    def _start_in_title_blank(self, page: Page) -> None:
        """A title with a blank in it opens there, ready to be typed."""
        if BLANK in page.title:
            QTimer.singleShot(
                0,
                lambda: self._scene.current_page is page and self._scene.edit_title_blank(BLANK),
            )

    def _on_delete_template_requested(self, template_uid: str) -> None:
        template = find_template(self.current_workspace_path, template_uid)
        if template is None:
            return
        if not glass_confirm(
            self,
            "Remove Template",
            f"Remove “{template.name}”?",
            detail="Pages already made from it stay as they are. Sections that "
            f"start with it go back to plain pages. {self._trash_window_note()}",
            confirm="Remove",
        ):
            return
        using = [s for s in self._notebook.sections if s.default_template == template_uid]
        rules = [rule for rule in self._rules() if rule.template == template_uid]
        if not remove_template(
            self.current_workspace_path,
            template_uid,
            sections=[section.uid for section in using],
            rules=[asdict(rule) for rule in rules],
        ):
            glass_warn(self, "Remove Template", "Could not remove the template.")
            return
        for rule in rules:
            delete_rule(self.current_workspace_path, rule.uid)
        for section in using:
            section.default_template = ""
        if using:
            self._checkpoint_section_metadata()
        self._refresh_trash_count()
        self._refresh_templates_panel()

    def _on_rename_template_requested(self, template_uid: str) -> None:
        template = find_template(self.current_workspace_path, template_uid)
        if template is None:
            return
        name = glass_text(
            self, "Rename Template", "Name the template", value=template.name, confirm="Rename"
        )
        if name is None or name == template.name:
            return
        if not rename_template(self.current_workspace_path, template_uid, name):
            glass_warn(self, "Rename Template", "Could not rename the template.")
            return
        self._refresh_templates_panel()

    def _on_duplicate_template_requested(self, template_uid: str) -> None:
        copy = duplicate_template(self.current_workspace_path, template_uid)
        if not copy:
            glass_warn(self, "Duplicate Template", "Could not copy the template.")
            return
        self._refresh_templates_panel()
        self._templates_panel.select(copy)

    def _on_section_template_requested(self, section_uid: str, template_uid: str) -> None:
        section = self._notebook.find_section(section_uid)
        if section is None or section.default_template == template_uid:
            return
        section.default_template = template_uid
        self._checkpoint_section_metadata()

    def _checkpoint_section_metadata(self) -> None:
        if self.current_workspace_path:
            save_workspace_metadata_checkpoint(self.current_workspace_path, self._notebook)

    # ── The gallery ──────────────────────────────────────────────────
    def _open_templates(self) -> None:
        feature_use.mark("templates")
        # From Settings it opens over Settings, and closing it lands back there.
        settings = self._settings_window
        over_settings = settings is not None and settings.is_open()
        self._hide_settings_popup()
        if not over_settings:
            self._show_canvas()
        panel = self._templates_panel
        if panel is None:
            from ..templates_panel import TemplatesPanel

            panel = self._templates_panel = TemplatesPanel(self._view.viewport())
            panel.hide()
            panel.closed.connect(self._on_templates_closed)
            panel.new_page_requested.connect(self._on_template_picked)
            panel.rename_requested.connect(self._on_rename_template_requested)
            panel.remove_requested.connect(self._on_delete_template_requested)
            panel.save_page_requested.connect(self._save_page_from_gallery)
            panel.edit_requested.connect(self._edit_from_gallery)
            panel.duplicate_requested.connect(self._on_duplicate_template_requested)
            panel.new_template_requested.connect(self._new_from_gallery)
            panel.removed_requested.connect(self._open_removed_templates)
            panel.automatic().add_requested.connect(lambda: self._edit_rule("", panel.selected()))
            panel.automatic().edit_requested.connect(self._edit_rule)
            panel.automatic().toggled.connect(self._on_rule_toggled)
            panel.section_toggled.connect(self._on_template_section_toggled)
        if over_settings and panel.parent() is not self.centralWidget():
            panel.setParent(self.centralWidget())
        panel.set_theme(self._theme)
        panel.show_tab(0)
        self._close_template_cards()
        self._present_overlay(panel, self._position_templates_panel)
        self._refresh_templates_panel()

    def _position_templates_panel(self) -> None:
        panel = self._templates_panel
        if panel is None or not panel.isVisible():
            return
        width = min(panel.CARD_W, panel.parentWidget().width() - 24)
        self._center_card(panel, 320, height=panel.CARD_H, width=width)

    def _refresh_templates_panel(self) -> None:
        panel = self._templates_panel
        if panel is None or not panel.is_open():
            return
        from ..templates_panel import SectionChoice

        templates = self._templates()
        panel.set_templates(
            [(t.uid, t.name) for t in templates],
            [
                SectionChoice(s.uid, s.title, label, s.default_template)
                for s, label in self._sidebar.section_choices()
            ],
            can_save=self._scene.current_page is not None and self._template_edit is None,
        )
        panel.set_any_removed(any(e["kind"] == "template" for e in self._trash.entries()))
        self._refresh_rules_view()
        self._show_template_thumbs(templates, start=panel.when_settled)

    # ── Pictures of them ─────────────────────────────────────────────
    #
    # Drawn one at a time and kept, for whoever shows a template: the gallery,
    # the strip on a new page, the card after saving.

    def _thumb_key(self, template: PageTemplate) -> tuple:
        return (template.uid, self._theme.dark, template.title, hash(repr(template.body)))

    def _hand_out_thumb(self, uid: str, pixmap) -> None:
        for shown in (self._templates_panel, self._template_strip, self._saved_template):
            if shown is not None and not is_deleted(shown) and shown.is_open():
                shown.set_thumbnail(uid, pixmap)

    def _show_template_thumbs(self, templates: list[PageTemplate], start=None) -> None:
        drawing = bool(self._template_thumbs)
        waiting = []
        for template in templates:
            pixmap = self._template_pixmaps.get(self._thumb_key(template))
            if pixmap is not None:
                self._hand_out_thumb(template.uid, pixmap)
            else:
                waiting.append(template)
        if drawing:
            # The one being drawn stays first; its picture may take a moment.
            waiting = [self._template_thumbs[0], *waiting]
        self._template_thumbs = waiting
        if waiting and not drawing:
            if start is not None:
                start(self._draw_next_template)
            else:
                QTimer.singleShot(0, self._draw_next_template)

    def _draw_next_template(self) -> None:
        """Draw the next one's page, then let the event loop breathe."""
        wanted = any(
            shown is not None and not is_deleted(shown) and shown.is_open()
            for shown in (self._templates_panel, self._template_strip, self._saved_template)
        )
        if not wanted or not self._template_thumbs:
            self._template_thumbs = []
            self._template_scene = None
            return
        from ...core.page_export import build_export_scene, thumbnail_of
        from ..templates_panel import TemplatesPanel

        template = self._template_thumbs[0]
        dark, key = self._theme.dark, self._thumb_key(template)

        def done(pixmap) -> None:
            if is_deleted(self):
                return
            if pixmap is not None:
                self._template_pixmaps[key] = pixmap
            self._hand_out_thumb(template.uid, pixmap)
            # The list may have been replaced while a PDF page was rendering.
            if self._template_thumbs and self._template_thumbs[0] is template:
                self._template_thumbs.pop(0)
            QTimer.singleShot(0, self._draw_next_template)

        if self._template_scene is None:
            self._template_scene = build_export_scene(dark=dark, include_header=True)
        try:
            home = self._home_section_of(template.uid)
            fill = self._fill_ins_for(home) if home is not None else None
            page = page_from_template(template, template.name, fill)
            page.resolve_assets(self.current_workspace_path)
            thumbnail_of(
                self._template_scene, page, TemplatesPanel.thumb_size(), dark,
                self.devicePixelRatioF(), blank_paper=True, then=done,
            )
        except Exception as exc:  # noqa: BLE001 - a preview is never worth a crash
            print(f"Template preview failed: {exc}")
            done(None)

    # ── Offered on a new page ────────────────────────────────────────
    def _offer_templates(self, section: Section, page: Page) -> None:
        """The strip, on a plain page just made where nothing says how pages start."""
        chosen: Section | None = section
        while chosen is not None:
            if chosen.default_template:
                return
            chosen = self._notebook.find_section(chosen.parent_uid) if chosen.parent_uid else None
        templates = self._templates()
        if not templates or not get_pref("template_offer") or self._scene.current_page is not page:
            return
        strip = self._template_strip
        if strip is None or is_deleted(strip):
            from ..template_strip import TemplateStrip

            strip = self._template_strip = TemplateStrip(self._view.viewport())
            strip.hide()
            strip.picked.connect(self._on_strip_picked)
            strip.always_requested.connect(self._on_strip_always)
            strip.offer_changed.connect(self._on_offer_changed)
            strip.gallery_requested.connect(self._open_templates)
        self._strip_page, self._strip_title = page, page.title
        strip.set_theme(self._theme)
        strip.set_templates(
            [(t.uid, t.name) for t in templates], section.title, self._view.viewport().width() - 48
        )
        self._present_overlay(strip, self._position_template_cards, click_away=False)
        self._show_template_thumbs(templates, start=strip.when_settled)

    def _on_offer_changed(self, on: bool) -> None:
        set_pref("template_offer", on)
        self._position_template_cards()  # the note it turns into is smaller

    def _on_strip_picked(self, template_uid: str) -> None:
        page = self._strip_page
        location = self._workspace.locate_page(page.uid) if page is not None else None
        if location is None or self._scene.current_page is not page:
            return
        section = self._notebook.find_section(location[0])
        template = find_template(self.current_workspace_path, template_uid)
        if template is None:
            source = Page(title=self._strip_title, layout=NEW_PAGE_LAYOUT)
        else:
            feature_use.mark("templates")
            # The page is already one of the section's.
            fill = replace(self._fill_ins_for(section), n=len(section.pages))
            source = page_from_template(template, self._strip_title, fill)
        self._fill_open_page(section, page, source)

    def _on_strip_always(self, template_uid: str) -> None:
        location = self._workspace.locate_page(self._strip_page.uid) if self._strip_page else None
        if location is not None:
            self._on_section_template_requested(location[0], template_uid)
        self._template_strip.close_animated()

    def _fill_open_page(self, section: Section, page: Page, source: Page) -> None:
        """Make the blank page that is open what *source* is, title and all."""
        self._scene.finalize_active_text_item(clear_selection=True)
        self._scene.commit_page_header_edit()
        self._filling_page = True
        try:
            source.resolve_assets(self.current_workspace_path)
            fill_page(page, source)
            page.title = source.title
            self._scene.discard_undo_history(page.uid)
            self._scene.load_page(page)
            self._frame_page(self._pane)
        finally:
            self._filling_page = False
        self._notebook.touch()
        if self.current_workspace_path:
            save_page(self.current_workspace_path, section.title, page, section.uid)
        self._sidebar.update_page_title(section.uid, page.uid, page.title)
        self._sync_background_controls_from_current_page()
        self._view.setFocus()
        self._start_in_title_blank(page)

    def _position_template_cards(self) -> None:
        """The strip and the saved card, at the foot of the canvas."""
        viewport = self._view.viewport()
        for card in (self._template_strip, self._saved_template):
            if card is None or is_deleted(card) or not card.isVisible():
                continue
            if card.parent() is not viewport:
                card.setParent(viewport)
                card.show()
            size = card.card_size()
            width = min(size.width(), viewport.width() - 24)
            card.set_card_size(width, size.height())
            card.move_card((viewport.width() - width) // 2, viewport.height() - size.height() - 18)

    def _restyle_template_cards(self) -> None:
        """These stay open while you work, so a theme change finds them there."""
        for card in (self._template_editor, self._template_strip, self._saved_template):
            if card is not None and not is_deleted(card) and card.is_open():
                card.set_theme(self._theme)
        if self._template_strip is not None and self._template_strip.is_open():
            self._show_template_thumbs(self._templates())

    def _close_template_cards(self) -> None:
        for card in (self._template_strip, self._saved_template):
            if card is not None and not is_deleted(card) and card.is_open():
                card.close_animated()

    def _note_page_written(self) -> None:
        """Something was written: the strip's question is answered."""
        strip = self._template_strip
        if strip is not None and strip.is_open() and not self._filling_page:
            strip.close_animated()

    def _note_page_arrived(self) -> None:
        strip = self._template_strip
        if strip is not None and strip.is_open() and self._scene.current_page is not self._strip_page:
            strip.close_animated()

    # ── Just saved ───────────────────────────────────────────────────
    def _show_saved_template(self, page: Page, template: PageTemplate) -> None:
        card = self._saved_template
        if card is None or is_deleted(card):
            from ..template_strip import SavedTemplateCard

            card = self._saved_template = SavedTemplateCard(self._view.viewport())
            card.hide()
            card.renamed.connect(self._on_saved_renamed)
            card.ink_toggled.connect(self._on_saved_ink_toggled)
            card.undo_requested.connect(self._on_saved_undone)
            card.edit_requested.connect(self._on_saved_edit)
        self._just_saved = (page, template)
        card.set_theme(self._theme)
        card.show_template(template.uid, template.name, has_ink=bool(page.strokes))
        self._present_overlay(card, self._position_template_cards, click_away=False)
        self._show_template_thumbs([template], start=card.when_settled)

    def _on_saved_renamed(self, name: str) -> None:
        if self._just_saved is None or not name:
            return
        page, template = self._just_saved
        if rename_template(self.current_workspace_path, template.uid, name):
            self._just_saved = (page, replace(template, name=name))
            self._refresh_templates_panel()

    def _on_saved_ink_toggled(self, keep: bool) -> None:
        if self._just_saved is None:
            return
        page, template = self._just_saved
        try:
            template = save_template(
                self.current_workspace_path, page, template.name,
                ink=keep, title=template.title, uid=template.uid,
            )
        except OSError as exc:
            glass_warn(self, "Save as Template", f"Could not save the template:\n{exc}")
            return
        self._just_saved = (page, template)
        self._refresh_templates_panel()
        self._show_template_thumbs([template])

    def _on_saved_undone(self) -> None:
        if self._just_saved is not None:
            delete_template(self.current_workspace_path, self._just_saved[1].uid)
            self._just_saved = None
            self._refresh_templates_panel()
        self._saved_template.close_animated()

    def _on_saved_edit(self) -> None:
        if self._just_saved is not None:
            self._open_template_editor(self._just_saved[1].uid)

    # ── Onto the open page ───────────────────────────────────────────
    def _insert_template(self, template_uid: str) -> None:
        """+ ▸ Template: a blank page becomes one, a written one gets it added."""
        page = self._scene.current_page
        template = find_template(self.current_workspace_path, template_uid)
        if template is None:
            return
        if page is None:
            glass_info(self, "Insert Template", "Select a page first.")
            return
        feature_use.mark("templates")
        self._scene.finalize_active_text_item(clear_selection=True)
        location = self._workspace.locate_page(page.uid)
        section = self._notebook.find_section(location[0]) if location is not None else None
        if section is None:  # a template being edited: its fill-ins stay fill-ins
            source = template_page(template)
        else:
            n = next(i for i, p in enumerate(section.pages) if p is page) + 1
            source = page_from_template(
                template, page.title, replace(self._fill_ins_for(section), n=n)
            )
        if section is not None and is_blank(page):
            if not _GIVEN_TITLE.fullmatch(page.title):
                source.title = page.title
            self._fill_open_page(section, page, source)
            self._close_template_cards()
            return
        self._place_template(template.name, source)

    def _place_template(self, name: str, source: Page) -> None:
        """Hang what is on *source* under the pointer; a tap puts it down."""
        from ...core.page_export import build_export_scene
        from ...core.paste_ghost import PasteGhost, render_items

        source.resolve_assets(self.current_workspace_path)
        scene = build_export_scene(dark=self._theme.dark, include_header=False)
        scene._suppress_ui_affordances = False  # hints are part of what lands
        scene.load_page(source)
        for item in scene.uid_item_index().values():
            item.setSelected(True)
        payload, bounds = scene.selection_payload()
        if not payload:
            glass_info(
                self, "Insert Template", f"“{name}” has nothing written on it, only its paper."
            )
            return
        ghost = PasteGhost(bounds.size(), render_items(scene.selectedItems(), bounds))
        scene.clear_active_page()

        def drop(at: QPointF) -> None:
            self._scene.drop_payload(payload, bounds, at)
            self._notebook.touch()

        self._hang_under_pointer(ghost, drop)

    # ── What the gallery asks for ────────────────────────────────────
    def _edit_from_gallery(self, template_uid: str) -> None:
        self._templates_panel.close_animated()
        self._open_template_editor(template_uid)

    def _new_from_gallery(self) -> None:
        self._templates_panel.close_animated()
        self._new_template()

    def _save_page_from_gallery(self) -> None:
        self._templates_panel.close_animated()
        self._dismiss_settings()
        self._save_current_page_as_template()

    def _on_template_picked(self, template_uid: str) -> None:
        self._templates_panel.close_animated()
        self._dismiss_settings()
        self._sidebar.request_page_from_template(template_uid)

    def _on_template_section_toggled(
        self, section_uid: str, template_uid: str, on: bool
    ) -> None:
        self._on_section_template_requested(section_uid, template_uid if on else "")
        self._refresh_templates_panel()
        self._sync_template_editor()

    def _on_templates_closed(self) -> None:
        self._release_overlay_filter()
        self._return_focus_to_canvas()
