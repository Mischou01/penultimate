"""Walking a notebook and reading its handwriting, a page at a time.

The pass has to be invisible. Somebody who turns handwriting search on is not
volunteering to watch a progress bar — they are asking for Ctrl+F to start
finding more, at some point, without the app going stiff in the meantime. So:

- one page per tick, and only once the app has been quiet for a moment;
- the geometry (loading, segmenting, drawing) stays on the GUI thread, because
  it is tens of milliseconds and it touches Qt; only the images cross to the
  recogniser's worker;
- every page this walker opened is closed again afterwards. Whole-notebook
  search already force-loads a notebook into memory and never lets go, and
  doing that a second time — on a timer, in the background — would be worse.

Nothing is remembered about where the pass got to. The to-do list is rebuilt
from the index files themselves, so a quit halfway through costs the page that
was in flight and nothing else.
"""

from __future__ import annotations

import time

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from ..io import ink_index
from . import handwriting, ink_lines

#: Between pages. Slow enough to stay out of the way, fast enough that a big
#: notebook is done inside an afternoon of having the app open.
_TICK_MS = 150

#: How long the app must have been quiet before a page is picked up. Reading
#: ink underneath somebody who is still writing it is the one way this feature
#: could make the app feel worse than not having it.
_IDLE_MS = 1500

#: Lines the recogniser was not confident about are still indexed — search is
#: forgiving and a half-right line is better than no line — but below this they
#: are not offered up as text to copy.
COPY_CONFIDENCE = 0.35


class InkIndexer(QObject):
    """Reads handwriting off every page of a notebook, in the background."""

    #: pages read, pages to read. (0, 0) once there is nothing left to do.
    progress = pyqtSignal(int, int)
    #: "off" | "not_installed" | "needs_model" | "working" | "done" | "failed"
    state_changed = pyqtSignal(str)
    #: A page whose entry just changed, so cached readers can drop it.
    page_indexed = pyqtSignal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._notebook = None
        self._workspace_path: str | None = None
        self._enabled = False
        self._state = "off"
        self._todo: list = []
        self._done = 0
        self._total = 0
        self._busy = False
        self._generation = 0
        self._last_activity = 0.0
        self._opened: set[str] = set()
        self._current_page_uid: str | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(_TICK_MS)
        self._timer.timeout.connect(self._tick)

    # ── The host's side ──────────────────────────────────────────────

    def set_workspace(self, notebook, workspace_path: str | None) -> None:
        """Point the walker at a notebook. Restarts the pass from scratch."""
        self._notebook = notebook
        self._workspace_path = workspace_path
        self.rescan()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if not self._enabled:
            self._generation += 1  # abandon anything in flight
            self._timer.stop()
            self._todo = []
            self._busy = False
            self._set_state("off")
            self.progress.emit(0, 0)
            return
        handwriting.preload()
        self.rescan()

    def note_activity(self) -> None:
        """The user did something. Stand back for a moment."""
        self._last_activity = time.monotonic()

    def set_current_page(self, page_uid: str | None) -> None:
        """Which page is open, so the walker never closes it underneath anyone."""
        self._current_page_uid = page_uid

    def rescan(self) -> None:
        """Rebuild the to-do list. Cheap: it only reads index files and stubs."""
        self._generation += 1
        self._busy = False
        if not (self._enabled and self._notebook and self._workspace_path):
            self._timer.stop()
            return
        if not handwriting.is_available():
            self._timer.stop()
            self._set_state("not_installed")
            return
        if not handwriting.model_is_cached():
            self._timer.stop()
            self._set_state("needs_model")
            return

        sections = self._notebook.sections
        done, total = ink_index.coverage(
            self._workspace_path, sections, model=handwriting.MODEL_ID
        )
        self._todo = ink_index.pages_needing_work(
            self._workspace_path, sections, model=handwriting.MODEL_ID
        )
        self._done, self._total = done, total
        self.progress.emit(self._done, self._total)
        if not self._todo:
            self._timer.stop()
            self._set_state("done")
            return
        self._set_state("working")
        self._timer.start()

    def state(self) -> str:
        return self._state

    def counts(self) -> tuple[int, int]:
        return self._done, self._total

    # ── The pass ─────────────────────────────────────────────────────

    def _set_state(self, state: str) -> None:
        if state != self._state:
            self._state = state
            self.state_changed.emit(state)

    def _tick(self) -> None:
        if self._busy or not self._enabled:
            return
        if (time.monotonic() - self._last_activity) * 1000.0 < _IDLE_MS:
            return
        if not self._todo:
            self._timer.stop()
            self._set_state("done")
            return
        page = self._todo.pop(0)
        try:
            self._read_page(page)
        except Exception:
            # A page that will not segment must not stop the pass; it will be
            # picked up again on the next rescan.
            self._busy = False
            self._advance()

    def _read_page(self, page) -> None:
        workspace = self._workspace_path
        if workspace is None:
            return
        opened = not getattr(page, "is_loaded", True)
        if opened:
            page.load_content(workspace)
            self._opened.add(page.uid)

        groups = _stroke_groups(page)
        candidates = [
            stroke
            for _offset, strokes in groups
            for stroke in strokes
            if ink_lines.is_writing_candidate(stroke)
        ]
        fingerprint = ink_index.stroke_fingerprint(candidates)
        existing = ink_index.read_entry(workspace, page.uid)

        if ink_index.is_current(
            existing, model=handwriting.MODEL_ID, fingerprint=fingerprint
        ):
            # The file moved but the ink did not — a rename, a moved frame, a
            # recolour. Restamp it and never wake the model.
            self._store(page, ink_index.lines_of(existing), fingerprint)
            self._release(page, opened)
            self._advance()
            return

        jobs: list[tuple[ink_lines.InkLine, tuple[float, float]]] = []
        images = []
        for offset, strokes in groups:
            for line in ink_lines.segment(strokes):
                jobs.append((line, offset))
                images.append(ink_lines.rasterise(strokes, line))

        if not images:
            self._store(page, [], fingerprint)
            self._release(page, opened)
            self._advance()
            return

        self._busy = True
        generation = self._generation
        handwriting.recognise(
            images,
            stale=lambda: generation != self._generation,
            deliver=self._on_recognised,
            token=(generation, page, jobs, fingerprint, opened),
        )

    def _on_recognised(self, payload) -> None:
        self._busy = False
        try:
            generation, page, jobs, fingerprint, opened = payload[0]
            results = payload[1]
        except (TypeError, ValueError, IndexError):
            return
        if generation != self._generation:
            return

        lines = []
        for (line, offset), result in zip(jobs, results):
            text = (result.text or "").strip()
            if not text or result.error:
                continue
            x, y, w, h = line.rect
            lines.append(
                {
                    "kind": "text",
                    "text": text,
                    "rect": [x + offset[0], y + offset[1], w, h],
                    "conf": round(float(result.confidence), 3),
                    "strokes": list(line.stroke_uids),
                }
            )
        self._store(page, lines, fingerprint)
        self._release(page, opened)
        self._advance()

    def _store(self, page, lines, fingerprint: str) -> None:
        if self._workspace_path is None:
            return
        ink_index.write_entry(
            self._workspace_path,
            ink_index.make_entry(
                page, lines, model=handwriting.MODEL_ID, fingerprint=fingerprint
            ),
        )
        self.page_indexed.emit(page.uid)

    def _release(self, page, opened: bool) -> None:
        """Close a page this walker opened, unless somebody is looking at it.

        Only pages that arrived as stubs are let go. One that was already loaded
        belongs to somebody else — the canvas, an export, the search that
        force-loaded the notebook — and dropping its content underneath them
        would be a use-after-free with extra steps.
        """
        if not opened or page.uid == self._current_page_uid:
            return
        self._opened.discard(page.uid)
        page.strokes = []
        page.text_boxes = []
        page.media_items = []
        page.frames = []
        page.is_loaded = False

    def _advance(self) -> None:
        self._done = min(self._total, self._done + 1)
        self.progress.emit(self._done, self._total)
        if not self._todo:
            self._timer.stop()
            self._set_state("done")


def _stroke_groups(page) -> list[tuple[tuple[float, float], list]]:
    """Page ink, and each media card's ink, in separate coordinate spaces.

    Ink annotating a PDF or an image is stored in that card's space so it moves
    with the card. Segmenting it alongside the page's own strokes would band
    the two together at wildly wrong offsets, so each parent gets its own pass
    and its own translation back into page coordinates.
    """
    positions = {
        media.uid: (float(media.x), float(media.y))
        for media in getattr(page, "media_items", []) or []
    }
    groups: dict[str | None, list] = {}
    for stroke in getattr(page, "strokes", []) or []:
        parent = getattr(stroke, "parent_uid", None)
        if parent is not None and parent not in positions:
            parent = None  # the card is gone; treat it as page ink
        groups.setdefault(parent, []).append(stroke)
    return [
        (positions.get(parent, (0.0, 0.0)) if parent else (0.0, 0.0), strokes)
        for parent, strokes in groups.items()
    ]


def lines_for_strokes(lines, stroke_uids) -> str:
    """The recognised text covering *stroke_uids*, in reading order.

    What "Copy as text" reads out of the index: a selection is a set of strokes,
    and a line belongs to it if the selection holds any of that line's ink.
    """
    wanted = set(stroke_uids)
    if not wanted:
        return ""
    hits = [
        line
        for line in lines
        if wanted.intersection(line.get("strokes") or ())
        and float(line.get("conf") or 0.0) >= COPY_CONFIDENCE
    ]
    hits.sort(key=lambda line: (_rect(line)[1], _rect(line)[0]))
    return "\n".join((line.get("text") or "").strip() for line in hits).strip()


def _rect(line: dict) -> tuple[float, float, float, float]:
    rect = line.get("rect") or [0.0, 0.0, 0.0, 0.0]
    values = [float(v) for v in (list(rect) + [0.0, 0.0, 0.0, 0.0])[:4]]
    return values[0], values[1], values[2], values[3]
