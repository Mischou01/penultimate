"""MainWindow's side of mirroring the notebook to a cloud drive (kDrive, for now).

The mirror itself is core/cloud_sync_controller; this is the setting-up: a
token and a drive, a folder on it for the notebook, or a notebook brought down
from it. Those few calls block on the network for a moment under a busy cursor;
the rounds after them never do.
"""

from __future__ import annotations

import contextlib
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from ...core import cloud_sync_controller as cloud
from ...core.glass_dialog import (
    glass_choose,
    glass_confirm,
    glass_info,
    glass_text,
    glass_warn,
)
from ...core.preferences import get_pref, set_pref
from ...io.cloud_sync import SyncState
from ...io.kdrive import TOKEN_URL, KDrive, KDriveError, parse_drive_id


@contextlib.contextmanager
def _busy():
    QApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)
    try:
        yield
    finally:
        QApplication.restoreOverrideCursor()


class CloudSyncMixin:
    def _push_cloud_state(self) -> None:
        if self._settings_window is not None:
            self._settings_window.set_cloud_state(
                self._cloud.status(),
                configured=self._cloud.configured,
                running=self._cloud.running,
            )

    def _cloud_account(self) -> tuple[KDrive, dict] | None:
        """The drive and its Penultimate folder, asking for whatever is missing."""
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
        except KDriveError as exc:
            glass_warn(self, "Couldn't connect to kDrive", str(exc))
            if exc.status == 401 and not asked:
                cloud.store_token("")  # so the next try asks again
            return None
        if asked and not self._keep_kdrive_token(token):
            return None
        set_pref("kdrive_drive_id", drive_id)
        return account

    def _keep_kdrive_token(self, token: str) -> bool:
        if cloud.store_token(token):
            return True
        if not glass_confirm(
            self,
            "No keyring here",
            "Keep the token in a private file instead?",
            detail=(
                f"It would sit unencrypted in {cloud.token_file()}, readable only "
                "by you. Anyone with a copy of that file could reach your kDrive."
            ),
            confirm="Keep it in a file",
            destructive=False,
        ):
            return False
        if cloud.store_token(token, allow_file=True):
            return True
        glass_warn(self, "kDrive", f"Couldn't write {cloud.token_file()}.")
        return False

    def _cloud_connect(self) -> None:
        if not self.current_workspace_path:
            return
        self._autosave()
        account = self._cloud_account()
        if account is None:
            return
        drive, parent = account
        uid = cloud.notebook_uid(self.current_workspace_path)
        name = Path(self.current_workspace_path).name or "Notebook"
        try:
            with _busy():
                taken = {
                    item["name"]: item["id"]
                    for item in drive.children(parent["id"])
                    if item.get("type") == "dir"
                }
                folder_id, label = None, name
                # A folder of this name holding this very notebook is where it
                # synced before; any other is someone else's, so pick a new name.
                for n in range(1, 100):
                    label = name if n == 1 else f"{name} {n}"
                    if label not in taken:
                        folder_id = drive.make_dir(parent["id"], label)["id"]
                        break
                    if cloud.remote_notebook_uid(drive, taken[label]) == uid:
                        folder_id = taken[label]
                        break
        except KDriveError as exc:
            glass_warn(self, "Couldn't set up the kDrive folder", str(exc))
            return
        if folder_id is None:
            return
        self._cloud.configure({
            "provider": "kdrive",
            "drive_id": drive.drive_id,
            "folder_id": folder_id,
            "folder_label": f"Penultimate/{label}",
        })

    def _cloud_disconnect(self) -> None:
        label = self._cloud.config.get("folder_label", "kDrive")
        if glass_confirm(
            self,
            "Stop syncing?",
            f"This notebook stops syncing with {label}.",
            detail="Nothing is deleted, here or on the drive.",
            confirm="Stop syncing",
            destructive=False,
        ):
            self._cloud.unlink()

    def _cloud_open(self) -> None:
        account = self._cloud_account()
        if account is None:
            return
        drive, parent = account
        try:
            with _busy():
                folders = [
                    item for item in drive.children(parent["id"]) if item.get("type") == "dir"
                ]
        except KDriveError as exc:
            glass_warn(self, "Couldn't read kDrive", str(exc))
            return
        if not folders:
            glass_info(
                self,
                "Nothing there yet",
                "No notebook is in Penultimate on your kDrive. Connect one from "
                "the computer it is on first.",
            )
            return
        folder = glass_choose(
            self,
            "Open from kDrive",
            "Which notebook?",
            [(item["name"], item) for item in sorted(folders, key=lambda i: i["name"].lower())],
        )
        if folder is None:
            return
        try:
            with _busy():
                uid = cloud.remote_notebook_uid(drive, folder["id"])
        except KDriveError as exc:
            glass_warn(self, "Couldn't read kDrive", str(exc))
            return
        if uid is None:
            glass_warn(self, "Not a notebook", f"“{folder['name']}” has no notebook in it.")
            return
        existing = self._cloud_local_copy(uid)
        if existing is not None:
            self._switch_to_notebook(existing)
            return

        home = Path(self._notebook_dialog_dir(ensure_notebooks_dir=True))
        target = home / folder["name"]
        n = 2
        while target.exists():
            target = home / f"{folder['name']} {n}"
            n += 1
        target.mkdir(parents=True)
        state = SyncState(
            cloud.state_path(uid),
            config={
                "provider": "kdrive",
                "drive_id": drive.drive_id,
                "folder_id": folder["id"],
                "folder_label": f"Penultimate/{folder['name']}",
                "local_path": str(target),
            },
        )
        state.save()
        glass_info(
            self,
            "Downloading",
            f"“{folder['name']}” is coming down from kDrive. It opens once it's here.",
        )

        def arrived(ok: bool) -> None:
            if ok:
                self._switch_to_notebook(str(target))
            else:
                glass_warn(
                    self,
                    "Couldn't download the notebook",
                    SyncState.load(state.path).last_error or "kDrive stopped answering.",
                    detail=f"What did arrive is in {target}.",
                )

        self._cloud.clone(target, state, arrived)

    def _cloud_local_copy(self, uid: str) -> str | None:
        """Where this device already keeps the notebook *uid* in sync, if anywhere."""
        state = SyncState.load(cloud.state_path(uid))
        path = state.config.get("local_path")
        return path if path and Path(path, "workspace.json").is_file() else None
