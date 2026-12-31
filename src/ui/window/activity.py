"""MainWindow: the background-activity pill beside the save square.

Collects what runs on its own and is not otherwise in sight — a sync that
failed or is moving files, a model downloading behind a card that was hidden,
handwriting being read — and hands the toolbar the list, most important first.
A click goes to wherever that activity is explained.
"""

from __future__ import annotations

import time

from PySide6.QtCore import QRect, QTimer

from ..activity_pill import Activity
from ..spotlight import Spotlight

#: Pages left before reading shows at all. Editing a page has it read again a
#: moment later; that is one page, and not worth a word every time.
_READING_BACKLOG = 3
#: A sync round that ends inside this was a quick look with nothing to move,
#: which every interval brings and nobody needs to see.
_SYNC_SHOW_AFTER_MS = 1500
#: This long without an edit before the note about downloads comes up.
_QUIET_S = 2.0


def _megabytes(count: int) -> str:
    return f"{count / 1_000_000:.0f} MB"


class ActivityMixin:
    _reading_shown = False
    _sync_long = False
    _sync_timer: QTimer | None = None
    _download_note: QTimer | None = None
    _spotlight: Spotlight | None = None

    def _refresh_activity(self) -> None:
        activities: list[Activity] = []
        cloud = self._cloud
        if cloud.error:
            activities.append(Activity("sync_error", "alert", "alert", f"Couldn't sync: {cloud.error}"))

        for key, name, card in (
            ("download:handwriting", "handwriting", self._handwriting_setup),
            ("download:voice", "voice", self._voice_setup),
        ):
            # A card on screen shows its own progress; only a hidden one hands over.
            if card is None or not card.downloading or card.isVisible():
                continue
            done, total = card.OFFER.backend.download_progress()
            label = f"Downloading the {name} model"
            if total > 0:
                label += f" — {_megabytes(done)} of {_megabytes(total)}"
            activities.append(Activity(key, "progress", "work", label, done / total if total else 0.0))

        indexer = self._ink_indexer
        if indexer is not None and self._handwriting_enabled and indexer.state() == "working":
            done, total = indexer.counts()
            if total - done >= _READING_BACKLOG:
                self._reading_shown = True
            if self._reading_shown and total:
                activities.append(
                    Activity(
                        "reading",
                        "progress",
                        "work",
                        f"Reading handwriting — {done} of {total} pages",
                        done / total,
                    )
                )
        else:
            self._reading_shown = False

        if cloud.running:
            if self._sync_timer is None:
                self._sync_timer = QTimer(self)
                self._sync_timer.setSingleShot(True)
                self._sync_timer.timeout.connect(self._on_sync_running_long)
            if not self._sync_long and not self._sync_timer.isActive():
                self._sync_timer.start(_SYNC_SHOW_AFTER_MS)
            if self._sync_long:
                activities.append(Activity("syncing", "busy", "ok", cloud.status()))
        else:
            self._sync_long = False
            if self._sync_timer is not None:
                self._sync_timer.stop()

        self._toolbar.set_activities(activities)

    # ── Showing where a download is, once ────────────────────────────

    def _introduce_downloads(self) -> None:
        """After setup: what was asked for there is on its way, and shows here."""
        if self._download_note is None:
            self._download_note = QTimer(self)
            self._download_note.setInterval(400)
            self._download_note.timeout.connect(self._try_introducing_downloads)
        self._download_note.start()

    def _try_introducing_downloads(self) -> None:
        names = [
            name
            for name, card in (
                ("Handwriting search", self._handwriting_setup),
                ("Voice typing", self._voice_setup),
            )
            if card is not None and card.downloading
        ]
        if not names:
            self._download_note.stop()  # it was quicker than this
            return
        pill = self._toolbar.activity_pill()
        # Only between things: never over a word being written.
        busy = (
            self._welcome is not None
            or self._hint_busy()
            or time.monotonic() - max(self._last_example_edit, self._welcome_over_at) < _QUIET_S
        )
        if busy or not pill.is_open():
            return
        self._download_note.stop()
        both = len(names) > 1
        what = f"{names[0]} and voice typing are" if both else f"{names[0]} is"
        self._spotlight = Spotlight(
            self,
            self._pill_place,
            "Downloading in the background",
            f"{what} downloading, and can be used once that is done. These lights fill "
            "up as it goes, and disappear at the end. Click them to see how much is left. "
            "You can start writing in the meantime.",
            self._theme,
        )
        self._spotlight.closed.connect(self._on_spotlight_closed)
        self._spotlight.open()

    def _pill_place(self) -> QRect | None:
        pill = self._toolbar.activity_pill()
        if not pill.is_open():
            return None
        lit = pill.rect().adjusted(0, 8, 0, -8)
        return QRect(pill.mapTo(self, lit.topLeft()), lit.size())

    def _on_spotlight_closed(self) -> None:
        self._spotlight.deleteLater()
        self._spotlight = None
        self._view.setFocus()

    def _on_sync_running_long(self) -> None:
        if self._cloud.running:
            self._sync_long = True
            self._refresh_activity()

    def _on_activity_clicked(self, key: str) -> None:
        if key in {"sync_error", "syncing"}:
            self._open_settings_window("saving")
        elif key == "reading":
            self._open_settings_window("features")
        elif key == "download:handwriting" and self._handwriting_setup is not None:
            self._reveal_setup_card(self._handwriting_setup)
        elif key == "download:voice" and self._voice_setup is not None:
            self._reveal_setup_card(self._voice_setup)

    def _reveal_setup_card(self, card) -> None:
        card.set_theme(self._theme)
        card.show()
        card.raise_()
        geometry = card.card_geometry()
        card.move_card(
            max(16, (self.width() - geometry.width()) // 2),
            max(16, self.height() - geometry.height() - 48),
        )
        card.play_in()
        self._refresh_activity()
