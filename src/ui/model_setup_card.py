"""The card that gets a downloaded model working: the packages, then the model.

Tour material, one beat — the same move ``TourTip`` makes, and for the same
reason: the glass card already reads as "the app is telling you something", so
a one-off explanation should look like one rather than invent a third style.
It is not part of a tour and no scrim comes with it.

What it exists to prevent: a model is a large download, and before this the
first thing that happened when the orb was opened was that download starting,
silently, with nothing on screen but "Thinking…" for a minute or more. An
unexplained pause that long is indistinguishable from a hang. So the size is
stated, the download is asked for, and once it is running the bar is filled
from real bytes rather than a spinner.

The install face is the same idea one step earlier. Optional extras are not in
the base install, so a fresh checkout answered the orb with "Voice not
installed" and stopped there — true, and no help at all. Now it says which
packages and hands over the command that gets them.

Two features want all of that now — dictation and handwriting search — and they
differ only in their words and in which module owns the download. So the faces
live here and the words arrive as a :class:`ModelOffer`; ``voice_setup_card``
and ``handwriting_setup_card`` are the two sets of words.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath
from PySide6.QtWidgets import QLabel, QWidget

from ..core.glass_popup import css_color, css_radius
from ..core.theme import Theme
from .tour_overlay import TourCard

_POLL_MS = 100  # the bar is pulled, not pushed; ten times a second is plenty


@dataclass(frozen=True)
class ModelOffer:
    """What one feature's setup card says, and who does its downloading.

    *backend* is a module with ``download_model(deliver)`` and
    ``download_progress()`` — :mod:`core.speech` or :mod:`core.handwriting`.
    Passing the module rather than two callables keeps the card honest about
    the fact that these are pulled from a worker, not pushed at it.
    """

    backend: object
    #: Run from the checkout with the app's environment active — and the same
    #: line the README gives, so there is only ever one command to keep right.
    install_command: str
    install_title: str
    install_body: str
    offer_title: str
    #: Ends without a full stop: the measured size is appended to it.
    offer_body: str


def _megabytes(byte_count: int) -> str:
    return f"{byte_count / 1e6:.0f} MB"


class _ProgressLine(QWidget):
    """A thin filled track. Hidden entirely when there is nothing to show."""

    HEIGHT = 6

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(self.HEIGHT)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self._fraction = 0.0
        self._track = QColor(0, 0, 0, 40)
        self._fill = QColor("#c96442")

    def set_fraction(self, fraction: float) -> None:
        fraction = min(1.0, max(0.0, fraction))
        if abs(fraction - self._fraction) < 0.001:
            return
        self._fraction = fraction
        self.update()

    def set_colors(self, track: QColor, fill: QColor) -> None:
        self._track = track
        self._fill = fill
        self.update()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        radius = self.HEIGHT / 2.0
        rect = QRectF(0, 0, self.width(), self.HEIGHT)
        track = QPainterPath()
        track.addRoundedRect(rect, radius, radius)
        p.fillPath(track, self._track)
        if self._fraction <= 0.0:
            return
        # Never narrower than it is tall, or the first percent paints as a
        # lozenge with its ends crossing over.
        width = max(self.HEIGHT, rect.width() * self._fraction)
        fill = QPainterPath()
        fill.addRoundedRect(QRectF(0, 0, width, self.HEIGHT), radius, radius)
        p.fillPath(fill, self._fill)


class ModelSetupCard(TourCard):
    """Explains what a feature still needs, then does the part it can.

    Four faces: the missing packages (which only a terminal can fix), the
    download offer, the bar, and — if that goes wrong — the reason and a way
    to try again.
    """

    dismissed = Signal()
    ready = Signal()
    #: Bytes fetched and expected, ticking while a download runs — hidden or
    #: not; (0, 0) once it ends.
    download_progress = Signal(int, int)

    CARD_W = 320

    #: Subclasses supply the words; see :class:`ModelOffer`.
    OFFER: ModelOffer

    def __init__(self, size: int = 0, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("tourCard")
        self._downloading = False
        # Handed in rather than looked up: asking the hub how big the download
        # is means a network round trip, and this runs on the GUI thread.
        self._size = size

        self._progress = _ProgressLine(self)
        self._progress.hide()
        self._command = QLabel(self.OFFER.install_command, self)
        self._command.setObjectName("setupCommand")
        self._command.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._command.hide()
        layout = self.layout()
        if layout is not None:
            layout.insertWidget(3, self._progress)
            layout.insertWidget(4, self._command)

        self._counter.hide()
        self._back_btn.hide()
        self._skip_chapter_btn.hide()

        self._skip_all_btn.setText("Not now")
        self._skip_all_btn.clicked.disconnect()
        self._skip_all_btn.clicked.connect(self.dismissed.emit)
        self._next_btn.setText("Download")
        self._next_btn.clicked.disconnect()
        self._next_btn.clicked.connect(self._on_primary)

        self._poll = QTimer(self)
        self._poll.setInterval(_POLL_MS)
        self._poll.timeout.connect(self._refresh_progress)

        self._needs_install = False
        self._show_offer()

    # ── Faces ────────────────────────────────────────────────────────

    def set_needs_install(self, needs_install: bool) -> None:
        """Which problem the card is here for, re-asked every time it opens."""
        self._needs_install = needs_install
        if needs_install:
            self._show_install()
        elif not self._downloading:
            self._show_offer()

    def _on_primary(self) -> None:
        if self._needs_install:
            self._copy_command()
        else:
            self._start_download()

    def _show_install(self) -> None:
        self._title.setText(self.OFFER.install_title)
        self._body.setText(self.OFFER.install_body)
        self._command.setText(self.OFFER.install_command)
        self._command.show()
        self._next_btn.setText("Copy command")
        self._next_btn.show()
        self._skip_all_btn.setText("Not now")
        self._progress.hide()
        self.adjustSize()

    def _copy_command(self) -> None:
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self.OFFER.install_command)
        # Reopening the card re-asks, so nothing here has to detect the install
        # landing — the button only has to admit it did something.
        self._next_btn.setText("Copied")

    def _show_offer(self) -> None:
        # The size may not have been obtainable — no network, or a hub that did
        # not answer. A number nobody could look up is left out of the sentence
        # rather than guessed at.
        measured = f" It is a {_megabytes(self._size)} download." if self._size else ""
        self._title.setText(self.OFFER.offer_title)
        self._body.setText(f"{self.OFFER.offer_body}{measured}")
        self._next_btn.setText("Download")
        self._next_btn.show()
        self._command.hide()
        self._progress.hide()
        self.adjustSize()

    def start_download(self) -> None:
        """Fetch without being asked here: the user already said yes (setup)."""
        if not self._downloading and not self._needs_install:
            self._start_download()

    def _start_download(self) -> None:
        self._downloading = True
        self._title.setText("Downloading")
        self._body.setText("Starting…")
        self._command.hide()
        self._next_btn.hide()
        self._skip_all_btn.setText("Hide")
        self._progress.set_fraction(0.0)
        self._progress.show()
        self.adjustSize()
        self._poll.start()
        self.OFFER.backend.download_model(self._on_finished)

    def _show_failure(self, error: str) -> None:
        self._title.setText("That did not work")
        self._body.setText(error)
        self._next_btn.setText("Try again")
        self._next_btn.show()
        self._skip_all_btn.setText("Not now")
        self._progress.hide()
        self.adjustSize()

    # ── Progress ─────────────────────────────────────────────────────

    def _refresh_progress(self) -> None:
        done, total = self.OFFER.backend.download_progress()
        self.download_progress.emit(done, total)
        if total <= 0:
            # Between the click and the first byte there is a round trip to work
            # out what to fetch. Saying so beats a bar sitting at zero.
            self._body.setText("Starting…")
            self._progress.hide()
            return
        self._progress.show()
        self._progress.set_fraction(done / total)
        self._body.setText(f"{_megabytes(done)} of {_megabytes(total)}")

    def _on_finished(self, error: object) -> None:
        self._poll.stop()
        self._downloading = False
        self.download_progress.emit(0, 0)
        if isinstance(error, str) and error:
            self._show_failure(error)
            return
        self.ready.emit()

    @property
    def downloading(self) -> bool:
        return self._downloading

    def set_size(self, size: int) -> None:
        """A price that was not known when the card was built."""
        if size == self._size:
            return
        self._size = size
        if not self._downloading and not self._needs_install:
            self._show_offer()

    # ── Appearance ───────────────────────────────────────────────────

    def set_theme(self, theme: Theme) -> None:
        super().set_theme(theme)
        dark = theme.dark
        track = QColor(255, 255, 255, 34) if dark else QColor(0, 0, 0, 34)
        self._progress.set_colors(track, QColor(theme.accent))
        # The card's own sheet is rebuilt from scratch above, so the one rule
        # it does not know about has to be re-appended each time.
        well = QColor(255, 255, 255, 22) if dark else QColor(0, 0, 0, 16)
        self.setStyleSheet(
            self.styleSheet()
            + f"""
            QLabel#setupCommand {{
                background: {css_color(well)};
                border-radius: {css_radius(8)}px;
                padding: 8px 10px;
                font-family: 'JetBrains Mono', 'DejaVu Sans Mono', monospace;
                font-size: 12px;
                color: {theme.text};
            }}
        """
        )
