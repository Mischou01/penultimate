"""Speech to text, off the GUI thread.

The shape here is ``pdf_render``'s, deliberately and almost line for line: a
module-level lock around a library that should only be entered once at a time,
one daemon worker draining a queue, and results handed back to the GUI thread
through a queued Qt signal. It is the concurrency pattern this codebase already
trusts, and there is no reason for the second one to differ.

onnx-asr is imported lazily behind a sentinel, so an install without the voice
extras pays nothing for this module existing — importing it is free, and
:func:`is_available` is the question to ask before offering to record.

The model is loaded once and kept. :func:`preload` exists so that load can be
paid when the orb is opened rather than in front of somebody who has just
finished speaking.
"""

from __future__ import annotations

import os
import queue
import threading
from dataclasses import dataclass
from typing import Callable

import numpy as np
from PyQt6.QtCore import QObject, pyqtSignal

from src.core.voice_capture import SAMPLE_RATE

_ONNX_ASR_UNSET = object()
_ONNX_ASR = _ONNX_ASR_UNSET

# A FastConformer encoder with a token-and-duration transducer on the end, which
# is a different shape of model from whisper: the decoder is small and skips
# frames rather than stepping once per token, so it is not paying whisper's
# per-token cost. It punctuates and capitalises on its own, and v3 understands 25
# European languages where the small.en it replaces only ever heard English. The
# download is bigger for it — 640 MB at int8 against small.en's 464 — which is
# the one thing here that got worse, and the reason this stays an extra.
MODEL_NAME = "nemo-parakeet-tdt-0.6b-v3"
_QUANTIZATION = "int8"

# onnxruntime would otherwise take every core, and the orb is animating at 60 fps
# on the GUI thread the whole time this runs. Half the machine transcribes fast
# enough that the wait is the speaking, not the thinking.
_THREADS = max(1, (os.cpu_count() or 4) // 2)

# Below this there is no sentence to transcribe, only a misfired click.
MIN_SECONDS = 0.35

_LOCK = threading.RLock()
_model = None
_model_error: str | None = None


@dataclass
class Transcription:
    text: str
    error: str | None = None


@dataclass
class _Job:
    audio: np.ndarray | None
    stale: Callable[[], bool]
    deliver: Callable[[Transcription], None] | None


def _get_onnx_asr():
    global _ONNX_ASR
    if _ONNX_ASR is _ONNX_ASR_UNSET:
        try:
            import onnx_asr
        except Exception:  # pragma: no cover - depends on the install
            _ONNX_ASR = None
        else:
            _ONNX_ASR = onnx_asr
    return _ONNX_ASR


def is_available() -> bool:
    return _get_onnx_asr() is not None


def _load_model_locked():
    """Fetch the model, loading it on first use. Lock must be held."""
    global _model, _model_error
    if _model is not None:
        return _model
    onnx_asr = _get_onnx_asr()
    if onnx_asr is None:
        _model_error = "Voice not installed"
        return None
    try:
        import onnxruntime

        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = _THREADS
        options.inter_op_num_threads = 1
        _model = onnx_asr.load_model(
            MODEL_NAME, quantization=_QUANTIZATION, sess_options=options
        )
    except Exception as exc:  # pragma: no cover - first run may need a download
        _model_error = str(exc) or "The speech model could not be loaded"
        return None
    _model_error = None
    return _model


def _transcribe_locked(audio: np.ndarray) -> Transcription:
    model = _load_model_locked()
    if model is None:
        return Transcription("", error=_model_error)
    # No language to declare — v3 identifies it per utterance — and no VAD,
    # because the capture is push-to-talk and the user already said when to
    # start and stop. One array in, one finished string out.
    text = model.recognize(audio, sample_rate=SAMPLE_RATE)
    return Transcription(str(text).strip())


class _Dispatcher(QObject):
    """Hops transcriptions from the worker thread onto the GUI thread."""

    done = pyqtSignal(object)

    def __init__(self) -> None:
        super().__init__()
        self.done.connect(self._deliver)

    @staticmethod
    def _deliver(payload) -> None:
        deliver, result = payload
        deliver(result)


_dispatcher: _Dispatcher | None = None
_jobs: queue.Queue[_Job] = queue.Queue()
_worker_started = False


def _worker_loop() -> None:
    while True:
        job = _jobs.get()
        try:
            if job.audio is None:
                with _LOCK:
                    _load_model_locked()  # a preload: warm it and say nothing
                continue
            if job.stale():
                continue
            try:
                with _LOCK:
                    result = _transcribe_locked(job.audio)
            except Exception as exc:
                result = Transcription("", error=str(exc))
            dispatcher = _dispatcher
            if dispatcher is not None and job.deliver is not None:
                dispatcher.done.emit((job.deliver, result))
        except Exception:
            pass
        finally:
            _jobs.task_done()


def _submit(job: _Job) -> None:
    """Queue work for the transcriber. Must be called from the GUI thread."""
    global _dispatcher, _worker_started
    if _dispatcher is None:
        _dispatcher = _Dispatcher()
    if not _worker_started:
        _worker_started = True
        threading.Thread(target=_worker_loop, name="speech", daemon=True).start()
    _jobs.put(job)


def preload() -> None:
    """Start loading the model now, so the first sentence does not wait for it.

    Deliberately does *not* ask :func:`is_available` first: that would resolve
    the lazy import here, and importing onnx-asr costs ~100 ms — paid on the GUI
    thread, at the exact moment the orb is animating in. The worker finds out
    whether the library exists, on its own time.
    """
    if _model is not None:
        return
    _submit(_Job(audio=None, stale=lambda: False, deliver=None))


def transcribe(
    audio: np.ndarray,
    *,
    stale: Callable[[], bool],
    deliver: Callable[[Transcription], None],
) -> None:
    """Transcribe *audio* (16 kHz mono float32) and deliver on the GUI thread."""
    _submit(_Job(audio=audio, stale=stale, deliver=deliver))


def transcribe_sync(audio: np.ndarray) -> Transcription:
    """Blocking transcription, for tests and measurement."""
    try:
        with _LOCK:
            return _transcribe_locked(audio)
    except Exception as exc:
        return Transcription("", error=str(exc))
