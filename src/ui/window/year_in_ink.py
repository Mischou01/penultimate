"""MainWindow's side of Year in ink.

Scanning the notebooks for the recap, showing it, saving it as an image, and
offering it when the year turns. The recap itself is core/recap.py,
recap_task.py and ui/recap_view.py.
"""

from __future__ import annotations

from ...core import feature_use

from pathlib import Path

from PySide6.QtWidgets import QFileDialog

from ...core.glass_dialog import glass_warn
from ...core.preferences import get_pref, set_pref


class YearInInkMixin:
    def _recap_sources(self) -> list:
        """Every notebook on the recent list — a year is a year, not a folder."""
        from ...core import recent_notebooks
        from ...core.recap import Source

        entries = recent_notebooks.entries(self.current_workspace_path)
        sources = [Source(entry["path"], entry["name"]) for entry in entries]
        if self.current_workspace_path and not any(e["current"] for e in entries):
            sources.insert(
                0, Source(str(Path(self.current_workspace_path)), self._notebook.title)
            )
        return sources

    def _ensure_recap_scanner(self):
        if self._recap_scanner is None:
            from ...core.recap_task import RecapScanner

            self._recap_scanner = RecapScanner(self)
            self._recap_scanner.progress.connect(self._on_recap_progress)
            self._recap_scanner.finished.connect(self._on_recap_scanned)
            self._recap_scanner.checked.connect(self._on_recap_checked)
        return self._recap_scanner

    def _ensure_recap(self):
        if self._recap is None:
            from ...ui.recap_view import RecapOverlay

            self._recap = RecapOverlay(self)
            self._recap.set_theme(self._theme)
            self._recap.closed.connect(self._view.setFocus)
            self._recap.save_requested.connect(self._save_recap_image)
            self._recap.year_requested.connect(self._show_recap_year)
        return self._recap

    def _open_year_in_ink(self, year: int = 0) -> None:
        """Show the recap, reading the notebooks again if anything changed."""
        feature_use.mark("year_in_ink")
        self._dismiss_settings()
        self._show_canvas()
        self._dismiss_recap_offer()
        self._recap_offer_year = 0
        self._mark_season_seen()
        if self._hints is not None:
            self._hints.dismiss()
        # What is on screen but not yet on disk belongs in the year too.
        self._autosave()
        self._recap_year = int(year or 0)
        overlay = self._ensure_recap()
        overlay.show_loading()
        overlay.open()
        # False means a scan is already running; its answer lands here anyway.
        self._ensure_recap_scanner().start(self._recap_sources())

    def _recap_is_loading(self) -> bool:
        return (
            self._recap is not None
            and self._recap.is_open()
            and self._recap.card.current_uid() == "loading"
        )

    def _on_recap_progress(self, done: int, total: int) -> None:
        if self._recap_is_loading():
            self._recap.show_loading(done, total)

    def _on_recap_scanned(self, result) -> None:
        from ...core.recap import Recap

        if not isinstance(result, Recap):
            if self._recap_is_loading():
                self._recap.show_message(
                    "The year could not be read", f"{type(result).__name__}: {result}"
                )
            return
        if self._recap_is_loading():
            self._recap.show_recap(result, self._recap_year or result.default_year())

    def _show_recap_year(self, year: int) -> None:
        scanner = self._recap_scanner
        if self._recap is not None and scanner is not None and scanner.last is not None:
            self._recap.show_recap(scanner.last, year)

    def _save_recap_image(self) -> None:
        overlay = self._recap
        if overlay is None or not overlay.is_open():
            return
        pixmap = overlay.capture()  # before the dialog covers anything
        name = f"year-in-ink-{overlay.year}.png"
        path, _ = QFileDialog.getSaveFileName(
            self, "Save as Image", str(Path.home() / name), "PNG images (*.png)"
        )
        overlay.card.setFocus()
        if not path:
            return
        if not path.lower().endswith(".png"):
            path += ".png"
        if not pixmap.save(path, "PNG"):
            glass_warn(self, "Save as Image", f"Could not write {path}.")

    def _mark_season_seen(self) -> None:
        """Whoever opened the recap this season needs no offer of it at the next launch."""
        from datetime import date

        from ...core.recap import season_year

        year = season_year(date.today())
        if year is not None and int(get_pref("recap_offered_year")) < year:
            _offer_done(year)

    def _maybe_offer_year_in_ink(self) -> bool:
        """Around the turn of the year, check the year has ink and offer it."""
        from datetime import date

        from ...core.recap import offer_year_due

        try:
            snoozed = date.fromisoformat(str(get_pref("recap_offer_snoozed_until")))
        except ValueError:
            snoozed = None
        year = offer_year_due(date.today(), int(get_pref("recap_offered_year")), snoozed)
        if year is None:
            return False
        self._recap_offer_year = year
        # Not the whole year's scan: that held the window back until the card
        # came. Whether the year has any ink at all is one file, usually.
        self._ensure_recap_scanner().check(self._recap_sources(), year)
        return True

    def _on_recap_checked(self, year: int, has_ink: bool) -> None:
        if year == self._recap_offer_year:
            self._maybe_show_recap_offer(has_ink)

    def _maybe_show_recap_offer(self, has_ink: bool) -> None:
        year, self._recap_offer_year = self._recap_offer_year, 0
        if not year:
            return
        if self._recap is not None and self._recap.is_open():
            return  # busy with something else; January has other launches
        if not has_ink:
            _offer_done(year)
            return  # nothing to look back on, and nothing to ask again
        # Shown is not seen: closing the app with the card up asks again at
        # the next launch. Only Take a look or Later settle it.
        from ...ui.recap_view import RecapOffer

        offer = RecapOffer(self, year)
        offer.set_theme(self._theme)
        offer.accepted.connect(lambda: self._open_year_in_ink(year))
        offer.declined.connect(lambda: self._later_recap_offer(year))
        self._recap_offer = offer
        offer.place(self.rect())
        offer.show()
        offer.raise_()
        offer.play_in()

    def _later_recap_offer(self, year: int) -> None:
        """Ask again a few launches on; the last Later of the season ends it."""
        from datetime import date, timedelta

        from ...core.recap import OFFER_LATER_DAYS, OFFER_MAX_LATERS

        laters = int(get_pref("recap_offer_laters")) + 1
        if laters >= OFFER_MAX_LATERS:
            _offer_done(year)
        else:
            set_pref("recap_offer_laters", laters)
            until = date.today() + timedelta(days=OFFER_LATER_DAYS)
            set_pref("recap_offer_snoozed_until", until.isoformat())
        self._dismiss_recap_offer()

    def _dismiss_recap_offer(self) -> None:
        if self._recap_offer is not None:
            self._recap_offer.hide()
            self._recap_offer.deleteLater()
            self._recap_offer = None


def _offer_done(year: int) -> None:
    """The season's offer is settled: nothing more to ask until next year's."""
    set_pref("recap_offered_year", year)
    set_pref("recap_offer_laters", 0)
    set_pref("recap_offer_snoozed_until", "")
