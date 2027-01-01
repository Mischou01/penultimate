"""What every cloud drive the mirror talks to has in common.

kDrive and Google Drive both address files by id, not by path, and both are
reached with plain urllib. A client for either offers the same six calls
(``children``, ``tree``, ``make_dir``, ``upload``, ``download``, ``trash``) over
items shaped ``{"id", "name", "parent_id", "type", "size", "hash"}``;
:class:`DriveFolder` turns a notebook's relative paths into those ids and back,
so the mirror in :mod:`cloud_sync` never sees one.
"""

from __future__ import annotations

import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

_TIMEOUT_S = 60
RETRIES = 4
# How long what a folder was last seen to hold is trusted before writing over it.
_FRESH_S = 5.0


class DriveError(Exception):
    def __init__(self, message: str, *, status: int = 0, code: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code


class Moved(DriveError):
    """Another device changed the file since the listing, so it was left alone."""


@dataclass(frozen=True)
class RemoteFile:
    id: int | str
    rel: str
    size: int
    rev: str  # opaque: changes exactly when the content does


def send(
    request: urllib.request.Request,
    *,
    name: str,
    error: Callable[[urllib.error.HTTPError], DriveError],
    sleep: Callable[[float], None] = time.sleep,
):
    """Open *request*, waiting out what a moment's wait fixes."""
    for attempt in range(RETRIES + 1):
        try:
            return urllib.request.urlopen(request, timeout=_TIMEOUT_S)
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 502, 503, 504) and attempt < RETRIES:
                wait = exc.headers.get("Retry-After", "")
                sleep(min(60.0, float(wait)) if wait.isdigit() else 2.0 ** attempt)
                continue
            raise error(exc) from None
        except (TimeoutError, urllib.error.URLError, ConnectionError) as exc:
            if attempt < RETRIES:
                sleep(2.0 ** attempt)
                continue
            reason = str(getattr(exc, "reason", None) or exc)[:120]
            raise DriveError(f"Couldn't reach {name} ({reason}).") from None
    raise AssertionError("unreachable")


def _rev(item: dict) -> str:
    # The content hash when the API gives one. A version bump is the fallback:
    # either way, our own upload's response carries the value the next listing
    # will show, so what we just sent never reads as news.
    return str(item.get("hash") or f"{item.get('size')}:{item.get('revised_at') or item.get('last_modified_at')}")


class DriveFolder:
    """One directory on a drive, read and written by relative path."""

    def __init__(self, drive, folder_id: int | str):
        self.drive = drive
        self.folder_id = folder_id
        self._dirs: dict[str, int | str] = {"": folder_id}
        self._ids: dict[str, int | str] = {}
        self._revs: dict[str, str] = {}
        self._listed = 0.0
        # Folders looked at again since the listing: when, and name → revision.
        self._seen: dict[str, tuple[float, dict[str, str]]] = {}

    def listing(self) -> dict[str, RemoteFile]:
        self._listed = time.monotonic()
        items = self.drive.tree(self.folder_id)
        by_id = {item["id"]: item for item in items}

        def rel_of(item: dict) -> str | None:
            parts = [item["name"]]
            parent = item.get("parent_id")
            while parent != self.folder_id:
                above = by_id.get(parent)
                if above is None:
                    return None  # outside the folder: not ours to touch
                parts.append(above["name"])
                parent = above.get("parent_id")
            return "/".join(reversed(parts))

        files: dict[str, RemoteFile] = {}
        self._dirs = {"": self.folder_id}
        for item in items:
            rel = rel_of(item)
            if rel is None:
                continue
            if item.get("type") == "dir":
                self._dirs[rel] = item["id"]
            else:
                files[rel] = RemoteFile(item["id"], rel, int(item.get("size") or 0), _rev(item))
        self._ids = {rel: entry.id for rel, entry in files.items()}
        self._revs = {rel: entry.rev for rel, entry in files.items()}
        self._seen = {}
        return files

    def _check_unmoved(self, rel: str) -> None:
        """Raise :class:`Moved` when *rel* is no longer as the listing had it.

        A long round writes minutes after it listed, and a device that saved in
        between would lose its edit without a word.
        """
        rel_dir, _, name = rel.rpartition("/")
        if rel_dir not in self._dirs:
            return
        at, revs = self._seen.get(rel_dir, (self._listed, None))
        if time.monotonic() - at >= _FRESH_S:
            at = time.monotonic()
            revs = {
                item["name"]: _rev(item)
                for item in self.drive.children(self._dirs[rel_dir])
                if item.get("type") != "dir"
            }
            self._seen[rel_dir] = at, revs
        if revs is not None and revs.get(name) != self._revs.get(rel):
            raise Moved(f"{name} changed on the drive meanwhile.")

    def _dir_id(self, rel_dir: str) -> int | str:
        if rel_dir in self._dirs:
            return self._dirs[rel_dir]
        parent, _, name = rel_dir.rpartition("/")
        parent_id = self._dir_id(parent)
        try:
            made = self.drive.make_dir(parent_id, name)
        except DriveError:
            # Made since the listing (by the other device, say): look it up.
            made = next(
                (item for item in self.drive.children(parent_id)
                 if item.get("type") == "dir" and item.get("name") == name),
                None,
            )
            if made is None:
                raise
        self._dirs[rel_dir] = made["id"]
        return made["id"]

    def fetch(self, entry: RemoteFile, target: Path) -> None:
        self.drive.download(entry.id, target)

    def put(self, rel: str, source: Path) -> RemoteFile:
        self._check_unmoved(rel)
        rel_dir, _, name = rel.rpartition("/")
        item = self.drive.upload(self._dir_id(rel_dir), name, source, self._ids.get(rel))
        self._ids[rel] = item["id"]
        self._revs[rel] = _rev(item)
        if rel_dir in self._seen:
            self._seen[rel_dir][1][name] = _rev(item)
        return RemoteFile(item["id"], rel, int(item.get("size") or 0), _rev(item))

    def remove(self, entry: RemoteFile) -> None:
        self._check_unmoved(entry.rel)
        self.drive.trash(entry.id)
        self._ids.pop(entry.rel, None)


def find_or_make_dir(drive, parent_id: int | str, name: str) -> dict:
    found = next(
        (item for item in drive.children(parent_id)
         if item.get("type") == "dir" and item.get("name") == name),
        None,
    )
    return found if found is not None else drive.make_dir(parent_id, name)
