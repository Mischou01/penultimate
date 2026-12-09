"""MainWindow's page templates: saving one, starting a page from one, and the
template a section starts its new pages from.

The files themselves are ``io/templates.py``; this is only the doors to it.
"""

from __future__ import annotations

from ...core import feature_use

from datetime import date

from ...core.glass_dialog import glass_choose, glass_confirm, glass_info, glass_text, glass_warn
from ...io.file_io import save_page, save_workspace_metadata_checkpoint
from ...io.templates import (
    FillIns,
    PageTemplate,
    delete_template,
    find_template,
    list_templates,
    page_from_template,
    rename_template,
    save_template,
)
from ...model.page import Page
from ...model.section import Section

_FILL_IN_HINT = (
    "Put {{date}}, {{weekday}}, {{section}} or {{n}} in the page's title or in "
    "a text box, and every new page fills it in."
)


class TemplatesMixin:
    def _templates(self) -> list[PageTemplate]:
        return list_templates(self.current_workspace_path)

    def _fill_ins_for(self, section: Section) -> FillIns:
        return FillIns(when=date.today(), section=section.title, n=len(section.pages) + 1)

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

        include_content = glass_choose(
            self,
            "Save as Template",
            "What should new pages start with?",
            [("Just the layout", False), ("Layout and content", True)],
            detail="The layout is the paper, its format and background. "
            "Content is everything written or placed on it.",
        )
        if include_content is None:
            return
        name = glass_text(
            self,
            "Save as Template",
            "Name the template",
            value=page.title,
            detail=_FILL_IN_HINT,
            confirm="Save",
        )
        if name is None:
            return
        try:
            save_template(
                self.current_workspace_path, page, name, include_content=include_content
            )
        except OSError as exc:
            glass_warn(self, "Save as Template", f"Could not save the template:\n{exc}")

    def _on_new_page_from_template_requested(
        self, section_uid: str, after_page_uid: str, template_uid: str
    ) -> None:
        feature_use.mark("templates")
        section = self._notebook.find_section(section_uid)
        template = find_template(self.current_workspace_path, template_uid)
        if section is None or template is None:
            return
        page = page_from_template(
            template, f"Page {len(section.pages) + 1}", self._fill_ins_for(section)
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

    def _on_delete_template_requested(self, template_uid: str) -> None:
        template = find_template(self.current_workspace_path, template_uid)
        if template is None:
            return
        if not glass_confirm(
            self,
            "Remove Template",
            f"Remove “{template.name}”?",
            detail="Pages already made from it stay as they are. Sections that "
            "started their new pages from it go back to plain pages.",
            confirm="Remove",
        ):
            return
        delete_template(self.current_workspace_path, template_uid)
        orphaned = [s for s in self._notebook.sections if s.default_template == template_uid]
        for section in orphaned:
            section.default_template = ""
        if orphaned:
            self._checkpoint_section_metadata()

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

    def _on_section_template_requested(self, section_uid: str, template_uid: str) -> None:
        section = self._notebook.find_section(section_uid)
        if section is None or section.default_template == template_uid:
            return
        section.default_template = template_uid
        self._checkpoint_section_metadata()

    def _checkpoint_section_metadata(self) -> None:
        if self.current_workspace_path:
            save_workspace_metadata_checkpoint(self.current_workspace_path, self._notebook)
