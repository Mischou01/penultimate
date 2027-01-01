"""Mirroring a notebook folder to a cloud drive, the app being its own sync client.

The folder stays the notebook. Everything the app already does about a synced
folder — the write guard, conflict copies in the History panel, merged
``workspace.json`` and ``section.json``, assets arriving after their page — is
about files appearing on disk, and none of it cares who put them there. So this
module is a sync client and nothing more: it brings the remote's changes into
the folder and sends the folder's changes out, and the watcher takes it from
there exactly as it would from Syncthing.

What it adds is a memory of the last time both sides agreed — per file, the
digest and stamp it had here and the revision it had there. That is what makes
"changed" mean something on each side, and what tells a deletion from a file
that has not arrived yet. With no memory (a first sync, or a lost state file)
nothing is ever deleted: both sides' files are kept, and where they disagree
the remote one is set aside as a conflict copy.

A page changed on both sides is merged item by item (src/io/page_merge) over
the copy both last agreed on, which the state keeps beside itself; only a real
clash, the same item changed differently, still makes a conflict copy.

No Qt here; :mod:`..core.cloud_sync_controller` runs this on a worker thread.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

from . import agenda, calendars, sync
from .page_merge import merge_page
from .history import HISTORY_DIR_NAME
from .drive import DriveError, Moved, RemoteFile

STATE_VERSION = 1
_WORKSPACE = "workspace.json"
_SECTION = "section.json"
_TEMP_SUFFIX = ".penultimate-dl"
# Sync-client litter and this device's own past: nothing another device wants.
_SKIP_NAMES = {".stfolder", ".stignore", ".stversions", ".DS_Store", "Thumbs.db", "desktop.ini"}


# Answers about one file rather than the drive: the others still go.
_ONE_FILE = {400, 404, 409, 413, 422}
_REFUSALS = 5  # this many in one round are about the drive after all


class SyncError(Exception):
    """Something that stops a sync before it touches anything."""


class Remote(Protocol):
    def listing(self) -> dict[str, RemoteFile]: ...
    def fetch(self, entry: RemoteFile, target: Path) -> None: ...
    def put(self, rel: str, source: Path) -> RemoteFile: ...
    def remove(self, entry: RemoteFile) -> None: ...


@dataclass
class Report:
    uploaded: int = 0
    downloaded: int = 0
    deleted_here: int = 0
    deleted_there: int = 0
    conflicts: int = 0
    # Pages changed on both sides whose edits were folded together here.
    merged: int = 0
    # Files left for the next round: changed under us mid-sync, or refused.
    deferred: list[str] = field(default_factory=list)
    # Merged pages where a clash went against a side, whose page was kept in history.
    overruled: list[str] = field(default_factory=list)

    @property
    def moved(self) -> int:
        return self.uploaded + self.downloaded + self.deleted_here + self.deleted_there


def skipped(rel: str) -> bool:
    parts = rel.split("/")
    name = parts[-1]
    return (
        parts[0] == HISTORY_DIR_NAME
        or name in _SKIP_NAMES
        or name.endswith((".tmp", _TEMP_SUFFIX))
    )


def scan(root: Path) -> dict[str, tuple[int, int]]:
    """Every file in the notebook folder worth sending: relative path → stamp."""
    found: dict[str, tuple[int, int]] = {}
    for directory, dirs, files in os.walk(root):
        rel_dir = Path(directory).relative_to(root).as_posix()
        if rel_dir == HISTORY_DIR_NAME:
            dirs[:] = []
            continue
        for name in files:
            rel = name if rel_dir == "." else f"{rel_dir}/{name}"
            if skipped(rel):
                continue
            stamp = sync.file_stamp(Path(directory) / name)
            if stamp is not None:
                found[rel] = stamp
    return found


def digest(path: Path) -> str | None:
    hasher = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                hasher.update(block)
    except OSError:
        return None
    return hasher.hexdigest()


# ── What both sides last agreed on ───────────────────────────────────


@dataclass
class SyncState:
    """Where a notebook syncs to, and the last state both sides agreed on.

    Per device, never in the notebook folder: it describes this copy of the
    folder, and a copy of it on another device would be describing the wrong one.
    """

    path: Path
    config: dict = field(default_factory=dict)
    files: dict[str, dict] = field(default_factory=dict)
    # The last agreed text of each workspace.json/section.json: the base the
    # three-way merge needs when both sides changed one.
    bases: dict[str, str] = field(default_factory=dict)
    # Uploads that went out without being agreed on: the file was saved again
    # on its way, or the answer never came back. ``{"d": digest, "r": rev}`` of
    # what was sent, so that finding it in the cloud next round reads as our
    # own earlier save and not as another device's edit.
    sent: dict[str, dict] = field(default_factory=dict)
    last_sync: float = 0.0
    last_error: str = ""
    # The link was taken back or replaced: a round still running on it stops,
    # and must not write it to disk again.
    retired: bool = False

    @classmethod
    def load(cls, path: Path) -> SyncState:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls(path)
        if not isinstance(data, dict) or data.get("version") != STATE_VERSION:
            return cls(path)
        return cls(
            path,
            config=dict(data.get("config") or {}),
            files=dict(data.get("files") or {}),
            bases=dict(data.get("bases") or {}),
            sent=dict(data.get("sent") or {}),
            last_sync=float(data.get("last_sync") or 0.0),
            last_error=str(data.get("last_error") or ""),
        )

    def save(self) -> None:
        if self.retired:
            return
        payload = {
            "version": STATE_VERSION,
            "config": self.config,
            "files": self.files,
            "bases": self.bases,
            "sent": self.sent,
            "last_sync": self.last_sync,
            "last_error": self.last_error,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp, self.path)

    def forget_files(self) -> None:
        self.files.clear()
        self.bases.clear()
        self.sent.clear()
        self.prune_page_bases()

    @property
    def page_bases(self) -> Path:
        """Where the last agreed copy of each page is kept, named by its digest.

        Files rather than ``bases``: pages are too big to rewrite into this
        state on every save of it.
        """
        return self.path.with_name(self.path.stem + ".bases")

    def keep_page_base(self, rel: str, path: Path) -> None:
        name = self.files[rel]["d"]
        target = self.page_bases / name
        if name and not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            temp = target.with_name(name + ".tmp")
            temp.write_bytes(path.read_bytes())
            os.replace(temp, target)

    def page_base(self, rel: str) -> dict | None:
        entry = self.files.get(rel)
        return _read_json(self.page_bases / entry["d"]) if entry and entry.get("d") else None

    def prune_page_bases(self) -> None:
        """Drop the copies no page is at any more."""
        wanted = {entry.get("d") for rel, entry in self.files.items() if _is_page(rel)}
        try:
            found = list(self.page_bases.iterdir())
        except OSError:
            return
        for path in found:
            if path.name not in wanted:
                path.unlink(missing_ok=True)


# ── One round ────────────────────────────────────────────────────────


def _is_metadata(rel: str) -> bool:
    name = rel.rsplit("/", 1)[-1]
    return rel == _WORKSPACE or (name == _SECTION and "/" in rel)


_MERGES = {agenda.FILE_NAME: agenda.merge, calendars.FILE_NAME: calendars.merge}


def _is_merged(rel: str) -> bool:
    """The JSON files whose edits on two devices are merged, not picked between."""
    return _is_metadata(rel) or rel in _MERGES


def _is_page(rel: str) -> bool:
    name = rel.rsplit("/", 1)[-1]
    return name.endswith(".page") and not sync.is_conflict_name(name)


def _read_bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def _parse_json(raw: bytes | None) -> dict | None:
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _read_json(path: Path) -> dict | None:
    return _parse_json(_read_bytes(path))


def _conflict_name(rel: str) -> str:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base = rel[: -len(".page")]
    return f"{base}{sync.CONFLICT_MARKER}{stamp}.page"


class _Round:
    def __init__(
        self,
        root: Path,
        remote: Remote,
        state: SyncState,
        before_overwrite: Callable[[], None] | None = None,
        keep_version: Callable[[bytes], None] | None = None,
    ):
        self.root = root
        self._before_overwrite = before_overwrite
        self._keep_version = keep_version
        self.remote = remote
        self.state = state
        self.report = Report()
        self.local = scan(root)
        self._digests: dict[str, str | None] = {}

    # Local side helpers
    def local_digest(self, rel: str) -> str | None:
        if rel not in self._digests:
            base = self.state.files.get(rel)
            stamp = self.local.get(rel)
            if base is not None and stamp is not None and [base.get("m"), base.get("s")] == list(stamp):
                self._digests[rel] = base.get("d")
            else:
                self._digests[rel] = digest(self.root / rel)
        return self._digests[rel]

    def _replacing(self, rel: str) -> None:
        """Called before this round first replaces or removes a local file, so
        what is about to go can be kept somewhere. Once per round: the hook
        captures the whole notebook as it sits on disk."""
        hook, self._before_overwrite = self._before_overwrite, None
        if hook is not None and (self.root / rel).exists():
            try:
                hook()
            except Exception:  # noqa: BLE001 - a failed backup must not stop the sync
                pass

    def _keep(self, raw: bytes) -> None:
        if self._keep_version is None:
            return
        try:
            self._keep_version(raw)
        except Exception:  # noqa: BLE001 - a failed backup must not stop the sync
            pass

    def _unmoved(self, rel: str) -> bool:
        """The local file is still as this round found it (or still absent)."""
        return sync.file_stamp(self.root / rel) == self.local.get(rel)

    def _temp(self, rel: str) -> Path:
        target = self.root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        return target.with_name(f".{target.name}{_TEMP_SUFFIX}")

    def _record(self, rel: str, entry: RemoteFile, path: Path | None = None) -> None:
        path = path or self.root / rel
        stamp = sync.file_stamp(path)
        if stamp is None:
            return
        self.state.files[rel] = {
            "d": digest(path), "m": stamp[0], "s": stamp[1], "id": entry.id, "r": entry.rev,
        }
        if _is_merged(rel):
            try:
                self.state.bases[rel] = path.read_text(encoding="utf-8")
            except OSError:
                self.state.bases.pop(rel, None)
        elif _is_page(rel):
            try:
                self.state.keep_page_base(rel, path)
            except OSError:
                pass  # without it the next clash is a conflict copy, as before

    def _forget(self, rel: str) -> None:
        self.state.files.pop(rel, None)
        self.state.bases.pop(rel, None)
        self.state.sent.pop(rel, None)

    # The moves
    def upload(self, rel: str) -> RemoteFile | None:
        before = self.local.get(rel)
        earlier = self.state.sent.get(rel)
        sent = self.state.sent[rel] = {"d": digest(self.root / rel), "r": None}
        try:
            entry = self.remote.put(rel, self.root / rel)
        except (Moved, FileNotFoundError):
            # Changed there, or renamed or deleted here, since this round
            # looked: nothing was sent, and the next round sees both.
            if earlier is None:
                self.state.sent.pop(rel, None)
            else:
                self.state.sent[rel] = earlier
            self.report.deferred.append(rel)
            return None
        if sync.file_stamp(self.root / rel) != before:
            # Saved again while it was on its way: the next round sends it.
            sent["r"] = entry.rev
            self.report.deferred.append(rel)
            return None
        self.state.sent.pop(rel, None)
        self._record(rel, entry)
        self.report.uploaded += 1
        return entry

    def fetch_temp(self, rel: str, entry: RemoteFile) -> Path:
        temp = self._temp(rel)
        self.remote.fetch(entry, temp)
        return temp

    def land(self, rel: str, temp: Path, entry: RemoteFile) -> None:
        """Put a fetched file in place, unless the app wrote it meanwhile."""
        if not self._unmoved(rel):
            temp.unlink(missing_ok=True)
            self.report.deferred.append(rel)
            return
        self._replacing(rel)
        os.replace(temp, self.root / rel)
        self._record(rel, entry)
        self.report.downloaded += 1

    def download(self, rel: str, entry: RemoteFile) -> None:
        temp = self.fetch_temp(rel, entry)
        base = self.state.files.get(rel)
        if base is not None and rel in self.local and digest(temp) == self.local_digest(rel):
            # Only the remote's revision moved (our own upload, reported
            # differently by the listing): nothing to write.
            temp.unlink(missing_ok=True)
            base["r"], base["id"] = entry.rev, entry.id
            return
        self.land(rel, temp, entry)

    def delete_here(self, rel: str) -> None:
        if not self._unmoved(rel):
            self.report.deferred.append(rel)
            return
        path = self.root / rel
        self._replacing(rel)
        path.unlink(missing_ok=True)
        parent = path.parent
        while parent != self.root:
            try:
                parent.rmdir()  # only ever succeeds on an empty directory
            except OSError:
                break
            parent = parent.parent
        self._forget(rel)
        self.report.deleted_here += 1

    def delete_there(self, rel: str, entry: RemoteFile) -> None:
        try:
            self.remote.remove(entry)
        except Moved:
            self.report.deferred.append(rel)  # an edit there beats a deletion here
            return
        self._forget(rel)
        self.report.deleted_there += 1

    def _put_merged(self, rel: str, temp: Path) -> bool:
        """Put a merge of both sides in place and send it, unless the app wrote the file meanwhile."""
        if not self._unmoved(rel):
            temp.unlink(missing_ok=True)
            self.report.deferred.append(rel)
            return False
        self._replacing(rel)
        os.replace(temp, self.root / rel)
        self.local[rel] = sync.file_stamp(self.root / rel)
        self._digests.pop(rel, None)
        self.upload(rel)
        return True

    def sent_by_us(self, rel: str, entry: RemoteFile, fetched: Path | None = None) -> bool:
        """What the cloud holds is an upload of ours that was never recorded."""
        sent = self.state.sent.get(rel)
        if not sent:
            return False
        if sent.get("r") is not None and sent["r"] == entry.rev:
            return True
        return fetched is not None and sent.get("d") is not None and sent["d"] == digest(fetched)

    def both_changed(self, rel: str, entry: RemoteFile) -> None:
        temp = self.fetch_temp(rel, entry)
        if digest(temp) == self.local_digest(rel):
            temp.unlink(missing_ok=True)
            self._record(rel, entry)
            return
        if self.sent_by_us(rel, entry, temp):
            temp.unlink(missing_ok=True)
            self.upload(rel)
            return
        if _is_merged(rel):
            base_text = self.state.bases.get(rel)
            base = json.loads(base_text) if base_text else None
            ours, theirs = _read_json(self.root / rel), _read_json(temp)
            if ours is None or theirs is None:
                # Unreadable on one side: the readable one stands.
                if ours is None and theirs is not None:
                    self.land(rel, temp, entry)
                else:
                    temp.unlink(missing_ok=True)
                    self.upload(rel)
                return
            merge = _MERGES.get(rel, sync.merge_metadata)
            merged = merge(base, ours, theirs)
            temp.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
            self._put_merged(rel, temp)
            return
        if _is_page(rel):
            base = self.state.page_base(rel)
            ours_raw, theirs_raw = _read_bytes(self.root / rel), _read_bytes(temp)
            ours, theirs = _parse_json(ours_raw), _parse_json(theirs_raw)
            merged = merge_page(base, ours, theirs) if base and ours and theirs else None
            if merged is not None:
                # Written as the app writes a page (file_io.save_page).
                temp.write_bytes(json.dumps(merged.page, separators=(",", ":")).encode("utf-8"))
                if self._put_merged(rel, temp):
                    self.report.merged += 1
                    # A clash settled against a side: that side's page stays in history.
                    for side, raw in (("ours", ours_raw), ("theirs", theirs_raw)):
                        if side in merged.overruled and raw is not None:
                            self._keep(raw)
                            self.report.overruled.append(rel)
                return
            # Ours keeps the name; theirs becomes a conflict copy, decided in
            # the page's History panel like any other.
            copy = _conflict_name(rel)
            os.replace(temp, self.root / copy)
            self.local[copy] = sync.file_stamp(self.root / copy)
            self.upload(copy)
            self.upload(rel)
            self.report.conflicts += 1
            return
        # Assets are named by their content, so two of one name agree; the
        # rest (search index, trash records, templates) are ours to win.
        temp.unlink(missing_ok=True)
        if rel.startswith("assets/"):
            self._record(rel, entry)
        else:
            self.upload(rel)


def _check_identity(round_: _Round, remote_files: dict[str, RemoteFile]) -> None:
    """Refuse to mix two different notebooks, or to read an outage as deletions."""
    entry = remote_files.get(_WORKSPACE)
    if _WORKSPACE not in round_.local:
        if not round_.local and not round_.state.files and entry is not None:
            return  # an empty folder being filled from the cloud
        raise SyncError("The notebook folder has no workspace.json — is it still there?")
    if entry is None:
        if round_.state.files.get(_WORKSPACE):
            raise SyncError("The notebook is gone from the cloud folder. Nothing was deleted here.")
        return
    if _WORKSPACE in round_.state.files:
        _check_mass_deletion(round_, remote_files)
        return
    temp = round_.fetch_temp(_WORKSPACE, entry)
    try:
        theirs = (_read_json(temp) or {}).get("uid")
    finally:
        temp.unlink(missing_ok=True)
    ours = (_read_json(round_.root / _WORKSPACE) or {}).get("uid")
    if theirs and ours and theirs != ours:
        raise SyncError("The cloud folder holds a different notebook.")


def _check_mass_deletion(round_: _Round, remote_files: dict[str, RemoteFile]) -> None:
    """Most of the notebook gone from one side at once is an outage or a
    half-answered listing far more often than a person's doing."""
    known = [rel for rel in round_.state.files if not skipped(rel)]
    limit = max(10, len(known) // 2)
    if sum(rel not in remote_files for rel in known) > limit:
        raise SyncError(
            "Most of the notebook seems to be missing from the cloud folder, so "
            "nothing was deleted here. Check the folder on the drive."
        )
    if sum(rel not in round_.local for rel in known) > limit:
        raise SyncError(
            "Most of the notebook seems to be missing from this folder, so "
            "nothing was deleted in the cloud."
        )


def sync_once(
    root: Path,
    remote: Remote,
    state: SyncState,
    progress: Callable[[int, int], None] | None = None,
    before_overwrite: Callable[[], None] | None = None,
    keep_version: Callable[[bytes], None] | None = None,
) -> Report:
    """Bring *root* and *remote* level. Saves *state* as it goes.

    *progress* hears ``(done, total)`` after each file. *before_overwrite* is
    called once, just before the first local file is replaced or removed.

    A file the drive refuses doesn't hold up the others; the refusal is raised
    once they are through.
    """
    root = Path(root)
    round_ = _Round(root, remote, state, before_overwrite, keep_version)
    remote_files = remote.listing()
    _check_identity(round_, remote_files)

    # workspace.json and the section.json files first: a page should not land
    # before the section that lists it.
    order = sorted(
        set(round_.local) | set(remote_files) | set(state.files),
        key=lambda rel: (not _is_metadata(rel), rel),
    )
    refused: list[DriveError] = []
    try:
        for count, rel in enumerate(order, 1):
            if state.retired:
                return round_.report
            if skipped(rel):
                continue
            try:
                _settle(round_, rel, remote_files.get(rel))
            except DriveError as exc:
                if exc.status not in _ONE_FILE or len(refused) >= _REFUSALS:
                    raise
                round_.report.deferred.append(rel)
                # 404: gone since the listing, which the next one will show.
                if exc.status != 404:
                    refused.append(DriveError(f"{rel}: {exc}", status=exc.status, code=exc.code))
            if count % 25 == 0:
                state.save()
            if progress is not None:
                progress(count, len(order))
    finally:
        state.save()
    if refused:
        raise refused[0]
    state.prune_page_bases()
    state.last_sync = time.time()
    state.last_error = ""
    state.save()
    return round_.report


def _settle(r: _Round, rel: str, there: RemoteFile | None) -> None:
    base = r.state.files.get(rel)
    here = rel in r.local
    if not here and there is None:
        r._forget(rel)
        return

    local_changed = here and (base is None or r.local_digest(rel) != base.get("d"))
    remote_changed = there is not None and (base is None or there.rev != base.get("r"))
    if here and remote_changed and r.sent_by_us(rel, there):
        # Our own save, sent while a newer one was being written: the cloud is
        # behind us, not ahead.
        local_changed, remote_changed = True, False

    if here and there is not None:
        if local_changed and remote_changed:
            r.both_changed(rel, there)
        elif local_changed:
            r.upload(rel)
        elif remote_changed:
            r.download(rel, there)
        elif base is not None and [base.get("m"), base.get("s")] != list(r.local[rel]):
            r._record(rel, there)  # touched, not changed
        elif base is not None and _is_page(rel) and not (r.state.page_bases / base.get("d", "")).is_file():
            # Agreed on before page bases were kept: the next clash can merge.
            try:
                r.state.keep_page_base(rel, r.root / rel)
            except OSError:
                pass
        return

    if here:
        if base is None or local_changed:
            r.upload(rel)  # new here, or edited here after being deleted there
        else:
            r.delete_here(rel)
        return

    if base is None or remote_changed:
        r.download(rel, there)  # new there, or edited there after being deleted here
    else:
        r.delete_there(rel, there)
