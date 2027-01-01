"""Infomaniak kDrive, over its REST API.

WebDAV would have been the obvious door, but Infomaniak keeps it for the paid
kSuite plans; the API answers on every plan, to a personal token the user makes
in the Manager (Profile → Developer → API tokens, scope "drive"). Plain urllib,
like the AI client: the six calls a mirror needs are not worth a dependency.

The API addresses files by id, not by path; :class:`drive.DriveFolder` is where
a notebook's relative paths are turned into ids and back.
"""

from __future__ import annotations

import json
import re
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .drive import DriveError, send

API = "https://api.infomaniak.com"
TOKEN_URL = "https://manager.infomaniak.com/v3/ng/accounts/token/list"
# The direct upload's own ceiling. A notebook's biggest file is a PDF, nowhere
# near it; the chunked session the API offers beyond it is not worth carrying.
MAX_UPLOAD = 1_000_000_000


class KDriveError(DriveError):
    pass


def parse_drive_id(text: str) -> int | None:
    """The drive id from a pasted kDrive address, or from the bare number."""
    text = text.strip()
    if text.isdigit():
        return int(text)
    found = re.search(r"/drive/(\d+)", text)
    return int(found.group(1)) if found else None


class KDrive:
    """One drive, one token. Every call blocks: run it off the GUI thread."""

    provider = "kdrive"

    def __init__(self, token: str, drive_id: int, *, sleep=time.sleep):
        self._token = token
        self.drive_id = drive_id
        self._sleep = sleep

    def _open(self, method: str, url: str, *, body: bytes | None = None, kind: str = "") -> object:
        request = urllib.request.Request(url, data=body, method=method)
        request.add_header("Authorization", f"Bearer {self._token}")
        if kind:
            request.add_header("Content-Type", kind)
        return send(request, name="kDrive", error=_api_error, sleep=self._sleep)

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

    def upload(self, dir_id: int, name: str, source: Path, existing: int | None = None) -> dict:
        """*source* as *name* in *dir_id*, replacing what is there (as a new version).

        kDrive finds the file to replace by its name, so *existing* goes unused.
        """
        size = source.stat().st_size
        if size > MAX_UPLOAD:
            raise KDriveError(f"{name} is over 1 GB, too big to send.", status=413)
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


def private_space(drive: KDrive) -> dict | None:
    """The user's own folder at the drive's top, where a new notebook goes."""
    return next(
        (item for item in drive.children(1) if item.get("visibility") == "is_private_space"),
        None,
    )

