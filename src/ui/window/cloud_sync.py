"""MainWindow's side of mirroring the notebook to a cloud drive: kDrive or
Google Drive.

The mirror itself is core/cloud_sync_controller; this is the setting-up: an
account on the drive, a folder on it for the notebook, or a notebook brought
down from it. Those few calls block on the network for a moment under a busy
cursor; the rounds after them never do.
"""

from __future__ import annotations

from ...core import feature_use

import contextlib
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication

from ...core import cloud_sync_controller as cloud
from ...core.glass_dialog import (
    glass_choose,
    glass_confirm,
    glass_info,
    glass_text,
    glass_wait,
    glass_warn,
)
from ...core.preferences import get_pref, set_pref
from ...io import gdrive
from ...io.cloud_sync import SyncState
from ...io.drive import DriveError
from ...io.kdrive import TOKEN_URL, parse_drive_id


@contextlib.contextmanager
def _busy():
    QApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)
    try:
        yield
    finally:
        QApplication.restoreOverrideCursor()


class CloudSyncMixin:
    def _push_cloud_state(self) -> None:
        self._refresh_start_sync()
        if self._settings_window is not None:
            self._settings_window.set_cloud_state(
                self._cloud.status(),
                provider=self._cloud.provider,
                running=self._cloud.running,
                signed_in={name for name in cloud.LABELS if cloud.saved_token(name)},
                interval_s=int(get_pref("cloud_sync_interval_s")),
                mode=cloud.sync_mode(),
                wifi_only=bool(get_pref("cloud_sync_wifi_only")),
                can_tell_metered=cloud.can_tell_metered(),
            )

    def _cloud_account(self, provider: str):
        """The drive and its Penultimate folder, asking for whatever is missing."""
        return self._gdrive_account() if provider == "gdrive" else self._kdrive_account()

    def _kdrive_account(self):
        token = cloud.saved_token()
        drive_id = int(get_pref("kdrive_drive_id") or 0)
        asked = False
        if not token:
            token = glass_text(
                self,
                "Connect kDrive",
                "Paste an API token from the Infomaniak Manager.",
                detail=(
                    f"Make one at {TOKEN_URL} (Profile → Developer → API tokens), "
                    "with the “drive” scope. It is kept in your system keyring."
                ),
                placeholder="API token",
                confirm="Next",
                secret=True,
            )
            if not token:
                return None
            asked = True
        if not drive_id or asked:
            answer = glass_text(
                self,
                "Which kDrive?",
                "Paste your kDrive’s address from the browser, or just its number.",
                value=str(drive_id or ""),
                placeholder="https://ksuite.infomaniak.com/…/drive/123456/…",
                confirm="Connect",
            )
            drive_id = parse_drive_id(answer or "") or 0
            if not drive_id:
                if answer:
                    glass_warn(self, "kDrive", "That doesn't look like a kDrive address.")
                return None
        try:
            with _busy():
                account = cloud.connect_account(token, drive_id)
        except DriveError as exc:
            glass_warn(self, "Couldn't connect to kDrive", str(exc))
            if exc.status == 401 and not asked:
                cloud.store_token("")  # so the next try asks again
            return None
        if asked and not self._keep_tokens("kdrive", {"kdrive": token}):
            return None
        set_pref("kdrive_drive_id", drive_id)
        return account

    def _gdrive_account(self):
        client = self._gdrive_client()
        if client is None:
            return None
        token = cloud.saved_token("gdrive")
        if not token:
            token = self._gdrive_sign_in(client)
            # Kept before the Drive is first asked anything: a Drive API not
            # yet switched on for the client should not cost a second sign-in.
            entries = {"gdrive-client": client.dumps(), "gdrive": token}
            if not token or not self._keep_tokens("gdrive", entries):
                return None
        try:
            with _busy():
                return cloud.connect_gdrive(client, token)
        except DriveError as exc:
            glass_warn(self, "Couldn't connect to Google Drive", str(exc))
            self._forget_refused_gdrive(exc)
            return None

    def _forget_refused_gdrive(self, exc: DriveError) -> None:
        """Drop what Google turned down, so the next try asks for it again."""
        if exc.code in ("invalid_client", "unauthorized_client"):
            cloud.store_token("", name="gdrive-client")
            cloud.store_token("", name="gdrive")
        elif exc.status == 401:
            cloud.store_token("", name="gdrive")

    def _gdrive_client(self) -> gdrive.Client | None:
        client = cloud.saved_client()
        if client is not None:
            return client
        answer = glass_text(
            self,
            "Connect Google Drive",
            "Paste an OAuth client ID from the Google Cloud Console.",
            detail=(
                f"Make one at {gdrive.CLIENT_URL}: switch on the Google Drive API, "
                "then Create credentials → OAuth client ID → Desktop app. The "
                "contents of its “Download JSON” file work here too."
            ),
            placeholder="Client ID",
            confirm="Next",
        )
        if not answer:
            return None
        client = gdrive.parse_client(answer)
        if client is not None:
            return client
        secret = glass_text(
            self,
            "Connect Google Drive",
            "Now the client secret shown beside it.",
            detail="Both are kept in your system keyring.",
            placeholder="Client secret",
            confirm="Sign in",
            secret=True,
        )
        return gdrive.Client(answer, secret) if secret else None

    def _gdrive_sign_in(self, client: gdrive.Client) -> str | None:
        """Send the user to Google in their browser; the refresh token it leaves."""
        try:
            sign_in = gdrive.SignIn(client)
        except OSError as exc:
            glass_warn(self, "Couldn't start the sign-in", str(exc))
            return None
        answer: dict = {}

        def start(done) -> None:
            def answered(token, error) -> None:
                answer.update(token=token, error=error)
                done()

            QDesktopServices.openUrl(QUrl(sign_in.url))
            self._cloud.ask(sign_in.wait, answered)

        if not glass_wait(
            self,
            "Sign in to Google",
            "Finish in the browser that just opened, then come back here.",
            detail=(
                "Penultimate asks only for the files it puts on your Drive "
                "itself. It can't see anything else there."
            ),
            start=start,
        ):
            sign_in.cancel()
            return None
        error = answer.get("error")
        if error is not None:
            glass_warn(self, "Couldn't sign in to Google", str(error))
            self._forget_refused_gdrive(error)
            return None
        return answer.get("token")

    def _keep_tokens(self, provider: str, entries: dict[str, str]) -> bool:
        if all(cloud.store_token(value, name=name) for name, value in entries.items()):
            return True
        label = cloud.LABELS[provider]
        if not glass_confirm(
            self,
            "No keyring here",
            f"Keep the {label} sign-in in a private file instead?",
            detail=(
                f"It would sit unencrypted in {cloud.token_file()}, readable only "
                f"by you. Anyone with a copy of that file could reach your {label}."
            ),
            confirm="Keep it in a file",
            destructive=False,
        ):
            return False
        if all(cloud.store_token(value, allow_file=True, name=name) for name, value in entries.items()):
            return True
        glass_warn(self, label, f"Couldn't write {cloud.token_file()}.")
        return False

    def _cloud_connect(self, provider: str = "kdrive") -> None:
        feature_use.mark("sync")
        if not self.current_workspace_path:
            return
        self._autosave()
        account = self._cloud_account(provider)
        if account is None:
            return
        drive, parent = account
        uid = cloud.notebook_uid(self.current_workspace_path)
        name = Path(self.current_workspace_path).name or "Notebook"
        try:
            with _busy():
                folder_id, label = cloud.notebook_folder(drive, parent["id"], name, uid)
        except DriveError as exc:
            glass_warn(self, f"Couldn't set up the {cloud.LABELS[provider]} folder", str(exc))
            return
        self._cloud.configure({
            "provider": provider,
            "drive_id": drive.drive_id,
            "folder_id": folder_id,
            "folder_label": f"Penultimate/{label}",
        })

    def _cloud_disconnect(self) -> None:
        label = self._cloud.config.get("folder_label", "the drive")
        if glass_confirm(
            self,
            "Stop syncing?",
            f"This notebook stops syncing with {label}.",
            detail="Nothing is deleted, here or on the drive.",
            confirm="Stop syncing",
            destructive=False,
        ):
            self._cloud.unlink()

    def _cloud_interval(self, seconds: int) -> None:
        set_pref("cloud_sync_interval_s", seconds)
        self._cloud.reschedule()

    def _cloud_mode(self, mode: str) -> None:
        set_pref("cloud_sync_mode", mode)
        self._cloud.reschedule()
        self._push_cloud_state()

    def _cloud_wifi_only(self, on: bool) -> None:
        set_pref("cloud_sync_wifi_only", on)

    def _cloud_forget(self, provider: str = "kdrive") -> None:
        if provider == "gdrive":
            title, confirm = "Sign out of Google Drive?", "Sign out"
            detail = (
                "This only signs this computer out. To cut off every device, "
                f"remove Penultimate at {gdrive.ACCESS_URL}."
            )
        else:
            title, confirm = "Forget the kDrive token?", "Forget"
            detail = (
                "This only removes it from this computer. To cut off every "
                "device, revoke it in the Infomaniak Manager."
            )
        if glass_confirm(
            self,
            title,
            "Notebooks stop syncing until you connect again. Nothing is deleted.",
            detail=detail,
            confirm=confirm,
            destructive=False,
        ):
            cloud.store_token("", name=provider)
            self._push_cloud_state()

    def _cloud_open(self, provider: str = "kdrive") -> None:
        name = cloud.LABELS[provider]
        account = self._cloud_account(provider)
        if account is None:
            return
        drive, parent = account
        try:
            with _busy():
                folders = cloud.remote_notebooks(drive, parent["id"])
        except DriveError as exc:
            glass_warn(self, f"Couldn't read {name}", str(exc))
            return
        if not folders:
            glass_info(
                self,
                "Nothing there yet",
                f"No notebook is in Penultimate on your {name}. Connect one from "
                "the computer it is on first.",
            )
            return
        folder = glass_choose(
            self,
            f"Open from {name}",
            "Which notebook?",
            [(item["name"], item) for item in folders],
        )
        if folder is None:
            return
        try:
            with _busy():
                uid = cloud.remote_notebook_uid(drive, folder["id"])
        except DriveError as exc:
            glass_warn(self, f"Couldn't read {name}", str(exc))
            return
        if uid is None:
            glass_warn(self, "Not a notebook", f"“{folder['name']}” has no notebook in it.")
            return
        if (
            not self._cloud.configured
            and self.current_workspace_path
            and uid == cloud.notebook_uid(self.current_workspace_path)
        ):
            # Already open here, only not linked: sync this copy, don't fetch another.
            self._cloud.link(drive.drive_id, folder, provider)
            return
        existing = cloud.local_copy(uid)
        if existing is not None:
            self._switch_to_notebook(existing)
            return
        home = Path(self._notebook_dialog_dir(ensure_notebooks_dir=True))
        target, state = cloud.prepare_clone(home, drive.drive_id, folder, uid, provider)
        glass_info(
            self,
            "Downloading",
            f"“{folder['name']}” is coming down from {name}. It opens once it's here.",
        )

        def arrived(ok: bool) -> None:
            if ok:
                self._switch_to_notebook(str(target))
            else:
                glass_warn(
                    self,
                    "Couldn't download the notebook",
                    SyncState.load(state.path).last_error or f"{name} stopped answering.",
                    detail=f"What did arrive is in {target}.",
                )

        self._cloud.clone(target, state, arrived)
