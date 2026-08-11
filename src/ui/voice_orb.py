"""The voice orb: a floating capsule that hears you and does something about it.

Click the core and it records; click it again and what you said arrives as text.
The orb itself only ever knows two things — :meth:`set_state`, which moves it
between idle, listening, working and done, and :meth:`set_level`, the loudness
it is hearing — so the drawing is entirely insulated from where either comes
from. :mod:`src.core.voice_capture` supplies the level and the audio,
:mod:`src.core.speech` turns that audio into a sentence on a worker thread, and
this class is the small state machine between them.

The core's material lives in :mod:`src.ui.orb_core` — threads of light rendered
per pixel from numpy — and everything else on the card is drawn here: the
soundbars holding the last second you spoke, the halo, the status lines, and the
readout saying how long you have been talking.

Two constraints shape it. It floats over a canvas whose pan and zoom budget was
won a millisecond at a time, so it repaints as little as it can get away with:
it is a child of the window rather than a QGraphicsItem — which would dirty the
scene, and the render buffer with it, on every frame — it idles at fifteen
frames a second, and it repaints the core plus, while a capture is running, the
strip of bars under the words. Nothing it draws ever crosses the whole card.
And it takes no focus at all: clicking it while a text box has the caret has to
leave that caret where it was, because that is where dictated text is going to
land.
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

from . import orb_core
from ..core import speech, voice_capture, voice_commands
from ..core.accent import accent
from ..core.glass_popup import radius_for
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

# How fast the threads run per state. Working ends up about four times slower
# than it was and listening about half: "Thinking…" pins the level at 0.45, and
# the level used to more than double the turn rate on top of the state's own, so
# working ran at fifteen times idle and reorganised the whole core about three
# times a second.
#
# Listening is now the fastest of the four, and that is deliberate rather than
# an oversight: listening answers *you* and should look eager, while something
# thinking should look deliberate — it is busy, not agitated, and the sweep
# around the rim is what says busy. What has to hold is that both are clearly
# livelier than idle; there is a test on that ordering.
#
# Idle then doubled, because it read as stalled rather than as resting, and the
# active states came up with it to keep that ordering honest — working is the
# tight one, since ``turn_rate`` gives it barely any lift from its pinned level
# while idle gets none at all.
_MOTION = {
    OrbState.IDLE: 0.45,
    OrbState.LISTENING: 0.95,
    OrbState.WORKING: 0.75,
    OrbState.DONE: 0.52,
}

# 15 fps. It was 8, which is enough for something breathing at the old pace and
# visibly steps at twice that — a thread crossing the core in jumps rather than
# running. Still an eighth of the frames the active states ask for.
_IDLE_INTERVAL_MS = 66
_ACTIVE_INTERVAL_MS = 16

# How quickly the drawn level chases the reported one, per second, rising and
# falling. See the smoothing in _tick for why the two differ.
_LEVEL_ATTACK = 12.0
_LEVEL_RELEASE = 4.5

_DONE_MS = 700  # how long "Done" stays up before the orb settles back to idle
_NOTICE_MS = 2400  # longer for something that went wrong: it has to be read

# Recording stops on a second click, and there is no way to know that from
# looking at it — "Listening…" reads as something that will finish by itself, so
# the first report of this feature was a capture left running forever. The line
# reassures first and instructs after, because being told "click to stop" the
# instant you started talking reads as if it never began listening.
_HINT_AFTER_S = 1.4
_LISTENING_HINT = "Click to stop"

# A stream delivering digital silence looks exactly like a capture going fine —
# the orb sits on "Listening…" and nothing moves — and the sentence comes back
# empty whenever it is finally stopped. That is a confusing minute, and it is
# how a muted or elsewhere-routed input presents. Said on the hint line rather
# than as a notice, because it is not over: it takes itself back the moment any
# sound arrives, without disturbing the capture.
_SILENT_AFTER_S = 2.5
_SILENT_HINT = "Mic is silent"  # 93 px is the whole budget — see the width test

# The soundbars: the last second of what the microphone heard, sitting under the
# status line. A new sample enters at the right and the strip walks left toward
# the orb, dimming as it goes, so what you said a moment ago is still on the
# card and fading rather than gone the instant it was over.
#
# Two shapes came before it and both failed the same test — *does this belong on
# a capsule*. Concentric rings had to be sliced flat top and bottom the moment
# they outgrew the card's height, and the wavefront that replaced them, though
# it took the pill's own shape, was still a thing sweeping across a panel that
# has words written on it. Bars sit in the space the layout already had, they
# are the one waveform idiom anybody dictating already reads, and they carry
# more than the wave did: a wave says "heard something", a strip of bars says
# what the last second actually sounded like.
#
# Sixteen at this pitch is 80 px of the label's 94 — see the width test.
_BAR_COUNT = 16
_BAR_W = 2.6
_BAR_GAP = 2.4
_BAR_MAX_H = 12.0
_BAR_STEP_S = 0.065  # how often a sample is committed, so the walk is not fps
_BAR_FADE = 6.0  # per second, how fast the strip arrives and leaves
# A laptop microphone spends its time around 0.3 and rarely sees 1.0 — the same
# fact the halo is shaped around — so the bars are read through a curve rather
# than straight, or the strip never rises past a third of its height.
_BAR_GAIN = 1.25
_BAR_KNEE = 0.62

# The working sweep, in degrees per second and degrees of arc.
_SWEEP_RATE = 155.0
_SWEEP_MIN, _SWEEP_MAX = 42.0, 128.0
_SWEEP_BREATH = 1.35  # radians per second the span opens and closes at


def _bar_height(level: float) -> float:
    """How tall the bar for *level* stands, in pixels.

    Never shorter than the bar is wide: at nothing at all a bar is a dot, so
    silence reads as a dotted line the sound rises out of rather than as a gap
    where the strip used to be.
    """
    return max(_BAR_W, _BAR_MAX_H * min(1.0, level**_BAR_KNEE * _BAR_GAIN))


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

    CARD_W = 244
    CARD_H = 66
    PAD = 10  # slack around the card for the island's shadow to fall into

    # The find panel's entrance, borrowed whole because it is the one the user
    # likes — mirrored only in direction, since the orb comes up from the
    # bottom edge rather than down from the top.
    FADE_MS = 170
    RISE = 10

    _CORE_D = 44.0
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
        self._silent = False  # the stream is delivering nothing at all
        self._level = 0.0  # smoothed, 0..1
        self._level_target = 0.0
        self._external_level = False
        self._lean = QPointF(0.0, 0.0)  # the weave shearing toward the pointer
        self._lean_target = QPointF(0.0, 0.0)
        self._hover_core = False
        self._hover_close = False
        self._lift = 0.0
        # The soundbars: one level per sample, oldest first, always full length
        # so the strip is a row of dots before anybody has said anything rather
        # than a thing that grows in from one end. `_bar_peak` is what has been
        # heard since the last sample was committed — the loudest of it, not the
        # latest, or a syllable landing between two samples is simply missed.
        self._bars: list[float] = [0.0] * _BAR_COUNT
        self._bar_peak = 0.0
        self._bar_at = self._t0
        self._bar_glow = 0.0  # 0..1, the strip fading in and out with the state
        # How long the current sentence has been running, and how long the one
        # being transcribed turned out to be. The readout freezes at the second
        # while it is thinking, because by then the length is a fact about the
        # thing in the queue rather than a clock.
        self._capture_started = 0.0
        self._capture_seconds = 0.0
        self._shown_elapsed = ""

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
        self._silent = False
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
        # rect below — repaint it the once, when either line changes.
        hint = (
            self._state is OrbState.LISTENING
            and self._notice is None
            and (now - self._state_since) >= _HINT_AFTER_S
        )
        silent = (
            listening
            and self._state is OrbState.LISTENING
            and capture.silent_seconds() >= _SILENT_AFTER_S
        )
        if hint != self._hint_visible or silent != self._silent:
            self._hint_visible = hint
            self._silent = silent
            self.update(self._label_rect().toAlignedRect())

        # The readout only moves once a second, and it sits outside the core's
        # dirty rect — repaint it on the tick that changes it, not every frame.
        if self._elapsed_text() != self._shown_elapsed:
            self._shown_elapsed = self._elapsed_text()
            self.update(self._elapsed_rect().toAlignedRect())

        # Attack fast, release slow — the shape every level meter wants, and the
        # reason it matters here is that speech is bursty: with one symmetrical
        # rate the halo and the live edge dropped into every gap between
        # syllables and flickered. It also lets the "Done" bloom go out over
        # half a second instead of snapping off.
        rate = _LEVEL_ATTACK if self._level_target > self._level else _LEVEL_RELEASE
        self._level += (self._level_target - self._level) * min(1.0, dt * rate)
        ease = min(1.0, dt * 7.0)
        self._lean = QPointF(
            self._lean.x() + (self._lean_target.x() - self._lean.x()) * ease,
            self._lean.y() + (self._lean_target.y() - self._lean.y()) * ease,
        )
        self._update_bars(now, dt)
        self.update(self._dirty_rect())

    def _update_bars(self, now: float, dt: float) -> None:
        """Walk the strip along, and fade it in or out with the state.

        The walk is on a clock rather than on frames, so the bars travel at the
        same speed whatever the orb is repainting at — and they keep walking
        while the strip is invisible, so it has drained back to dots by the time
        it is next asked for.
        """
        listening = self._state is OrbState.LISTENING
        if listening:
            self._bar_peak = max(self._bar_peak, self._level)
        shown = self._bar_glow > 0.01
        self._bar_glow += ((1.0 if listening else 0.0) - self._bar_glow) * min(
            1.0, dt * _BAR_FADE
        )
        if now - self._bar_at >= _BAR_STEP_S:
            self._bar_at = now
            self._bars.append(self._bar_peak)
            del self._bars[:-_BAR_COUNT]
            self._bar_peak = 0.0
        if shown != (self._bar_glow > 0.01):
            # The text block sits higher while the strip is up, so the two
            # arrive and leave together — repaint the column the once.
            self.update(self._label_rect().toAlignedRect())

    # ── Capture ──────────────────────────────────────────────────────

    def begin_capture(self) -> None:
        """Start recording, or stop and transcribe if already listening."""
        if self._state is OrbState.LISTENING:
            self._finish_capture()
            return
        if self._state is OrbState.WORKING:
            return  # it is already thinking about the last one

        if self._setup_required:
            # Recording a sentence there is nothing to transcribe it with would
            # only fail slowly. Ask for the missing piece instead — the card
            # knows whether that is the packages or the model.
            self.setup_requested.emit()
            return

        missing = self._missing_dependency()
        if missing is not None:
            self._say(missing)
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
        self._capture_started = time.perf_counter()
        self._capture_seconds = 0.0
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
        self._capture_seconds = time.perf_counter() - self._capture_started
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
        self._bars = [0.0] * _BAR_COUNT
        self._bar_peak = 0.0
        self._bar_glow = 0.0
        self._capture_seconds = 0.0
        self._notice = None
        self.set_state(OrbState.IDLE)

    def _missing_dependency(self) -> str | None:
        # The package being absent and the machine having no microphone are
        # different problems with different fixes, so they get different lines —
        # and both have to fit the status area, which is 118 px wide. A missing
        # package normally reaches the setup card before this ever runs; this
        # is what answers a click that beats the worker to the answer.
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

    def _dirty_rect(self) -> QRect:
        # The strip is outside the core, so it has to be added while it is up —
        # but only the strip. The wave this replaced crossed the whole capsule
        # and cost a full-card repaint on every frame of every syllable.
        core = self._core_dirty_rect()
        strip = self._block_layout()[2]
        return core if strip is None else core.united(strip.toAlignedRect())

    def _close_rect(self) -> QRectF:
        card = self.card_rect()
        return QRectF(
            card.right() - 10.0 - self._CLOSE_D,
            card.center().y() - self._CLOSE_D / 2.0,
            self._CLOSE_D,
            self._CLOSE_D,
        )

    _ELAPSED_W = 34.0

    def _elapsed_rect(self) -> QRectF:
        card = self.card_rect()
        return QRectF(
            self._close_rect().left() - 6.0 - self._ELAPSED_W,
            card.top(),
            self._ELAPSED_W,
            card.height(),
        )

    _BAR_LEAD = 3.0  # air between the words and the strip under them

    def _block_layout(self) -> tuple[QRectF, QRectF | None, QRectF | None]:
        """The status line, the hint under it and the soundbars, as one stack.

        Centred as a block rather than row by row, so the status does not sit in
        one place alone and another with something beneath it. One function for
        all three because they have to agree about where the stack starts — and
        the dirty rect asks it where the bars are, too.
        """
        rect = self._label_rect()
        metrics = QFontMetricsF(self._label_font())
        hint = self.hint_text()
        sub_h = QFontMetricsF(self._sub_font()).height() if hint else 0.0
        strip = _BAR_MAX_H + self._BAR_LEAD if self._bar_glow > 0.01 else 0.0

        top = rect.center().y() - (metrics.height() + sub_h + strip) / 2.0
        if strip:
            # A line of text carries its leading with it and a row of bars does
            # not, so a block centred by its boxes sits visibly low. Centring on
            # the cap height instead is worth the two pixels here: the strip is
            # the one thing on this card with a hard measured edge.
            top -= (metrics.ascent() - metrics.capHeight()) / 2.0
        status = QRectF(rect.left(), top, rect.width(), metrics.height())
        top += metrics.height()

        sub = None
        if hint:
            sub = QRectF(rect.left(), top, rect.width(), sub_h)
            top += sub_h

        bars = None
        if strip:
            width = _BAR_COUNT * (_BAR_W + _BAR_GAP) - _BAR_GAP
            bars = QRectF(
                rect.left(), top + self._BAR_LEAD, min(width, rect.width()), _BAR_MAX_H
            )
        return status, sub, bars

    def _label_rect(self) -> QRectF:
        """The text block — widened to the × whenever there is no readout.

        The status lines are the tightest constraint on this widget (there is a
        test that every one of them fits without eliding), so the label takes
        the readout's space back the moment the clock is not using it.
        """
        card = self.card_rect()
        left = self._core_rect().right() + 13.0
        right = (
            self._elapsed_rect().left()
            if self._elapsed_text()
            else self._close_rect().left()
        )
        return QRectF(left, card.top(), right - 8.0 - left, card.height())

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

        # The weave leans toward the pointer anywhere on the card, not only over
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
        radius = card.height() / 2.0
        paint_island(p, card, self._tint, self._dark, radius)
        # The island tightens the capsule in plain mode, and the live edge is
        # drawn on top of it — it has to follow the corner it traces.
        self._paint_live_edge(p, card, radius_for(radius))

        self._paint_core(p)
        self._paint_status(p)
        self._paint_bars(p)
        self._paint_elapsed(p)
        self._paint_close(p)
        p.end()

    def _paint_live_edge(self, p: QPainter, card: QRectF, radius: float) -> None:
        """A breath of the accent along the capsule while the orb is in use.

        The island's edge is a fixed specular gradient — the same whatever the
        orb is doing. The core is 44 px of a 244 px card, so on its own it left
        the other two hundred looking switched off; one pen stroke that answers
        the level makes the whole panel part of the same instrument.
        """
        if self._state not in (OrbState.LISTENING, OrbState.WORKING):
            return
        colour = QColor.fromHslF(self._hue(), 0.80, 0.62 if self._dark else 0.50)
        colour.setAlpha(round((62 if self._dark else 52) * (0.35 + 0.65 * self._level)))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(colour, 1.2))
        p.drawRoundedRect(card, radius, radius)

    def _paint_bars(self, p: QPainter) -> None:
        """The last second of what the microphone heard, under the words.

        The newest sample is at the right and the strip walks left toward the
        orb, dimming as it goes: brightest where it is being written, and spent
        by the time it reaches the core rather than ending on an edge. Each bar
        is a capsule with its own rounded ends — the shape everything else on
        this card is made of — and none of them is ever shorter than it is wide,
        so a silent moment is a dot in the line and not a hole in it.
        """
        rect = self._block_layout()[2]
        if rect is None:
            return
        hue = self._hue()
        mid = rect.center().y()
        pitch = _BAR_W + _BAR_GAP
        # Darker and heavier against light glass, for the same reason every
        # other accent on this card is: it has to be read against the frost.
        weight = 205 if self._dark else 170
        light = 0.66 if self._dark else 0.46
        p.setPen(Qt.PenStyle.NoPen)
        for i, level in enumerate(reversed(self._bars[-_BAR_COUNT:])):
            age = i / (_BAR_COUNT - 1)
            colour = QColor.fromHslF(hue, 0.85, light)
            colour.setAlpha(round(weight * self._bar_glow * (1.0 - 0.68 * age)))
            p.setBrush(colour)
            height = _bar_height(level)
            x = rect.right() - (i + 1) * pitch + _BAR_GAP
            p.drawRoundedRect(
                QRectF(x, mid - height / 2.0, _BAR_W, height),
                _BAR_W / 2.0,
                _BAR_W / 2.0,
            )

    def _hue(self) -> float:
        """The accent's hue, or the default's when the pick has none to give."""
        hue = QColor(accent("border")).hslHueF()
        return hue if hue >= 0.0 else 0.045

    def _saturation(self) -> float:
        """How muted the live colourway is — the core matches it.

        Clay is the loudest of the presets at 0.63 and every other one sits at
        0.34, so a core with its own fixed saturation is either neon in five
        colourways or flat in one.
        """
        return QColor(accent("border")).hslSaturationF()

    def _paint_core(self, p: QPainter) -> None:
        rect = self._core_rect()
        hue = self._hue()

        # Under the core, so the feathered silhouette composites over it.
        if self._level > 0.01:
            self._paint_halo(p, rect, hue)

        image = orb_core.core_image(
            round(rect.width() * self.devicePixelRatioF()),
            hue,
            time.perf_counter() - self._t0,
            self._level,
            _MOTION[self._state],
            self._dark,
            (self._lean.x(), self._lean.y()),
            self._saturation(),
        )
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.drawImage(rect, image)

        if self._state is OrbState.WORKING:
            self._paint_sweep(p, rect)
        # A thin rim to seat the core in the glass it is sitting in.
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 34 if self._dark else 66), 1.0))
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
        # Never over the core (it would wash the threads out) and never outside
        # the glass, whatever the level does.
        card = QPainterPath()
        card.addRoundedRect(self.card_rect(), self.CARD_H / 2.0, self.CARD_H / 2.0)
        p.setClipPath(ring.subtracted(core).intersected(card))

        bloom = QRadialGradient(rect.center(), outer.width() / 2.0)
        edge = rect.width() / outer.width()  # where the core stops
        # Softer than it was: the waves now carry "it heard that", so the halo
        # only has to say how loud, and two bright things fighting over the same
        # 10 px read as a smear.
        for offset, alpha in ((edge, 120), (edge + (1.0 - edge) * 0.4, 58), (1.0, 0)):
            colour = QColor.fromHslF(hue, 0.85, 0.62)
            colour.setAlpha(round(alpha * strength))
            bloom.setColorAt(min(1.0, offset), colour)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bloom)
        p.drawEllipse(outer)
        p.restore()

    def _paint_sweep(self, p: QPainter, rect: QRectF) -> None:
        """A bright arc running round the core while it is working.

        Kept through the redesign because a spinning core alone does not read as
        *busy* — the threads run in every state — but moved off the glass and
        into the halo band around it. Drawn on the rim, as it used to be, it was
        indistinguishable from the core's own rim light: a scratch on the
        surface rather than something going round.

        It used to go round at 320°/s — nearly a revolution a second, on a
        50 px circle, which is fast enough to read as a strobe rather than as
        progress. It is half that now and the arc breathes as it goes, which is
        what keeps a slow spinner from looking stalled.
        """
        t = time.perf_counter() - self._t0
        colour = QColor.fromHslF(
            (self._hue() + 0.055) % 1.0, 0.95, 0.80 if self._dark else 0.52
        )
        p.setBrush(Qt.BrushStyle.NoBrush)
        pen = QPen(colour, 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        # Qt wants sixteenths of a degree, and a positive angle turns the way a
        # clock does not — hence the negation.
        breathe = 0.5 - 0.5 * math.cos(t * _SWEEP_BREATH)
        span = round((_SWEEP_MIN + (_SWEEP_MAX - _SWEEP_MIN) * breathe) * 16)
        start = round(-t * _SWEEP_RATE * 16) % (360 * 16)
        p.drawArc(rect.adjusted(-3.0, -3.0, 3.0, 3.0), start, span)

    def status_text(self) -> str:
        """The line under the orb's own name for what it is currently doing."""
        if self._notice is not None:
            return self._notice
        return _STATUS[self._state]

    def hint_text(self) -> str | None:
        """The second line, when there is one.

        "Click to stop" used to *replace* the status, which took "Listening…"
        away at the moment it was still the most reassuring thing on the card.
        A line of its own says both at once, and it still arrives late — being
        told how to stop the instant you start talking reads as though it never
        began.
        """
        if self._notice is None and self._state is OrbState.LISTENING:
            if self._silent:
                return _SILENT_HINT  # outranks the how-to: it is the news
            if self._hint_visible:
                return _LISTENING_HINT
        return None

    def _label_font(self) -> QFont:
        font = QFont(self.font())
        if font.pointSizeF() > 0:
            font.setPointSizeF(font.pointSizeF() * 0.95)
        font.setWeight(QFont.Weight.Medium)
        return font

    def _sub_font(self) -> QFont:
        font = QFont(self.font())
        if font.pointSizeF() > 0:
            font.setPointSizeF(font.pointSizeF() * 0.82)
        return font

    def _paint_status(self, p: QPainter) -> None:
        status, sub_rect, _bars = self._block_layout()
        font = self._label_font()
        speaking = self._state is OrbState.LISTENING or self._notice is not None
        align = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        p.setFont(font)
        p.setPen(QColor(self._colors["text" if speaking else "muted"]))
        p.drawText(
            status,
            align,
            QFontMetricsF(font).elidedText(
                self.status_text(), Qt.TextElideMode.ElideRight, status.width()
            ),
        )

        sub = self.hint_text()
        if sub is None or sub_rect is None:
            return
        sub_font = self._sub_font()
        p.setFont(sub_font)
        p.setPen(QColor(self._colors["muted"]))
        p.drawText(
            sub_rect,
            align,
            QFontMetricsF(sub_font).elidedText(
                sub, Qt.TextElideMode.ElideRight, sub_rect.width()
            ),
        )

    def _elapsed_text(self) -> str:
        """How long the sentence has been running — empty when that is not a
        question anybody is asking."""
        if self._state is OrbState.LISTENING:
            seconds = time.perf_counter() - self._capture_started
        elif self._state is OrbState.WORKING:
            seconds = self._capture_seconds
        else:
            return ""
        whole = max(0, int(seconds))
        return f"{whole // 60}:{whole % 60:02d}"

    def _paint_elapsed(self, p: QPainter) -> None:
        text = self._elapsed_text()
        if not text:
            return
        p.setFont(self._sub_font())
        p.setPen(QColor(self._colors["muted"]))
        p.drawText(
            self._elapsed_rect(),
            int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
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
