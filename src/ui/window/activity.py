"""MainWindow: the background-activity pill beside the save square.

Collects what runs on its own and is not otherwise in sight — a sync that
failed or is moving files, a model downloading behind a card that was hidden,
handwriting being read — and hands the toolbar the list, most important first.
A click goes to wherever that activity is explained.
"""

from __future__ import annotations

from PySide6.QtCore import QTimer

from ..activity_pill import Activity

#: Pages left before reading shows at all. Editing a page has it read again a
#: moment later; that is one page, and not worth a word every time.
_READING_BACKLOG = 3
#: A sync round that ends inside this was a quick look with nothing to move,
#: which every interval brings and nobody needs to see.
_SYNC_SHOW_AFTER_MS = 1500


def _megabytes(count: int) -> str:
    return f"{count / 1_000_000:.0f} MB"


class ActivityMixin:
    _reading_shown = False
    _sync_long = False
    _sync_timer: QTimer | None = None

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
