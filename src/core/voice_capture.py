"""The microphone half of the voice assistant: raw audio, and how loud it is.

Records 16 kHz mono float32 — what the recogniser wants, so nothing downstream
has to resample — into a bounded ring buffer, and keeps a running loudness that
the orb reads to size its halo.

The one rule here is about threads. PortAudio calls :meth:`_on_audio` on its own
thread with a hard deadline, so that callback touches no Qt object, allocates as
little as it can and never blocks: it appends to a deque and assigns one float.
The GUI side *pulls* both, off the timer the orb is already running, rather than
being pushed at from the audio thread. That is a deliberate departure from
``pdf_render``'s queued-signal handoff — a render result arrives once and wants
delivering, whereas a level is a value being sampled, and pushing it 31 times a
second at a consumer that redraws 60 times a second would only mean overwriting
it between frames.

Nothing here imports sounddevice until something asks to record, so the module
costs nothing on an install that has no voice extras (see :func:`is_available`).
"""

from __future__ import annotations

import math
from collections import deque

import numpy as np

_SOUNDDEVICE_UNSET = object()
_SOUNDDEVICE = _SOUNDDEVICE_UNSET

SAMPLE_RATE = 16_000
_BLOCK = 512  # 32 ms per callback: fine enough for a live meter, coarse
# enough that PortAudio is not calling us hundreds of times a second
_MAX_SECONDS = 120  # a dictation, not a recording session
_MAX_BLOCKS = math.ceil(_MAX_SECONDS * SAMPLE_RATE / _BLOCK)

# Chunking. Transcription cost is linear in the audio handed over, so waiting
# for the whole capture means the wait grows with how much was said. Cutting at
# the pauses instead lets each slice be transcribed while the next one is still
# being spoken, and the only wait left at the end is the last slice.
#
# The hard limit is also a real ceiling now rather than only a courtesy: the
# recogniser's exported graph takes something in the region of 20–30 seconds in
# one pass, so a slice must stay clear of it. 15 leaves margin, and nobody can
# tell where a cut lands when it lands in silence anyway.
_CHUNK_PAUSE_S = 0.7  # the gap a fresh slice waits for: a sentence ending
_CHUNK_PAUSE_MIN_S = 0.2  # the gap a slice that has run long will settle for
_CHUNK_MIN_S = 1.2  # never hand over a fragment shorter than this
_CHUNK_RELAX_S = 6.0  # by this long, take whatever gap is going
_CHUNK_MAX_S = 15.0  # and cut regardless for somebody who never pauses at all
_QUIET_LEVEL = 0.02  # the gated meter sits at zero for room tone

# Level tracking, all in dBFS. Raw RMS is useless as a meter — ordinary speech
# sits around 0.02–0.2, so a linear map would leave the halo barely moving — and
# a *fixed* dB window is not much better, because input gain varies enormously
# between devices: the machine this was written on has a room tone of -11 dBFS
# and clips at the peaks, while a quiet laptop mic can idle below -60. Either
# one pins a fixed window to a constant. So the meter calibrates itself to the
# microphone it actually has, between a floor that follows the room and a peak
# that follows the voice.
_START_FLOOR_DB = -50.0
_MIN_SPAN_DB = 7.0  # a compressed microphone may have no more than this to give
_FLOOR_FALL = 0.35  # drop to a newly quieter room quickly
_FLOOR_CREEP_DB = 0.02  # but rise at a fixed 0.6 dB/s, whatever the voice is doing
_PEAK_ATTACK = 0.55  # catch the start of a word
_PEAK_DECAY = 0.04  # and let it fall away slowly afterwards
_GATE_FRACTION = 0.45  # the bottom of the range is room tone, not anybody talking
_GAMMA = 0.6  # loudness is perceived closer to a power law than a linear one


class LevelTracker:
    """Turns a stream of RMS readings into a self-calibrating 0..1.

    Split out from the capture so it can be tested without a sound card, and
    reset per capture so one session's shouting does not flatten the next.
    """

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._floor = _START_FLOOR_DB
        self._peak = _START_FLOOR_DB + _MIN_SPAN_DB
        self._seeded = False

    def update(self, rms: float) -> float:
        db = 20.0 * math.log10(max(rms, 1e-7))

        if not self._seeded:
            # The first block is whatever the room sounds like before anybody
            # has said anything, which is the best guess at a floor there is.
            # Without it a hot microphone reads full-scale until the floor
            # creeps up to meet it, which takes seconds.
            self._seeded = True
            self._floor = db - 3.0
            self._peak = db + _MIN_SPAN_DB

        if db < self._floor:
            self._floor += (db - self._floor) * _FLOOR_FALL
        else:
            # A *fixed* creep rather than a fraction of the gap. A proportional
            # rise is dragged upward by the very voice it is supposed to sit
            # under, and on a microphone with little room between its tone and
            # speech it catches up within a second or two — so the meter dies
            # partway through the first sentence and never comes back.
            self._floor += _FLOOR_CREEP_DB
        rate = _PEAK_ATTACK if db > self._peak else _PEAK_DECAY
        self._peak += (db - self._peak) * rate

        # The bottom slice of the range is the room, not the speaker: gating it
        # off is what lets the span go narrow enough for a compressed mic
        # without a quiet room jittering its way into a visible halo.
        span = max(self._peak - self._floor, _MIN_SPAN_DB)
        gate = span * _GATE_FRACTION
        raw = (db - self._floor - gate) / (span - gate)
        return min(1.0, max(0.0, raw)) ** _GAMMA


def _required_pause(seconds: float) -> float:
    """How long a gap has to be, for a slice holding *seconds* of audio.

    A fresh slice holds out for a real sentence-ending pause. One that has been
    running a while takes whatever gap it can get: waiting costs a longer silence
    at the end of the dictation, and cutting at a comma instead of a full stop
    costs a little punctuation. Measured need — a reader who does not stop to
    breathe never produces a 700 ms gap at all, and would only ever be cut by the
    hard limit, which is the one cut that can land mid-word.
    """
    if seconds >= _CHUNK_RELAX_S:
        return _CHUNK_PAUSE_MIN_S
    along = max(0.0, seconds - _CHUNK_MIN_S) / (_CHUNK_RELAX_S - _CHUNK_MIN_S)
    return _CHUNK_PAUSE_S + (_CHUNK_PAUSE_MIN_S - _CHUNK_PAUSE_S) * along


def _get_sounddevice():
    global _SOUNDDEVICE
    if _SOUNDDEVICE is _SOUNDDEVICE_UNSET:
        try:
            import sounddevice
        except Exception:  # pragma: no cover - depends on the install
            _SOUNDDEVICE = None
        else:
            _SOUNDDEVICE = sounddevice
    return _SOUNDDEVICE


def is_installed() -> bool:
    """Whether the library is here at all, regardless of what is plugged in."""
    return _get_sounddevice() is not None


def is_available() -> bool:
    """Whether recording is possible at all — sounddevice, and an input device."""
    sounddevice = _get_sounddevice()
    if sounddevice is None:
        return False
    try:
        return any(
            device.get("max_input_channels", 0) > 0
            for device in sounddevice.query_devices()
        )
    except Exception:  # pragma: no cover - portaudio can fail to enumerate
        return False


class VoiceCapture:
    """One microphone stream, its ring buffer, and its running level.

    Deliberately not a ``QObject``: it owns no signals, because everything it
    has to say is pulled from it. That also keeps it usable from a test with no
    event loop running.
    """

    def __init__(self) -> None:
        self._stream = None
        # maxlen makes overrun impossible: a capture left running drops its
        # oldest audio rather than growing until the machine notices.
        self._blocks: deque[np.ndarray] = deque(maxlen=_MAX_BLOCKS)
        self._meter = LevelTracker()
        self._level = 0.0
        self._error: str | None = None
        self._overflowed = False
        # Chunking state. The audio thread only ever increments these; the GUI
        # thread reads them and resets them when it takes a chunk.
        self._quiet_run = 0
        self._voiced = False
        self._total_blocks = 0

    # ── State the GUI pulls ──────────────────────────────────────────

    @property
    def recording(self) -> bool:
        return self._stream is not None

    def level(self) -> float:
        """Loudness of the last block heard, 0..1."""
        return self._level

    def error(self) -> str | None:
        """Why the last start or stream failed, if it did."""
        return self._error

    @property
    def voiced(self) -> bool:
        """Whether anything above room tone has been heard since the last chunk.

        What makes a short tail worth transcribing. A slice nobody spoke into
        cannot come back with words in it, and the sentence is not delivered
        until every slice sent has returned — so sending one buys a round trip
        through the worker and an empty string at the end of it.
        """
        return self._voiced

    def seconds_captured(self) -> float:
        """Everything heard this capture, including chunks already handed over."""
        return self._total_blocks * _BLOCK / SAMPLE_RATE

    # ── Running ──────────────────────────────────────────────────────

    def start(self) -> bool:
        """Open the stream. False (with :meth:`error` set) if it could not."""
        if self._stream is not None:
            return True
        sounddevice = _get_sounddevice()
        if sounddevice is None:
            self._error = "Voice not installed"
            return False

        self._blocks.clear()
        self._meter.reset()
        self._level = 0.0
        self._error = None
        self._overflowed = False
        self._quiet_run = 0
        self._voiced = False
        self._total_blocks = 0
        try:
            stream = sounddevice.InputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="float32",
                blocksize=_BLOCK,
                callback=self._on_audio,
            )
            stream.start()
        except Exception as exc:
            self._error = str(exc) or "The microphone could not be opened"
            return False
        self._stream = stream
        return True

    def take_chunk(self) -> np.ndarray | None:
        """The next finished slice of speech, or ``None`` if none has closed yet.

        Pulled from the GUI thread on the tick the orb is already running, like
        the level. A slice closes at a pause long enough to be a real sentence
        boundary — so the cut lands *in* the silence and never mid-word — or at
        :data:`_CHUNK_MAX_S` for somebody who talks straight through.
        """
        pending = len(self._blocks)
        if pending == 0:
            return None
        seconds = pending * _BLOCK / SAMPLE_RATE

        if seconds >= _CHUNK_MAX_S:
            # Long enough that it has to go, but if none of it was speech there
            # is nothing to transcribe — drop it rather than pay the recogniser
            # to find words in a recording of a quiet room.
            voiced = self._voiced
            drained = self._drain(pending)
            return drained if voiced else None
        if seconds < _CHUNK_MIN_S or not self._voiced:
            return None
        needed = _required_pause(seconds) * SAMPLE_RATE / _BLOCK
        if self._quiet_run < needed:
            return None
        return self._drain(pending)

    def _drain(self, count: int) -> np.ndarray | None:
        """Pop *count* blocks off the front. Only the GUI thread calls this."""
        blocks = [self._blocks.popleft() for _ in range(min(count, len(self._blocks)))]
        self._voiced = False
        if not blocks:
            return None
        return np.concatenate(blocks)

    def stop(self) -> np.ndarray | None:
        """Close the stream and hand back everything heard, as one flat array."""
        stream = self._stream
        self._stream = None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:  # pragma: no cover - teardown is best-effort
                pass
        self._level = 0.0
        if not self._blocks:
            return None
        # One concatenate at the end rather than a growing array per callback:
        # the audio thread only ever appends.
        audio = np.concatenate(list(self._blocks))
        self._blocks.clear()
        return audio

    def abandon(self) -> None:
        """Stop and throw the audio away — the orb was dismissed mid-sentence."""
        self.stop()

    # ── The audio thread ─────────────────────────────────────────────

    def _on_audio(self, indata, frames, time_info, status) -> None:
        """PortAudio's callback. No Qt, no locks, no blocking calls."""
        if status:
            # An overrun means we lost samples; worth reporting once, but not
            # worth stopping for — the sentence is mostly still there.
            self._overflowed = True
        # indata is reused by PortAudio between callbacks, so this must copy.
        block = indata[:, 0].copy()
        self._blocks.append(block)
        self._total_blocks += 1
        # float assignment is atomic under the GIL, so the GUI can read it
        # without a lock and at worst sees the previous block's value.
        level = self._meter.update(float(np.sqrt(np.mean(block * block))))
        self._level = level
        # How long the tail has been quiet is what closes a chunk. The meter is
        # gated, so room tone genuinely reads zero and this needs no threshold
        # of its own beyond a hair above it.
        if level <= _QUIET_LEVEL:
            self._quiet_run += 1
        else:
            self._quiet_run = 0
            self._voiced = True
