"""What the recogniser read off each page, kept beside the notebook.

``.index/<page uid>.json``, one small file per page, in the shape ``.trash/``
already uses. It lives *inside* the workspace and is deliberately not marked
sync-ignored the way ``.history/`` is: recognising a notebook is minutes of CPU,
the result is a few hundred kilobytes of text, and a second device — or the
Android build, which cannot run onnxruntime at all — should get handwriting
search for free rather than doing the work again.

The index is derived data and never authoritative. A missing, stale or corrupt
entry costs a re-read and nothing else, which is why every reader here treats a
failure as "not indexed" rather than raising.

Staleness is asked in two steps, and the split is the point:

``disk_digest``
    the page file's digest, which a *lazy stub* already carries. Comparing it
    is free and needs nothing loaded, so "which pages might have changed?" can
    be answered across a whole notebook without pulling any of it into memory.

``fingerprint``
    a hash of the ink itself. It answers the expensive question — do we have to
    run the model again? — and is deliberately blind to colour, pen width and
    everything that is not a stroke. So renaming a page makes the digest stale,
    the page loads, the fingerprint matches, and the entry is rewritten without
    the model ever waking up.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
from pathlib import Path
from typing import Iterable, Sequence

INDEX_DIR_NAME = ".index"
INDEX_VERSION = 1


def index_dir(workspace_path: Path | str) -> Path:
    return Path(workspace_path) / INDEX_DIR_NAME


def entry_path(workspace_path: Path | str, page_uid: str) -> Path:
    return index_dir(workspace_path) / f"{page_uid}.json"


# ── Reading ──────────────────────────────────────────────────────────


def read_entry(workspace_path: Path | str, page_uid: str) -> dict | None:
    """This page's index entry, or None when there isn't a usable one."""
    if not page_uid:
        return None
    try:
        with open(entry_path(workspace_path, page_uid), "r", encoding="utf-8") as f:
            entry = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(entry, dict) or entry.get("version") != INDEX_VERSION:
        return None
    return entry


def lines_of(entry: dict | None) -> list[dict]:
    """The recognised lines in *entry*, defensively."""
    if not entry:
        return []
    lines = entry.get("lines")
    return [line for line in lines if isinstance(line, dict)] if lines else []


class IndexReader:
    """Lookup of recognised lines by page uid, holding what it has read.

    Search re-runs on every settled keystroke, so the reader is kept by the
    window and reused rather than rebuilt per query; :meth:`invalidate` is what
    the indexer calls after it writes a page.
    """

    def __init__(self, workspace_path: Path | str) -> None:
        self.workspace_path = Path(workspace_path)
        self._cache: dict[str, list[dict]] = {}

    def __call__(self, page_uid: str) -> list[dict]:
        cached = self._cache.get(page_uid)
        if cached is None:
            cached = lines_of(read_entry(self.workspace_path, page_uid))
            self._cache[page_uid] = cached
        return cached

    def invalidate(self, page_uid: str | None = None) -> None:
        if page_uid is None:
            self._cache.clear()
        else:
            self._cache.pop(page_uid, None)


def reader(workspace_path: Path | str) -> IndexReader:
    return IndexReader(workspace_path)


# ── Writing ──────────────────────────────────────────────────────────


def write_entry(workspace_path: Path | str, entry: dict) -> None:
    """Put *entry* on disk atomically. Best effort — never fatal."""
    page_uid = entry.get("page_uid")
    if not page_uid:
        return
    from .file_io import _atomic_write_json

    with contextlib.suppress(OSError):
        _atomic_write_json(
            entry_path(workspace_path, page_uid), entry, separators=(",", ":")
        )


def make_entry(page, lines: Sequence[dict], *, model: str, fingerprint: str) -> dict:
    import time

    return {
        "version": INDEX_VERSION,
        "page_uid": page.uid,
        "model": model,
        "disk_digest": getattr(page, "disk_digest", None),
        "fingerprint": fingerprint,
        "indexed_at": time.time(),
        "lines": list(lines),
    }


def forget(workspace_path: Path | str, page_uid: str) -> None:
    """Drop one page's entry — it was deleted, or its ink was."""
    with contextlib.suppress(OSError):
        entry_path(workspace_path, page_uid).unlink()


def clear(workspace_path: Path | str) -> int:
    """Throw the whole index away. Returns how many entries went."""
    root = index_dir(workspace_path)
    gone = 0
    try:
        entries = list(root.glob("*.json"))
    except OSError:
        return 0
    for path in entries:
        try:
            path.unlink()
            gone += 1
        except OSError:
            pass
    return gone


# ── Staleness ────────────────────────────────────────────────────────


def stroke_fingerprint(strokes: Iterable) -> str:
    """A hash of the ink that would be recognised.

    Takes strokes the caller has *already* filtered down to the ones handwriting
    recognition looks at — this module deliberately knows nothing about which
    those are, so the rule lives in one place (``core.ink_lines``) rather than
    two that can drift apart.

    Position is rounded to a tenth of a unit: a stroke nudged by less than that
    is not a different word, and re-recognising the page would cost seconds to
    produce the same string.
    """
    digest = hashlib.sha256()
    parts = sorted(
        f"{s.uid}:{len(s.points)}:{s.points[0].x:.1f}:{s.points[0].y:.1f}"
        for s in strokes
        if s.points
    )
    for part in parts:
        digest.update(part.encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


def maybe_stale(workspace_path: Path | str, page, *, model: str) -> bool:
    """Whether *page* might need re-reading. Safe to ask about a lazy stub.

    Deliberately pessimistic: it answers from the page file's digest alone, so
    any edit at all — a rename, a moved frame — says "maybe". Confirming it
    needs the ink, and that is :func:`stroke_fingerprint`'s job once the page is
    actually loaded.
    """
    entry = read_entry(workspace_path, getattr(page, "uid", ""))
    if entry is None or entry.get("model") != model:
        return True
    return entry.get("disk_digest") != getattr(page, "disk_digest", None)


def is_current(entry: dict | None, *, model: str, fingerprint: str) -> bool:
    """Whether *entry* already holds this exact ink, read by this exact model."""
    if entry is None:
        return False
    return entry.get("model") == model and entry.get("fingerprint") == fingerprint


def pages_needing_work(
    workspace_path: Path | str, sections: Iterable, *, model: str
) -> list:
    """Every page whose entry might be out of date, in notebook order."""
    todo = []
    for section in sections:
        for page in section.pages:
            if maybe_stale(workspace_path, page, model=model):
                todo.append(page)
    return todo


def coverage(
    workspace_path: Path | str, sections: Iterable, *, model: str
) -> tuple[int, int]:
    """(pages already read, pages in the notebook) — for the status line."""
    done = total = 0
    for section in sections:
        for page in section.pages:
            total += 1
            if not maybe_stale(workspace_path, page, model=model):
                done += 1
    return done, total
