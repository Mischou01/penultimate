"""Google Drive, over its REST API (v3).

Google has no personal token to paste. An app signs in as an OAuth client and
the user approves it in their browser, which Google then sends back to a port
on this machine with a code (:class:`SignIn`). What is kept afterwards is a
refresh token; the hour-long access tokens made from it stay in memory.

The scope asked for is ``drive.file``: the app reaches only what it put on the
Drive itself, never the rest of it. That is also why Google asks for no review
of the client, and why one listing of "everything we can see" is the notebooks
and nothing else.

:class:`GDrive` offers the same six calls as :class:`kdrive.KDrive`, over items
of the same shape, so :class:`drive.DriveFolder` serves both.
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import secrets
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .drive import RETRIES, DriveError, send

API = "https://www.googleapis.com"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
# Where a client is made, and where the user can take the app's access away.
CLIENT_URL = "https://console.cloud.google.com/apis/credentials"
ACCESS_URL = "https://myaccount.google.com/connections"
SCOPE = "https://www.googleapis.com/auth/drive.file"
_FOLDER = "application/vnd.google-apps.folder"
_FIELDS = "id,name,parents,mimeType,size,md5Checksum,modifiedTime"
_SIGN_IN_WAIT_S = 300
_PAGE = (
    "<!doctype html><meta charset=utf-8><title>Penultimate</title>"
    "<body style='font-family:sans-serif;text-align:center;margin-top:20vh'>"
    "<h2>{}</h2><p>You can close this tab and go back to Penultimate.</p>"
)

# Refresh token → (access token, good until). Shared by every GDrive made in
# this process, so a sync round does not start by asking for a new one.
_ACCESS: dict[str, tuple[str, float]] = {}


class GDriveError(DriveError):
    pass


@dataclass(frozen=True)
class Client:
    """The OAuth client the app signs in as, made once in the Cloud Console."""

    id: str
    secret: str

    def dumps(self) -> str:
        return json.dumps({"client_id": self.id, "client_secret": self.secret})


def parse_client(text: str) -> Client | None:
    """The client in the Console's "Download JSON" file, or in :meth:`Client.dumps`."""
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    inner = data.get("installed")
    data = inner if isinstance(inner, dict) else data
    found = data.get("client_id"), data.get("client_secret")
    return Client(*found) if all(isinstance(v, str) and v for v in found) else None


def _payload(exc: urllib.error.HTTPError) -> dict:
    try:
        payload = json.loads(exc.read() or b"{}")
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _auth_error(exc: urllib.error.HTTPError) -> GDriveError:
    payload = _payload(exc)
    code = str(payload.get("error") or "")
    if code == "invalid_grant":
        text = "Google no longer accepts this sign-in."
    elif code in ("invalid_client", "unauthorized_client"):
        text = "Google didn't accept the OAuth client."
    else:
        text = str(payload.get("error_description") or code or f"Google answered {exc.code}.")
    return GDriveError(text, status=401 if code == "invalid_grant" else exc.code, code=code)


def _api_error(exc: urllib.error.HTTPError) -> GDriveError:
    error = _payload(exc).get("error")
    error = error if isinstance(error, dict) else {}
    reasons = [item.get("reason") for item in error.get("errors") or [] if isinstance(item, dict)]
    code = str(next(filter(None, reasons), ""))
    if exc.code == 401:
        return GDriveError("Google Drive didn't accept the sign-in.", status=401, code=code)
    text = str(error.get("message") or f"Google Drive answered {exc.code}.")
    return GDriveError(text, status=exc.code, code=code)


def _token_request(fields: dict) -> dict:
    request = urllib.request.Request(
        TOKEN_URL, data=urllib.parse.urlencode(fields).encode(), method="POST"
    )
    request.add_header("Content-Type", "application/x-www-form-urlencoded")
    with send(request, name="Google", error=_auth_error) as response:
        granted = json.loads(response.read() or b"{}")
    if not isinstance(granted, dict) or not granted.get("access_token"):
        raise GDriveError("Google sent no sign-in back.")
    return granted


def _keep_access(refresh_token: str, granted: dict) -> str:
    good_for = float(granted.get("expires_in") or 3600) - 60
    _ACCESS[refresh_token] = (granted["access_token"], time.time() + good_for)
    return granted["access_token"]


# ── Signing in ───────────────────────────────────────────────────────


class SignIn:
    """One sign-in through the user's browser.

    Open :attr:`url` in it, then :meth:`wait` (off the GUI thread) for Google
    to send it back to the port opened here, which lives only that long.
    """

    def __init__(self, client: Client):
        self._client = client
        self._verifier = secrets.token_urlsafe(64)
        self._state = secrets.token_urlsafe(16)
        self._answer: dict | None = None
        self._cancelled = False
        self._server = http.server.HTTPServer(("127.0.0.1", 0), self._handler())
        self._server.timeout = 0.25
        self._redirect = f"http://127.0.0.1:{self._server.server_port}"
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self._verifier.encode()).digest())
        self.url = AUTH_URL + "?" + urllib.parse.urlencode({
            "client_id": client.id,
            "redirect_uri": self._redirect,
            "response_type": "code",
            "scope": SCOPE,
            "state": self._state,
            "code_challenge": challenge.rstrip(b"=").decode(),
            "code_challenge_method": "S256",
            "access_type": "offline",
            # Without it Google hands out a refresh token only the first time.
            "prompt": "consent",
        })

    def _handler(self):
        sign_in = self

        class Handler(http.server.BaseHTTPRequestHandler):
            # A browser opens spare connections it never speaks on; one of
            # those must not hold the real answer up behind it.
            timeout = 2

            def do_GET(self) -> None:  # noqa: N802 (http.server's name)
                query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
                ours = secrets.compare_digest(query.get("state", ""), sign_in._state) and (
                    "code" in query or "error" in query
                )
                if ours:
                    sign_in._answer = query
                signed_in = ours and "code" in query
                body = _PAGE.format("Signed in" if signed_in else "Not signed in").encode()
                self.send_response(200 if ours else 404)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args) -> None:
                pass  # the address carries the code: it goes nowhere near stderr

        return Handler

    def cancel(self) -> None:
        self._cancelled = True

    def wait(self) -> str:
        """The refresh token, once the user has signed in. Blocks until then."""
        deadline = time.monotonic() + _SIGN_IN_WAIT_S
        try:
            while self._answer is None:
                if self._cancelled:
                    raise GDriveError("Sign-in was cancelled.", code="cancelled")
                if time.monotonic() > deadline:
                    raise GDriveError("Nobody signed in within five minutes.", code="timeout")
                self._server.handle_request()
        finally:
            self._server.server_close()
        if "code" not in self._answer:
            raise GDriveError("Google didn't sign you in.", code=self._answer.get("error", ""))
        granted = _token_request({
            "grant_type": "authorization_code",
            "code": self._answer["code"],
            "code_verifier": self._verifier,
            "redirect_uri": self._redirect,
            "client_id": self._client.id,
            "client_secret": self._client.secret,
        })
        refresh_token = granted.get("refresh_token")
        if not refresh_token or SCOPE not in str(granted.get("scope") or SCOPE).split():
            raise GDriveError("Google didn't grant access to Drive. Sign in again and allow it.")
        _keep_access(refresh_token, granted)
        return refresh_token


# ── The Drive ────────────────────────────────────────────────────────


def _item(found: dict) -> dict:
    """A Drive file in the shape :class:`drive.DriveFolder` reads."""
    return {
        "id": found["id"],
        "name": found.get("name", ""),
        "parent_id": (found.get("parents") or [None])[0],
        "type": "dir" if found.get("mimeType") == _FOLDER else "file",
        "size": int(found.get("size") or 0),
        "hash": found.get("md5Checksum"),
        "last_modified_at": found.get("modifiedTime") or "",
    }


class GDrive:
    """One Google account's Drive. Every call blocks: run it off the GUI thread."""

    provider = "gdrive"
    drive_id = 0  # an account has the one Drive: nothing to choose, as kDrive has

    def __init__(self, client: Client, refresh_token: str, *, sleep=time.sleep):
        self._client = client
        self._refresh = refresh_token
        self._sleep = sleep

    def _access(self) -> str:
        token, until = _ACCESS.get(self._refresh, ("", 0.0))
        if time.time() < until:
            return token
        return _keep_access(self._refresh, _token_request({
            "grant_type": "refresh_token",
            "refresh_token": self._refresh,
            "client_id": self._client.id,
            "client_secret": self._client.secret,
        }))

    def _open(self, method: str, url: str, *, body: bytes | None = None, kind: str = ""):
        for attempt in range(RETRIES + 1):
            request = urllib.request.Request(url, data=body, method=method)
            request.add_header("Authorization", f"Bearer {self._access()}")
            if kind:
                request.add_header("Content-Type", kind)
            try:
                return send(request, name="Google Drive", error=_api_error, sleep=self._sleep)
            except GDriveError as exc:
                if exc.status == 401 and attempt == 0:
                    _ACCESS.pop(self._refresh, None)  # withdrawn before its hour was up
                elif exc.status == 403 and "LimitExceeded" in exc.code and attempt < RETRIES:
                    self._sleep(2.0 ** attempt)
                else:
                    raise
        raise AssertionError("unreachable")

    def _call(self, method: str, path: str, query: dict | None = None, *, body: dict | None = None) -> dict:
        url = f"{API}{path}?" + urllib.parse.urlencode({"fields": _FIELDS, **(query or {})})
        data = None if body is None else json.dumps(body).encode()
        with self._open(method, url, body=data, kind="application/json" if body else "") as response:
            return json.loads(response.read() or b"{}")

    def _list(self, q: str) -> list[dict]:
        found: list[dict] = []
        query = {"q": q, "fields": f"nextPageToken,files({_FIELDS})", "pageSize": 1000}
        while True:
            page = self._call("GET", "/drive/v3/files", query)
            found += map(_item, page.get("files") or [])
            if not page.get("nextPageToken"):
                return found
            query["pageToken"] = page["nextPageToken"]

    # ── The six calls ────────────────────────────────────────────────
    def children(self, dir_id: str) -> list[dict]:
        return self._list(f"'{dir_id}' in parents and trashed=false")

    def tree(self, dir_id: str) -> list[dict]:
        """Everything the app has on the Drive; the caller keeps what is under *dir_id*.

        Drive has no listing in depth, but under ``drive.file`` one flat listing
        is our own files and no others. Drive also lets two files in a folder
        share a name, which two devices sending the same new file at once would
        get: the newer stays, the other goes to the trash.
        """
        kept: dict[tuple, dict] = {}
        dirs: list[dict] = []
        for item in self._list("trashed=false"):
            if item["type"] == "dir":
                dirs.append(item)
                continue
            key = (item["parent_id"], item["name"])
            twin = kept.get(key)
            if twin is None:
                kept[key] = item
                continue
            older, newer = sorted((twin, item), key=lambda i: (i["last_modified_at"], i["id"]))
            kept[key] = newer
            self.trash(older["id"])
        return dirs + list(kept.values())

    def make_dir(self, parent_id: str, name: str) -> dict:
        # Found before made: Drive would make a second folder of the same name.
        found = next(
            (item for item in self.children(parent_id)
             if item["type"] == "dir" and item["name"] == name),
            None,
        )
        if found is not None:
            return found
        body = {"name": name, "mimeType": _FOLDER, "parents": [parent_id]}
        return _item(self._call("POST", "/drive/v3/files", body=body))

    def upload(self, dir_id: str, name: str, source: Path, existing: str | None = None) -> dict:
        """*source* as *name* in *dir_id*; over the file *existing*, when there is one."""
        data = source.read_bytes()
        if existing is not None:
            try:
                # Out of the trash too, had another device just deleted it: an
                # edit beats a deletion.
                return self._send_file("PATCH", f"/upload/drive/v3/files/{existing}", {"trashed": False}, data)
            except GDriveError as exc:
                if exc.status != 404:
                    raise  # 404: gone for good, so it is made anew
        return self._send_file("POST", "/upload/drive/v3/files", {"name": name, "parents": [dir_id]}, data)

    def _send_file(self, method: str, path: str, meta: dict, data: bytes) -> dict:
        # A resumable session sent in one piece: the one upload Drive takes at
        # any size, where the single-request kinds are for small files.
        url = f"{API}{path}?" + urllib.parse.urlencode({"uploadType": "resumable", "fields": _FIELDS})
        with self._open(method, url, body=json.dumps(meta).encode(), kind="application/json") as response:
            session = response.headers["Location"]
        with self._open("PUT", session, body=data, kind="application/octet-stream") as response:
            return _item(json.loads(response.read()))

    def download(self, file_id: str, target: Path) -> None:
        url = f"{API}/drive/v3/files/{file_id}?alt=media"
        with self._open("GET", url) as response, open(target, "wb") as out:
            shutil.copyfileobj(response, out)

    def trash(self, file_id: str) -> None:
        """Into Drive's own trash, where it can be restored for thirty days."""
        self._call("PATCH", f"/drive/v3/files/{file_id}", body={"trashed": True})
