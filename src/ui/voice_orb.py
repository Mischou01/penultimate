"""The voice orb: a floating capsule that hears you and does something about it.

Click the core and it records; click it again and what you said arrives as text.
The orb itself only ever knows two things — :meth:`set_state`, which moves it
between idle, listening, working and done, and :meth:`set_level`, the loudness
it is hearing — so the drawing is entirely insulated from where either comes
from. :mod:`src.core.voice_capture` supplies the level and the audio,
:mod:`src.core.speech` turns that audio into a sentence on a worker thread, and
this class is the small state machine between them.

Two constraints shape it. It floats over a canvas whose pan and zoom budget was
won a millisecond at a time, so it repaints as little as it can get away with:
it is a child of the window rather than a QGraphicsItem — which would dirty the
scene, and the render buffer with it, on every frame — it idles at eight frames
a second, and even then it repaints the core rather than the whole card. And it
takes no focus at all: clicking it while a text box has the caret has to leave
that caret where it was, because that is where dictated text is going to land.
"""

from __future__ import annotations

import math
import random
import time
from enum import Enum

from PyQt6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QParallelAnimationGroup,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QTimer,
    pyqtProperty,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PyQt6.QtWidgets import QGraphicsOpacityEffect, QWidget

from ..core import speech, voice_capture, voice_commands
from ..core.accent import accent
from ..core.island import paint_island
from ..core.sliding_pill import hover_colors, spring_curve


class OrbState(Enum):
    IDLE = "idle"
    LISTENING = "listening"
    WORKING = "working"
    DONE = "done"


# Fallbacks until set_theme() supplies the live palette.
_DEFAULTS = {
    True: dict(bg="#262624", text="#e8e5dc", muted="#9a978d"),
    False: dict(bg="#faf9f5", text="#3d3929", muted="#8a8678"),
}

_STATUS = {
    OrbState.IDLE: "Click to speak",
    OrbState.LISTENING: "Listening…",
    OrbState.WORKING: "Thinking…",
    OrbState.DONE: "Done",
}

# How fast the blobs drift, and how far the level pushes them, per state. Idle
# is slow enough to read as breathing rather than as something still loading.
_MOTION = {
    OrbState.IDLE: (0.30, 0.10),
    OrbState.LISTENING: (1.15, 0.55),
    OrbState.WORKING: (2.30, 0.30),
    OrbState.DONE: (0.60, 0.22),
}

_IDLE_INTERVAL_MS = 125  # 8 fps: it is breathing, not animating
_ACTIVE_INTERVAL_MS = 16

# The blobs inside the core, as (hue turn from the accent, saturation, lightness,
# how much of the core they fill, drift rate, phase). One hue for all three came
# out as a flat copper marble: it is the spread in lightness that reads as depth,
# and the small turn either side of the accent that reads as something alive.
_BLOBS = (
    (0.055, 0.92, 0.70, 0.62, 1.00, 0.00),
    (0.000, 0.88, 0.50, 0.74, 0.74, 2.10),
    (-0.055, 0.72, 0.33, 0.66, 1.35, 4.20),
)

_DONE_MS = 700  # how long "Done" stays up before the orb settles back to idle
_NOTICE_MS = 2400  # longer for something that went wrong: it has to be read

# Recording stops on a second click, and there is no way to know that from
# looking at it — "Listening…" reads as something that will finish by itself, so
# the first report of this feature was a capture left running forever. The line
# reassures first and instructs after, because being told "click to stop" the
# instant you started talking reads as if it never began listening.
_HINT_AFTER_S = 1.4
_LISTENING_HINT = "Click to stop"


class VoiceOrb(QWidget):
    """The floating capsule. Click the core to talk, the × to send it away."""

    transcript_ready = pyqtSignal(str)
    # A shortcut id to run. Emitted interleaved with :attr:`transcript_ready`,
    # in the order the two were spoken — both are direct connections on the GUI
    # thread, so the emission order *is* the execution order.
    command_recognized = pyqtSignal(str)
    closed = pyqtSignal()
    # Clicked while the speech model is still missing. The orb does not know
    # what to do about that — the window owns the setup card — so it asks.
    setup_requested = pyqtSignal()

    CARD_W = 226
    CARD_H = 64
    PAD = 10  # slack around the card for the island's shadow to fall into

    # The find panel's entrance, borrowed whole because it is the one the user
    # likes — mirrored only in direction, since the orb comes up from the
    # bottom edge rather than down from the top.
    FADE_MS = 170
    RISE = 10

    _CORE_D = 42.0
    _CLOSE_D = 24.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(self.CARD_W + 2 * self.PAD, self.CARD_H + 2 * self.PAD)
        # Never take focus: the caret this is about to dictate into belongs to
        # somebody else, and a click that moved it would lose the target.
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.ArrowCursor)

        self._dark = True
        self._colors = _DEFAULTS[True]
        self._tint = QColor(38, 38, 36, 214)

        self._state = OrbState.IDLE
        self._t0 = time.perf_counter()
        self._last_tick = self._t0
        self._state_since = self._t0
        self._hint_visible = False
        self._level = 0.0  # smoothed, 0..1
        self._level_target = 0.0
        self._external_level = False
        self._lean = QPointF(0.0, 0.0)  # blobs drifting toward the pointer
        self._lean_target = QPointF(0.0, 0.0)
        self._hover_core = False
        self._hover_close = False
        self._lift = 0.0

        self._capture: voice_capture.VoiceCapture | None = None
        # Bumped per capture, so a transcription that comes back after its
        # sentence was abandoned can tell that it is answering a dead question.
        self._capture_id = 0
        # The sentence being assembled: one entry per slice sent, keyed by the
        # order it was sent in, filled in as the transcriber returns them.
        self._chunks: dict[int, str] = {}
        self._chunks_sent = 0
        self._chunk_error: str | None = None
        # Replaces the state's own line when the orb has something particular
        # to say — no microphone, nothing heard, the recogniser not installed.
        self._notice: str | None = None
        # Set when the orb was asked to go away mid-sentence: it stays up long
        # enough to finish transcribing and hand the text over, then closes.
        self._close_when_done = False
        # Whether the model still has to be downloaded. Answered off the GUI
        # thread, so it starts as "assume fine" and is corrected a moment later.
        self._setup_required = False

        self._timer = QTimer(self)
        self._timer.setInterval(_IDLE_INTERVAL_MS)
        self._timer.timeout.connect(self._tick)

        self._settle_timer = QTimer(self)
        self._settle_timer.setSingleShot(True)
        self._settle_timer.timeout.connect(self._settle_to_idle)

        self._lift_anim = QPropertyAnimation(self, b"lift", self)
        self._lift_anim.setDuration(220)
        self._lift_anim.setEasingCurve(spring_curve())

        # Kept disabled outside the entrance and the exit: an opacity effect
        # re-renders the whole widget into a pixmap on every repaint, which for
        # something that repaints as often as this would be a permanent tax.
        self._fade_effect = QGraphicsOpacityEffect(self)
        self._fade_effect.setOpacity(1.0)
        self._fade_effect.setEnabled(False)
        self.setGraphicsEffect(self._fade_effect)

        self._fade = QPropertyAnimation(self._fade_effect, b"opacity", self)
        self._fade.setDuration(self.FADE_MS)
        self._slide = QPropertyAnimation(self, b"pos", self)
        self._slide.setDuration(self.FADE_MS)
        self._transition = QParallelAnimationGroup(self)
        self._transition.addAnimation(self._fade)
        self._transition.addAnimation(self._slide)
        self._transition.finished.connect(self._on_transition_done)
        self._closing = False

    # ── Coming and going ─────────────────────────────────────────────

    def is_open(self) -> bool:
        """Visible and not already animating away."""
        return self.isVisible() and not self._closing

    def move_to(self, pos: QPoint) -> None:
        """Put the widget's top-left at *pos* in the parent's coordinates."""
        if self._slide.state() == QAbstractAnimation.State.Running:
            # Re-aim the flight rather than snapping: a resize mid-entrance
            # would otherwise cancel the drift and teleport the orb.
            self._slide.setEndValue(pos)
            return
        self.move(pos)

    def open_animated(self) -> None:
        self._transition.stop()
        self._closing = False
        self._fade_effect.setEnabled(True)
        self._fade_effect.setOpacity(0.0)
        self.show()
        self.raise_()

    def play_open(self) -> None:
        """Run the entrance. Call once the orb has been positioned."""
        end = self.pos()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide.setStartValue(end + QPoint(0, self.RISE))
        self._slide.setEndValue(end)
        self._slide.setEasingCurve(spring_curve())
        self._transition.start()

    def close_animated(self) -> None:
        """Sink and fade out, then hide and emit :attr:`closed`."""
        if not self.isVisible() or self._closing:
            return
        self._closing = True
        # Whatever it was in the middle of hearing is over.
        self.abandon_capture()
        self._transition.stop()
        self._fade_effect.setEnabled(True)
        start = self.pos()
        self._fade.setStartValue(self._fade_effect.opacity())
        self._fade.setEndValue(0.0)
        self._fade.setEasingCurve(QEasingCurve.Type.InCubic)
        self._slide.setStartValue(start)
        self._slide.setEndValue(start + QPoint(0, self.RISE))
        self._slide.setEasingCurve(QEasingCurve.Type.InCubic)
        self._transition.start()

    def _on_transition_done(self) -> None:
        self._fade_effect.setEnabled(False)  # back to painting straight to screen
        self._fade_effect.setOpacity(1.0)
        if self._closing:
            self._closing = False
            self.hide()
            self.closed.emit()

    # ── Theming ──────────────────────────────────────────────────────

    def set_theme(self, dark: bool, palette: dict) -> None:
        self._dark = dark
        source = palette or {}
        fallback = _DEFAULTS[dark]
        self._colors = {
            key: source.get(key) or fallback[key] for key in ("text", "muted")
        }
        tint = QColor(source.get("settings_bg") or fallback["bg"])
        tint.setAlpha(214 if dark else 206)
        self._tint = tint
        self.update()

    # ── State ────────────────────────────────────────────────────────

    @property
    def state(self) -> OrbState:
        return self._state

    def set_state(self, state: OrbState) -> None:
        if state is self._state:
            return
        self._state = state
        self._state_since = time.perf_counter()
        self._hint_visible = False
        active = state in (OrbState.LISTENING, OrbState.WORKING)
        self._timer.setInterval(_ACTIVE_INTERVAL_MS if active else _IDLE_INTERVAL_MS)
        if state is OrbState.DONE and not self._external_level:
            # Bloom, then settle: the halo going out is the whole "that worked".
            self._level = 0.9
            self._level_target = 0.0
        elif not active and not self._external_level:
            self._level_target = 0.0
        # The status line changes with the state, and it lives outside the core.
        self.update()

    def set_level(self, level: float) -> None:
        """Feed the loudness being heard, 0..1 — the core swells with it.

        Calling this at all switches the orb off its synthetic envelope, so the
        recogniser can take over simply by starting to report.
        """
        self._external_level = True
        self._level_target = min(1.0, max(0.0, level))

    def clear_level(self) -> None:
        """Hand the level back to the orb's own envelope, and let it fall.

        The counterpart to :meth:`set_level`: without it a capture that has
        ended would leave the halo pinned at whatever the last block measured,
        and ``set_state(DONE)`` would skip its bloom on the grounds that
        something else was still driving the level.
        """
        self._external_level = False
        self._level_target = 0.0

    # ── Lifecycle ────────────────────────────────────────────────────

    def showEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().showEvent(a0)
        self._t0 = time.perf_counter()
        self._last_tick = self._t0
        self._timer.start()
        # Pay the model load now, in the background, rather than in front of
        # somebody who has just finished a sentence.
        speech.preload()

    def hideEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self._timer.stop()
        self.abandon_capture()
        super().hideEvent(a0)

    def _tick(self) -> None:
        now = time.perf_counter()
        dt = min(0.1, now - self._last_tick)
        self._last_tick = now

        capture = self._capture
        listening = capture is not None and capture.recording
        if self._state is OrbState.LISTENING and listening:
            # Pulled, not pushed: the audio thread must not touch a widget, and
            # the level only needs reading as often as the orb redraws.
            self.set_level(capture.level())
            chunk = capture.take_chunk()
            if chunk is not None:
                self._submit_chunk(chunk)
        elif self._state is OrbState.LISTENING and not self._external_level:
            # Put in this state by something other than a microphone. Keep it
            # looking alive: a speech envelope is bursty, mostly loud with gaps.
            if random.random() < 0.25:
                self._level_target = random.uniform(0.15, 1.0)
        elif self._state is OrbState.WORKING:
            self._level_target = 0.45

        # The status line is outside the core, so it is not covered by the dirty
        # rect below — repaint it the once, when the hint appears.
        hint = (
            self._state is OrbState.LISTENING
            and self._notice is None
            and (now - self._state_since) >= _HINT_AFTER_S
        )
        if hint != self._hint_visible:
            self._hint_visible = hint
            self.update(self._label_rect().toAlignedRect())

        self._level += (self._level_target - self._level) * min(1.0, dt * 9.0)
        ease = min(1.0, dt * 7.0)
        self._lean = QPointF(
            self._lean.x() + (self._lean_target.x() - self._lean.x()) * ease,
            self._lean.y() + (self._lean_target.y() - self._lean.y()) * ease,
        )
        self.update(self._core_dirty_rect())

    # ── Capture ──────────────────────────────────────────────────────

    def begin_capture(self) -> None:
        """Start recording, or stop and transcribe if already listening."""
        if self._state is OrbState.LISTENING:
            self._finish_capture()
            return
        if self._state is OrbState.WORKING:
            return  # it is already thinking about the last one

        missing = self._missing_dependency()
        if missing is not None:
            self._say(missing)
            return

        if self._setup_required:
            # Recording a sentence there is no model to transcribe would only
            # fail slowly. Ask for the download instead.
            self.setup_requested.emit()
            return

        if self._capture is None:
            self._capture = voice_capture.VoiceCapture()
        if not self._capture.start():
            self._say(self._capture.error() or "The microphone could not be opened")
            return

        self._capture_id += 1
        self._chunks.clear()
        self._chunks_sent = 0
        self._chunk_error = None
        self._notice = None
        self._settle_timer.stop()
        self.set_state(OrbState.LISTENING)

    def set_setup_required(self, required: bool) -> None:
        """Tell the orb whether clicking it can lead anywhere yet."""
        self._setup_required = required

    def finish_if_listening(self) -> None:
        """Stop and transcribe whatever has been said so far, and stay open.

        What an interruption gets: the window losing the focus mid-sentence
        closes the microphone, but the half a sentence already spoken is worth
        more delivered than discarded, and the user is the one who decides
        whether to keep it once it has landed.
        """
        if self._state is OrbState.LISTENING:
            self._finish_capture()

    def finish_and_close(self) -> None:
        """Transcribe what has been said, hand it over, and *then* go away.

        Dismissing the orb with the shortcut used to throw the sentence away
        without saying so — the capture was abandoned, every slice already
        queued went stale, and nothing ever arrived. Closing is now the same
        gesture as stopping: it finishes the thought first.

        Pressing it again while it is still thinking is the way out of that
        wait, and *does* discard, since by then there is a visible "Thinking…"
        to be impatient with.
        """
        if self._close_when_done or self._state not in (
            OrbState.LISTENING,
            OrbState.WORKING,
        ):
            self.close_animated()
            return
        self._close_when_done = True
        if self._state is OrbState.LISTENING:
            self._finish_capture()

    def _submit_chunk(self, audio) -> None:
        """Send one slice off to be transcribed, keeping its place in the queue.

        The index is what puts the sentence back together in order. The worker
        is a single thread draining a FIFO, so results already arrive in order,
        but nothing here should depend on that staying true.
        """
        index = self._chunks_sent
        self._chunks_sent += 1
        # Captured now, so the closure compares against the id of *this*
        # sentence rather than whatever the orb is up to when it finishes.
        token = self._capture_id
        speech.transcribe(
            audio,
            stale=lambda: token != self._capture_id,
            deliver=lambda result, i=index: self._on_chunk(i, result),
        )

    def _finish_capture(self) -> None:
        """Stop recording and send the tail off to join the slices already sent."""
        capture = self._capture
        voiced = capture is not None and capture.voiced
        audio = capture.stop() if capture is not None else None
        self.clear_level()
        self.set_state(OrbState.WORKING)

        if audio is None:
            worth_sending = False
        elif self._chunks_sent:
            # Mid-dictation, so this is the tail after the last cut rather than
            # a whole sentence, and length says nothing about whether it holds a
            # word. Whether it was *spoken into* does, and the sentence waits on
            # every slice sent — so a silent one only delays the delivery.
            worth_sending = voiced
        else:
            worth_sending = len(audio) >= speech.MIN_SECONDS * voice_capture.SAMPLE_RATE

        if worth_sending:
            self._submit_chunk(audio)
        elif self._chunks_sent == 0:
            self._say("Nothing heard")  # a misfired click, not a sentence
            return
        self._deliver_if_complete()

    def _on_chunk(self, index: int, result: speech.Transcription) -> None:
        if result.error:
            # Held rather than shown: an earlier slice may still have produced
            # something worth keeping, and only an empty result needs a reason.
            self._chunk_error = result.error
        self._chunks[index] = result.text.strip()
        self._deliver_if_complete()

    def _deliver_if_complete(self) -> None:
        """Hand over the sentence, once every slice of it has come back.

        Safe to call from either side of the race: a slice that finishes while
        the microphone is still open lands here too, and the state guard is what
        keeps it waiting for the rest rather than delivering half a sentence.
        """
        if self._state is not OrbState.WORKING:
            return  # still listening, or already delivered, or abandoned
        if len(self._chunks) < self._chunks_sent:
            return  # still chewing on one of them
        segments = voice_commands.split([self._chunks[i] for i in sorted(self._chunks)])
        if not segments:
            self._say(self._chunk_error or "Nothing heard")
            return
        self._notice = None
        self.set_state(OrbState.DONE)
        self._run(segments)

    def _run(self, segments: list[tuple[str, object]]) -> None:
        """Hand over the dictation and the commands, in the order they were said.

        Order is the whole point of doing this at the end rather than as each
        slice comes back. "Write this, new page, write that" has to put the
        first half on the page it was spoken on, and a command that fired the
        moment it transcribed would run before any of the text existed.
        """
        did: voice_commands.VoiceCommand | None = None
        for _kind, value in segments:
            if isinstance(value, str):
                self.transcript_ready.emit(value)
            elif value.action == voice_commands.STOP:
                # Not a shortcut: being asked to stop is the orb's own business,
                # and sending it out would be the assistant asking somebody else
                # to make it stop talking.
                did = value
                self._close_when_done = True
            else:
                did = value
                self.command_recognized.emit(value.action)
        if did is None:
            self._settle_timer.start(_DONE_MS)
            return
        # Say what it did. A command has no other trace — the page simply
        # changes — so a mistaken trigger is only ever visible here.
        self._notice = did.label
        self.update(self._label_rect().toAlignedRect())
        self._settle_timer.start(_DONE_MS if self._close_when_done else _NOTICE_MS)

    def abandon_capture(self) -> None:
        """Drop whatever is in flight — the orb is going away or being hidden."""
        self._capture_id += 1  # every slice still queued goes stale on this
        self._chunks.clear()
        self._chunks_sent = 0
        self._chunk_error = None
        self._close_when_done = False
        self._settle_timer.stop()
        if self._capture is not None:
            self._capture.abandon()
        self.clear_level()
        self._notice = None
        self.set_state(OrbState.IDLE)

    def _missing_dependency(self) -> str | None:
        # The package being absent and the machine having no microphone are
        # different problems with different fixes, so they get different lines —
        # and both have to fit the status area, which is 118 px wide.
        if not voice_capture.is_installed() or not speech.is_available():
            return "Voice not installed"
        if not voice_capture.is_available():
            return "No microphone found"
        return None

    def _say(self, notice: str) -> None:
        """Put a one-off line in the status area and settle back to idle."""
        self._notice = notice
        self.set_state(OrbState.IDLE)
        self.update()
        self._settle_timer.start(_NOTICE_MS)

    def _settle_to_idle(self) -> None:
        self._notice = None
        if self._close_when_done:
            # The sentence has landed (or failed and been reported). Both roads
            # out of a capture come through here, which is why this is the one
            # place that has to honour it.
            self._close_when_done = False
            self.close_animated()
            return
        self.set_state(OrbState.IDLE)
        self.update()

    # ── Geometry ─────────────────────────────────────────────────────

    def card_rect(self) -> QRectF:
        """The capsule itself, inset by half a pixel so its edge lands cleanly."""
        return QRectF(
            self.PAD + 0.5, self.PAD + 0.5, self.CARD_W - 1.0, self.CARD_H - 1.0
        )

    def _core_rect(self) -> QRectF:
        card = self.card_rect()
        return QRectF(
            card.left() + 11.0,
            card.center().y() - self._CORE_D / 2.0,
            self._CORE_D,
            self._CORE_D,
        )

    def _core_dirty_rect(self) -> QRect:
        # The halo reaches past the core, and the level decides how far. This
        # has to cover its widest, or a loud syllable leaves a trimmed glow.
        reach = self._HALO_REACH + 2.0
        return self._core_rect().adjusted(-reach, -reach, reach, reach).toAlignedRect()

    def _close_rect(self) -> QRectF:
        card = self.card_rect()
        return QRectF(
            card.right() - 10.0 - self._CLOSE_D,
            card.center().y() - self._CLOSE_D / 2.0,
            self._CLOSE_D,
            self._CLOSE_D,
        )

    def _label_rect(self) -> QRectF:
        core, close = self._core_rect(), self._close_rect()
        left = core.right() + 12.0
        return QRectF(
            left, self.card_rect().top(), close.left() - 8.0 - left, self.CARD_H
        )

    # ── Hover ────────────────────────────────────────────────────────

    def _get_lift(self) -> float:
        return self._lift

    def _set_lift(self, value: float) -> None:
        self._lift = value
        self.update()

    lift = pyqtProperty(float, fget=_get_lift, fset=_set_lift)

    def mouseMoveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        pos = a0.position() if a0 is not None else QPointF()
        core = self._core_rect()
        was_core, was_close = self._hover_core, self._hover_close
        self._hover_core = core.contains(pos)
        self._hover_close = self._close_rect().contains(pos)

        # The blobs lean toward the pointer anywhere on the card, not only over
        # the core — the whole capsule is the thing being pointed at.
        centre = core.center()
        reach = max(self.CARD_W * 0.5, 1.0)
        self._lean_target = QPointF(
            max(-1.0, min(1.0, (pos.x() - centre.x()) / reach)) * 0.13,
            max(-1.0, min(1.0, (pos.y() - centre.y()) / (core.height()))) * 0.10,
        )
        if self._hover_close != was_close:
            self.update(self._close_rect().toAlignedRect().adjusted(-2, -2, 2, 2))
        if self._hover_core != was_core:
            self._animate_lift(1.0 if self._hover_core else 0.0)
        self.setCursor(
            Qt.CursorShape.PointingHandCursor
            if self._hover_core or self._hover_close
            else Qt.CursorShape.ArrowCursor
        )

    def leaveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self._hover_core = self._hover_close = False
        self._lean_target = QPointF(0.0, 0.0)
        self._animate_lift(0.0)
        self.update()
        super().leaveEvent(a0)

    def _animate_lift(self, target: float) -> None:
        self._lift_anim.stop()
        self._lift_anim.setStartValue(self._lift)
        self._lift_anim.setEndValue(target)
        self._lift_anim.start()

    def mousePressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if a0 is None or a0.button() is not Qt.MouseButton.LeftButton:
            super().mousePressEvent(a0)
            return
        pos = a0.position()
        if self._close_rect().contains(pos):
            a0.accept()
            self.close_animated()
        elif self.card_rect().contains(pos):
            a0.accept()
            self.begin_capture()
        else:
            # The corners outside the capsule belong to whatever is behind it.
            a0.ignore()

    # ── Painting ─────────────────────────────────────────────────────

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        card = self.card_rect()
        if self._lift > 0.0:
            # Grow about the centre, so the capsule swells rather than drifts.
            grow = 1.5 * self._lift
            card = card.adjusted(-grow, -grow, grow, grow)
        paint_island(p, card, self._tint, self._dark, card.height() / 2.0)

        self._paint_core(p)
        self._paint_status(p)
        self._paint_close(p)
        p.end()

    def _hue(self) -> float:
        """The accent's hue, or the default's when the pick has none to give."""
        hue = QColor(accent("border")).hslHueF()
        return hue if hue >= 0.0 else 0.045

    def _paint_core(self, p: QPainter) -> None:
        rect = self._core_rect()
        t = time.perf_counter() - self._t0
        speed, swell = _MOTION[self._state]
        hue = self._hue()

        path = QPainterPath()
        path.addEllipse(rect)
        p.save()
        p.setClipPath(path)
        # A deep well of the accent's own hue: dark enough for the blobs to glow
        # out of it in either theme, and never the flat black of the reference.
        p.fillRect(rect, QColor.fromHslF(hue, 0.55, 0.09 if self._dark else 0.12))

        centre = rect.center()
        radius = rect.width() / 2.0
        p.setPen(Qt.PenStyle.NoPen)
        for turn, saturation, lightness, size, rate, phase in _BLOBS:
            colour = QColor.fromHslF((hue + turn) % 1.0, saturation, lightness)
            drift = 0.26 + 0.20 * self._level * swell
            bx = math.sin(t * speed * rate + phase) * drift + self._lean.x()
            by = math.cos(t * speed * rate * 0.83 + phase * 1.7) * drift
            by += self._lean.y()
            pos = QPointF(centre.x() + bx * radius, centre.y() + by * radius)
            blob_r = radius * size * (0.80 + 0.50 * self._level * swell)
            gradient = QRadialGradient(pos, max(blob_r, 1.0))
            near, far = QColor(colour), QColor(colour)
            near.setAlpha(240)
            far.setAlpha(0)
            gradient.setColorAt(0.0, near)
            gradient.setColorAt(0.55, QColor(colour.red(), colour.green(), colour.blue(), 120))
            gradient.setColorAt(1.0, far)
            p.setBrush(gradient)
            p.drawEllipse(rect)

        if self._state is OrbState.WORKING:
            self._paint_sweep(p, rect, t)
        self._paint_specular(p, rect, radius)
        p.restore()

        # A rim to seat the core in the glass, and a halo that answers the level.
        if self._level > 0.01:
            self._paint_halo(p, rect, hue)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 46 if self._dark else 90), 1.0))
        p.drawEllipse(rect)

    _HALO_REACH = 10.0  # any further and the glow leaves the capsule

    def _paint_halo(self, p: QPainter, rect: QRectF, hue: float) -> None:
        """A bloom around the core that answers the microphone.

        A stroked ring was the first attempt and it could not be seen: an
        ordinary laptop microphone compresses the gap between room tone and
        speech to a few dB, so the level spends its time around 0.3 rather than
        near 1, and 30% of an already-faint ring is nothing. The weight lives in
        alpha and blur now, and only the reach follows the level.
        """
        strength = self._level**0.7
        reach = 2.5 + (self._HALO_REACH - 2.5) * self._level
        outer = rect.adjusted(-reach, -reach, reach, reach)

        ring = QPainterPath()
        ring.addEllipse(outer)
        core = QPainterPath()
        core.addEllipse(rect)
        p.save()
        # Never over the core (it would wash the blobs out) and never outside
        # the glass, whatever the level does.
        card = QPainterPath()
        card.addRoundedRect(self.card_rect(), self.CARD_H / 2.0, self.CARD_H / 2.0)
        p.setClipPath(ring.subtracted(core).intersected(card))

        bloom = QRadialGradient(rect.center(), outer.width() / 2.0)
        edge = rect.width() / outer.width()  # where the core stops
        for offset, alpha in ((edge, 170), (edge + (1.0 - edge) * 0.4, 80), (1.0, 0)):
            colour = QColor.fromHslF(hue, 0.85, 0.62)
            colour.setAlpha(round(alpha * strength))
            bloom.setColorAt(min(1.0, offset), colour)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bloom)
        p.drawEllipse(outer)
        p.restore()

        rim = QColor.fromHslF(hue, 0.90, 0.66)
        rim.setAlpha(round(200 * strength))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(rim, 1.5 + 2.0 * self._level))
        p.drawEllipse(rect.adjusted(0.5, 0.5, -0.5, -0.5))

    def _paint_specular(self, p: QPainter, rect: QRectF, radius: float) -> None:
        """The highlight on the glass over the core — fixed, so it reads as a
        surface the blobs are moving under rather than as another blob."""
        pos = QPointF(
            rect.center().x() - radius * 0.34, rect.center().y() - radius * 0.42
        )
        gradient = QRadialGradient(pos, radius * 0.85)
        gradient.setColorAt(0.0, QColor(255, 255, 255, 105))
        gradient.setColorAt(0.45, QColor(255, 255, 255, 26))
        gradient.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(gradient)
        p.drawEllipse(rect)

    def _paint_sweep(self, p: QPainter, rect: QRectF, t: float) -> None:
        """A bright arc running round the core while it is working."""
        colour = QColor.fromHslF((self._hue() + 0.055) % 1.0, 0.95, 0.78)
        p.setBrush(Qt.BrushStyle.NoBrush)
        pen = QPen(colour, 2.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        span = 100 * 16
        start = round(-t * 320) % 360 * 16
        p.drawArc(rect.adjusted(2.6, 2.6, -2.6, -2.6), start, span)

    def status_text(self) -> str:
        """The line under the orb's own name for what it is currently doing."""
        if self._notice is not None:
            return self._notice
        if self._hint_visible and self._state is OrbState.LISTENING:
            return _LISTENING_HINT
        return _STATUS[self._state]

    def _paint_status(self, p: QPainter) -> None:
        rect = self._label_rect()
        font = QFont(self.font())
        if font.pointSizeF() > 0:
            font.setPointSizeF(font.pointSizeF() * 0.95)
        font.setWeight(QFont.Weight.Medium)
        p.setFont(font)
        speaking = self._state is OrbState.LISTENING or self._notice is not None
        p.setPen(QColor(self._colors["text" if speaking else "muted"]))
        text = QFontMetricsF(font).elidedText(
            self.status_text(), Qt.TextElideMode.ElideRight, rect.width()
        )
        p.drawText(
            rect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            text,
        )

    def _paint_close(self, p: QPainter) -> None:
        rect = self._close_rect()
        if self._hover_close:
            fill, edge = hover_colors(self._dark)
            p.setPen(QPen(edge, 1.0))
            p.setBrush(fill)
            p.drawEllipse(rect)

        glyph = QColor(self._colors["text" if self._hover_close else "muted"])
        pen = QPen(glyph, 1.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        inset = rect.adjusted(8.0, 8.0, -8.0, -8.0)
        p.drawLine(inset.topLeft(), inset.bottomRight())
        p.drawLine(inset.bottomLeft(), inset.topRight())
