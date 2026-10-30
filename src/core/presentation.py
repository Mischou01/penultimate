"""Presentation mode: the state machine behind frame authoring and presenting.

Every action is a named method here and the key bindings are a thin table on
top, so a touch or radial front-end can later drive the same API without any of
this changing.

The deck is simply the current page's ``frames`` list — walk it in order and
that is the presentation. No separate deck object earns its place until one
notebook needs to yield two different talks.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QEvent,
    QObject,
    QRectF,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QGuiApplication

from . import motion
from ..model.frame import REVEAL_REPLAY, Frame
from .frame_item import FrameItem, SpotlightItem
from .frame_tool import FrameTool
from .page_deck import Deck, read_deck
from .rehearsal import RehearsalClock, rehearsed_minutes

if TYPE_CHECKING:
    from .canvas_scene import CanvasScene
    from .canvas_view import CanvasView
    from .stroke_item import StrokeItem

_DIM_FADE_MS = 320
_FIRST_FLIGHT_MS = 520

# ── replay tuning ────────────────────────────────────────────────────
# A pause in the original writing is worth a beat — the audience reads it as
# "and then" — but the minute you spent choosing a word is dead air now.
_REPLAY_MAX_GAP = 1.2
# Ink written without timings (files older than Stroke.created_at) can only be
# staggered by a made-up beat. A steady one at least reads as writing.
_REPLAY_BEAT = 0.09
# However long a frame took to write, it has to fit inside the sentence the
# presenter is saying over it. Past this the whole timeline is scaled to fit.
_REPLAY_MAX_MS = 15000

# Where a duplicated frame lands, as a fraction of the original's width past
# its right edge. Beside it, not on top of it: a copy you cannot see the edge
# of is one you cannot grab.
_DUPLICATE_GAP = 0.06

# Number keys jump straight to a frame; only the first nine get one.
_NUMBER_KEYS = {
    getattr(Qt.Key, f"Key_{n}"): n - 1 for n in range(1, 10)
}


def _rect_of(frame: Frame) -> QRectF:
    return QRectF(frame.x, frame.y, frame.width, frame.height)


class PresentationController(QObject):
    """Owns frame editing and the presentation run for the current page."""

    # The panel mirrors these; the window uses them to swap chrome.
    started = Signal()
    stopped = Signal()
    index_changed = Signal(int)
    frames_changed = Signal()
    selection_changed = Signal(object)  # Frame | None
    minimap_toggled = Signal()
    # Emitted from stop(), before the run's bookkeeping is cleared, when the
    # talk gained ink or text: {frame index: [item, …]}.
    annotations_made = Signal(object)  # {frame index: [items drawn on it]}
    # Emitted from stop(), after stopped, when the run was a rehearsal.
    rehearsal_finished = Signal(object)  # [seconds spent on each frame]

    # What the rehearsal clock reads; a test puts its own clock here.
    rehearsal_now = staticmethod(time.monotonic)

    def __init__(self, view: CanvasView, scene: CanvasScene, parent=None) -> None:
        super().__init__(parent)
        self._view = view
        self._scene = scene
        self._authoring = False
        self._presenting = False
        self._browsing = False
        self._index = 0
        self._selected: Frame | None = None
        self._items: dict[str, FrameItem] = {}
        self._spotlight: SpotlightItem | None = None
        self._dark = False
        self._accent = "#c96442"
        self._badges_were_suppressed = False
        # Annotation bookkeeping for the run: uids present when the current
        # frame opened, and the uids each frame has gained so far.
        self._seen_uids: set[str] = set()
        self._gained: dict[int, set[str]] = {}
        # What the page held when the talk began, and where its undo stack
        # stood — together they say which erasures are the run's to reverse.
        self._baseline_uids: set[str] = set()
        self._undo_mark = 0
        self._rehearsal: RehearsalClock | None = None

        # Replay: [(seconds into the replay, item)], and how far down it the
        # tick has already got. Held back items are hidden, never removed.
        self._replay_plan: list[tuple[float, StrokeItem]] = []
        self._replay_next = 0
        self._pending_replay: int | None = None

        self._dim_anim = QVariantAnimation(self)
        motion.timed(self._dim_anim, _DIM_FADE_MS)
        self._dim_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._dim_anim.valueChanged.connect(self._on_dim_tick)

        # One animation drives the whole frame's ink, not a timer per stroke:
        # a dense frame is thousands of strokes and would be thousands of
        # timers. Linear — the recording already holds the rhythm.
        self._replay_anim = QVariantAnimation(self)
        self._replay_anim.setEasingCurve(QEasingCurve.Type.Linear)
        self._replay_anim.valueChanged.connect(self._on_replay_tick)
        self._replay_anim.finished.connect(self.finish_replay)
        # These two are the whole of what a talk animates in the scene itself —
        # the laser draws in the view's foreground and a flight is the view's
        # own business — so the render buffer is stood down for exactly as long
        # as one of them is running, rather than for the length of the talk.
        # stateChanged rather than started/finished: an animation that is
        # stopped or restarted must release the hold just as surely as one that
        # runs out, and this is the only signal that covers every transition.
        self._dim_anim.stateChanged.connect(self._sync_render_bypass)
        self._replay_anim.stateChanged.connect(self._sync_render_bypass)
        self._view.flight_finished.connect(self._on_flight_finished)

    def _sync_render_bypass(self, *_args) -> None:
        running = QAbstractAnimation.State.Running
        if (
            self._dim_anim.state() == running
            or self._replay_anim.state() == running
        ):
            self._view.begin_render_bypass("presentation")
        else:
            self._view.end_render_bypass("presentation")

    # ── queries ──────────────────────────────────────────────────────
    def frames(self) -> list[Frame]:
        page = self._scene.current_page
        return page.frames if page is not None else []

    def frame_count(self) -> int:
        return len(self.frames())

    def is_authoring(self) -> bool:
        return self._authoring

    def is_presenting(self) -> bool:
        return self._presenting

    def is_rehearsing(self) -> bool:
        return self._rehearsal is not None

    def rehearsal(self) -> RehearsalClock | None:
        """The run-through's clock, while one is being timed."""
        return self._rehearsal

    def current_index(self) -> int:
        return self._index

    def set_browsing(self, browsing: bool) -> None:
        """Walk the deck as a cut, not a flight, while an overlay owns the screen.

        With the minimap up there is no audience for a flight: the card covers
        the canvas, and the spotlight — whose hole moves to the target before
        the view does — blacks out the little that shows around it for the whole
        620ms, so every press reads as a flash to dark and back. A replay would
        be just as invisible, and worse: it holds ink back past the arrival, so
        the glass snapshot taken there would frost a half-written slide.
        """
        self._browsing = browsing

    def selected_frame(self) -> Frame | None:
        return self._selected

    def can_present(self) -> bool:
        return self.frame_count() > 0

    # ── theme ────────────────────────────────────────────────────────
    def set_theme(self, dark: bool, accent: str) -> None:
        self._dark = dark
        self._accent = accent
        for item in self._items.values():
            item.set_theme(dark, accent)

    # ── authoring ────────────────────────────────────────────────────
    def begin_authoring(self) -> None:
        if self._presenting or self._authoring:
            return
        self._authoring = True
        self._rebuild_items()
        self._install_tool()
        # Frame outlines, handles and badges are all sized in device px, so
        # their scene-space footprint changes with the zoom.
        self._view.zoom_changed.connect(self._on_zoom_changed)

    def end_authoring(self) -> None:
        if not self._authoring:
            return
        self._authoring = False
        self._view.zoom_changed.disconnect(self._on_zoom_changed)
        self._clear_items()
        self.select_frame(None)

    def _on_zoom_changed(self, _factor: float) -> None:
        for item in self._items.values():
            item.refresh_bounds()

    def reload(self) -> None:
        """Rebuild for whatever page the scene now holds (called on page switch).

        Everything we had in the scene is already gone — ``load_page`` clear()s
        it — so the references are dropped *before* anything reads them: calling
        a method on a deleted item raises.
        """
        self._items.clear()
        self._spotlight = None
        self._selected = None
        # Dropped, not finished: finish_replay() would call setVisible on items
        # the page switch has already deleted underneath us.
        self._replay_anim.stop()
        self._replay_plan = []
        self._replay_next = 0
        if self._presenting:
            # Abandon the run's annotation tracking rather than banking it: the
            # page those marks belong to is already out of the scene, so there
            # is nothing left to resolve them against — and harvesting here
            # would diff the *incoming* page against the outgoing baseline and
            # offer to discard everything already on it.
            self.stop(harvest=False)
        if self._authoring:
            self._rebuild_items()
            self._install_tool()
            self.frames_changed.emit()
            self.selection_changed.emit(None)

    def _install_tool(self) -> None:
        self._view.set_tool(
            FrameTool(
                self._scene,
                aspect=self.screen_aspect(),
                on_changed=self._on_frames_edited,
                on_create=self.add_frame,
                on_select=self.select_frame,
            )
        )

    def _rebuild_items(self) -> None:
        self._clear_items()
        for frame in self.frames():
            self._add_item(frame)
        self._resync_indices()

    def _add_item(self, frame: Frame) -> FrameItem:
        item = FrameItem(frame)
        item.set_theme(self._dark, self._accent)
        self._scene.addItem(item)
        self._items[frame.uid] = item
        return item

    def _clear_items(self) -> None:
        for item in self._items.values():
            if item.scene() is not None:
                dirty = item.sceneBoundingRect()
                self._scene.removeItem(item)
                # removeItem alone can leave ghosts behind on the next pan.
                self._scene.update(dirty)
        self._items.clear()

    def _resync_indices(self) -> None:
        for i, frame in enumerate(self.frames()):
            item = self._items.get(frame.uid)
            if item is not None:
                item.set_index(i)

    def _on_frames_edited(self) -> None:
        # A frame dragged towards the edge takes the canvas with it, or the
        # presentation could not scroll as far as the frame it has to show.
        self._scene.ensure_scene_rect_covers_non_fixed_content()
        self.frames_changed.emit()

    # ── frame mutation ───────────────────────────────────────────────
    def add_frame(self, rect: QRectF) -> FrameItem | None:
        page = self._scene.current_page
        if page is None:
            return None
        frame = Frame(
            x=rect.x(), y=rect.y(), width=rect.width(), height=rect.height()
        )
        page.frames.append(frame)
        item = self._add_item(frame)
        self._resync_indices()
        self._scene.ensure_scene_rect_covers_non_fixed_content()
        self.frames_changed.emit()
        return item

    def deck_offer(self) -> Deck | None:
        """The repeat the page already holds, when it could be the deck.

        Only ever offered to a page with no frames on it: once the presenter
        has drawn even one, the deck is theirs and a dozen frames arriving from
        under it is a mess to undo one row at a time.
        """
        page = self._scene.current_page
        if page is None or page.frames:
            return None
        return read_deck(page)

    def frame_deck(self) -> int:
        """Lay a frame over each page-shaped region. Returns how many."""
        deck = self.deck_offer()
        page = self._scene.current_page
        if deck is None or page is None:
            return 0
        for title, rect in zip(deck.titles(), deck.rects):
            frame = Frame(
                title=title,
                x=rect.x(),
                y=rect.y(),
                width=rect.width(),
                height=rect.height(),
            )
            page.frames.append(frame)
            if self._authoring:
                self._add_item(frame)
        self._resync_indices()
        # One emit for the lot: the panel rebuilds its whole filmstrip on each.
        self.frames_changed.emit()
        return len(deck.rects)

    def duplicate_frame(self, uid: str) -> Frame | None:
        """A second frame the same size as *uid*, laid beside it in the deck.

        A deck's format is a rectangle, and drawing the same one twice by hand
        never quite matches — so the way to a second slide of the first one's
        shape is to copy it. It lands one width to the right, next in the
        order, and selected: click it again and again and you have a row.

        The reveal comes along (it is part of the format), the running time
        does not (that is a budget for the slide, not the shape of it), and
        the title does not — this is a new slide, not the old one twice.
        """
        page = self._scene.current_page
        frame = self._frame_by_uid(uid)
        if page is None or frame is None:
            return None
        copy = Frame(
            x=frame.x + frame.width * (1.0 + _DUPLICATE_GAP),
            y=frame.y,
            width=frame.width,
            height=frame.height,
            reveal=frame.reveal,
        )
        page.frames.insert(page.frames.index(frame) + 1, copy)
        if self._authoring:
            self._add_item(copy)
        self._resync_indices()
        self.select_frame(copy)
        self.frames_changed.emit()
        return copy

    def delete_frame(self, uid: str) -> None:
        page = self._scene.current_page
        if page is None:
            return
        index = next((i for i, f in enumerate(page.frames) if f.uid == uid), -1)
        if index < 0:
            return
        del page.frames[index]
        item = self._items.pop(uid, None)
        if item is not None and item.scene() is not None:
            dirty = item.sceneBoundingRect()
            self._scene.removeItem(item)
            self._scene.update(dirty)
        if self._selected is not None and self._selected.uid == uid:
            # Land on the slide that took its place, or on the new last one:
            # deleting from the middle of a deck is a pass down it, and having
            # to re-pick a row by hand after every delete is what makes that
            # pass a chore. An empty deck selects nothing, as before.
            self.select_index(min(index, len(page.frames) - 1))
        self._resync_indices()
        self.frames_changed.emit()

    def move_frame(self, from_index: int, to_index: int) -> None:
        frames = self.frames()
        if not (0 <= from_index < len(frames)) or not (0 <= to_index < len(frames)):
            return
        frames.insert(to_index, frames.pop(from_index))
        self._resync_indices()
        self.frames_changed.emit()

    def set_frame_title(self, uid: str, title: str) -> None:
        frame = self._frame_by_uid(uid)
        if frame is None or frame.title == title:
            return
        frame.title = title
        item = self._items.get(uid)
        if item is not None:
            item.update()
        self.frames_changed.emit()

    def set_frame_notes(self, uid: str, notes: str) -> None:
        frame = self._frame_by_uid(uid)
        if frame is None or frame.notes == notes:
            return
        frame.notes = notes
        self.frames_changed.emit()

    def set_frame_duration(self, uid: str, minutes: float) -> None:
        frame = self._frame_by_uid(uid)
        if frame is None or frame.duration == minutes:
            return
        frame.duration = max(0.0, minutes)
        self.frames_changed.emit()

    def apply_rehearsal(self, seconds: list[float]) -> float:
        """Plan the deck by a rehearsal's times. Returns the talk's new length
        in minutes: the frames' own times, added up."""
        minutes = rehearsed_minutes(seconds)
        for frame, value in zip(self.frames(), minutes):
            frame.duration = value
        self.frames_changed.emit()
        return round(sum(minutes), 1)

    def set_frame_reveal(self, uid: str, reveal: str) -> None:
        frame = self._frame_by_uid(uid)
        if frame is None or frame.reveal == reveal:
            return
        frame.reveal = reveal
        item = self._items.get(uid)
        if item is not None:
            item.update()
        self.frames_changed.emit()

    def select_frame(self, frame: Frame | None) -> None:
        if frame is self._selected:
            return
        self._selected = frame
        for uid, item in self._items.items():
            item.set_active(frame is not None and uid == frame.uid)
        self.selection_changed.emit(frame)

    def select_index(self, index: int) -> None:
        frames = self.frames()
        self.select_frame(frames[index] if 0 <= index < len(frames) else None)

    def reveal_frame(self, frame: Frame) -> None:
        """Bring *frame* into view without presenting — the panel's click."""
        self._view.fly_to(_rect_of(frame))

    def _frame_by_uid(self, uid: str) -> Frame | None:
        return next((f for f in self.frames() if f.uid == uid), None)

    # ── annotation tracking ──────────────────────────────────────────
    # Diffing the page's uids at every frame boundary, rather than listening
    # for each new item: scene.stroke_added fires for erases and pastes too and
    # carries no payload, so a diff is both simpler and harder to fool. It
    # tracks additions only — ink erased mid-talk stays erased, which is what
    # "save the annotations" means. Undo is still there for the other case.
    def _content_uids(self) -> set[str]:
        page = self._scene.current_page
        if page is None:
            return set()
        return {s.uid for s in page.strokes} | {t.uid for t in page.text_boxes}

    def _harvest(self) -> None:
        """Attribute anything new since the last checkpoint to the open frame."""
        now = self._content_uids()
        gained = now - self._seen_uids
        if gained:
            self._gained.setdefault(self._index, set()).update(gained)
        self._seen_uids = now

    def _annotation_items(self) -> dict[int, list]:
        """{frame index: [item, …]} for everything this run added.

        The scene's uid index is taken once for the whole harvest: resolving
        each frame's uids by walking ``scene.items()`` made this O(frames x
        items). Nothing downstream depends on the order — the save panel counts
        them, and the discard path addresses models by identity.
        """
        from .stroke_item import StrokeItem
        from .text_box_item import TextBoxItem

        index = self._scene.uid_item_index()
        by_frame: dict[int, list] = {}
        for frame_index, uids in sorted(self._gained.items()):
            items = [
                item
                for item in (index.get(uid) for uid in uids)
                if isinstance(item, StrokeItem | TextBoxItem)
            ]
            if items:
                by_frame[frame_index] = items
        return by_frame

    # ── replay ───────────────────────────────────────────────────────
    # A frame set to REVEAL_REPLAY re-writes itself on arrival, at the speed it
    # was written. Whole strokes, not partial paths: a stroke is about a letter
    # of handwriting, which is fine grain for an audience, and it costs one
    # setVisible instead of a re-built path every tick. A frame is thousands of
    # strokes at worst, so everything here is O(strokes) once, then a walk down
    # a sorted list — never a timer or an animation per stroke.
    def _strokes_in(self, rect: QRectF) -> list[StrokeItem]:
        from .stroke_item import StrokeItem

        return [
            item
            for item in self._scene.items(rect)
            if isinstance(item, StrokeItem)
        ]

    @staticmethod
    def _plan_replay(items: list[StrokeItem]) -> tuple[list[tuple[float, StrokeItem]], float]:
        """[(offset in seconds, item)] in writing order, and the total."""
        ordered = sorted(items, key=lambda item: item.stroke.created_at)
        plan: list[tuple[float, StrokeItem]] = []
        at = 0.0
        previous_end: float | None = None
        for item in ordered:
            stroke = item.stroke
            drawn = stroke.points[-1].timestamp if stroke.points else 0.0
            drawn = max(0.0, min(drawn, _REPLAY_MAX_GAP))
            if previous_end is not None:
                if stroke.created_at > 0.0 and previous_end > 0.0:
                    at += min(max(0.0, stroke.created_at - previous_end), _REPLAY_MAX_GAP)
                else:
                    at += _REPLAY_BEAT  # untimed ink: a made-up, steady beat
            plan.append((at, item))
            at += drawn
            previous_end = stroke.created_at + drawn
        return plan, at

    def _start_replay(self, index: int) -> None:
        frames = self.frames()
        if not (0 <= index < len(frames)):
            return
        items = self._strokes_in(_rect_of(frames[index]))
        plan, total = self._plan_replay(items)
        if total <= 0.0:
            return  # one stroke, or ink with no timings to stagger it by
        for _, item in plan:
            item.setVisible(False)
        self._replay_plan = plan
        self._replay_next = 0
        self._replay_anim.stop()
        self._replay_anim.setStartValue(0.0)
        self._replay_anim.setEndValue(total)
        self._replay_anim.setDuration(min(round(total * 1000), _REPLAY_MAX_MS))
        self._replay_anim.start()

    def _on_replay_tick(self, value) -> None:
        at = float(value)
        plan = self._replay_plan
        while self._replay_next < len(plan) and plan[self._replay_next][0] <= at:
            plan[self._replay_next][1].setVisible(True)
            self._replay_next += 1

    def finish_replay(self) -> bool:
        """Show whatever a running replay still holds back. True if one was."""
        if not self._replay_plan:
            return False
        self._replay_anim.stop()
        for _, item in self._replay_plan[self._replay_next:]:
            item.setVisible(True)
        self._replay_plan = []
        self._replay_next = 0
        return True

    def _on_flight_finished(self) -> None:
        index, self._pending_replay = self._pending_replay, None
        if index is not None and self._presenting:
            self._start_replay(index)

    # ── presenting ───────────────────────────────────────────────────
    def start(self, index: int = 0, *, rehearse: bool = False) -> None:
        if self._presenting or not self.can_present():
            return
        self.end_authoring()
        self._presenting = True
        self._index = max(0, min(index, self.frame_count() - 1))
        self._rehearsal = None
        if rehearse:
            self._rehearsal = RehearsalClock(self.frame_count(), self.rehearsal_now)
            self._rehearsal.start(self._index)
        self._gained = {}
        self._seen_uids = self._content_uids()
        self._baseline_uids = set(self._seen_uids)
        self._undo_mark = self._scene.undo_depth()

        self._spotlight = SpotlightItem()
        self._spotlight.set_dim(0.0)
        self._scene.addItem(self._spotlight)

        # A card inserted in the last half minute still wears its "PDF 1/3"
        # badge, and a PDF presented straight after importing it is the whole
        # point — the badge would sit in the corner of the first slides.
        self._badges_were_suppressed = self._scene._suppress_media_badges
        self._scene._suppress_media_badges = True

        self._view.set_max_zoom(self._view.PRESENTATION_MAX_ZOOM)
        app = QGuiApplication.instance()
        if app is not None:
            app.installEventFilter(self)

        self.started.emit()
        self._goto(self._index, animate=True, duration_ms=_FIRST_FLIGHT_MS)
        self._animate_dim(1.0)

    def start_here(self) -> None:
        """Present from the frame nearest the middle of the current view."""
        self.start(self._frame_nearest_view())

    def stop(self, *, harvest: bool = True) -> None:
        if not self._presenting:
            return
        self.finish_replay()  # never leave a frame's ink held back
        # Only a run that ends on its own deck has times worth offering: a
        # page switch (harvest=False) has already swapped the frames out.
        timings = (
            self._rehearsal.seconds() if harvest and self._rehearsal is not None else None
        )
        self._rehearsal = None
        annotations: dict[int, list] = {}
        if harvest:
            self._harvest()  # the frame we are standing on, before we leave it
            annotations = self._annotation_items()
            # Rubbing ink out to make a point is a gesture over the notes, not
            # an edit to them: the page gets it back, whatever the presenter
            # then answers about the marks they *added*.
            self._scene.undo_erasures(self._undo_mark, self._baseline_uids)
        self._presenting = False
        self._browsing = False
        self._gained = {}
        self._seen_uids = set()
        self._baseline_uids = set()
        self._pending_replay = None
        app = QGuiApplication.instance()
        if app is not None:
            app.removeEventFilter(self)

        self._scene._suppress_media_badges = self._badges_were_suppressed

        self._dim_anim.stop()
        spotlight = self._spotlight
        self._spotlight = None
        if spotlight is not None and spotlight.scene() is not None:
            dirty = spotlight.sceneBoundingRect()
            self._scene.removeItem(spotlight)
            self._scene.update(dirty)

        self._view.cancel_flight()
        self._view.set_max_zoom(None)
        self.stopped.emit()
        if timings is not None:
            self.rehearsal_finished.emit(timings)
        # After stopped: the window restores its chrome on that signal, and the
        # prompt this raises has to land against the restored window, not the
        # fullscreen one we are still in at this point.
        if annotations:
            self.annotations_made.emit(annotations)

    def next(self) -> None:
        # A replay in flight swallows the first advance, the way a slide build
        # does: the presenter who is talking over it and wants the rest *now*
        # reaches for the same key they would have pressed anyway.
        if self.finish_replay():
            return
        if self._index + 1 >= self.frame_count():
            return
        self._goto(self._index + 1)

    def previous(self) -> None:
        if self._index <= 0:
            return
        self._goto(self._index - 1)

    def goto(self, index: int) -> None:
        if 0 <= index < self.frame_count():
            self._goto(index)

    def _goto(
        self, index: int, animate: bool = True, duration_ms: int = 620
    ) -> None:
        frames = self.frames()
        if not (0 <= index < len(frames)):
            return
        if self._presenting:
            # Bank what the outgoing frame gained before the index moves.
            self._harvest()
        if self._rehearsal is not None:
            self._rehearsal.enter(index)
        self.finish_replay()  # the frame we are leaving keeps all of its ink
        self._index = index
        rect = _rect_of(frames[index])
        if self._spotlight is not None:
            # Set the hole before the flight: you fly toward the lit region,
            # rather than watching the light chase you once you arrive.
            self._spotlight.set_frame_rect(rect)
        # Armed before the flight, because a flight with nowhere to go reports
        # itself finished from inside fly_to.
        self._pending_replay = (
            index
            if self._presenting
            and not self._browsing
            and frames[index].reveal == REVEAL_REPLAY
            else None
        )
        self._view.fly_to(rect, duration_ms, animate and not self._browsing)
        self.index_changed.emit(index)

    def _frame_nearest_view(self) -> int:
        frames = self.frames()
        if not frames:
            return 0
        center = self._view.mapToScene(self._view.viewport().rect().center())
        distances = [
            (
                (frame.x + frame.width / 2 - center.x()) ** 2
                + (frame.y + frame.height / 2 - center.y()) ** 2,
                i,
            )
            for i, frame in enumerate(frames)
        ]
        return min(distances)[1]

    # ── dim ──────────────────────────────────────────────────────────
    def _animate_dim(self, target: float) -> None:
        if self._spotlight is None:
            return
        self._dim_anim.stop()
        self._dim_anim.setStartValue(self._spotlight.dim())
        self._dim_anim.setEndValue(float(target))
        self._dim_anim.start()

    def _on_dim_tick(self, value) -> None:
        if self._spotlight is not None:
            self._spotlight.set_dim(float(value))

    # ── screen ───────────────────────────────────────────────────────
    def screen_aspect(self) -> float:
        """The aspect an aspect-snapped frame takes: the screen it will fill."""
        screen = self._view.screen() or QGuiApplication.primaryScreen()
        if screen is None:
            return 16 / 9
        size = screen.geometry()
        if size.height() <= 0:
            return 16 / 9
        return size.width() / size.height()

    # ── keys ─────────────────────────────────────────────────────────
    def _is_typing(self) -> bool:
        """True while a text box holds the keyboard.

        Not ``active_text_item()``: that also reports a box that is merely
        selected, and the deck must still advance on Space then.
        """
        from .text_box_item import TextBoxItem

        return isinstance(self._scene.focusItem(), TextBoxItem)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt override)
        if not self._presenting or event.type() != QEvent.Type.KeyPress:
            return super().eventFilter(obj, event)
        if event.isAutoRepeat():
            return True
        if self._is_typing():
            # Every key below is also a character or a caret move. While the
            # presenter is annotating with the text tool the sentence wins;
            # Escape is the way back out to the deck.
            return super().eventFilter(obj, event)

        key = event.key()
        if self._browsing and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            # The arrows have already cut the canvas to the slide the map
            # marks, so entering it is just putting the map away.
            self.minimap_toggled.emit()
        elif key in (
            Qt.Key.Key_Right,
            Qt.Key.Key_Down,
            Qt.Key.Key_Space,
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
            Qt.Key.Key_PageDown,
            Qt.Key.Key_Forward,
        ):
            self.next()
        elif key in (
            Qt.Key.Key_Left,
            Qt.Key.Key_Up,
            Qt.Key.Key_Backspace,
            Qt.Key.Key_PageUp,
            Qt.Key.Key_Back,
        ):
            self.previous()
        elif key in _NUMBER_KEYS:
            self.goto(_NUMBER_KEYS[key])
        elif key == Qt.Key.Key_M:
            self.minimap_toggled.emit()
        elif key == Qt.Key.Key_P and self._rehearsal is not None:
            self._rehearsal.toggle_pause()
        elif key == Qt.Key.Key_Escape:
            # This filter is app-wide, so it sees Escape before the minimap it
            # is focused on ever could: the map has to be closed from here or
            # its own handler never runs and the talk ends instead. Escape while
            # browsing means "put the map away", never "stop presenting".
            if self._browsing:
                self.minimap_toggled.emit()
            else:
                self.stop()
        else:
            return super().eventFilter(obj, event)
        return True  # never let a presentation key reach a tool
