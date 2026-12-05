"""Version history — content-addressed snapshots of a workspace's pages.

Unlike the trash, history is *derived*: the live ``.page`` file still exists, so
a lost snapshot only costs a rewind. That is why ``.history/`` may be excluded
from sync, relocated outside the notebook folder, and expired after a week,
while ``.trash/`` never is.

Layout::

    .history/
      objects/ab/cdef0123…          zlib'd page JSON, content-addressed
      snapshots/20260727T1732.json  manifest: page uid → hash, metadata inline

Objects are **extension-less** and live under a dot-directory, both deliberate:
``load_workspace`` keeps the newest copy of every ``.page`` file it finds
anywhere under the workspace, so a stored page body with a fresh mtime would
beat the live one — or resurrect a deleted page into ``__recovered__``.

Snapshots read the workspace *from disk*, so this module needs neither Qt nor
the model classes: capturing is hashing bytes, and restoring hands a page dict
back to the caller, who owns the live notebook.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sys
import time
import zlib
from pathlib import Path

from . import sync

HISTORY_DIR_NAME = ".history"
# Snapshot labels for an edit made through the MCP server, either side of the
# write. Shared so the history panel can mark the version an assistant wrote:
# a change nobody at this machine made must not read as one they did.
ASSISTANT_LABEL = "assistant"
ASSISTANT_BEFORE_LABEL = "pre-assistant"
# Taken just before a sync round replaces a local file with another device's.
SYNC_LABEL = "before-sync"
# One device's page as it was before a sync merge settled a clash against it:
# the edit that lost, kept so it can be had back.
OVERRULED_LABEL = "overruled"
DEFAULT_RETENTION_DAYS = 7
DEFAULT_MAX_BYTES = 500 * 1024 * 1024
if sys.platform == "win32":
    # Local, not Roaming: up to DEFAULT_MAX_BYTES has no business following a
    # domain profile from machine to machine.
    EXTERNAL_ROOT = (
        Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        / "penultimate"
        / "history"
    )
else:
    EXTERNAL_ROOT = Path.home() / ".local" / "share" / "penultimate" / "history"
_MANIFEST_VERSION = 1


# ── Locating the store ───────────────────────────────────────────────


def _workspace_key(workspace_path: Path) -> str:
    """Identify a workspace for the external store: its uid, or its path.

    The uid lives in ``workspace.json`` and survives renames and moves, which is
    the whole reason the external store is keyed by it. The path hash is only a
    fallback for a workspace that has never been saved.
    """
    data = _read_json(workspace_path / "workspace.json")
    uid = (data or {}).get("uid")
    if isinstance(uid, str) and uid:
        return uid
    digest = hashlib.sha256(str(workspace_path.resolve()).encode("utf-8"))
    return digest.hexdigest()[:16]


def history_dir(workspace_path: Path | str, *, external: bool = False) -> Path:
    """Where this workspace's history lives — inside it, or in the data dir."""
    workspace_path = Path(workspace_path)
    if not external:
        return workspace_path / HISTORY_DIR_NAME
    return EXTERNAL_ROOT / _workspace_key(workspace_path)


def _ensure_dirs(root: Path, workspace_path: Path) -> None:
    fresh = not root.exists()
    (root / "objects").mkdir(parents=True, exist_ok=True)
    (root / "snapshots").mkdir(parents=True, exist_ok=True)
    if fresh and root.parent == workspace_path:
        _mark_sync_ignored(root, workspace_path)


def _mark_sync_ignored(root: Path, workspace_path: Path) -> None:
    """Best-effort: ask the usual sync clients to skip history. Never fatal."""
    with contextlib.suppress(OSError, AttributeError):
        os.setxattr(str(root), "user.com.dropbox.ignored", b"1")
    # Syncthing only reads .stignore at the sync root, so this helps when the
    # workspace *is* the root and is inert otherwise. Never create the file and
    # never rewrite one the user owns — only append a line that is missing.
    stignore = workspace_path / ".stignore"
    try:
        if not stignore.is_file():
            return
        lines = stignore.read_text(encoding="utf-8").splitlines()
        if any(line.strip() == f"/{HISTORY_DIR_NAME}" for line in lines):
            return
        with open(stignore, "a", encoding="utf-8") as f:
            f.write(f"\n/{HISTORY_DIR_NAME}\n")
    except OSError:
        pass


# ── Small shared helpers ─────────────────────────────────────────────


def _read_json(path: Path) -> dict | None:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _read_bytes_json(raw: bytes) -> dict | None:
    """The same, for bytes already read."""
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _object_path(root: Path, digest: str) -> Path:
    return root / "objects" / digest[:2] / digest[2:]


def _write_object(root: Path, digest: str, raw: bytes) -> None:
    path = _object_path(root, digest)
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        tmp.write_bytes(zlib.compress(raw, 6))
        os.replace(tmp, path)
    except OSError:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


def read_object(
    workspace_path: Path | str, digest: str, *, external: bool = False
) -> dict | None:
    """The page JSON stored under *digest*, or None if it is gone or corrupt."""
    root = history_dir(workspace_path, external=external)
    try:
        raw = zlib.decompress(_object_path(root, digest).read_bytes())
        data = json.loads(raw.decode("utf-8"))
    except (OSError, zlib.error, json.JSONDecodeError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _manifest_paths(root: Path) -> list[Path]:
    """Manifests oldest first. Ids are timestamps, so name order is time order."""
    try:
        return sorted((root / "snapshots").glob("*.json"))
    except OSError:
        return []


# ── Capturing ────────────────────────────────────────────────────────


def _scan(workspace_path: Path) -> tuple[dict[str, dict], list[dict]]:
    """Read the workspace off disk: page bodies by uid, plus section metadata."""
    from .file_io import _is_section_dir

    pages: dict[str, dict] = {}
    sections: list[dict] = []
    try:
        children = sorted(workspace_path.iterdir(), key=lambda entry: entry.name)
    except OSError:
        return pages, sections

    for child in children:
        if not _is_section_dir(child):
            continue
        section = _read_json(child / "section.json")
        if section is None:
            continue
        section_uid = section.get("uid") or child.name
        sections.append(
            {
                "uid": section_uid,
                "title": section.get("title", "Untitled"),
                "hidden": bool(section.get("hidden", False)),
                "page_order": list(section.get("page_order", [])),
            }
        )
        for page_file in sync.page_files(child):
            try:
                raw = page_file.read_bytes()
            except OSError:
                continue
            # A uid and a title, off bytes we are holding anyway: the snapshot
            # stores the file whole, so parsing the ink to index it is work
            # thrown away — and this walks every page of the workspace on the
            # tick that takes the snapshot. Parsed from `raw` rather than the
            # file so the hash and the title describe the same bytes.
            page = sync.page_header(raw)
            if page is None:
                page = _read_bytes_json(raw)
            if page is None:
                continue
            uid = page.get("uid") or page_file.stem
            pages[uid] = {
                "hash": hashlib.sha256(raw).hexdigest(),
                "size": len(raw),
                "title": page.get("title", "Untitled"),
                "section_uid": section_uid,
                **_edited_on(page),
                "raw": raw,
            }
    return pages, sections


def _edited_on(page: dict) -> dict:
    """The device that last edited *page*, as a manifest entry carries it
    (absent when the page doesn't say)."""
    device = page.get("edited_on")
    return {"edited_on": device} if isinstance(device, dict) else {}


def _state(manifest: dict) -> tuple:
    """The part of a manifest that decides whether anything actually changed."""
    pages = manifest.get("pages", {})
    return (
        tuple(sorted((uid, meta.get("hash")) for uid, meta in pages.items())),
        json.dumps(manifest.get("sections", []), sort_keys=True),
    )


def _next_snapshot_id(root: Path, when: float) -> str:
    """A timestamp id, nudged forward a second at a time until it is free.

    Ids are sorted as plain strings everywhere in this module, so they must stay
    the same shape — hence nudging the second rather than appending a suffix,
    which would sort before the unsuffixed id. ``created_at`` in the manifest
    stays the true time.
    """
    for offset in range(60):
        candidate = time.strftime("%Y%m%dT%H%M%S", time.localtime(when + offset))
        if not (root / "snapshots" / f"{candidate}.json").exists():
            return candidate
    return time.strftime("%Y%m%dT%H%M%S", time.localtime(when + 60))


def snapshot(
    workspace_path: Path | str, *, label: str = "", external: bool = False
) -> str | None:
    """Capture the workspace as it currently sits on disk.

    Returns the new snapshot's id, or None when nothing has changed since the
    last one — which is the common case on open, and costs only the hashing.
    """
    workspace_path = Path(workspace_path)
    if not workspace_path.is_dir():
        return None

    pages, sections = _scan(workspace_path)
    if not pages and not sections:
        return None

    now = time.time()
    manifest = {
        "version": _MANIFEST_VERSION,
        "created_at": now,
        "label": label,
        "workspace": _read_json(workspace_path / "workspace.json") or {},
        "sections": sections,
        "pages": {
            uid: {
                "hash": meta["hash"],
                "size": meta["size"],
                "title": meta["title"],
                "section_uid": meta["section_uid"],
                **_edited_on(meta),
            }
            for uid, meta in pages.items()
        },
    }

    root = history_dir(workspace_path, external=external)
    existing = _manifest_paths(root)
    if existing:
        previous = _read_json(existing[-1])
        if previous is not None and _state(previous) == _state(manifest):
            return None

    _ensure_dirs(root, workspace_path)
    for meta in pages.values():
        _write_object(root, meta["hash"], meta["raw"])

    snapshot_id = _next_snapshot_id(root, now)
    _atomic_write(root / "snapshots" / f"{snapshot_id}.json", manifest)
    return snapshot_id


def keep_page_version(
    workspace_path: Path | str, raw: bytes, *, label: str, external: bool = False
) -> str | None:
    """Keep one page's bytes as a version of it, in a snapshot of that page alone.

    For a version that never sat in this folder (another device's, settled
    against in a merge), so a whole-notebook snapshot would not have it.
    """
    workspace_path = Path(workspace_path)
    page = sync.page_header(raw) or _read_bytes_json(raw)
    uid = page.get("uid") if isinstance(page, dict) else None
    if not isinstance(uid, str):
        return None
    root = history_dir(workspace_path, external=external)
    section_uid = None
    existing = _manifest_paths(root)
    if existing:
        previous = (_read_json(existing[-1]) or {}).get("pages", {}).get(uid)
        if isinstance(previous, dict):
            section_uid = previous.get("section_uid")
    digest = hashlib.sha256(raw).hexdigest()
    now = time.time()
    manifest = {
        "version": _MANIFEST_VERSION,
        "created_at": now,
        "label": label,
        "workspace": {},
        "sections": [],
        "pages": {
            uid: {
                "hash": digest,
                "size": len(raw),
                "title": page.get("title", "Untitled"),
                "section_uid": section_uid,
                **_edited_on(page),
            }
        },
    }
    _ensure_dirs(root, workspace_path)
    _write_object(root, digest, raw)
    snapshot_id = _next_snapshot_id(root, now)
    _atomic_write(root / "snapshots" / f"{snapshot_id}.json", manifest)
    return snapshot_id


def _atomic_write(path: Path, payload: object) -> None:
    from .file_io import _atomic_write_json

    _atomic_write_json(path, payload, separators=(",", ":"))


# ── Reading ──────────────────────────────────────────────────────────


def list_snapshots(
    workspace_path: Path | str, *, external: bool = False
) -> list[dict]:
    """Snapshots newest first: ``id``, ``created_at``, ``label``, ``page_count``."""
    root = history_dir(workspace_path, external=external)
    out: list[dict] = []
    for path in _manifest_paths(root):
        manifest = _read_json(path)
        if manifest is None:
            continue
        out.append(
            {
                "id": path.stem,
                "created_at": float(manifest.get("created_at", 0.0)),
                "label": manifest.get("label", ""),
                "page_count": len(manifest.get("pages", {})),
            }
        )
    out.reverse()
    return out


def page_versions(
    workspace_path: Path | str, page_uid: str, *, external: bool = False
) -> list[dict]:
    """Distinct versions of one page, newest first.

    A page that went untouched across ten snapshots is *one* version, dated when
    its content first appeared — that timestamp is when the page actually
    changed, which is what a history list is asked to answer.
    """
    root = history_dir(workspace_path, external=external)
    runs: list[dict] = []
    for path in _manifest_paths(root):  # oldest first, so runs collapse forwards
        manifest = _read_json(path)
        if manifest is None:
            continue
        meta = manifest.get("pages", {}).get(page_uid)
        if not isinstance(meta, dict):
            continue
        digest = meta.get("hash")
        if runs and runs[-1]["hash"] == digest:
            runs[-1]["last_seen_at"] = float(manifest.get("created_at", 0.0))
            # Our own page lost a merge: the before-sync snapshot already held
            # it, and "overruled" is the more useful thing to say about it.
            if manifest.get("label") == OVERRULED_LABEL:
                runs[-1]["label"] = OVERRULED_LABEL
            continue
        runs.append(
            {
                "hash": digest,
                "snapshot_id": path.stem,
                "created_at": float(manifest.get("created_at", 0.0)),
                "last_seen_at": float(manifest.get("created_at", 0.0)),
                "size": int(meta.get("size", 0)),
                "title": meta.get("title", "Untitled"),
                "section_uid": meta.get("section_uid"),
                "edited_on": meta.get("edited_on") if isinstance(meta.get("edited_on"), dict) else None,
                # Of the snapshot this content first appeared in — i.e. what
                # was going on when the page came to look like this.
                "label": manifest.get("label", ""),
            }
        )
    runs.reverse()
    return runs


def restore_page(
    workspace_path: Path | str,
    page_uid: str,
    digest: str,
    *,
    external: bool = False,
) -> dict | None:
    """The stored page dict for *digest*, or None if it is not this page's.

    Deliberately does not write anything: the caller holds the live notebook,
    and a ``.page`` file written behind the model's back would be overwritten by
    the next autosave.
    """
    if not any(
        version["hash"] == digest
        for version in page_versions(workspace_path, page_uid, external=external)
    ):
        return None
    page = read_object(workspace_path, digest, external=external)
    if page is None or page.get("uid") not in (None, page_uid):
        return None
    return page


def usage_bytes(workspace_path: Path | str, *, external: bool = False) -> int:
    """Total bytes on disk, for the settings readout."""
    root = history_dir(workspace_path, external=external)
    total = 0
    try:
        for path in root.rglob("*"):
            if path.is_file():
                total += path.stat().st_size
    except OSError:
        pass
    return total


# ── Pruning ──────────────────────────────────────────────────────────


def prune(
    workspace_path: Path | str,
    *,
    retention_days: int = DEFAULT_RETENTION_DAYS,
    max_bytes: int = DEFAULT_MAX_BYTES,
    external: bool = False,
) -> dict:
    """Age out old snapshots, then sweep objects nothing references any more.

    The newest snapshot always survives, whatever its age: history that has
    simply gone untouched for a fortnight is still the only record of what the
    notebook looked like, and dropping it buys back a few hundred KB.
    """
    root = history_dir(workspace_path, external=external)
    paths = _manifest_paths(root)
    if not paths:
        return {"snapshots_removed": 0, "objects_removed": 0, "bytes": 0}

    removed = 0
    if retention_days > 0:
        cutoff = time.time() - retention_days * 86_400
        for path in paths[:-1]:
            manifest = _read_json(path)
            # Unreadable manifests are dropped: unlike a trash entry they hold
            # no data, only references, and the objects survive the sweep below
            # if any other snapshot still names them.
            if manifest is not None and float(manifest.get("created_at", 0.0)) >= cutoff:
                continue
            if _unlink(path):
                removed += 1

    swept = _sweep_objects(root)

    # The size cap has to sweep as it goes: dropping a manifest frees nothing on
    # its own, since the bytes are all in the objects it referenced.
    while max_bytes > 0 and usage_bytes(workspace_path, external=external) > max_bytes:
        survivors = _manifest_paths(root)
        if len(survivors) <= 1 or not _unlink(survivors[0]):
            break
        removed += 1
        swept += _sweep_objects(root)

    return {
        "snapshots_removed": removed,
        "objects_removed": swept,
        "bytes": usage_bytes(workspace_path, external=external),
    }


def _sweep_objects(root: Path) -> int:
    """Delete objects no surviving manifest names. Mark and sweep, no refcounts."""
    referenced: set[str] = set()
    for path in _manifest_paths(root):
        manifest = _read_json(path)
        if manifest is None:
            continue
        for meta in manifest.get("pages", {}).values():
            if isinstance(meta, dict) and meta.get("hash"):
                referenced.add(str(meta["hash"]))

    removed = 0
    objects = root / "objects"
    try:
        shards = sorted(p for p in objects.iterdir() if p.is_dir())
    except OSError:
        return 0
    for shard in shards:
        try:
            entries = sorted(shard.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_file() or entry.name.startswith("."):
                continue
            if shard.name + entry.name in referenced:
                continue
            if _unlink(entry):
                removed += 1
        try:
            shard.rmdir()  # only succeeds once the shard is empty
        except OSError:
            pass
    return removed


def _unlink(path: Path) -> bool:
    try:
        path.unlink()
    except OSError:
        return False
    return True
