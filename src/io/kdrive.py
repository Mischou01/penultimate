"""Infomaniak kDrive, over its REST API.

WebDAV would have been the obvious door, but Infomaniak keeps it for the paid
kSuite plans; the API answers on every plan, to a personal token the user makes
in the Manager (Profile → Developer → API tokens, scope "drive"). Plain urllib,
like the AI client: the six calls a mirror needs are not worth a dependency.

The API addresses files by id, not by path. :class:`KDriveFolder` is where a
notebook's relative paths are turned into ids and back, so the mirror in
:mod:`cloud_sync` never sees one.
"""

from __future__ import annotations

import functools
import json
import re
import shutil
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

API = "https://api.infomaniak.com"
TOKEN_URL = "https://manager.infomaniak.com/v3/ng/accounts/token/list"
# The direct upload's own ceiling. A notebook's biggest file is a PDF, nowhere
# near it; the chunked session the API offers beyond it is not worth carrying.
MAX_UPLOAD = 1_000_000_000
_TIMEOUT_S = 60
_RETRIES = 4
# Android's trusted roots, newest home first (an APEX since Android 14). They
# are PEM files under a hash naming OpenSSL no longer reads, so Python's
# default context there trusts nothing.
_ANDROID_CA_DIRS = ("/apex/com.android.conscrypt/cacerts", "/system/etc/security/cacerts")


@functools.cache
def _tls() -> ssl.SSLContext | None:
    for folder in map(Path, _ANDROID_CA_DIRS):
        certs = sorted(folder.glob("*")) if folder.is_dir() else []
        if certs:
            context = ssl.create_default_context()
            pem = "".join(cert.read_text(encoding="ascii", errors="ignore") for cert in certs)
            context.load_verify_locations(cadata=pem)
            return context
    return None  # not Android: the default context finds the system's roots


class KDriveError(Exception):
    def __init__(self, message: str, *, status: int = 0, code: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code


@dataclass(frozen=True)
class RemoteFile:
    id: int
    rel: str
    size: int
    rev: str  # opaque: changes exactly when the content does


def parse_drive_id(text: str) -> int | None:
    """The drive id from a pasted kDrive address, or from the bare number."""
    text = text.strip()
    if text.isdigit():
        return int(text)
    found = re.search(r"/drive/(\d+)", text)
    return int(found.group(1)) if found else None


def _rev(item: dict) -> str:
    # The content hash when the API gives one. A version bump is the fallback:
    # either way, our own upload's response carries the value the next listing
    # will show, so what we just sent never reads as news.
    return str(item.get("hash") or f"{item.get('size')}:{item.get('revised_at') or item.get('last_modified_at')}")


class KDrive:
    """One drive, one token. Every call blocks: run it off the GUI thread."""

    def __init__(self, token: str, drive_id: int, *, sleep=time.sleep):
        self._token = token
        self.drive_id = drive_id
        self._sleep = sleep

    def _open(self, method: str, url: str, *, body: bytes | None = None, kind: str = "") -> object:
        request = urllib.request.Request(url, data=body, method=method)
        request.add_header("Authorization", f"Bearer {self._token}")
        if kind:
            request.add_header("Content-Type", kind)
        for attempt in range(_RETRIES + 1):
            try:
                return urllib.request.urlopen(request, timeout=_TIMEOUT_S, context=_tls())
            except urllib.error.HTTPError as exc:
                if exc.code in (429, 502, 503, 504) and attempt < _RETRIES:
                    wait = exc.headers.get("Retry-After", "")
                    self._sleep(min(60.0, float(wait)) if wait.isdigit() else 2.0 ** attempt)
                    continue
                raise _api_error(exc) from None
            except (TimeoutError, urllib.error.URLError, ConnectionError) as exc:
                if attempt < _RETRIES:
                    self._sleep(2.0 ** attempt)
                    continue
                raise KDriveError(f"Couldn't reach kDrive ({_reason(exc)}).") from None
        raise AssertionError("unreachable")

    def _call(self, method: str, path: str, query: dict | None = None, *, body: bytes | None = None, kind: str = "") -> dict:
        url = f"{API}{path}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        with self._open(method, url, body=body, kind=kind) as response:
            payload = json.loads(response.read() or b"{}")
        if payload.get("result") != "success":
            raise _payload_error(payload, 200)
        return payload

    # ── The six calls ────────────────────────────────────────────────
    def children(self, dir_id: int) -> list[dict]:
        return self._listing(dir_id, depth="child")

    def tree(self, dir_id: int) -> list[dict]:
        """Everything under *dir_id*, files and directories, at any depth."""
        return self._listing(dir_id, depth="unlimited")

    def _listing(self, dir_id: int, *, depth: str) -> list[dict]:
        found: list[dict] = []
        query = {"depth": depth, "limit": 1000, "with": "hash"}
        while True:
            page = self._call("GET", f"/3/drive/{self.drive_id}/files/{dir_id}/files", query)
            found += page.get("data") or []
            if not page.get("has_more") or not page.get("cursor"):
                return found
            query["cursor"] = page["cursor"]

    def make_dir(self, parent_id: int, name: str) -> dict:
        body = json.dumps({"name": name}).encode()
        return self._call(
            "POST", f"/3/drive/{self.drive_id}/files/{parent_id}/directory",
            body=body, kind="application/json",
        )["data"]

    def upload(self, dir_id: int, name: str, source: Path) -> dict:
        """*source* as *name* in *dir_id*, replacing what is there (as a new version)."""
        size = source.stat().st_size
        if size > MAX_UPLOAD:
            raise KDriveError(f"{name} is over 1 GB, too big to send.")
        query = {
            "directory_id": dir_id,
            "file_name": name,
            "total_size": size,
            "conflict": "version",
            "with": "hash",
        }
        body = source.read_bytes()
        return self._call(
            "POST", f"/3/drive/{self.drive_id}/upload", query,
            body=body, kind="application/octet-stream",
        )["data"]

    def download(self, file_id: int, target: Path) -> None:
        url = f"{API}/2/drive/{self.drive_id}/files/{file_id}/download"
        with self._open("GET", url) as response, open(target, "wb") as out:
            shutil.copyfileobj(response, out)

    def trash(self, file_id: int) -> None:
        """Into kDrive's own trash, where it can still be restored for a while."""
        self._call("DELETE", f"/2/drive/{self.drive_id}/files/{file_id}")


def _reason(exc: BaseException) -> str:
    reason = getattr(exc, "reason", None) or exc
    return str(reason)[:120]


def _payload_error(payload: dict, status: int) -> KDriveError:
    error = payload.get("error") if isinstance(payload, dict) else None
    error = error if isinstance(error, dict) else {}
    code = str(error.get("code") or "")
    text = str(error.get("description") or code or "kDrive refused the request.")
    return KDriveError(text, status=status, code=code)


def _api_error(exc: urllib.error.HTTPError) -> KDriveError:
    if exc.code == 401:
        return KDriveError("kDrive didn't accept the token.", status=401, code="not_authorized")
    try:
        payload = json.loads(exc.read() or b"{}")
    except ValueError:
        payload = {}
    found = _payload_error(payload, exc.code)
    if not found.code:
        found = KDriveError(f"kDrive answered {exc.code}.", status=exc.code)
    return found


# ── A notebook's folder on the drive ─────────────────────────────────


class KDriveFolder:
    """One directory on the drive, read and written by relative path."""

    def __init__(self, drive: KDrive, folder_id: int):
        self.drive = drive
        self.folder_id = folder_id
        self._dirs: dict[str, int] = {"": folder_id}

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
        return files

    def _dir_id(self, rel_dir: str) -> int:
        if rel_dir in self._dirs:
            return self._dirs[rel_dir]
        parent, _, name = rel_dir.rpartition("/")
        parent_id = self._dir_id(parent)
        try:
            made = self.drive.make_dir(parent_id, name)
        except KDriveError:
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
        item = self.drive.upload(self._dir_id(rel_dir), name, source)
        return RemoteFile(item["id"], rel, int(item.get("size") or 0), _rev(item))

    def remove(self, entry: RemoteFile) -> None:
        self.drive.trash(entry.id)


def private_space(drive: KDrive) -> dict | None:
    """The user's own folder at the drive's top, where a new notebook goes."""
    return next(
        (item for item in drive.children(1) if item.get("visibility") == "is_private_space"),
        None,
    )


def find_or_make_dir(drive: KDrive, parent_id: int, name: str) -> dict:
    found = next(
        (item for item in drive.children(parent_id)
         if item.get("type") == "dir" and item.get("name") == name),
        None,
    )
    return found if found is not None else drive.make_dir(parent_id, name)
