"""The text of the notebook's PDFs, read once so that search can scan it.

Read on a thread of its own the first time it is asked for and kept in memory
for the session: a hundred files take about half a second, which is not worth a
file that would have to be kept up to date. If that stops being true, a store on
disk belongs behind :meth:`PdfWords.read`; nothing else needs to know of it.
"""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Iterable

from PySide6.QtCore import QObject, Signal

from ..model.media_item import MediaItem
from . import pdf_render
from .text_search import pdf_to_text

_TELL_S = 0.25  # how often results are refreshed while there is more to read


class PdfWords(QObject):
    #: More can be found than before: a search already run is worth repeating.
    found = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._texts: dict[tuple[str, int], str] = {}
        self._lock = threading.Lock()  # guards the two below
        self._jobs: dict[str, tuple[bytes | None, str | None, set[int]]] = {}
        self._reading = False

    def of(self, card: MediaItem) -> str:
        """The words on the PDF page *card* shows, as far as they are read."""
        return self._texts.get((pdf_render.document_key(card), card.page_index), "")

    def read(self, cards: Iterable[MediaItem]) -> None:
        """Read what is not read yet of *cards*, every PDF card to be searched."""
        jobs: dict[str, tuple[bytes | None, str | None, set[int]]] = {}
        for card in cards:
            key = pdf_render.document_key(card)
            if (key, card.page_index) not in self._texts:
                job = jobs.setdefault(key, (card.asset_bytes, card.source_path, set()))
                job[2].add(card.page_index)
        with self._lock:
            self._jobs = jobs
            if not jobs or self._reading:
                return
            self._reading = True
        threading.Thread(target=self._run, name="pdf-words", daemon=True).start()

    def _run(self) -> None:
        told, news = time.monotonic(), False
        while True:
            with self._lock:
                key = next(iter(self._jobs), None)
                if key is None:
                    self._reading = False
                    break
                data, path, indexes = self._jobs.pop(key)
            for index, raw in pdf_render.read_texts(data, path, sorted(indexes)):
                self._texts[key, index] = pdf_to_text(raw)
                news = True
            if news and time.monotonic() - told > _TELL_S:
                self._tell()
                told, news = time.monotonic(), False
        if news:
            self._tell()

    def _tell(self) -> None:
        with contextlib.suppress(RuntimeError):  # the window closed meanwhile
            self.found.emit()
