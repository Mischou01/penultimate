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
from PySide6.QtCore import QObject, Signal

from src.core import voice_capture

_ONNX_ASR_UNSET = object()
_ONNX_ASR = _ONNX_ASR_UNSET

# A FastConformer encoder with a token-and-duration transducer on the end, which
# is a different shape of model from whisper: the decoder is small and skips
# frames rather than stepping once per token, so it is not paying whisper's
# per-token cost. It punctuates and capitalises on its own, and v3 understands 25
# European languages where the small.en it replaces only ever heard English. The
# download is bigger for it — 670 MB at int8 against small.en's 487 — which is
# the one thing here that got worse, and the reason this stays an extra.
MODEL_NAME = "nemo-parakeet-tdt-0.6b-v3"
# Where onnx-asr fetches MODEL_NAME from. Only removing the model needs it by
# name; downloading asks onnx-asr (see _model_files).
MODEL_REPO = "istupakov/parakeet-tdt-0.6b-v3-onnx"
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
class Readiness:
    """What the worker found out about dictation's chances.

    ``installed`` is the two packages; ``ready`` is those *and* a model on disk.
    They are kept apart because the fixes are nothing alike — one is a pip
    command, the other a 670 MB download — and offering the wrong one sends
    somebody after a problem they do not have.
    """

    ready: bool
    download_bytes: int = 0
    installed: bool = True


@dataclass
class _Job:
    audio: np.ndarray | None
    stale: Callable[[], bool]
    deliver: Callable[[object], None] | None
    download: bool = False


# Download progress, in bytes, and deliberately *pulled* — the card polls it on
# a timer it is already running. huggingface_hub reports from several download
# threads at once, so pushing a signal per chunk would be thousands of queued
# events for something being sampled ten times a second. Same reasoning as the
# level meter in ``voice_capture``, and the same rule kept: those threads touch
# no Qt object. The lock is because ``+=`` on a global is a read-modify-write,
# which the GIL does not make atomic.
_progress_lock = threading.Lock()
_download_done = 0
_download_total = 0


def download_progress() -> tuple[int, int]:
    """Bytes fetched so far and bytes expected. ``(0, 0)`` before it starts."""
    with _progress_lock:
        return _download_done, _download_total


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


def _model_files() -> tuple[str, list[str]] | None:
    """The repository and the exact files :func:`load_model` would fetch.

    This asks onnx-asr what it is going to download so the fetch can be done
    up front, with a size to show and a progress bar to fill. The catch is that
    ``_get_model_files`` is private, so this is allowed to fail: every caller
    treats ``None`` as "cannot know", and falls back to letting ``load_model``
    do its own downloading exactly as it did before any of this existed.
    """
    try:
        from onnx_asr.loader import create_asr_resolver

        resolver = create_asr_resolver(MODEL_NAME)
        repo = resolver.repo_id
        files = list(resolver.model_type._get_model_files(_QUANTIZATION).values())
    except Exception:  # pragma: no cover - depends on the onnx-asr version
        return None
    if not repo or not files:
        return None
    return repo, files


def model_is_cached() -> bool:
    """Whether the model is already on disk, asked without touching the network.

    The question behind the setup card: opening the orb on a machine that has
    never fetched the model used to start a 670 MB download on the spot, with
    nothing on screen to say so.
    """
    plan = _model_files()
    if plan is None:
        return False
    repo, files = plan
    try:
        from huggingface_hub import snapshot_download

        snapshot_download(repo, allow_patterns=files, local_files_only=True)
    except Exception:
        return False
    return True


def download_size() -> int:
    """Bytes still to fetch. Hits the network; 0 if it is all here already."""
    plan = _model_files()
    if plan is None:
        return 0
    repo, files = plan
    try:
        from huggingface_hub import snapshot_download

        quiet = _quiet_tqdm()
        infos = snapshot_download(
            repo,
            allow_patterns=files,
            dry_run=True,
            **({"tqdm_class": quiet} if quiet is not None else {}),
        )
        return sum(int(i.file_size or 0) for i in infos if i.will_download)
    except Exception:
        return 0


def _quiet_tqdm(count: bool = False):
    """A silent tqdm, optionally one that adds up the bytes it is told about.

    huggingface_hub funnels every file's progress into one shared bar and builds
    it from whatever class it is handed, so subclassing is the whole hook. Two
    details are load-bearing:

    - **Which bar.** The byte bar is the one measured in ``B``; the other counts
      files, and adding those two together would be nonsense. The unit has to be
      read off the keyword arguments and kept, because a *disabled* tqdm returns
      early from ``__init__`` without ever setting ``self.unit``.
    - **Disabled, always.** This is a GUI, and a progress bar scribbling over
      stderr is not the progress bar anybody asked for. ``update`` is still
      called on a disabled bar, which is the only part that matters here.
    """
    try:
        from tqdm.auto import tqdm
    except Exception:  # pragma: no cover - tqdm ships with huggingface_hub
        return None

    class _Quiet(tqdm):
        def __init__(self, *args, **kwargs):
            self._counts = count and kwargs.get("unit") == "B"
            kwargs["disable"] = True
            super().__init__(*args, **kwargs)

        def update(self, n=1):
            global _download_done
            if self._counts:
                with _progress_lock:
                    _download_done += int(n or 0)
            return super().update(n)

    return _Quiet


def _check_ready_now(want_size: bool = False) -> Readiness:
    """Whether dictation can happen, and what it would cost to make it so.

    Always called on the worker: loading the model touches the disk, pricing the
    download touches the network, and even asking whether the packages are here
    imports them — none of which the GUI thread should be waiting on. The size
    is only worth asking for when somebody is waiting to be told.
    """
    with _LOCK:
        if _get_onnx_asr() is None or not voice_capture.is_installed():
            # No recogniser, or no way to record. Downloading a model would not
            # help; the card says which package is missing and how to get it.
            return Readiness(ready=False, installed=False)
        ready = _model is not None or (
            model_is_cached() and _load_model_locked() is not None
        )
    return Readiness(ready, 0 if ready or not want_size else download_size())


def _run_download() -> str | None:
    """Fetch the model with progress, then load it. Returns an error, or None."""
    global _download_done, _download_total
    try:
        plan = _model_files()
        if plan is not None:
            repo, files = plan
            from huggingface_hub import snapshot_download

            total = download_size()
            with _progress_lock:
                _download_done = 0
                _download_total = total
            reporter = _quiet_tqdm(count=True)
            kwargs = {"tqdm_class": reporter} if reporter is not None else {}
            snapshot_download(repo, allow_patterns=files, **kwargs)
        with _LOCK:
            if _load_model_locked() is None:
                return _model_error or "The speech model could not be loaded"
    except Exception as exc:
        return str(exc) or "The download failed"
    return None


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
    text = model.recognize(audio, sample_rate=voice_capture.SAMPLE_RATE)
    return Transcription(str(text).strip())


class _Dispatcher(QObject):
    """Hops transcriptions from the worker thread onto the GUI thread."""

    done = Signal(object)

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
            if job.download:
                error = _run_download()
                dispatcher = _dispatcher
                if dispatcher is not None and job.deliver is not None:
                    dispatcher.done.emit((job.deliver, error))
                continue
            if job.audio is None:
                # A preload, and it only ever loads what is already on disk.
                # Fetching the model belongs to the setup card, which asks
                # first and shows a bar — not to a widget having been shown.
                answer = _check_ready_now(want_size=job.deliver is not None)
                dispatcher = _dispatcher
                if dispatcher is not None and job.deliver is not None:
                    dispatcher.done.emit((job.deliver, answer))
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

    Only loads a model that is already downloaded. Warming the cache is
    :func:`download_model`'s job, because it is 670 MB and wants asking first.
    """
    if _model is not None:
        return
    _submit(_Job(audio=None, stale=lambda: False, deliver=None))


def check_ready(deliver: Callable[[object], None]) -> None:
    """Ask whether dictation can happen yet, and load the model if it can.

    Delivers a :class:`Readiness` on the GUI thread. Every part of that question
    touches the filesystem and possibly the network, which is why it is asked
    here rather than inline: this is the same work :func:`preload` does, with
    the answer kept instead of thrown away.
    """
    _submit(_Job(audio=None, stale=lambda: False, deliver=deliver))


def download_model(deliver: Callable[[object], None]) -> None:
    """Fetch the model on the worker thread, then load it.

    Progress is read from :func:`download_progress` rather than pushed. *deliver*
    is called once on the GUI thread with ``None``, or with a string saying what
    went wrong.
    """
    _submit(_Job(audio=None, stale=lambda: False, deliver=deliver, download=True))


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
