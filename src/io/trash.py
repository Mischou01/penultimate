"""Trash — deleted pages, sections and page templates kept for a while instead of unlinked.

Unlike version history, a trash entry is the *only* remaining copy of what it
holds, so ``.trash/`` always lives inside the notebook folder and always syncs
with it. Entries are ``.trash/<uid>.json``: the deleted object, where it came
from, and when it went. Written by ``file_io.delete_page_file`` /
``delete_section_dir`` rather than by the UI, so nothing can delete around it.

Deliberately free of Qt and of the app's model classes: restoring is a matter of
putting JSON back where it came from, and the caller owns the live notebook.
"""

from __future__ import annotations

import contextlib
import json
import time
from collections.abc import Sequence
from pathlib import Path

from . import sync

TRASH_DIR_NAME = ".trash"
DEFAULT_RETENTION_DAYS = 30
_ENTRY_VERSION = 1


def trash_dir(workspace_path: Path | str) -> Path:
    return Path(workspace_path) / TRASH_DIR_NAME


def _write_entry(workspace_path: Path, entry: dict) -> None:
    from .file_io import _atomic_write_json

    target = trash_dir(workspace_path) / f"{entry['uid']}.json"
    _atomic_write_json(target, entry, separators=(",", ":"))


def _read_json(path: Path) -> dict | None:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


# Where an entry stops being about itself and starts being the thing it holds.
# A trashed section is every stroke of every page it had — tens of megabytes is
# ordinary — and the list and the purge want a title and a date. Reading the
# header alone is the difference between opening the app in a moment and in
# several seconds.
_HEADER_BYTES = 256 * 1024
_BODY_KEYS = (b',"page":', b',"pages":', b',"template":')


def _read_header(path: Path) -> dict | None:
    """The entry with the bodies left on disk, or None if it cannot be read.

    Entries are written compact and in a fixed key order, so a body always
    begins at one of ``_BODY_KEYS`` and nothing before it is a container. That
    byte pattern cannot occur inside a title either: a quote in a string is
    escaped, so an unescaped one is always structure. Anything not written to
    that shape falls back to reading the whole file, which costs time and never
    correctness.

    A section's own metadata stays in the header — it is a few kilobytes even
    for a section of a hundred and eighty pages, and it is what carries the
    page count.
    """
    try:
        with open(path, "rb") as f:
            prefix = f.read(_HEADER_BYTES)
    except OSError:
        return None
    offsets = [at for at in (prefix.find(key) for key in _BODY_KEYS) if at >= 0]
    if not offsets:
        return _read_json(path)
    try:
        data = json.loads(prefix[: min(offsets)] + b"}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _read_json(path)
    return data if isinstance(data, dict) else None


def _page_count(entry: dict) -> int | None:
    """How many pages an entry holds, or None if the entry does not say.

    Read off the section's ``page_order`` rather than the bodies: the two are
    built from the same dict one line apart in :func:`trash_section`, so they
    cannot disagree, and this one is in the header.
    """
    if entry.get("kind") != "section":
        return 1
    section = entry.get("section")
    if not isinstance(section, dict):
        return None
    order = section.get("page_order")
    return len(order) if isinstance(order, list) else None


def trash_page(
    workspace_path: Path | str,
    page_file: Path,
    *,
    section_uid: str | None,
    section_title: str,
) -> bool:
    """Record *page_file* in the trash. Returns False if it could not be read."""
    page_dict = _read_json(page_file)
    if page_dict is None:
        return False
    uid = page_dict.get("uid") or page_file.stem
    _write_entry(
        Path(workspace_path),
        {
            "version": _ENTRY_VERSION,
            "kind": "page",
            "uid": uid,
            "title": page_dict.get("title", "Untitled"),
            "deleted_at": time.time(),
            "section_uid": section_uid,
            "section_title": section_title,
            "page_index": _page_index(page_file.parent, uid),
            "page": page_dict,
        },
    )
    return True


def trash_template(
    workspace_path: Path | str, template_file: Path, *, sections: list[str], rules: list[dict]
) -> bool:
    """Record a page template, with the *sections* that started from it and the
    *rules* that started it. Returns False if it could not be read.

    Under a key of its own: a version that doesn't know the kind takes an entry
    for a page, and must find none in it.
    """
    template = _read_json(template_file)
    if template is None:
        return False
    _write_entry(
        Path(workspace_path),
        {
            "version": _ENTRY_VERSION,
            "kind": "template",
            "uid": template_file.stem,
            "title": template.get("name", "Untitled"),
            "deleted_at": time.time(),
            "sections": sections,
            "template": template,
            "rules": rules,
        },
    )
    return True


def _page_index(section_dir: Path, page_uid: str) -> int | None:
    """Where the page sat in its section, so a restore can put it back there.

    Read from the section's ``page_order`` on disk, which still lists the page:
    the model drops it before the file is deleted, but section.json is only
    rewritten at the next checkpoint. Best-effort — None means "append".
    """
    section_dict = _read_json(section_dir / "section.json")
    if section_dict is None:
        return None
    try:
        return list(section_dict.get("page_order", [])).index(page_uid)
    except ValueError:
        return None


def trash_section(
    workspace_path: Path | str, section_dirs: Path | Sequence[Path]
) -> bool:
    """Record a whole section — its metadata and every page it owns.

    A section can own more than one directory: a title-named one and the legacy
    uid-named one it was migrated from, or two that a sync brought together.
    ``load_workspace`` merges them into a single section, so this has to gather
    all of them too — reading only the first would write an entry that restores
    a fraction of the section and silently drops the rest, which is the one
    thing the trash exists to prevent.
    """
    if isinstance(section_dirs, Path):
        section_dirs = [section_dirs]
    section_dict: dict | None = None
    # uid -> (mtime, body), keeping the freshest copy of a page that appears in
    # more than one directory. Same rule load_workspace resolves duplicates by.
    newest: dict[str, tuple[float, dict]] = {}
    for section_dir in section_dirs:
        meta = _read_json(section_dir / "section.json")
        if meta is None:
            continue
        if section_dict is None:
            section_dict = meta  # the caller passes the canonical directory first
        for page_file in sync.page_files(section_dir):
            page_dict = _read_json(page_file)
            if page_dict is None:
                continue
            uid = page_dict.get("uid") or page_file.stem
            try:
                stamp = page_file.stat().st_mtime
            except OSError:
                stamp = 0.0
            if uid not in newest or stamp > newest[uid][0]:
                newest[uid] = (stamp, page_dict)
    if section_dict is None:
        return False

    pages = [body for _, body in newest.values()]
    # Page order lives in section.json, but a page whose file survived without
    # being listed there would otherwise come back invisible.
    order = list(section_dict.get("page_order", []))
    section_dict["page_order"] = [uid for uid in order if uid in newest] + [
        uid for uid in newest if uid not in order
    ]
    _write_entry(
        Path(workspace_path),
        {
            "version": _ENTRY_VERSION,
            "kind": "section",
            "uid": section_dict.get("uid") or Path(section_dirs[0]).name,
            "title": section_dict.get("title", "Untitled"),
            "deleted_at": time.time(),
            "section": section_dict,
            "pages": pages,
        },
    )
    return True


def list_entries(workspace_path: Path | str) -> list[dict]:
    """Trash entries newest first, without the page bodies.

    Each summary carries ``uid``, ``kind``, ``title``, ``deleted_at``,
    ``page_count`` and (for pages) ``section_title``. ``page_count`` is None
    only for an entry that does not say.
    """
    entries: list[dict] = []
    for path in trash_dir(workspace_path).glob("*.json"):
        entry = _read_header(path)
        if entry is None or "uid" not in entry:
            continue
        entries.append(
            {
                "uid": entry["uid"],
                "kind": entry.get("kind", "page"),
                "title": entry.get("title", "Untitled"),
                "deleted_at": float(entry.get("deleted_at", 0.0)),
                "section_title": entry.get("section_title"),
                "page_count": _page_count(entry),
            }
        )
    entries.sort(key=lambda e: e["deleted_at"], reverse=True)
    return entries


def read_entry(workspace_path: Path | str, uid: str) -> dict | None:
    """The full entry, bodies included, or None if it is gone or unreadable."""
    return _read_json(trash_dir(workspace_path) / f"{uid}.json")


def discard_entry(workspace_path: Path | str, uid: str) -> None:
    """Remove an entry — after a successful restore, or on a deliberate purge."""
    with contextlib.suppress(OSError):
        (trash_dir(workspace_path) / f"{uid}.json").unlink()


def purge_expired(
    workspace_path: Path | str, retention_days: int = DEFAULT_RETENTION_DAYS
) -> int:
    """Delete entries older than *retention_days*. Returns how many went.

    A retention of 0 or less keeps everything: "never expire" is a legitimate
    setting, and it must not read as "expire immediately".
    """
    if retention_days <= 0:
        return 0
    cutoff = time.time() - retention_days * 86_400
    purged = 0
    for path in trash_dir(workspace_path).glob("*.json"):
        entry = _read_header(path)
        # Unreadable entries are left alone: they are the only copy of whatever
        # they hold, and a parse failure is not evidence that they are stale.
        if entry is None or float(entry.get("deleted_at", 0.0)) >= cutoff:
            continue
        try:
            path.unlink()
        except OSError:
            continue
        purged += 1
    return purged


def empty_trash(workspace_path: Path | str) -> int:
    """Delete every entry. Returns how many went."""
    purged = 0
    for path in trash_dir(workspace_path).glob("*.json"):
        try:
            path.unlink()
        except OSError:
            continue
        purged += 1
    return purged
