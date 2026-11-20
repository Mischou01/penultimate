"""Guided tour: a core chapter on first run, opt-in chapters on demand.

The controller owns the scrim and the card and walks a :class:`TourChapter`
step by step. Steps name their spotlight target by *key* rather than holding a
widget, so the tour never reaches into the toolbar's internals and a target
that no longer exists degrades to a centred card instead of a crash.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QWidget

from ..core.preferences import (
    add_to_pref_set,
    clear_pref_set,
    get_pref,
    get_pref_set,
    set_pref,
)
from ..core.theme import Theme, build
from .tour_overlay import TourCard, TourScrim, TourTip

# Where the card sits relative to the spotlight. AUTO picks the side with the
# most room, which is what you want for anything the user can resize.
AUTO = "auto"
CENTER = "center"


@dataclass(frozen=True)
class TourStep:
    title: str
    body: str
    target: str | None = None  # key into the host's target registry
    placement: str = AUTO
    dim: int = 150  # scrim alpha; 0 hands the app back to the user
    next_label: str = "Done"  # only the last step's button wears it
    # Something the host opens for this step — Settings at a page, a panel —
    # so the step can point at the real thing instead of describing a path.
    stage: str | None = None
    # The target pulses and takes clicks through the scrim; clicking it is
    # the same as Next.
    click: bool = False


@dataclass(frozen=True)
class TourChapter:
    uid: str
    title: str
    summary: str
    steps: tuple[TourStep, ...] = field(default_factory=tuple)
    core: bool = False
    # Short form for the settings chips. Chip text sets the popup's width, and
    # the popup is a narrow column — the descriptive title goes on the card.
    chip: str = ""

    def chip_label(self) -> str:
        return self.chip or self.title


class TourController(QObject):
    """Drives a chapter over the window. One instance per :class:`MainWindow`."""

    finished = Signal()

    MARGIN = 16  # card-to-window and card-to-spotlight gap
    # A stage's surface animates in; the spotlight is placed once it has
    # settled, and checked again after the entrance.
    STAGE_SETTLE_MS = (60, 380)

    def __init__(
        self,
        host: QWidget,
        targets: dict[str, Callable[[], QWidget | QRect | None]],
        stages: dict[str, tuple[Callable[[], None], Callable[[], None]]] | None = None,
        lookup: Callable[[str], QWidget | QRect | None] | None = None,
    ) -> None:
        super().__init__(host)
        self._host = host
        self._targets = targets
        self._stages = stages or {}
        self._lookup = lookup  # for keys built on the fly, e.g. a settings group
        self._stage: str | None = None
        self._click_rect: QRectF | None = None
        self._settle: list[QTimer] = []
        for delay in self.STAGE_SETTLE_MS:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(delay)
            timer.timeout.connect(self._resettle)
            self._settle.append(timer)
        self._chapter: TourChapter | None = None
        self._index = 0
        self._theme = build(dark=False)

        self._scrim = TourScrim(host)
        self._scrim.hide()
        self._card = TourCard(host)
        self._card.hide()
        self._card.next_clicked.connect(self._advance)
        self._card.back_clicked.connect(self._retreat)
        self._card.skip_chapter_clicked.connect(self._skip_chapter)
        self._card.skip_all_clicked.connect(self._skip_all)

        self._tip: TourTip | None = None
        self._tip_uid: str | None = None
        self._tip_target: str | None = None
        self._tip_shown_this_session = False

    # ── State ────────────────────────────────────────────────────────

    def is_running(self) -> bool:
        return self._chapter is not None

    def set_theme(self, theme: Theme) -> None:
        self._theme = theme
        self._scrim.set_theme(theme.dark, theme.accent)
        self._card.set_theme(theme)
        if self._tip is not None:
            self._tip.set_theme(theme)

    # ── Running a chapter ────────────────────────────────────────────

    def start(self, chapter: TourChapter) -> None:
        if not chapter.steps:
            return
        self.stop_tip()
        self._chapter = chapter
        self._index = 0
        self._scrim.setGeometry(self._host.rect())
        self._scrim.set_hole(None, animate=False)
        self._scrim.show()
        self._scrim.raise_()
        self._card.set_skip_all_label(
            "Skip tour" if chapter.core else "Close"
        )
        self._card.show()
        self._card.raise_()
        self._card.play_in()
        self._show_step(animate=False)

    def _show_step(self, animate: bool = True) -> None:
        chapter = self._chapter
        if chapter is None:
            return
        step = chapter.steps[self._index]

        staged = self._set_stage(step.stage)
        self._scrim.set_dim(step.dim)
        # A hands-on step wants the app usable, so the scrim stops eating input;
        # the card is a sibling widget and stays live either way.
        self._scrim.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, step.dim == 0
        )

        last = self._index == len(chapter.steps) - 1
        self._card.set_step(
            title=step.title,
            body=step.body,
            counter=f"{chapter.title.upper()}  ·  {self._index + 1}/{len(chapter.steps)}",
            next_label=step.next_label if last else "Next",
            can_go_back=self._index > 0,
            can_skip_chapter=not last and not chapter.core,
        )
        self._place_step(step, animate)
        if staged:
            for timer in self._settle:
                timer.start()

    def _place_step(self, step: TourStep, animate: bool) -> None:
        rect = self._leave_room(self._resolve(step.target))
        self._scrim.set_hole(rect, animate=animate)
        self._scrim.set_pulse(step.click and rect is not None)
        self._set_click_rect(rect if step.click else None)
        self._place_card(rect, step.placement)

    def _resettle(self) -> None:
        if self._chapter is not None:
            self._place_step(self._chapter.steps[self._index], animate=True)

    def _leave_room(self, hole: QRectF | None) -> QRectF | None:
        """Trim a spotlight too big for the card to sit beside it.

        A tall settings group can fill the window; the card then had nowhere
        to go but on top of what it describes. Its top part — the heading and
        first rows — says what it is, so the spotlight keeps that and the card
        goes underneath.
        """
        if hole is None:
            return None
        self._card.adjustSize()
        size = self._card.card_geometry().size()
        host = self._host.rect()
        room = self.MARGIN + self._scrim.HOLE_PAD
        fits = (
            host.height() - hole.bottom() >= size.height() + 2 * room
            or hole.top() >= size.height() + 2 * room
            or host.width() - hole.right() >= size.width() + 2 * room
            or hole.left() >= size.width() + 2 * room
        )
        if fits:
            return hole
        bottom = host.height() - size.height() - 2 * room
        if bottom - hole.top() < 80:
            return hole  # too little would be left; the card centres instead
        return QRectF(hole.left(), hole.top(), hole.width(), bottom - hole.top())

    def _set_stage(self, stage: str | None, *, keep: bool = False) -> bool:
        """Open what *stage* names and close the previous one; True if it changed.

        With *keep*, the previous one stays open: a chapter that ends inside
        Settings leaves you there to try what it showed.
        """
        if stage == self._stage:
            return False
        previous, self._stage = self._stage, stage
        if previous is not None and not keep:
            self._stages.get(previous, (None, lambda: None))[1]()
        if stage is not None:
            self._stages.get(stage, (lambda: None, None))[0]()
            # The surface it opened is a sibling under us; stay on top of it.
            self._scrim.raise_()
            self._card.raise_()
        return True

    # ── Click-through steps ──────────────────────────────────────────

    def _set_click_rect(self, rect: QRectF | None) -> None:
        app = QApplication.instance()
        if (rect is None) != (self._click_rect is None) and app is not None:
            if rect is None:
                app.removeEventFilter(self)
            else:
                app.installEventFilter(self)
        self._click_rect = rect

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt override)
        # A press, not a release: a button that opens a menu takes the release
        # into the menu, where the click would never be seen.
        if (
            self._click_rect is not None
            and event.type() == QEvent.Type.MouseButtonPress
            and isinstance(obj, QWidget)
            and obj.window() is self._host.window()
        ):
            pos = self._host.mapFromGlobal(event.globalPosition().toPoint())
            if self._scrim.hole().contains(QPoint(pos)) and not self._card.geometry().contains(pos):
                # After the click has done its job, not instead of it.
                QTimer.singleShot(0, self._advance)
                self._set_click_rect(None)
        return False

    def _resolve(self, key: str | None) -> QRectF | None:
        if not key:
            return None
        factory = self._targets.get(key)
        if factory is None and self._lookup is not None:
            factory = lambda: self._lookup(key)  # noqa: E731
        if factory is None:
            return None
        try:
            target = factory()
        except RuntimeError:  # C++ side already deleted
            return None
        if target is None:
            return None
        if isinstance(target, QWidget):
            return self._widget_rect(target)
        if isinstance(target, (tuple, list)):
            # A step can talk about several controls at once (undo *and* redo
            # *and* the ruler); spotlight the box that holds all of them.
            united = QRectF()
            for widget in target:
                rect = self._widget_rect(widget)
                if rect is not None:
                    united = rect if united.isNull() else united.united(rect)
            return None if united.isNull() else united
        return QRectF(target)

    def _widget_rect(self, widget: QWidget) -> QRectF | None:
        if not isinstance(widget, QWidget) or not widget.isVisible():
            return None
        top_left = widget.mapTo(self._host, widget.rect().topLeft())
        return QRectF(QRect(top_left, widget.size()))

    def _place_card(self, hole: QRectF | None, placement: str) -> None:
        self._card.adjustSize()
        size = self._card.card_geometry().size()
        host = self._host.rect()
        pad = self.MARGIN

        if hole is None or placement == CENTER:
            x = (host.width() - size.width()) // 2
            y = (host.height() - size.height()) // 2
            self._card.move_card(x, y)
            return

        # The scrim's live hole is mid-slide while the spotlight travels, so
        # place against where it is *going* — otherwise the card lands beside
        # the previous step's target and stays there.
        pad_h = self._scrim.HOLE_PAD
        spot = hole.adjusted(-pad_h, -pad_h, pad_h, pad_h)
        # Prefer the side of the spotlight with room for the whole card.
        below = host.height() - spot.bottom() - pad
        above = spot.top() - pad
        right = host.width() - spot.right() - pad
        left = spot.left() - pad

        if below >= size.height() + pad:
            x, y = spot.center().x() - size.width() / 2, spot.bottom() + pad
        elif above >= size.height() + pad:
            x, y = spot.center().x() - size.width() / 2, spot.top() - pad - size.height()
        elif right >= size.width() + pad:
            x, y = spot.right() + pad, spot.center().y() - size.height() / 2
        elif left >= size.width() + pad:
            x, y = spot.left() - pad - size.width(), spot.center().y() - size.height() / 2
        else:
            x = (host.width() - size.width()) / 2
            y = (host.height() - size.height()) / 2

        x = max(pad, min(x, host.width() - size.width() - pad))
        y = max(pad, min(y, host.height() - size.height() - pad))
        self._card.move_card(round(x), round(y))

    # ── Navigation ───────────────────────────────────────────────────

    def _advance(self) -> None:
        chapter = self._chapter
        if chapter is None:
            return
        if self._index >= len(chapter.steps) - 1:
            self._complete_chapter(keep_stage=True)
            return
        self._index += 1
        self._show_step()

    def _retreat(self) -> None:
        if self._chapter is None or self._index == 0:
            return
        self._index -= 1
        self._show_step()

    def _skip_chapter(self) -> None:
        self._complete_chapter()

    def _skip_all(self) -> None:
        set_pref("tour_seen", True)
        self.stop()

    def _complete_chapter(self, keep_stage: bool = False) -> None:
        chapter = self._chapter
        if chapter is not None:
            add_to_pref_set("tour_chapters_done", chapter.uid)
            if chapter.core:
                set_pref("tour_seen", True)
        self.stop(keep_stage=keep_stage)

    def stop(self, keep_stage: bool = False) -> None:
        for timer in self._settle:
            timer.stop()
        self._set_click_rect(None)
        self._set_stage(None, keep=keep_stage)
        self._scrim.set_pulse(False)
        self._chapter = None
        self._scrim.hide()
        self._scrim.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, False
        )
        self._card.hide()
        self.finished.emit()

    # ── Host callbacks ───────────────────────────────────────────────

    def relayout(self) -> None:
        """Re-pin scrim and card; call from the host's resizeEvent."""
        if self._chapter is None:
            if self._tip is not None and self._tip.isVisible():
                self._place_tip()
            return
        self._scrim.setGeometry(self._host.rect())
        self._place_step(self._chapter.steps[self._index], animate=False)

    def handle_key(self, key: int) -> bool:
        """Let the host route Esc / Enter here while a tour is up."""
        if self._chapter is None:
            return False
        if key == Qt.Key.Key_Escape:
            self._skip_all()
            return True
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self._advance()
            return True
        return False

    # ── Tips ─────────────────────────────────────────────────────────

    def show_tip(self, uid: str, title: str, body: str, target: str | None) -> None:
        """Surface a one-off nudge, unless tips are off or this one is spent."""
        if self._chapter is not None or not get_pref("tips_enabled"):
            return
        if uid in get_pref_set("tips_seen"):
            return
        # One per launch. Tips are a nudge, and a second one in the same
        # sitting is nagging.
        if self._tip_shown_this_session:
            return
        self._tip_shown_this_session = True
        if self._tip is None:
            self._tip = TourTip(self._host)
            self._tip.set_theme(self._theme)
            self._tip.dismissed.connect(self._dismiss_tip)
            self._tip.disable_tips.connect(self._disable_tips)
        self._tip_uid = uid
        self._tip_target = target
        self._tip.set_tip(title, body)
        self._place_tip()
        self._tip.show()
        self._tip.raise_()
        self._tip.play_in()

    def _place_tip(self) -> None:
        if self._tip is None:
            return
        self._tip.adjustSize()
        size = self._tip.card_geometry().size()
        host = self._host.rect()
        rect = self._resolve(self._tip_target)
        pad = self.MARGIN
        if rect is None:
            x = host.width() - size.width() - pad
            y = host.height() - size.height() - pad
        else:
            x = min(rect.center().x() - size.width() / 2,
                    host.width() - size.width() - pad)
            y = min(rect.bottom() + pad, host.height() - size.height() - pad)
        self._tip.move_card(round(max(pad, x)), round(max(pad, y)))

    def _dismiss_tip(self) -> None:
        if self._tip_uid:
            add_to_pref_set("tips_seen", self._tip_uid)
        self.stop_tip()

    def _disable_tips(self) -> None:
        set_pref("tips_enabled", False)
        self.stop_tip()

    def stop_tip(self) -> None:
        if self._tip is not None:
            self._tip.hide()
        self._tip_uid = None


# ── Progress helpers (used by the host and the settings popup) ───────


def tour_is_seen() -> bool:
    return bool(get_pref("tour_seen"))


def chapter_is_done(uid: str) -> bool:
    return uid in get_pref_set("tour_chapters_done")


def reset_tour_progress() -> None:
    """Back to a factory first run — what "Replay tour" hands the user."""
    set_pref("tour_seen", False)
    set_pref("tips_enabled", True)
    clear_pref_set("tour_chapters_done")
    clear_pref_set("tips_seen")
