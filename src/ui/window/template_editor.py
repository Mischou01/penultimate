"""MainWindow's template editor: a template open on the canvas as a page.

The page is in no section, so nothing that looks a page up finds it. Autosave
hands it here instead (:meth:`_save_template_edit`), and any other page
arriving on the canvas is what ends the edit, however that came about.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPoint, Qt

from ...core import feature_use
from ...core.glass_dialog import glass_warn
from ...core.glass_menu import GlassMenu, popup_below
from ...core.qt_compat import is_deleted
from ...core.tools import ToolType
from ...io.templates import (
    PARTS,
    FillIns,
    delete_template,
    find_template,
    is_blank,
    marker,
    page_as_template,
    save_template,
    template_page,
)
from ...model.page import NEW_PAGE_LAYOUT, Page
from ...model.text_box import TextBox

_HINT_WIDTH = 600.0


@dataclass
class TemplateEdit:
    uid: str
    name: str
    page: Page
    workspace: str
    back: tuple[str, str] | None  # the page that was open: (section, page)
    sidebar: bool
    tool: ToolType
    fresh: bool  # made for this edit: gone again if nothing is done with it
    saved: tuple = ()  # what the file holds, see _template_edit_state


class TemplateEditorMixin:
    _template_edit: TemplateEdit | None = None
    _template_editor = None  # ui/template_editor_panel.TemplateEditorPanel

    def _new_template(self) -> None:
        if not self.current_workspace_path:
            return
        names = {t.name for t in self._templates()}
        name = "New template"
        n = 2
        while name in names:
            name, n = f"New template {n}", n + 1
        try:
            template = save_template(
                self.current_workspace_path, Page(layout=NEW_PAGE_LAYOUT), name, title=""
            )
        except OSError as exc:
            glass_warn(self, "New Template", f"Could not save the template:\n{exc}")
            return
        self._open_template_editor(template.uid, fresh=True)

    def _open_template_editor(self, uid: str, *, fresh: bool = False) -> None:
        template = find_template(self.current_workspace_path, uid)
        if template is None:
            return
        feature_use.mark("templates")
        if self._template_edit is not None:
            self._finish_template_edit()
        self._dismiss_settings()
        self._close_template_cards()
        self._set_split(False)
        self._autosave()

        current = self._scene.current_page
        page = template_page(template)
        page.resolve_assets(self.current_workspace_path)
        home = self._home_section_of(uid)
        fill = self._fill_ins_for(home) if home is not None else FillIns.today()
        self._template_edit = edit = TemplateEdit(
            uid=uid,
            name=template.name,
            page=page,
            workspace=str(self.current_workspace_path),
            back=self._workspace.locate_page(current.uid) if current is not None else None,
            sidebar=self._sidebar.isVisible(),
            tool=self._current_tool_type,
            fresh=fresh,
        )
        edit.saved = self._template_edit_state()
        scene = self._scene
        scene.template_page, scene.template_fill = page, (fill, f"Page {fill.n}")
        self._sidebar.let_go_of_page()
        self._load_page_into_pane(self._pane, page)
        self._show_canvas()
        self._sync_background_controls_from_current_page()
        self._set_sidebar_visible(False, persist=False)
        self._switch_tool(ToolType.TEXT)

        panel = self._template_editor
        if panel is None or is_deleted(panel):
            from ..template_editor_panel import TemplateEditorPanel

            panel = self._template_editor = TemplateEditorPanel(self._view.viewport())
            panel.hide()
            panel.done_requested.connect(self._finish_template_edit)
            panel.closed.connect(self._on_template_editor_closed)
            panel.gallery_requested.connect(self._back_to_templates)
            panel.name_changed.connect(self._on_template_name_changed)
            panel.part_requested.connect(self._add_template_part)
            panel.titles_requested.connect(self._open_template_titles_menu)
            panel.paper_requested.connect(self._open_template_paper_menu)
            panel.sections_requested.connect(self._open_template_sections_menu)
            panel.hint_requested.connect(self._add_template_hint)
            panel.hint_toggled.connect(self._toggle_template_hint)
            panel.rule_requested.connect(lambda rule: self._edit_rule(rule, template=self._template_edit.uid))
            self._scene.focusItemChanged.connect(lambda *_: self._sync_template_text_state())
        panel.set_theme(self._theme)
        panel.set_template(template.name)
        self._sync_template_editor()
        self._present_overlay(panel, self._position_template_editor, click_away=False)
        self._view.setFocus()

    def _position_template_editor(self) -> None:
        panel = self._template_editor
        if panel is None or not panel.isVisible():
            return
        viewport = self._view.viewport()
        if panel.parent() is not viewport:
            panel.setParent(viewport)
            panel.show()
        panel.set_card_size(panel.CARD_W, max(320, min(700, viewport.height() - 24)))
        right = self._sidebar_side == "right"
        panel.move_card(viewport.width() - panel.CARD_W - 12 if right else 12, 12)
        self._refresh_overlay_backdrop(panel)

    def _sync_template_editor(self) -> None:
        """The panel's word on where the template is used, after either changed."""
        edit, panel = self._template_edit, self._template_editor
        if edit is None or panel is None:
            return
        panel.set_sections(
            [s.title for s in self._notebook.sections if s.default_template == edit.uid]
        )
        panel.set_rules([(r.uid, self._rule_words(r)) for r in self._rules() if r.template == edit.uid])

    # ── Saving, and leaving ──────────────────────────────────────────
    def _template_edit_state(self) -> tuple:
        edit = self._template_edit
        return (edit.name, repr(page_as_template(edit.page).to_dict()))

    def _save_template_edit(self) -> bool:
        """Write the template if it moved. True when it did."""
        edit = self._template_edit
        if edit is None:
            return False
        state = self._template_edit_state()
        if state == edit.saved:
            return False
        copy = page_as_template(edit.page)
        content = not is_blank(copy) or any(box.hint for box in copy.text_boxes)
        save_template(
            edit.workspace, copy, edit.name, include_content=content, title=edit.page.title, uid=edit.uid
        )
        edit.saved, edit.fresh = state, False
        return True

    def _finish_template_edit(self) -> None:
        """Done: back to the page that was open, or the Start page."""
        edit = self._template_edit
        if edit is None:
            return
        self._scene.finalize_active_text_item(clear_selection=True)
        self._scene.commit_page_header_edit()
        if edit.back is not None and self._notebook.find_page(*edit.back) is not None:
            self._sidebar.select_page(*edit.back)
            if self._scene.current_page is edit.page:
                self._on_page_selected(*edit.back)
        if self._scene.current_page is edit.page:
            self._on_no_page_selected()

    def _note_template_left(self) -> None:
        """A page arrived on the canvas: if it is another one, the edit is over."""
        edit = self._template_edit
        if edit is None or self._scene.current_page is edit.page:
            return
        try:
            # The title commits as its page is taken down, after the autosave.
            self._save_template_edit()
        except OSError as exc:
            glass_warn(self, "Template", f"Could not save the template:\n{exc}")
        self._template_edit = None
        self._scene.template_page = self._scene.template_fill = None
        self._scene.discard_undo_history(edit.page.uid)
        if edit.fresh:
            delete_template(edit.workspace, edit.uid)
        if self._template_editor is not None:
            self._template_editor.close_animated()
        self._switch_tool(edit.tool)
        if edit.sidebar and not self._is_fullscreen:
            self._set_sidebar_visible(True, persist=False)

    def _on_template_editor_closed(self) -> None:
        self._finish_template_edit()  # Esc on the panel
        self._return_focus_to_canvas()

    def _back_to_templates(self) -> None:
        uid = self._template_edit.uid if self._template_edit is not None else ""
        self._finish_template_edit()
        self._open_templates()
        if self._templates_panel is not None:
            self._templates_panel.select(uid)

    # ── What the panel does to the page ──────────────────────────────
    def _on_template_name_changed(self, name: str) -> None:
        if self._template_edit is not None and name:
            self._template_edit.name = name
            self._mark_dirty()

    def _add_template_part(self, part: str) -> None:
        item = self._scene.active_text_item()
        if item is not None and item.is_editing():
            item.textCursor().insertText(marker(part))
            return
        title = self._scene.page_title_item
        if title is not None:
            title.add_part(part)
            self._view.setFocus()

    def _open_title_chip_menu(self, position: int, at: QPoint) -> None:
        title = self._scene.page_title_item
        fill = self._scene.template_fill
        chip = title.chip_format(position) if title is not None and fill is not None else None
        if chip is None:
            return
        part, form = chip
        menu = GlassMenu(self)
        for option in PARTS[part][1]:
            action = menu.addAction(fill[0].value(part, option).replace("&", "&&"))
            action.setCheckable(True)
            action.setChecked(option == form)
            action.triggered.connect(lambda _c=False, f=option: title.change_chip(position, f))
        menu.addSeparator()
        menu.addAction("Remove").triggered.connect(
            lambda _c=False: title.change_chip(position, None)
        )
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(at)

    def _open_template_titles_menu(self, anchor) -> None:
        edit, fill = self._template_edit, self._scene.template_fill
        if edit is None or fill is None:
            return
        name = edit.name
        menu = GlassMenu(self)
        for raw in (
            f"{name} from {marker('date', 'short')}",
            f"{marker('section')} {marker('n')}",
            f"{marker('section')} — {marker('date')}",
            f"{marker('week')}: {marker('blank')}",
            f"{marker('weekday')}, {marker('date', 'long')}",
        ):
            menu.addAction(fill[0].expand(raw).replace("&", "&&")).triggered.connect(
                lambda _c=False, r=raw: self._scene.page_title_item.show_title(r)
            )
        menu.aboutToHide.connect(menu.deleteLater)
        popup_below(menu, anchor)

    def _open_template_paper_menu(self, anchor) -> None:
        menu = GlassMenu(self)
        self._toolbar.fill_paper_menu(menu)
        menu.aboutToHide.connect(menu.deleteLater)
        popup_below(menu, anchor)

    def _open_template_sections_menu(self, anchor) -> None:
        edit = self._template_edit
        if edit is None:
            return
        menu = GlassMenu(self)
        for section, label in self._sidebar.section_choices():
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(section.default_template == edit.uid)
            action.triggered.connect(
                lambda on, s=section.uid: self._on_template_section_toggled(s, edit.uid, on)
            )
        menu.aboutToHide.connect(menu.deleteLater)
        popup_below(menu, anchor)

    # ── Hints ────────────────────────────────────────────────────────
    def _sync_template_text_state(self) -> None:
        panel, edit = self._template_editor, self._template_edit
        if panel is None or edit is None:
            return
        item = self._scene.active_text_item()
        editing = item is not None and item.is_editing()
        panel.set_text_state(editing=editing, hint=editing and bool(item.text_box.hint))

    def _add_template_hint(self) -> None:
        """A box of grey text under what is there, open for its words."""
        edit = self._template_edit
        if edit is None:
            return
        self._scene.finalize_active_text_item(clear_selection=True)
        page = edit.page
        bottoms = [b.y + b.height for b in page.text_boxes] + [m.y + m.height for m in page.media_items]
        anchor, centred = page.content_anchor_x()
        x = anchor - _HINT_WIDTH / 2 if centred else anchor + 40.0
        if page.text_boxes:
            x = min(b.x for b in page.text_boxes)
        y = max(bottoms) + 16.0 if bottoms else self._scene.content_safe_top_y()
        box = TextBox(x=x, y=y, width=_HINT_WIDTH, height=30.0, auto_width=False, hint=" ")
        item = self._scene.place_text_box(box)
        self._view.ensureVisible(item.sceneBoundingRect(), 40, 80)
        self._view.setFocus(Qt.FocusReason.OtherFocusReason)
        item.begin_editing()

    def _toggle_template_hint(self) -> None:
        item = self._scene.active_text_item()
        if item is None:
            return
        # Any words will do: what it says is read from its text on saving.
        item.text_box.hint = "" if item.text_box.hint else " "
        item.update()
        self._sync_template_text_state()
        self._mark_dirty()

