"""Living in a synced folder — the write guard and conflict copies.

A workspace is a directory of small files: ``workspace.json``, one
``section.json`` per section, one ``<uid>.page`` per page, and a shared
content-addressed ``assets/``. That shape is deliberate, and it means the
folder can simply be handed to Syncthing, Dropbox, Nextcloud or iCloud Drive
without a sync service of our own. Assets are named by their hash and so can
never disagree; a page is the smallest thing two devices can fight over.

What the app has to add is the part a sync client cannot do for us: noticing
that the file under an open page changed while we were holding it. Autosave
writes what the model has, and without a guard that write silently reverts
whatever the other device wrote in the meantime.

So every page carries a stamp of what we last read or wrote — ``(mtime_ns,
size)`` as the fast path, a digest behind it, since a sync client may rewrite
the same bytes and only the digest can tell that apart from a real edit. When
the file on disk no longer matches, the copy that is already there is moved
aside to a conflict name and ours takes the real name: the user is looking at
our version, and the other one is a file rather than a memory.

Conflict copies are also read, not only written. Syncthing and friends make
their own when they cannot decide, and theirs keep the ``.page`` extension —
so ``load_workspace`` would happily read one as another copy of the same page
uid and, being newer, let it win. Everything that walks a section directory
has to skip them and let the user resolve them deliberately.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

# Ours. The other markers belong to the sync clients named beside them; we
# recognise those so their conflict copies are surfaced rather than mistaken
# for pages.
CONFLICT_MARKER = ".penultimate-conflict-"

_CONFLICT_MARKERS = (
    CONFLICT_MARKER,
    ".sync-conflict-",  # Syncthing
    " (conflicted copy",  # Dropbox
    "_conflict-",  # Nextcloud / ownCloud
    " (case conflict",  # Dropbox, again
)

def is_conflict_name(name: str) -> bool:
    """True for a file some sync client (or we) parked beside the real one."""
    return any(marker in name for marker in _CONFLICT_MARKERS)


def section_dirs(workspace_path: Path | str) -> list[Path]:
    """Every directory in the workspace that may hold pages, in name order."""
    from .file_io import _is_section_dir

    try:
        children = sorted(Path(workspace_path).iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    return [child for child in children if _is_section_dir(child)]


def page_files(section_dir: Path) -> list[Path]:
    """Every real ``.page`` file in a section directory, conflicts excluded."""
    return sorted(
        path
        for path in section_dir.glob("*.page")
        if not is_conflict_name(path.name)
    )


def file_stamp(path: Path) -> tuple[int, int] | None:
    """``(mtime_ns, size)`` for *path*, or None when it is not there."""
    try:
        info = path.stat()
    except OSError:
        return None
    return (info.st_mtime_ns, info.st_size)


def digest_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def file_digest(path: Path) -> str | None:
    try:
        return digest_bytes(path.read_bytes())
    except OSError:
        return None


def stash_conflict(page_file: Path, *, when: float | None = None) -> Path | None:
    """Move *page_file* aside so ours can take its name. Returns the new path.

    Kept beside the page it came from, under a name shaped like the ones
    Syncthing leaves — including the ``.page`` extension. That is deliberate:
    third-party conflict copies keep their extension whether we like it or
    not, so a name filter is required either way, and one shape is easier to
    keep right than two. :func:`page_files` is that filter — enumerate pages
    through it and nothing can read a conflict copy as a page.
    """
    if not page_file.is_file():
        return None
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(when or time.time()))
    base = page_file.name[: -len(".page")]
    target = page_file.with_name(f"{base}{CONFLICT_MARKER}{stamp}.page")
    suffix = 1
    while target.exists():
        target = page_file.with_name(f"{base}{CONFLICT_MARKER}{stamp}-{suffix}.page")
        suffix += 1
    try:
        page_file.rename(target)
    except OSError:
        return None
    return target


def _origin(name: str) -> str:
    """How this copy came to be sitting here, in words.

    Never "from this device": our own marker means *we* wrote the file, but
    what is in it came from somewhere else — it is the version that was on
    disk when a save found the page had moved underneath it.
    """
    if CONFLICT_MARKER in name:
        return "set aside when you saved"
    if ".sync-conflict-" in name:
        return "left by Syncthing"
    if "conflicted copy" in name or "case conflict" in name:
        return "left by Dropbox"
    if "_conflict-" in name:
        return "left by Nextcloud"
    return ""


def list_conflicts(workspace_path: Path | str) -> list[dict]:
    """Every conflict copy in the workspace, newest first.

    The uid is read out of the file rather than off its name: only the file
    knows which page it is a copy of, and the clients that made it disagree
    about where the uid stops and their suffix starts.
    """
    found: list[dict] = []
    for child in section_dirs(workspace_path):
        for path in sorted(child.glob("*.page")):
            if not is_conflict_name(path.name):
                continue
            try:
                raw = path.read_bytes()
                page = json.loads(raw)
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(page, dict):
                continue
            stamp = file_stamp(path) or (0, len(raw))
            found.append(
                {
                    "path": str(path),
                    "page_uid": page.get("uid", ""),
                    "title": page.get("title", "Untitled"),
                    "section_dir": child.name,
                    "origin": _origin(path.name),
                    "modified_at": stamp[0] / 1e9,
                    "size": stamp[1],
                }
            )

    found.sort(key=lambda entry: entry["modified_at"], reverse=True)
    return found


def read_conflict(path: Path | str) -> dict | None:
    """The page dict inside one conflict copy, or None if it is unreadable."""
    path = Path(path)
    if not is_conflict_name(path.name):
        return None
    try:
        page = json.loads(path.read_bytes())
    except (OSError, json.JSONDecodeError):
        return None
    return page if isinstance(page, dict) else None


def discard_conflict(path: Path | str) -> bool:
    """Delete one conflict copy. Only ever called with the user's say-so."""
    path = Path(path)
    if not is_conflict_name(path.name) or not path.is_file():
        return False
    try:
        path.unlink()
    except OSError:
        return False
    return True
