"""MainWindow's side of handwriting search.

The indexer that reads ink into searchable text, its first-run model setup card
and progress, and Copy ink as text. Recognition itself is core/ink_indexer.py
and io/ink_index.py.
"""

from __future__ import annotations

from ...core.glass_dialog import glass_info
from ...core.preferences import set_pref


class InkSearchMixin:
    def _ensure_ink_indexer(self):
        """Build the background walker on first need, never before.

        Imported here rather than at the top of the module for the reason the
        voice orb is: it pulls in onnxruntime and numpy, and an install that
        never switches this on should not pay for either at launch.
        """
        if self._ink_indexer is None:
            from ...core.ink_indexer import InkIndexer

            indexer = InkIndexer(self)
            indexer.progress.connect(self._on_ink_progress)
            indexer.state_changed.connect(self._on_ink_state)
            indexer.page_indexed.connect(self._on_page_indexed)
            self._ink_indexer = indexer
        return self._ink_indexer

    def _ink_lookup(self):
        """The recognised-handwriting reader for the open workspace, if any."""
        if not (self._handwriting_enabled and self.current_workspace_path):
            return None
        path = str(self.current_workspace_path)
        if self._ink_reader is None or str(self._ink_reader.workspace_path) != path:
            from ...io import ink_index

            self._ink_reader = ink_index.reader(path)
        return self._ink_reader

    def _start_ink_indexing_when_ready(self) -> None:
        """Start the pass once the worker has found and opened the model.

        Asked of the worker rather than here: the answer imports
        huggingface_hub and onnxruntime, which would stall the GUI thread.
        """
        if not self._handwriting_enabled or self._notebook is None:
            return
        from ...core import handwriting

        handwriting.check_ready(self._on_handwriting_ready)

    def _start_ink_indexing(self) -> None:
        if not self._handwriting_enabled or self._notebook is None:
            return
        indexer = self._ensure_ink_indexer()
        page = self._scene.current_page
        indexer.set_current_page(page.uid if page is not None else None)
        indexer.set_enabled(True)
        indexer.set_workspace(self._notebook, self.current_workspace_path)

    def _on_handwriting_search_toggled(self, enabled: bool) -> None:
        """Switch handwriting search on or off.

        Switching it off stops the pass and stands the copy shortcut down, but
        deliberately leaves ``.index/`` where it is: the work is expensive, the
        files are small, and somebody who switches it back on next week should
        not have to sit through the whole notebook again. "Read everything
        again" is the button that throws it away, and it says so.
        """
        self._handwriting_enabled = bool(enabled)
        set_pref("experimental_handwriting_search", self._handwriting_enabled)
        self._shortcuts.set_available("copy_ink_as_text", self._handwriting_enabled)
        if not self._handwriting_enabled:
            self._hide_handwriting_setup()
            if self._ink_indexer is not None:
                self._ink_indexer.set_enabled(False)
            self._ink_reader = None
            self._push_handwriting_state()
            return

        from ...core import handwriting

        handwriting.check_ready(self._on_handwriting_ready)
        self._start_ink_indexing()
        self._push_handwriting_state()

    def _on_handwriting_ready(self, payload) -> None:
        """The worker's answer about the packages and the model."""
        if not self._handwriting_enabled:
            return
        ready = bool(getattr(payload, "ready", False))
        installed = bool(getattr(payload, "installed", True))
        if ready:
            self._hide_handwriting_setup()
            self._start_ink_indexing()
            return
        self._show_handwriting_setup(
            int(getattr(payload, "download_bytes", 0) or 0), installed
        )

    def _show_handwriting_setup(self, size: int, installed: bool) -> None:
        tour = self._tour
        if tour is not None and tour.is_running():
            # Switched on in setup, the card would land on the tour's first
            # card: it waits until the tour is done or skipped.
            if not getattr(self, "_handwriting_waits_for_tour", False):
                self._handwriting_waits_for_tour = True

                def after_tour() -> None:
                    tour.finished.disconnect(after_tour)
                    self._handwriting_waits_for_tour = False
                    self._start_ink_indexing_when_ready()

                tour.finished.connect(after_tour)
            return
        card = self._handwriting_setup
        if card is not None and card.downloading and not card.isVisible():
            return  # fetching quietly after setup; the activity pill shows it
        card = self._handwriting_card(size)
        card.set_needs_install(not installed)
        card.set_theme(self._theme)
        card.show()
        card.raise_()
        self._position_handwriting_setup()
        card.play_in()
        self._refresh_activity()

    def _handwriting_card(self, size: int):
        card = self._handwriting_setup
        if card is None:
            from ...ui.handwriting_setup_card import HandwritingSetupCard

            card = HandwritingSetupCard(size, self)
            card.dismissed.connect(self._hide_handwriting_setup)
            card.ready.connect(self._on_handwriting_model_ready)
            card.download_progress.connect(self._refresh_activity)
            self._handwriting_setup = card
        card.set_size(size)
        return card

    def _position_handwriting_setup(self) -> None:
        card = self._handwriting_setup
        if card is None or not card.isVisible():
            return
        geometry = card.card_geometry()
        card.move_card(
            max(16, (self.width() - geometry.width()) // 2),
            max(16, self.height() - geometry.height() - 48),
        )

    def _hide_handwriting_setup(self) -> None:
        # Hiding is not cancelling: a download already running stays running on
        # the worker, exactly as the voice card's "Hide" behaves.
        if self._handwriting_setup is not None:
            self._handwriting_setup.hide()
            self._refresh_activity()

    def _on_handwriting_model_ready(self) -> None:
        self._hide_handwriting_setup()
        self._start_ink_indexing()

    def _on_ink_progress(self, done: int, total: int) -> None:
        self._push_handwriting_state(done=done, total=total)
        self._refresh_activity()

    def _on_ink_state(self, state: str) -> None:
        if state == "needs_model" and self._handwriting_enabled:
            from ...core import handwriting

            handwriting.check_ready(self._on_handwriting_ready)
        self._push_handwriting_state()
        self._refresh_activity()

    def _on_page_indexed(self, page_uid: str) -> None:
        if self._ink_reader is not None:
            self._ink_reader.invalidate(page_uid)

    def _on_handwriting_reindex_requested(self) -> None:
        if not self.current_workspace_path:
            return
        from ...io import ink_index

        ink_index.clear(self.current_workspace_path)
        self._ink_reader = None
        if self._ink_indexer is not None:
            self._ink_indexer.rescan()

    def _push_handwriting_state(self, done: int = -1, total: int = -1) -> None:
        window = self._settings_window
        if window is None:
            return
        indexer = self._ink_indexer
        if done < 0 or total < 0:
            done, total = indexer.counts() if indexer is not None else (0, 0)
        state = indexer.state() if indexer is not None else "off"
        window.set_handwriting_state(
            enabled=self._handwriting_enabled,
            state=state,
            done=done,
            total=total,
        )

    def _copy_ink_as_text(self) -> None:
        """Put the recognised words for the selected ink on the clipboard.

        Answered from the index wherever it can be — a selection whose page has
        been read is instant, which is the common case and the reason each
        indexed line remembers which strokes it came from. A page not read yet
        says so rather than silently copying nothing.
        """
        if not self._handwriting_enabled:
            return
        from ...core.ink_indexer import lines_for_strokes
        from ...core.stroke_item import StrokeItem

        uids = {
            item.stroke.uid
            for item in self._scene.selectedItems()
            if isinstance(item, StrokeItem)
        }
        if not uids:
            glass_info(
                self,
                "Nothing selected",
                "Select some handwriting with the select tool first.",
            )
            return
        page = self._scene.current_page
        lookup = self._ink_lookup()
        lines = lookup(page.uid) if (lookup and page is not None) else []
        text = lines_for_strokes(lines, uids)
        if not text:
            glass_info(
                self,
                "Not read yet",
                "This page has not been read, or the recogniser could not make "
                "out the selected handwriting. Pages are read in the "
                "background; Settings \u203a Tools says how far along it is.",
            )
            return
        # Silent on success, like every other copy: the paste is the feedback.
        self._scene.copy_text_to_clipboard(text)
