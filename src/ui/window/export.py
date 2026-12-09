"""MainWindow's way out for pages: PDF, the static site, and printing.

The rendering lives in core/page_export.py. This is the dialogs around it,
which pages go, and the progress while they do.
"""

from __future__ import annotations

from ...core import feature_use

import shutil
import tempfile
from pathlib import Path
from typing import cast

from PySide6.QtCore import QRectF, QSize
from PySide6.QtGui import QPixmap
from PySide6.QtPrintSupport import QPrinter
from PySide6.QtWidgets import QFileDialog

from ...core import page_export
from ...core.glass_dialog import glass_choose, glass_confirm, glass_info, glass_warn
from ...core.preferences import flush as flush_prefs
from ...core.preferences import get_pref, set_pref
from ...io.publish import (
    DEFAULT_BRANCH,
    PublishError,
    Target,
    gh_account,
    has_gh,
    repo_name_for,
    unpublish,
)
from ...io.site import RenderedSection, build_site
from ...model.page import Page
from ..page_html import render_page


class ExportMixin:
    def _export_pdf(self) -> None:
        feature_use.mark("export")
        self._scene.sync_text_items_to_model()

        pages = [page for section in self._notebook.sections for page in section.pages]
        if not pages:
            glass_info(self, "Export", "There are no pages to export.")
            return

        default_name = page_export.safe_filename(self._notebook.title, "notebook")
        self._export_pages_to_pdf(pages, default_name, "Export")

    # The save dialog's filter list *is* the format picker — choosing "PNG"
    # and choosing a name are one step instead of two.
    _EXPORT_FILTERS = (
        "PDF document (*.pdf);;"
        "PNG image (*.png);;"
        "SVG vector image (*.svg);;"
        "Web page (*.html)"
    )
    _FILTER_SUFFIX = {"PDF": ".pdf", "PNG": ".png", "SVG": ".svg", "Web": ".html"}

    def _export_pages_to_pdf(
        self, pages: list[Page], default_name: str, dialog_title: str
    ) -> None:
        if not pages:
            glass_info(self, dialog_title, "There are no pages to export.")
            return

        default_path = Path(self._notebook_dialog_dir(ensure_notebooks_dir=False))
        path, chosen = QFileDialog.getSaveFileName(
            self,
            dialog_title,
            str(default_path / f"{default_name}.pdf"),
            self._EXPORT_FILTERS,
        )
        if not path:
            return

        output_path = Path(path)
        # An explicit extension wins; otherwise the picked filter names it.
        suffix = output_path.suffix.lower()
        if suffix not in {".pdf", ".png", ".svg", ".html"}:
            suffix = self._FILTER_SUFFIX.get(chosen.split(" ")[0], ".pdf")
            output_path = output_path.with_suffix(suffix)
        self._write_export(output_path, pages, suffix, dialog_title)

    def _write_export(
        self, output_path: Path, pages: list[Page], suffix: str, dialog_title: str
    ) -> None:
        options = dict(
            title=self._notebook.title,
            workspace=self.current_workspace_path,
            dark=self._theme_is_dark,
        )
        try:
            if suffix == ".pdf":
                written = [page_export.write_pages_pdf(output_path, pages, **options)]
            elif suffix == ".html":
                written = [self._write_pages_site(output_path, pages)]
            else:
                written = page_export.write_pages_images(
                    output_path, pages, suffix, **options
                )
        except Exception as exc:
            glass_warn(self, dialog_title, f"Failed to export:\n{exc}")
            return

        if len(written) == 1:
            glass_info(self, dialog_title, "Exported to", path=str(written[0]))
        else:
            glass_info(
                self,
                dialog_title,
                f"Exported {len(written)} pages to",
                path=str(written[0].parent),
            )

    def _write_pages_site(
        self, output_path: Path, pages: list[Page], *, text_mode: str | None = None
    ) -> Path:
        """Every page as a small static website, returning its index.

        A website is a folder, not a file, so the name picked in the save dialog
        names the *folder* and the link to open is the ``index.html`` inside it.

        Pages are grouped back into their sections rather than published as a
        flat list: the section is how the notebook is organised, so it is what
        the contents page should show.
        """
        if text_mode is None:
            text_mode = str(get_pref("publish_text_mode"))

        wanted = {page.uid for page in pages}
        workspace = self.current_workspace_path
        export_scene = page_export.build_export_scene(dark=self._theme_is_dark)
        sections: list[RenderedSection] = []
        try:
            for section in self._notebook.sections:
                rendered = [
                    render_page(
                        export_scene,
                        page,
                        page_export.load_into(export_scene, page, workspace),
                        text_mode=text_mode,
                        workspace=workspace,
                    )
                    for page in section.pages
                    if page.uid in wanted
                ]
                if rendered:
                    sections.append(
                        RenderedSection(section.uid, section.title, rendered)
                    )
        finally:
            export_scene.clear_active_page()

        root = output_path.with_suffix("")
        build_site(
            root,
            title=self._notebook.title,
            sections=sections,
            text_mode=text_mode,
        )
        return root / "index.html"

    # ── publishing to the web ─────────────────────────────────────────

    def _publish_scope_pages(self, dialog_title: str) -> list[Page] | None:
        """Ask what to publish, the way printing asks what to print.

        The whole notebook is never the default and never the only option: a
        notebook holds whatever its owner put in it, and this is the one action
        in the app that makes something public.
        """
        self._scene.sync_text_items_to_model()

        page = self._scene.current_page
        location = self._workspace.locate_page(page.uid) if page is not None else None
        section = self._workspace.find_section(location[0]) if location is not None else None
        visible = [s for s in self._notebook.sections if not s.hidden]
        all_pages = [p for s in visible for p in s.pages]
        if not all_pages:
            glass_info(self, dialog_title, "There are no pages to publish.")
            return None

        # Subsections come along, as they do when a section is printed.
        branch = self._section_tree_pages(section.uid) if section is not None else []
        choices: list[tuple[str, str]] = []
        if page is not None:
            choices.append(("This page", "page"))
        if len(branch) > 1:
            choices.append((f"This section ({len(branch)})", "section"))
        choices.append((f"Whole notebook ({len(all_pages)})", "notebook"))

        scope = glass_choose(
            self,
            dialog_title,
            "What would you like to publish?",
            choices,
            detail="Anyone with the link can read it.",
            cancel_value=None,
        )
        if scope is None:
            return None
        if scope == "page" and page is not None:
            return [page]
        if scope == "section" and branch:
            return branch

        # The whole notebook is the one scope that can publish something the
        # user has forgotten is in there, so it is asked about twice.
        named = ", ".join(s.title for s in visible[:4])
        if len(visible) > 4:
            named += f" and {len(visible) - 4} more"
        if not glass_confirm(
            self,
            dialog_title,
            f"All {len(all_pages)} pages?",
            detail=named,
            confirm="Publish everything",
            destructive=False,
        ):
            return None
        return all_pages

    def _discard_previews(self) -> None:
        """Throw away the preview sites built this session."""
        for directory in self._preview_dirs:
            shutil.rmtree(directory, ignore_errors=True)
        self._preview_dirs.clear()

    def _preview_site(self) -> None:
        """Build the site into a scratch folder and open it in a browser.

        Where you find out whether the words sit where they should, and exactly
        what would become public, before any of it does.
        """
        pages = self._publish_scope_pages("Preview")
        if pages is None:
            return

        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        target = Path(tempfile.mkdtemp(prefix="penultimate-preview-"))
        try:
            index = self._write_pages_site(target / "preview.html", pages)
        except Exception as exc:
            glass_warn(self, "Preview", f"Could not build the preview:\n{exc}")
            return

        self._preview_dirs.append(target)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(index)))
        glass_info(
            self,
            "Preview",
            f"Built {len(pages)} page{'s' if len(pages) != 1 else ''}. "
            "Nothing has been published.",
            path=str(index),
        )

    def _on_publish_page_requested(self, section_uid: str, page_uid: str) -> None:
        page = self._workspace.find_page(section_uid, page_uid)
        if page is not None:
            self._publish_to_web([page])

    def _on_publish_section_requested(self, section_uid: str) -> None:
        self._publish_to_web(self._section_tree_pages(section_uid))

    def _publish_to_web(self, pages: list[Page] | None = None) -> None:
        """Build *pages*, or the ones asked for, and push them to GitHub Pages."""
        feature_use.mark("publish")
        if pages is not None:
            self._scene.sync_text_items_to_model()
            if not pages:
                glass_info(self, "Publish", "There are no pages to publish.")
                return
        if not has_gh():
            glass_warn(
                self,
                "Publish",
                "Publishing needs the GitHub CLI, which is not installed.",
                detail="Install it from cli.github.com, then run `gh auth login`.",
            )
            return

        account = self._measure_gh_account()
        if account is None:
            glass_warn(
                self,
                "Publish",
                "The GitHub CLI is installed but not signed in.",
                detail="Run `gh auth login` in a terminal, then try again.",
            )
            return

        if self._publisher.busy():
            glass_info(self, "Publish", "A publish is already running.")
            return

        if pages is None:
            pages = self._publish_scope_pages("Publish")
        if pages is None:
            return

        repo = str(get_pref("publish_repo")) or repo_name_for(self._notebook.title)
        private = bool(get_pref("publish_private"))
        target = Target(
            owner=account,
            repo=repo,
            branch=str(get_pref("publish_branch")) or DEFAULT_BRANCH,
            private=private,
        )

        # The last thing said before it becomes public, and the one place the
        # address is shown before it exists.
        if not glass_confirm(
            self,
            "Publish",
            f"Publish {len(pages)} page{'s' if len(pages) != 1 else ''} to the web?",
            detail=(
                f"Anyone with the link can read them: {target.url}\n"
                f"The files go to a {'private' if private else 'public'} "
                f"repository, {target.slug}."
                # Every publish is the whole site, so a single page takes the
                # place of a notebook published before it.
                + (
                    "\nThis replaces what is published there now."
                    if get_pref("publish_last_url")
                    else ""
                )
            ),
            confirm="Publish",
            destructive=False,
        ):
            return

        staging = Path(tempfile.mkdtemp(prefix="penultimate-publish-"))
        self._preview_dirs.append(staging)
        try:
            self._write_pages_site(staging / "site.html", pages)
        except Exception as exc:
            glass_warn(self, "Publish", f"Could not build the site:\n{exc}")
            return

        set_pref("publish_repo", target.repo)
        flush_prefs()
        self._publisher.start(staging / "site", target)

    def _on_publish_step(self, message: str) -> None:
        if self._settings_window is not None:
            self._settings_window.set_publish_message(message)

    def _on_publish_finished(self, result: object) -> None:
        if self._settings_window is not None:
            self._settings_window.set_publish_message("")
        if not result.ok:
            glass_warn(self, "Publish", "Could not publish:", detail=result.error)
            return

        # A declined site has an address that does not answer, so it is not
        # remembered as one: the page would offer a dead link, and "Take it
        # down" — which is enabled by having published something — would offer
        # to stop serving a site nobody is serving.
        set_pref("publish_last_url", "" if result.pages_declined else result.url or "")
        flush_prefs()
        self._sync_settings_window_from_state()

        if result.pages_declined:
            glass_info(
                self,
                "Publish",
                "The site is uploaded, but GitHub would not turn the web page on.",
                detail=(
                    "Serving a site from a private repository needs GitHub "
                    "Pro. Switch the repository back to public, or upgrade the "
                    f"plan. The files are in {result.target.slug}."
                    if result.target.private
                    else "The files are in "
                    f"{result.target.slug}, ready for Pages to be turned on."
                ),
            )
            return

        glass_info(
            self,
            "Publish",
            "Published. It can take a minute for the address to answer.",
            detail=result.url or result.target.url,
        )

    # ── printing ──────────────────────────────────────────────────────

    def _print_notebook(self) -> None:
        """Ask what to print before building a preview of it.

        The preview holds every page it renders in memory at once, so sending
        the whole notebook is a deliberate choice rather than what a shortcut
        does by default — and the counts are on the buttons to make it one.
        """
        feature_use.mark("export")
        self._scene.sync_text_items_to_model()

        page = self._scene.current_page
        location = self._workspace.locate_page(page.uid) if page is not None else None
        section = self._workspace.find_section(location[0]) if location is not None else None
        all_pages = [p for s in self._notebook.sections for p in s.pages]

        choices: list[tuple[str, str]] = []
        if page is not None:
            choices.append(("This page", "page"))
        if section is not None and len(section.pages) > 1:
            choices.append((f"This section ({len(section.pages)})", "section"))
        choices.append((f"Whole notebook ({len(all_pages)})", "notebook"))

        # Nothing to ask when every option would print the same sheet.
        if len(choices) == 1 or len(all_pages) <= 1:
            scope = choices[0][1]
        else:
            scope = glass_choose(
                self,
                "Print",
                "What would you like to print?",
                choices,
                cancel_value=None,
            )
        if scope is None:
            return

        if scope == "page" and page is not None:
            self._print_pages([page], "Print Page")
        elif scope == "section" and section is not None:
            self._print_pages(list(section.pages), "Print Section")
        else:
            self._print_pages(all_pages, "Print")

    def _on_print_page_requested(self, section_uid: str, page_uid: str) -> None:
        page = self._workspace.find_page(section_uid, page_uid)
        if page is None:
            return
        self._scene.sync_text_items_to_model()
        self._print_pages([page], "Print or Export", name=page.title)

    def _on_print_section_requested(self, section_uid: str) -> None:
        section = self._workspace.find_section(section_uid)
        if section is None:
            return
        self._scene.sync_text_items_to_model()
        self._print_pages(
            self._section_tree_pages(section_uid), "Print or Export", name=section.title
        )

    def _print_pages(self, pages: list[Page], dialog_title: str, name: str = "") -> None:
        if not pages:
            glass_info(self, dialog_title, "There are no pages to print.")
            return

        from ...ui.print_dialog import PrintDialog, PrintOptions

        doc_name = page_export.safe_filename(name or self._notebook.title, "notebook")
        # One scene for the whole session: every preview reloads the page into
        # it, and building a CanvasScene per repaint is the expensive half.
        preview_scene = page_export.build_export_scene(dark=self._theme_is_dark)
        # Which page that scene is currently holding, and how big it came out.
        # The dialog asks for a sheet count and then for a render of the same
        # page; without this each of those is a fresh load of its content.
        held: dict[str, object] = {"key": None, "rect": QRectF()}

        def export_rect_for(page: Page, include_header: bool) -> QRectF:
            key = (id(page), include_header)
            if held["key"] != key:
                preview_scene._suppress_page_header = not include_header
                held["rect"] = page_export.load_into(
                    preview_scene, page, self.current_workspace_path
                )
                held["key"] = key
            return cast(QRectF, held["rect"])

        def sheets_of(page: Page, options: PrintOptions) -> tuple[list[QRectF], bool]:
            rect = export_rect_for(page, options.include_header)
            sheets = page_export.print_sheet_rects(page, rect)
            if options.split:
                return sheets, options.fit
            return [rect], page_export.one_sheet_fit(options.fit, len(sheets))

        def sheet_count(index: int, options: PrintOptions) -> int:
            page = pages[index]
            # A fixed page knows its stack without its content being read.
            rects = page.sheet_rects()
            if rects:
                return len(rects)
            return len(sheets_of(page, options)[0])

        def render(
            index: int, sheet: int, printer: QPrinter, size: QSize,
            options: PrintOptions,
        ) -> QPixmap | None:
            rects, fit = sheets_of(pages[index], options)
            source = rects[min(max(0, sheet), len(rects) - 1)]
            return page_export.render_print_preview(
                preview_scene, source, printer, size, fit=fit, dpr=self.devicePixelRatioF()
            )

        try:
            request = PrintDialog(
                self,
                title=dialog_title,
                page_count=len(pages),
                render=render,
                sheet_count=sheet_count,
                can_split=any(page_export.page_splits(page) for page in pages),
                doc_name=doc_name,
                start_dir=self._notebook_dialog_dir(ensure_notebooks_dir=False),
            ).exec()
        finally:
            preview_scene.clear_active_page()
        if request is None:
            return
        if request.export_format:
            self._write_export(
                Path(request.export_path),
                [pages[index] for index in request.pages],
                f".{request.export_format}",
                dialog_title,
            )
            return

        request.printer.setDocName(doc_name)
        try:
            page_export.paint_pages_to_device(
                request.printer,
                [pages[index] for index in request.pages],
                workspace=self.current_workspace_path,
                dark=self._theme_is_dark,
                fit_to_device=True,
                include_header=request.options.include_header,
                fit=request.options.fit,
                split=request.options.split,
            )
        except Exception as exc:
            glass_warn(self, dialog_title, f"Failed to print:\n{exc}")
            return

        if request.pdf_path:
            glass_info(self, dialog_title, "Saved to", path=request.pdf_path)

    def _push_publish_state(self) -> None:
        """Tell the Publishing page what is true right now.

        The account is still *measured* rather than remembered — a token can be
        revoked between one publish and the next — but the measuring happens on
        a pool thread (see _refresh_gh_account) and lands here through
        _on_gh_account. This method only reads what came back, because it is
        reached from every pane switch and every page click.
        """
        window = self._settings_window
        if window is None:
            return
        window.set_publish_state(
            account=self._gh_account,
            gh_installed=has_gh(),
            text_mode=str(get_pref("publish_text_mode")),
            last_url=str(get_pref("publish_last_url")),
            busy=self._publisher.busy(),
            private=bool(get_pref("publish_private")),
            checking=not self._gh_account_known,
        )

    def _refresh_gh_account(self) -> None:
        """Re-measure the signed-in account in the background."""
        self._publisher.check_account()

    def _measure_gh_account(self) -> str | None:
        """Ask now, and wait for the answer.

        Only for the two moments the user has asked us to touch their GitHub
        account — publishing and unpublishing — where acting on a stale login
        would push to the wrong place. Everywhere else reads the cache.
        """
        account = gh_account()
        self._on_gh_account(account or "")
        return account

    def _on_gh_account(self, login: str) -> None:
        """Adopt the login the pool thread found, and redraw if it moved."""
        account = login or None
        changed = not self._gh_account_known or account != self._gh_account
        self._gh_account = account
        self._gh_account_known = True
        if changed:
            self._push_publish_state()

    def _check_published_site(self) -> None:
        """Ask GitHub whether the address we remember is still being served.

        A site can be taken down anywhere — the repository deleted from the
        web, Pages switched off — and nothing tells us. Without this the page
        offers a link that answers with a 404, so the address is re-measured
        whenever the page carrying it opens. Off the GUI thread: it is a
        network call, and the page is already on screen.
        """
        if not str(get_pref("publish_last_url")):
            return
        self._publisher.check_site(
            str(get_pref("publish_repo")),
            str(get_pref("publish_branch")) or DEFAULT_BRANCH,
        )

    def _on_site_checked(self, known: bool, url: str) -> None:
        """Adopt what GitHub actually serves — but only when it could say."""
        remembered = str(get_pref("publish_last_url"))
        if not known or not remembered or url == remembered:
            return
        set_pref("publish_last_url", url)
        flush_prefs()
        self._push_publish_state()
        if not url and self._settings_window is not None:
            self._settings_window.set_publish_message(
                "That site is not being served any more. Publishing puts it back."
            )

    def _on_publish_text_mode_changed(self, mode: str) -> None:
        set_pref("publish_text_mode", mode)
        flush_prefs()

    def _on_publish_private_toggled(self, private: bool) -> None:
        # Remembered, not applied: the repository is brought to this visibility
        # by the next publish, which is the only moment the user has agreed to
        # us touching their GitHub account.
        set_pref("publish_private", private)
        flush_prefs()

    def _unpublish_site(self) -> None:
        """Stop serving the site, leaving the files where they are."""
        account = self._measure_gh_account()
        repo = str(get_pref("publish_repo"))
        if account is None or not repo:
            return
        target = Target(
            owner=account,
            repo=repo,
            branch=str(get_pref("publish_branch")) or DEFAULT_BRANCH,
        )
        if not glass_confirm(
            self,
            "Take it down",
            "Stop serving this site?",
            detail=(
                f"{target.url} will stop answering, and the published copy of "
                "the pages is removed. Your notebook is untouched — publishing "
                "again puts the site back."
            ),
            confirm="Take it down",
        ):
            return
        try:
            unpublish(target)
        except PublishError as exc:
            glass_warn(self, "Take it down", "Could not take it down:", detail=str(exc))
            return
        set_pref("publish_last_url", "")
        flush_prefs()
        self._push_publish_state()
        glass_info(self, "Take it down", "The site is no longer being served.")

    def _section_tree_pages(self, section_uid: str) -> list[Page]:
        """Every page under a section, its subsections included, in reading order."""
        return [
            page
            for branch in self._notebook.section_subtree(section_uid)
            for page in branch.pages
        ]
