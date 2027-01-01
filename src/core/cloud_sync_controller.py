"""Keeping the open notebook mirrored to the cloud: when, on which thread, and
what to tell the user.

Shared by the desktop and phone windows. A round runs on a plain thread — every
call in it blocks on the network — and never more than one at a time; a request
that arrives mid-round is folded into one more round after it. What the round
writes into the folder, the WorkspaceWatcher picks up like any other device's
edits.

When rounds run is the ``cloud_sync_mode`` preference, the same three choices
the phone offers: "auto" (on opening, ``cloud_sync_interval_s`` after the last
round while the window has focus — ``BACKGROUND_FACTOR`` times that while it
hasn't —, at once on coming back when the plain interval has passed, and once
more on the way out), "open" (on opening and on the way out) or "hand". Due
rounds are found by a minute's check against the wall clock rather than a timer
for the whole interval: a Qt timer stands still while the laptop sleeps. In the
first two, an edit goes out ``EDIT_DELAY_S`` after the last one (after
``EDIT_MAX_S`` at the latest, however long the writing goes on) unless a round
took it first; so does anything else that changed the folder, such as a to-do
or an assistant's page. Sync now always runs one. With ``cloud_sync_wifi_only`` the
automatic rounds wait while the connection is metered. Nothing syncs while the
app is closed: the laptop only makes changes while it is open, and the round on
opening brings in the other devices' in seconds.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtNetwork import QNetworkInformation

from ..io import gdrive, kdrive
from ..io.cloud_sync import Report, SyncError, SyncState, scan, sync_once
from ..io.drive import DriveError, DriveFolder, find_or_make_dir
from ..io.gdrive import GDrive
from ..io.kdrive import KDrive
from . import platform_paths
from .preferences import get_pref

LABELS = {"kdrive": "kDrive", "gdrive": "Google Drive"}
MODES = ("auto", "open", "hand")
# The shortest gap between automatic rounds. kDrive allows 60 requests a
# minute per token, shared by every device on it.
MIN_INTERVAL_S = 120
# How long after the last edit it goes out on its own: a run of edits while
# writing is one round, and the phone sees it within a minute.
EDIT_DELAY_S = 30
# …but writing without a pause doesn't hold it back for longer than this, which
# is also how soon an edit whose round failed is tried again.
EDIT_MAX_S = 120
# While the window is in the background, rounds come this many intervals apart;
# coming back brings it up to date at once. The phone's closed app uses the same.
BACKGROUND_FACTOR = 3
CHECK_S = 60


def _network() -> QNetworkInformation | None:
    if QNetworkInformation.instance() is None:
        QNetworkInformation.loadBackendByFeatures(QNetworkInformation.Feature.Metered)
    info = QNetworkInformation.instance()
    return info if info is not None and info.supports(QNetworkInformation.Feature.Metered) else None


def can_tell_metered() -> bool:
    """Whether this computer says when its connection is metered (Wi-Fi only needs it)."""
    return _network() is not None


def metered() -> bool:
    """On a metered connection, such as a phone's hotspot, as far as the system knows."""
    info = _network()
    return info is not None and (
        info.isMetered() or info.transportMedium() == QNetworkInformation.TransportMedium.Cellular
    )


def sync_mode() -> str:
    mode = str(get_pref("cloud_sync_mode"))
    return mode if mode in MODES else "auto"


# ── The tokens ───────────────────────────────────────────────────────
# Kept by the AI keys' store, under their own names. Imported only when wanted:
# with the Studio off the window must not load anything of core.ai.


def keyring_entries() -> dict:
    """The keyring entries sync keeps beside the AI keys, by name.

    kDrive's is its API token; Google Drive's is the refresh token a sign-in
    left, with the OAuth client it was made for in an entry of its own.
    """
    from .ai.providers import Provider

    return {
        "kdrive": Provider(
            "kdrive", "Infomaniak kDrive", "kdrive", kdrive.API,
            key_env="PENULTIMATE_KDRIVE_TOKEN", key_url=kdrive.TOKEN_URL,
        ),
        "gdrive": Provider("gdrive", "Google Drive", "gdrive", gdrive.API),
        "gdrive-client": Provider(
            "gdrive-client", "Google Drive client", "gdrive", gdrive.API,
            key_url=gdrive.CLIENT_URL,
        ),
    }


def saved_token(name: str = "kdrive") -> str:
    from .ai import secrets

    return secrets.get_key(keyring_entries()[name])


def store_token(token: str, *, allow_file: bool = False, name: str = "kdrive") -> bool:
    """False: no keyring, so ask before *allow_file*. An empty token forgets it."""
    from .ai import secrets

    return secrets.set_key(keyring_entries()[name], token, allow_file=allow_file)


def saved_client() -> gdrive.Client | None:
    return gdrive.parse_client(saved_token("gdrive-client"))


def open_drive(config: dict) -> KDrive | GDrive:
    """The drive a notebook's link names, signed in with what the keyring holds."""
    if config.get("provider") == "gdrive":
        client, token = saved_client(), saved_token("gdrive")
        if client is None or not token:
            raise SyncError("Not signed in to Google Drive. Connect again in Settings.")
        return GDrive(client, token)
    token = saved_token()
    if not token:
        raise SyncError("No kDrive token saved. Connect again in Settings.")
    return KDrive(token, int(config["drive_id"]))


def token_file() -> Path:
    from .ai import secrets

    return secrets.key_file()


def state_path(uid: str) -> Path:
    return platform_paths.app_data_dir() / "cloud-sync" / f"{uid}.json"


def notebook_uid(path: Path | str) -> str | None:
    try:
        data = json.loads((Path(path) / "workspace.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    uid = data.get("uid") if isinstance(data, dict) else None
    return uid if isinstance(uid, str) and uid else None


class CloudSync(QObject):
    """The mirror for whichever notebook is open."""

    # The status moved: ask status() / configured.
    changed = Signal()
    # One round ended; the Report, or None when it failed (see status()).
    round_done = Signal(object)
    # A download into a new folder moved on: root, files done, files in all.
    clone_progress = Signal(object, int, int)
    _finished = Signal(object, object, str)  # root, report, error — off-thread
    _progress = Signal(object, int, int)  # root, done, total — off-thread
    _answered = Signal(object, object, object)  # then, result, error — off-thread

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._root: Path | None = None
        self._state: SyncState | None = None
        # Held around _busy and _next, so that a round asked for while the last
        # one is ending is never lost between the two threads.
        self._lock = threading.Lock()
        self._busy = False
        self._next: tuple[Path, SyncState] | None = None
        self._quitting = False
        self._after: dict[Path, object] = {}
        # Runs on the GUI thread before a round, to write what is only on screen yet.
        self.save_first: Callable[[], None] | None = None
        # Runs on the sync thread, before a round first overwrites a local file.
        self.before_overwrite: Callable[[], None] | None = None
        # Runs on the sync thread with a page's bytes a merge settled a clash against.
        self.keep_version: Callable[[bytes], None] | None = None
        self._cloning: dict[Path, tuple[int, int]] = {}
        self._finished.connect(self._on_finished)
        self._progress.connect(self._on_progress)
        self._answered.connect(lambda then, result, error: then(result, error))
        self._timer = QTimer(self)
        self._timer.setInterval(CHECK_S * 1000)
        self._timer.timeout.connect(self._tick)
        # Wall clock: when the last round in this window ended, 0 before one has.
        self._last_round = 0.0
        app = QGuiApplication.instance()
        self._active = app is None or app.applicationState() == Qt.ApplicationState.ApplicationActive
        if app is not None:
            app.applicationStateChanged.connect(self._on_app_state)
        self._edit_pending = False
        self._edit_since = 0.0  # monotonic: the first edit still to go out
        self._edit_timer = QTimer(self)
        self._edit_timer.setSingleShot(True)
        self._edit_timer.timeout.connect(self._after_edit)

    # ── Which notebook ───────────────────────────────────────────────
    def set_workspace(self, path: Path | str | None) -> None:
        self._root = Path(path) if path else None
        self._state = None
        uid = notebook_uid(path) if path else None
        if uid is not None:
            state = SyncState.load(state_path(uid))
            if state.config.get("local_path") == str(self._root):
                self._state = state
        if self.configured:
            self.reschedule()
            if not self.held():
                self._request()
        else:
            self._timer.stop()
        self.changed.emit()

    @property
    def configured(self) -> bool:
        return self._state is not None and bool(self._state.config.get("folder_id"))

    @property
    def provider(self) -> str:
        """Which drive the open notebook syncs with; "" when it doesn't."""
        return self._state.config.get("provider", "kdrive") if self.configured else ""

    @property
    def running(self) -> bool:
        with self._lock:
            return self._busy

    @property
    def error(self) -> str:
        """Why the last round failed; "" once one succeeds."""
        return self._state.last_error if self.configured else ""

    @property
    def last_sync(self) -> float:
        """When the last round finished; 0 when none has yet."""
        return float(self._state.last_sync or 0.0) if self.configured else 0.0

    @property
    def label(self) -> str:
        """The drive as the status line names it: the folder's label or the provider."""
        return (self._state.config.get("folder_label") or LABELS[self.provider]) if self.configured else ""

    @property
    def config(self) -> dict:
        return dict(self._state.config) if self._state is not None else {}

    def configure(self, config: dict) -> None:
        """Start mirroring the open notebook to the folder *config* names."""
        uid = notebook_uid(self._root) if self._root else None
        if uid is None:
            return
        if self._state is not None:
            self._state.retired = True
        state = SyncState(state_path(uid), config={**config, "local_path": str(self._root)})
        state.save()
        self._state = state
        self.reschedule()
        self.sync_now()
        self.changed.emit()

    def link(self, drive_id: int, folder: dict, provider: str = "kdrive") -> None:
        """Mirror the open notebook to *folder*, which already holds it.

        For a copy of the notebook that lost its link: the first round settles
        the two by content, so nothing is downloaded again that is already here.
        """
        self.configure({
            "provider": provider,
            "drive_id": drive_id,
            "folder_id": folder["id"],
            "folder_label": f"Penultimate/{folder['name']}",
        })

    def unlink(self) -> None:
        """Stop mirroring the open notebook. Neither side's files are touched."""
        if self._state is not None:
            self._state.retired = True
            self._state.path.unlink(missing_ok=True)
            shutil.rmtree(self._state.page_bases, ignore_errors=True)
        self._state = None
        self._timer.stop()
        self.changed.emit()

    def clone(self, root: Path, state: SyncState, then) -> None:
        """Fill the empty *root* from the drive, then call ``then(ok)``."""
        self._after[root] = then
        self._cloning[root] = (0, 0)
        threading.Thread(
            target=self._work, args=(root, state, False), name="cloud-clone", daemon=False
        ).start()

    def downloading(self) -> tuple[Path, int, int] | None:
        """The download under way, if any: its folder, files done, files in all."""
        for root, (done, total) in self._cloning.items():
            return root, done, total
        return None

    def ask(self, question, then) -> None:
        """Run the blocking *question* off the GUI thread, then ``then(result, error)`` on it.

        For the setting-up calls, on a phone, where a few seconds' wait on the
        GUI thread is an "app isn't responding" dialog.
        """

        def work() -> None:
            result, error = None, None
            try:
                result = question()
            except DriveError as exc:
                error = exc
            except Exception as exc:  # noqa: BLE001 - said, not raised
                error = DriveError(f"Something went wrong ({exc}).")
            try:
                self._answered.emit(then, result, error)
            except RuntimeError:
                pass  # the window went while we asked

        threading.Thread(target=work, name="cloud-ask", daemon=True).start()

    # ── When ─────────────────────────────────────────────────────────
    def held(self) -> bool:
        """Whether a round that wasn't asked for waits: by hand only, or Wi-Fi only on a metered line."""
        if sync_mode() == "hand":
            return True
        return bool(get_pref("cloud_sync_wifi_only")) and metered()

    def sync_now(self, manual: bool = True) -> None:
        if not self.configured or self._root is None or (not manual and self.held()):
            return
        if self.save_first is not None:
            self.save_first()
        self._request()

    def _request(self) -> None:
        """A round of the open notebook: now, or right after the one running."""
        # It takes every save made before it.
        self._edit_pending = False
        self._edit_timer.stop()
        with self._lock:
            if self._busy:
                self._next = self._root, self._state
                return
        self._start(self._root, self._state)

    def note_edit(self) -> None:
        """Something was edited: it goes out EDIT_DELAY_S after the last edit,
        or EDIT_MAX_S after the first."""
        if not self.configured or sync_mode() == "hand":
            return
        now = time.monotonic()
        if not self._edit_pending:
            self._edit_pending, self._edit_since = True, now
        wait = min(EDIT_DELAY_S, self._edit_since + EDIT_MAX_S - now)
        self._edit_timer.start(max(0, round(wait * 1000)))

    def note_write(self) -> None:
        """The folder was written to, here or by another program. Not an edit
        of its own when one is waiting already: that one's time stands."""
        if not self._edit_pending:
            self.note_edit()

    def _after_edit(self) -> None:
        if not self._edit_pending or not self.configured:
            return
        if sync_mode() != "hand" and self.held():
            self._edit_timer.start(EDIT_DELAY_S * 1000)  # until the line is free again
            return
        if self.save_first is not None:
            self.save_first()
        if self.running or self._local_moved():
            self.sync_now(manual=False)
        else:
            self._edit_pending = False  # what a round of ours wrote here

    def reschedule(self) -> None:
        """Take up the sync preferences."""
        if self.configured and sync_mode() == "auto":
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def interval_s(self, background: bool = False) -> int:
        seconds = max(MIN_INTERVAL_S, int(get_pref("cloud_sync_interval_s")))
        return seconds * BACKGROUND_FACTOR if background else seconds

    def _due(self) -> bool:
        since = time.time() - self._last_round
        # Less than none: the clock was set back, and would hold rounds up until it caught up.
        return since < 0 or since >= self.interval_s(background=not self._active)

    def _tick(self) -> None:
        if self._timer.isActive() and not self.running and self._due():
            self.sync_now(manual=False)

    def _on_app_state(self, state) -> None:
        self._active = state == Qt.ApplicationState.ApplicationActive
        if self._active:
            self._tick()

    def _local_moved(self) -> bool:
        known = self._state.files
        found = scan(self._root)
        return found.keys() != known.keys() or any(
            [known[rel].get("m"), known[rel].get("s")] != list(stamp)
            for rel, stamp in found.items()
        )

    def finish_on_quit(self) -> None:
        """Send what the last save wrote. The thread outlives the window."""
        self._quitting = True
        self._timer.stop()
        self._edit_timer.stop()
        if not self.configured or self._root is None:
            return
        if self.running or (not self.held() and self._local_moved()):
            self._request()

    def stay(self) -> None:
        """The quit was called off: carry on as before."""
        self._quitting = False
        self.reschedule()
        self.changed.emit()

    # ── The round itself ─────────────────────────────────────────────
    def _start(self, root: Path, state: SyncState) -> None:
        with self._lock:
            self._busy = True
        # Not a daemon: a round still running at quit finishes its uploads
        # rather than leaving half a notebook on the drive.
        threading.Thread(
            target=self._work, args=(root, state, True), name="cloud-sync", daemon=False
        ).start()
        self.changed.emit()

    def _work(self, root: Path, state: SyncState, tracked: bool) -> None:
        while True:
            report, error = None, ""
            try:
                report = sync_once(
                    root,
                    DriveFolder(open_drive(state.config), state.config["folder_id"]),
                    state,
                    None if tracked else (lambda done, total: self._tell_progress(root, done, total)),
                    self.before_overwrite,
                    self.keep_version,
                )
            except (SyncError, DriveError) as exc:
                error = str(exc)
            except Exception as exc:  # noqa: BLE001 - the round must never take the app down
                error = f"Sync stopped: {exc}"
            if error:
                state.last_error = error
                try:
                    state.save()
                except OSError:
                    pass
            following = None
            # The outcome is posted inside the lock, so whoever sees no round
            # running can count on it being there.
            with self._lock:
                if tracked:
                    following, self._next = self._next, None
                    self._busy = following is not None
                if not self._quitting:
                    try:
                        self._finished.emit(root, report, error)
                    except RuntimeError:
                        self._busy = False
                        return  # the window went while we worked
            if following is None:
                return
            root, state = following

    def _tell_progress(self, root: Path, done: int, total: int) -> None:
        try:
            self._progress.emit(root, done, total)
        except RuntimeError:
            pass  # the window went while we worked

    def _on_progress(self, root: Path, done: int, total: int) -> None:
        if root in self._cloning:
            self._cloning[root] = (done, total)
            self.clone_progress.emit(root, done, total)

    def _on_finished(self, root: Path, report: Report | None, error: str) -> None:
        if root == self._root:
            self._last_round = time.time()  # the next automatic round counts from this one
            if self.configured and sync_mode() != "hand" and not self.running:
                if report is not None and report.deferred:
                    self.note_edit()
                elif report is None and self._local_moved():
                    self._edit_pending, self._edit_since = True, time.monotonic()
                    self._edit_timer.start(EDIT_MAX_S * 1000)
        self._cloning.pop(root, None)
        then = self._after.pop(root, None)
        if then is not None:
            then(report is not None)
        self.round_done.emit(report)
        self.changed.emit()

    # ── What to say ──────────────────────────────────────────────────
    def status(self) -> str:
        if not self.configured:
            return "Not syncing."
        label = self._state.config.get("folder_label") or LABELS[self.provider]
        if self.running:
            return f"Syncing with {label}…"
        if self._state.last_error:
            return f"Couldn't sync with {label}: {self._state.last_error}"
        if not self._state.last_sync:
            return f"Syncing with {label}."
        when = time.strftime("%H:%M", time.localtime(self._state.last_sync))
        return f"Syncing with {label}. Last synced at {when}."


def connect_account(token: str, drive_id: int) -> tuple[KDrive, dict]:
    """Check *token* against *drive_id*; the drive and its "Penultimate" folder.

    Blocks on the network. Raises DriveError with something sayable.
    """
    drive = KDrive(token, drive_id)
    space = kdrive.private_space(drive) or {"id": 1}
    return drive, find_or_make_dir(drive, space["id"], "Penultimate")


def connect_gdrive(client: gdrive.Client, refresh_token: str) -> tuple[GDrive, dict]:
    """The same for a Google account: its Drive and the "Penultimate" folder on it."""
    drive = GDrive(client, refresh_token)
    return drive, find_or_make_dir(drive, "root", "Penultimate")


def notebook_folder(drive, parent_id, name: str, uid: str | None) -> tuple[int | str, str]:
    """The folder under *parent_id* for the notebook *uid*, and its name.

    One named *name* that already holds this very notebook is where it synced
    before; any other belongs to another notebook, so a new one is made beside
    it as "name 2", "name 3"…
    """
    taken = {
        item["name"]: item["id"] for item in drive.children(parent_id) if item.get("type") == "dir"
    }
    for n in range(1, 100):
        label = name if n == 1 else f"{name} {n}"
        if label not in taken:
            return drive.make_dir(parent_id, label)["id"], label
        if uid is not None and remote_notebook_uid(drive, taken[label]) == uid:
            return taken[label], label
    raise DriveError(f"Too many folders called “{name}” on {LABELS[drive.provider]}.")


def local_copy(uid: str) -> str | None:
    """Where this device already keeps the notebook *uid* in sync, if anywhere.

    Only once one round has finished there: workspace.json is the first file a
    download brings, so a copy whose download stopped part way would otherwise
    open with most of its pages missing — and the first save then drops them
    from every section's page order.
    """
    state = SyncState.load(state_path(uid))
    path = state.config.get("local_path")
    if not (path and state.last_sync and Path(path, "workspace.json").is_file()):
        return None
    return path


def prepare_clone(
    home: Path, drive_id: int, folder: dict, uid: str, provider: str = "kdrive"
) -> tuple[Path, SyncState]:
    """A new empty folder in *home* for the remote notebook *folder*, linked to it.

    A download of it that stopped part way is taken up where it stopped
    rather than started again beside it.
    """
    state = SyncState.load(state_path(uid))
    path = state.config.get("local_path")
    if (
        path
        and not state.last_sync
        and state.config.get("folder_id") == folder["id"]
        and Path(path).is_dir()
    ):
        return Path(path), state
    target = home / folder["name"]
    n = 2
    while target.exists():
        target = home / f"{folder['name']} {n}"
        n += 1
    target.mkdir(parents=True)
    state = SyncState(
        state_path(uid),
        config={
            "provider": provider,
            "drive_id": drive_id,
            "folder_id": folder["id"],
            "folder_label": f"Penultimate/{folder['name']}",
            "local_path": str(target),
        },
    )
    state.save()
    return target, state


def remote_notebooks(drive, parent_id) -> list[dict]:
    """The folders under *parent_id*, by name."""
    return sorted(
        (item for item in drive.children(parent_id) if item.get("type") == "dir"),
        key=lambda item: item["name"].lower(),
    )


def remote_notebook_uid(drive, folder_id) -> str | None:
    """The uid in a remote notebook folder's workspace.json, or None."""
    entry = next(
        (item for item in drive.children(folder_id) if item.get("name") == "workspace.json"),
        None,
    )
    if entry is None:
        return None
    with tempfile.TemporaryDirectory() as scratch:
        drive.download(entry["id"], Path(scratch) / "workspace.json")
        return notebook_uid(scratch)
