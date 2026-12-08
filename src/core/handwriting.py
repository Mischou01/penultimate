"""Reading handwriting, off the GUI thread.

The shape here is :mod:`core.speech`'s, which is :mod:`core.pdf_render`'s: a
module-level lock around sessions that should only be entered one at a time, one
daemon worker draining a queue, and results handed back to the GUI thread
through a queued Qt signal. Third time this pattern is used and there is still
no reason for one of them to differ.

onnxruntime and PyYAML are imported lazily behind sentinels, so an install
without the OCR extras pays nothing for this module existing. :func:`is_available`
is the question to ask before offering to index anything.

What runs is PP-OCRv6's medium recogniser, the ONNX build Baidu publishes — 19M
parameters, 77 MB, fifty languages in one model. It reads *one line at a time*
and has no idea where lines are; finding them is :mod:`core.ink_lines`' job, done
from stroke geometry rather than from pixels, which is the reason this needs one
small model and not a detector as well.

The head is CTC, so a line is one forward pass and a walk down the output: no
decoder loop, no attention cache, and no way for the model to keep talking after
it has run out of picture. It replaced TrOCR-small-handwritten, which was better
prose and worse reading — an English decoder given French wrote English back
("la matriz es invertible" → "la matrix is invertible"), which is a failure the
index cannot recover from.

It will still get words wrong. That is survivable for a search index — Ctrl+F
matches ink approximately, see :mod:`core.text_search` — and is exactly why
nothing here ever replaces the user's ink with what it read.
"""

from __future__ import annotations

import os
import queue
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

import numpy as np
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QImage

MODEL_REPO = "PaddlePaddle/PP-OCRv6_medium_rec_onnx"

#: Stamped into every index entry. Bump it whenever the model or the way pages
#: are drawn for it changes: an entry read by a different model is not stale in
#: any way the page file can show, so this is the only thing that can say so.
MODEL_ID = "ppocrv6-medium-rec/fp32/lines2-latin"

# The weights and the label list. The repo's fourth file, inference.json, is the
# Paddle graph the ONNX was exported *from* — 222 KB nothing here can read.
MODEL_FILES = [
    "inference.onnx",
    "inference.yml",
]

# Same bargain as speech.py: onnxruntime would otherwise take every core, and
# indexing is meant to happen underneath somebody who is still writing.
_THREADS = max(1, (os.cpu_count() or 4) // 2)

#: What the model was trained to see: a line squashed to this many pixels tall,
#: its width left to follow. Colour, pen width and pressure are already gone by
#: the time a crop gets here — ink_lines.py draws flat black on white.
_LINE_HEIGHT = 48

#: The characters a line may come back in. The model reads Chinese and Japanese
#: too — sixteen thousand of its eighteen thousand labels — and a structural
#: formula or an arrow it is unsure of came back as 一, 十 or の. Latin, Greek,
#: punctuation, arrows and maths are what notes here are written in.
_ALLOWED_RANGES = (
    (0x20, 0x7E),
    (0xA0, 0x24F),  # Latin-1 and Latin Extended
    (0x370, 0x3FF),  # Greek
    (0x1E00, 0x1EFF),  # Latin Extended Additional
    (0x2010, 0x205E),  # dashes, quotes, bullets, primes
    (0x2070, 0x20CF),  # super- and subscripts, currency
    (0x2100, 0x214F),  # letterlike: ℃, ℝ, ℏ
    (0x2190, 0x22FF),  # arrows, mathematical operators
)

#: The export's own dynamic-shape hints, in the widths they allow a line.
_MIN_WIDTH = 320
_MAX_WIDTH = 3200

_LOCK = threading.RLock()
_model = None
_model_error: str | None = None

_ORT_UNSET = object()
_ORT = _ORT_UNSET
_YAML_UNSET = object()
_YAML = _YAML_UNSET


@dataclass
class Recognition:
    """One line, as the model read it."""

    text: str
    #: Mean probability of the characters the model settled on. Not calibrated
    #: — useful for ranking and for hiding the worst lines, not as a percentage.
    confidence: float = 0.0
    error: str | None = None


@dataclass
class Readiness:
    """What the worker found out about recognition's chances.

    ``installed`` is the packages; ``ready`` is those *and* a model on disk.
    Kept apart for the same reason :class:`speech.Readiness` keeps them apart:
    one is fixed with a pip command and the other with a download, and offering
    the wrong one sends somebody after a problem they do not have.
    """

    ready: bool
    download_bytes: int = 0
    installed: bool = True


@dataclass
class _Job:
    images: list[QImage] | None
    stale: Callable[[], bool]
    deliver: Callable[[object], None] | None
    download: bool = False
    token: object = None


# Download progress, in bytes, pulled rather than pushed — see speech.py, where
# the same three globals and the same tqdm subclass are explained at length.
_progress_lock = threading.Lock()
_download_done = 0
_download_total = 0


def download_progress() -> tuple[int, int]:
    """Bytes fetched so far and bytes expected. ``(0, 0)`` before it starts."""
    with _progress_lock:
        return _download_done, _download_total


# ── Availability ─────────────────────────────────────────────────────


def _get_ort():
    global _ORT
    if _ORT is _ORT_UNSET:
        try:
            import onnxruntime
        except Exception:  # pragma: no cover - depends on the install
            _ORT = None
        else:
            _ORT = onnxruntime
    return _ORT


def _get_yaml():
    global _YAML
    if _YAML is _YAML_UNSET:
        try:
            import yaml
        except Exception:  # pragma: no cover - depends on the install
            _YAML = None
        else:
            _YAML = yaml
    return _YAML


def is_installed() -> bool:
    """Whether the OCR extras are on disk, without importing them (cheap)."""
    from importlib.util import find_spec

    return all(find_spec(name) for name in ("onnxruntime", "yaml", "huggingface_hub"))


def is_available() -> bool:
    """Whether the OCR extras are installed. Resolves the lazy imports."""
    return _get_ort() is not None and _get_yaml() is not None


def _quiet_tqdm(count: bool = False):
    """A silent tqdm, optionally one that adds up the bytes it is told about.

    huggingface_hub has no progress callback — it builds one shared bar from
    whatever class it is handed, so subclassing is the whole hook. The two
    load-bearing details are documented in :func:`speech._quiet_tqdm`, and the
    tests that pin them live beside that one.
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


def model_is_cached() -> bool:
    """Whether the model is already on disk, asked without touching the network."""
    # Asking huggingface_hub costs ~300 ms of imports; a loaded model answers it.
    return _model is not None or _local_dir(local_files_only=True) is not None


def _local_dir(*, local_files_only: bool = False) -> Path | None:
    try:
        from huggingface_hub import snapshot_download

        return Path(
            snapshot_download(
                MODEL_REPO,
                allow_patterns=MODEL_FILES,
                local_files_only=local_files_only,
            )
        )
    except Exception:
        return None


def download_size() -> int:
    """Bytes still to fetch. Hits the network; 0 if it is all here already."""
    try:
        from huggingface_hub import snapshot_download

        quiet = _quiet_tqdm()
        infos = snapshot_download(
            MODEL_REPO,
            allow_patterns=MODEL_FILES,
            dry_run=True,
            **({"tqdm_class": quiet} if quiet is not None else {}),
        )
        return sum(int(i.file_size or 0) for i in infos if i.will_download)
    except Exception:
        return 0


def _check_ready_now(want_size: bool = False) -> Readiness:
    """Whether recognition can happen, and what it would cost to make it so.

    Always called on the worker: loading two ONNX sessions touches the disk,
    pricing the download touches the network, and even asking whether the
    packages are here imports them.
    """
    with _LOCK:
        if not is_available():
            return Readiness(ready=False, installed=False)
        ready = _model is not None or (
            model_is_cached() and _load_model_locked() is not None
        )
    return Readiness(ready, 0 if ready or not want_size else download_size())


def _run_download() -> str | None:
    """Fetch the model with progress, then load it. Returns an error, or None."""
    global _download_done, _download_total
    try:
        from huggingface_hub import snapshot_download

        total = download_size()
        with _progress_lock:
            _download_done = 0
            _download_total = total
        reporter = _quiet_tqdm(count=True)
        kwargs = {"tqdm_class": reporter} if reporter is not None else {}
        snapshot_download(MODEL_REPO, allow_patterns=MODEL_FILES, **kwargs)
        with _LOCK:
            if _load_model_locked() is None:
                return _model_error or "The handwriting model could not be loaded"
    except Exception as exc:
        return str(exc) or "The download failed"
    return None


# ── The model ────────────────────────────────────────────────────────


@dataclass
class _Model:
    session: object
    input_name: str
    #: CTC label → the character it stands for.
    charset: list[str]
    #: Per label, whether it may be read at all (see _ALLOWED_RANGES).
    allowed: np.ndarray


def _read_charset(path: Path, yaml) -> list[str]:
    """The label list, in the order the CTC head was trained to emit it.

    PaddleOCR builds this rather than storing it: a blank in front, then the
    model's own character list, then a space on the end. Off by one and every
    line comes back in a different alphabet, which is what the length check in
    :func:`_load_model_locked` is there to catch.

    The list is eighteen thousand entries, so the C loader is worth asking for.
    """
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    with open(path, "r", encoding="utf-8") as f:
        config = yaml.load(f, Loader=loader)
    characters = config["PostProcess"]["character_dict"]
    return ["", *(str(character) for character in characters), " "]


def _load_model_locked() -> _Model | None:
    """Open the session and read the labels, once. Lock must be held."""
    global _model, _model_error
    if _model is not None:
        return _model
    ort = _get_ort()
    yaml = _get_yaml()
    if ort is None or yaml is None:
        _model_error = "Handwriting recognition is not installed"
        return None
    root = _local_dir(local_files_only=True)
    if root is None:
        _model_error = "The handwriting model has not been downloaded"
        return None
    try:
        options = ort.SessionOptions()
        options.intra_op_num_threads = _THREADS
        options.inter_op_num_threads = 1
        session = ort.InferenceSession(
            str(root / "inference.onnx"),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        charset = _read_charset(root / "inference.yml", yaml)
        # The label count is static in the graph, so a mismatch here means the
        # two files came from different versions of the model. Better to refuse
        # than to spend five minutes filling an index with a shifted alphabet.
        labels = session.get_outputs()[0].shape[-1]
        if isinstance(labels, int) and labels != len(charset):
            raise ValueError(
                f"the model emits {labels} labels and the character list has "
                f"{len(charset)}"
            )
        model = _Model(
            session=session,
            input_name=session.get_inputs()[0].name,
            charset=charset,
            allowed=_allowed_labels(charset),
        )
    except Exception as exc:
        _model_error = str(exc) or "The handwriting model could not be loaded"
        return None
    _model_error = None
    _model = model
    return _model


def _allowed_labels(charset: list[str]) -> np.ndarray:
    def allowed(label: str) -> bool:
        return all(
            any(low <= ord(ch) <= high for low, high in _ALLOWED_RANGES) for ch in label
        )

    mask = np.array([allowed(label) for label in charset], dtype=bool)
    mask[0] = True  # the blank
    return mask


# ── Inference ────────────────────────────────────────────────────────


def _line_width(image: QImage) -> int:
    """How wide *image* comes out once it is 48 pixels tall."""
    height = max(1, image.height())
    scaled = int(round(_LINE_HEIGHT * image.width() / height))
    return max(8, min(_MAX_WIDTH, scaled))


def _to_array(image: QImage, width: int) -> np.ndarray:
    """One line image → the ``[3, 48, width]`` float tensor, padded on the right.

    Aspect ratio is kept: the model reads a line by scanning along it, and
    squashing a long line into a short one takes the letters apart. Whatever is
    left over at the right is filled with zeros — mid-grey once the image itself
    has been shifted into ±1, which is the padding the model was trained with.
    """
    scaled = image.convertToFormat(QImage.Format.Format_Grayscale8).scaled(
        min(width, _line_width(image)),
        _LINE_HEIGHT,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    bits = scaled.constBits()
    grey = (
        np.frombuffer(bits, dtype=np.uint8)
        .reshape(scaled.height(), scaled.bytesPerLine())[:, : scaled.width()]
        .astype(np.float32)
        / 255.0
    )
    tensor = np.zeros((3, _LINE_HEIGHT, width), dtype=np.float32)
    tensor[:, :, : scaled.width()] = (grey - 0.5) / 0.5
    return tensor


def _decode(model: _Model, probabilities: np.ndarray) -> Recognition:
    """One line's ``[steps, labels]`` probabilities → what it says.

    Standard CTC collapse: take the likeliest label at each step, drop the ones
    that repeat the step before, drop the blank. A repeat the writer meant — the
    two ``l``s in "still" — survives because the model puts a blank between
    them, which is the whole point of having one.
    """
    # A label that may not be read never wins a step; the likeliest one that may
    # does. Its own probability is the confidence, so a step the model wanted to
    # spend on 十 comes out as an unsure "+" rather than a sure one.
    probabilities = np.where(model.allowed, probabilities, 0.0)
    labels = probabilities.argmax(axis=-1)
    scores = probabilities.max(axis=-1)
    characters: list[str] = []
    confidences: list[float] = []
    previous = -1
    for step, label in enumerate(labels):
        label = int(label)
        if label != 0 and label != previous:
            characters.append(model.charset[label])
            confidences.append(float(scores[step]))
        previous = label
    return Recognition(
        text="".join(characters).strip(),
        confidence=float(np.mean(confidences)) if confidences else 0.0,
    )


def _recognise_locked(images: Sequence[QImage]) -> list[Recognition]:
    model = _load_model_locked()
    if model is None:
        return [Recognition("", error=_model_error) for _ in images]
    return [_read_line(model, image) for image in images]


def _read_line(model: _Model, image: QImage) -> Recognition:
    """One line, one forward pass.

    Deliberately not batched, which is the opposite of what the model this
    replaced wanted. A batch is a single tensor, so every line in it is padded
    out to the widest — and onnxruntime already spreads one line across the
    threads, so there is no parallelism left for a batch to find. Measured on a
    twenty-line page: 38 ms a line alone, 50 in eights, 82 in one batch of
    twenty.
    """
    width = max(_MIN_WIDTH, _line_width(image))
    batch = _to_array(image, width)[None]
    probabilities = model.session.run(None, {model.input_name: batch})[0][0]
    return _decode(model, probabilities)


# ── The worker ───────────────────────────────────────────────────────


class _Dispatcher(QObject):
    """Hops results from the worker thread onto the GUI thread."""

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
                _emit(job, _run_download())
                continue
            if job.images is None:
                _emit(job, _check_ready_now(want_size=job.deliver is not None))
                continue
            if job.stale():
                continue
            try:
                with _LOCK:
                    result = _recognise_locked(job.images)
            except Exception as exc:
                result = [Recognition("", error=str(exc)) for _ in job.images]
            if not job.stale():
                _emit(job, (job.token, result))
        except Exception:
            pass
        finally:
            _jobs.task_done()


def _emit(job: _Job, payload: object) -> None:
    dispatcher = _dispatcher
    if dispatcher is not None and job.deliver is not None:
        dispatcher.done.emit((job.deliver, payload))


def _submit(job: _Job) -> None:
    """Queue work for the recogniser. Must be called from the GUI thread."""
    global _dispatcher, _worker_started
    if _dispatcher is None:
        _dispatcher = _Dispatcher()
    if not _worker_started:
        _worker_started = True
        threading.Thread(target=_worker_loop, name="handwriting", daemon=True).start()
    _jobs.put(job)


def preload() -> None:
    """Start opening the sessions now, if the model is already downloaded.

    Deliberately does not ask :func:`is_available` first — that resolves the
    lazy imports, and importing onnxruntime on the GUI thread is a visible
    stutter. The worker finds out on its own time.
    """
    if _model is not None:
        return
    _submit(_Job(images=None, stale=lambda: False, deliver=None))


def check_ready(deliver: Callable[[object], None]) -> None:
    """Ask whether recognition can happen yet, and open the model if it can."""
    _submit(_Job(images=None, stale=lambda: False, deliver=deliver))


def download_model(deliver: Callable[[object], None]) -> None:
    """Fetch the model on the worker, then load it.

    Progress is read from :func:`download_progress` rather than pushed.
    *deliver* is called once on the GUI thread with ``None``, or with a string
    saying what went wrong.
    """
    _submit(_Job(images=None, stale=lambda: False, deliver=deliver, download=True))


def recognise(
    images: Sequence[QImage],
    *,
    stale: Callable[[], bool],
    deliver: Callable[[object], None],
    token: object = None,
) -> None:
    """Read *images*, one line each, and deliver on the GUI thread.

    *deliver* receives ``(token, list[Recognition])`` — the token comes back so
    a caller that has moved on can tell whose answer this was.
    """
    _submit(
        _Job(images=list(images), stale=stale, deliver=deliver, token=token)
    )


def recognise_sync(images: Sequence[QImage]) -> list[Recognition]:
    """Blocking recognition, for tests and measurement."""
    try:
        with _LOCK:
            return _recognise_locked(list(images))
    except Exception as exc:
        return [Recognition("", error=str(exc)) for _ in images]
