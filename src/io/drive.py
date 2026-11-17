"""What every cloud drive the mirror talks to has in common.

kDrive and Google Drive both address files by id, not by path, and both are
reached with plain urllib. A client for either offers the same six calls
(``children``, ``tree``, ``make_dir``, ``upload``, ``download``, ``trash``) over
items shaped ``{"id", "name", "parent_id", "type", "size", "hash"}``;
:class:`DriveFolder` turns a notebook's relative paths into those ids and back,
so the mirror in :mod:`cloud_sync` never sees one.
"""

from __future__ import annotations

import functools
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

_TIMEOUT_S = 60
RETRIES = 4
# Android's trusted roots, newest home first (an APEX since Android 14). They
# are PEM files under a hash naming OpenSSL no longer reads, so Python's
# default context there trusts nothing.
_ANDROID_CA_DIRS = ("/apex/com.android.conscrypt/cacerts", "/system/etc/security/cacerts")


@functools.cache
def tls() -> ssl.SSLContext | None:
    for folder in map(Path, _ANDROID_CA_DIRS):
        certs = sorted(folder.glob("*")) if folder.is_dir() else []
        if certs:
            context = ssl.create_default_context()
            pem = "".join(cert.read_text(encoding="ascii", errors="ignore") for cert in certs)
            context.load_verify_locations(cadata=pem)
            return context
    return None  # not Android: the default context finds the system's roots


class DriveError(Exception):
    def __init__(self, message: str, *, status: int = 0, code: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code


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
            return urllib.request.urlopen(request, timeout=_TIMEOUT_S, context=tls())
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

    def listing(self) -> dict[str, RemoteFile]:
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
        return files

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
        rel_dir, _, name = rel.rpartition("/")
        item = self.drive.upload(self._dir_id(rel_dir), name, source, self._ids.get(rel))
        self._ids[rel] = item["id"]
        return RemoteFile(item["id"], rel, int(item.get("size") or 0), _rev(item))

    def remove(self, entry: RemoteFile) -> None:
        self.drive.trash(entry.id)
        self._ids.pop(entry.rel, None)


def find_or_make_dir(drive, parent_id: int | str, name: str) -> dict:
    found = next(
        (item for item in drive.children(parent_id)
         if item.get("type") == "dir" and item.get("name") == name),
        None,
    )
    return found if found is not None else drive.make_dir(parent_id, name)
