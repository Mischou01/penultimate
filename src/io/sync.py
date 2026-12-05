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

``workspace.json`` and the ``section.json`` files are the other kind of file
in the folder, and they cannot be treated this way. Parking one aside would
ask the user to resolve a conflict in a file they have never seen, about a
title and an ordering; it is not a question anyone can answer. They are also
the one thing here that genuinely merges — a handful of independent fields,
where a rename on one device and a reordering on another are not really in
disagreement at all. So those are merged field by field instead, by
:func:`merge_metadata`.
"""

from __future__ import annotations

import hashlib
import json
import os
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


# Where a page file stops being about itself and starts being what is drawn on
# it. Every field a stub carries is written before this key — ``Page.to_dict``
# has put the content last since the first revision that had it — and pages are
# written compact, so this exact byte pattern is where the header ends. It
# cannot occur inside a title either: a quote in a JSON string is escaped, so an
# unescaped one is always structure.
_PAGE_BODY_KEY = b',"strokes":'


def page_header(raw: bytes) -> dict | None:
    """A page's own fields, read without parsing the ink under them.

    A lazy stub wants a title, two dates and a handful of scalars. Parsing every
    stroke to reach them and dropping them on the floor is most of the cost of
    opening a notebook — on a 270 MB one, 2.9 s of the 3.1.

    Returns None for anything not in our compact shape (a pretty-printed file, a
    foreign writer, a truncated one), and the caller reads the whole file
    instead: the fall-back costs time and never correctness.

    The closing brace is checked because the header alone cannot tell a whole
    file from half of one, and half a page file is the realistic corruption — a
    sync client interrupted mid-copy. Without it such a file would quietly
    become a stub with nothing behind it, where before it was refused.
    """
    return _cut_header(raw) if raw.endswith(b"}") else None


def _cut_header(raw: bytes) -> dict | None:
    """Parse what comes before the ink in *raw*, whether or not the rest is here."""
    at = raw.find(_PAGE_BODY_KEY)
    if at < 0:
        return None
    try:
        data = json.loads(raw[:at] + b"}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


# Generous: the header is a title, two dates, a handful of scalars and however
# many tags and links the page carries. Past this it is not our shape and the
# caller reads the file properly.
_HEADER_BYTES = 64 * 1024


def read_page_header(path: Path) -> dict | None:
    """:func:`page_header`, without reading the file to find out.

    For a caller that wants only what a page says about itself and has no use
    for its bytes — the watcher asking what arrived from another device, which
    was reading a notebook's worth of ink to read its titles.

    The last byte is fetched separately rather than trusting the prefix, because
    that byte is the whole truncation guard and a prefix cannot see the end of a
    file it did not reach.
    """
    try:
        with open(path, "rb") as f:
            prefix = f.read(_HEADER_BYTES)
            if f.seek(0, os.SEEK_END) > len(prefix):
                f.seek(-1, os.SEEK_END)
                tail = f.read(1)
            else:
                tail = prefix[-1:]
    except OSError:
        return None
    if tail != b"}":
        return None
    # A prefix that stops short of the key reads as "not our shape", which is
    # the right answer and the same fall-back.
    return _cut_header(prefix)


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


_MISSING = object()


def _merge_order(winner: list, loser: list, weave: list) -> list:
    """*winner*'s arrangement, with the entries of *weave* folded back into it.

    Each one lands directly after the nearest thing *loser* had in front of it
    that the winner also holds — which is as much of the loser's intent as
    survives a reordering, and beats appending everything to the end. *weave*
    is given in the loser's own order so that each entry finds the place the
    one before it has just made.
    """
    newly = set(weave)
    merged = [entry for entry in winner if entry not in newly]
    for entry in weave:
        at = 0
        for other in loser[: loser.index(entry)]:
            if other in merged:
                at = merged.index(other) + 1
        merged.insert(at, entry)
    return merged


def merge_metadata(base: dict | None, ours: dict, theirs: dict | None) -> dict:
    """Fold another device's copy of a metadata file into the one we'd write.

    *base* is what the file held the last time we read or wrote it, *ours* the
    payload we would write now, *theirs* what is on disk this moment. A field
    that still matches *base* is one nobody here has touched since we last
    looked, so whatever is on disk stands, whoever put it there; a field we
    changed is ours. That is the whole trick, and it is what lets a section
    renamed on the tablet and reordered on the laptop both survive.

    Two smaller rules. Fields we know nothing about — an older app reading what
    a newer one wrote — are carried through rather than dropped, so passing a
    folder between versions does not quietly strip it. And the orderings are
    not decided outright but folded together by :func:`_merge_order`, because
    an order is a statement about the pages you have, never a claim about the
    ones the other device has not told you about yet.
    """
    if not isinstance(theirs, dict):
        return dict(ours)
    base = base if isinstance(base, dict) else {}

    merged = dict(theirs)
    for key, mine in ours.items():
        alternative = theirs.get(key)
        untouched = key in theirs and mine == base.get(key, _MISSING)
        if isinstance(mine, list) and isinstance(alternative, list):
            if untouched:
                # We have not rearranged this list since we last looked, so
                # theirs is the arrangement — but it can only speak for what it
                # knows about. Anything we hold that it leaves out is a page it
                # has not heard of yet (or one it deleted, in which case the
                # entry names a file that is gone and does nothing).
                held = set(alternative)
                weave = [entry for entry in mine if entry not in held]
            else:
                # Ours is the arrangement. Something that appeared over there
                # since we last looked has never been arranged here — it was
                # put at the end of our list the moment its file turned up — so
                # it takes the place they gave it instead. Something that was in
                # both and is gone from ours is a deletion, and stays deleted:
                # weaving those back is how two devices end up handing the same
                # dead entry to each other forever.
                was = base.get(key)
                known = set(was) if isinstance(was, list) else set(mine)
                weave = [entry for entry in alternative if entry not in known]
            merged[key] = (
                _merge_order(alternative, mine, weave)
                if untouched
                else _merge_order(mine, alternative, weave)
            )
        elif not untouched:
            merged[key] = mine
    return merged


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
    """How this copy came to be sitting here, short enough for a subtitle.

    Never "from this device": our own marker means *we* wrote the file, but
    what is in it came from somewhere else — it is the version that was on
    disk when a save found the page had moved underneath it.
    """
    if CONFLICT_MARKER in name:
        return "⇄ Synced"
    if ".sync-conflict-" in name:
        return "⇄ Left by Syncthing"
    if "conflicted copy" in name or "case conflict" in name:
        return "⇄ Left by Dropbox"
    if "_conflict-" in name:
        return "⇄ Left by Nextcloud"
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
            # The uid and the title are in the header; the ink under them is
            # only ever read once the user asks to look at this copy.
            try:
                raw = path.read_bytes()
                page = page_header(raw)
                if page is None:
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
                    "edited_on": page.get("edited_on") if isinstance(page.get("edited_on"), dict) else None,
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
