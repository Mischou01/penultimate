"""Who is connected over MCP right now, and when they last touched anything.

The server is a separate program, started by whichever client wants it, with
no channel back to a running app — so presence is left on disk instead. Each
server writes one small file while it lives and rewrites it on every call; the
app reads the directory and asks the operating system which of those processes
are still there. Beside them sits one file nobody owns, holding the last time
anything was asked of the notebook at all — that outlives the servers, because
the question it answers does.

The files go in the session's runtime directory, not the workspace: presence is
about *this machine right now*, and a workspace is the one place a file would
be synced to every other device and outlive the process that wrote it.

Kept free of Qt — the server writes these, and the server does not import Qt.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

# Long enough to cover a person reading the answer before asking the next
# thing, short enough that "active" means what it looks like it means.
ACTIVE_WINDOW_S = 90.0

# One file for the whole machine, outliving every server that writes it. A
# client restarts its server freely — often several times an hour — and the
# per-process files go with it, so "last used" read off those alone resets to
# "not used yet" moments after a real edit. This is the answer to the question
# actually being asked, which is about the notebook, not about a process.
_ACTIVITY_NAME = "last-activity.json"

_our_file: Path | None = None
_workspace = ""
_started_at = 0.0
_calls = 0


def presence_dir() -> Path:
    """Where session files live. Runtime dir if there is one, else temp.

    ``XDG_RUNTIME_DIR`` is per-user, per-session and cleared on logout, which
    is exactly the lifetime a "who is connected" file wants. The temp fallback
    is name-scoped by uid so two users on one machine cannot read each other's.
    """
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        return Path(runtime) / "penultimate" / "mcp"
    return Path(tempfile.gettempdir()) / f"penultimate-mcp-{os.getuid()}"


def _start_ticks(pid: int) -> int | None:
    """When *pid* was started, in clock ticks since boot, or None if unknowable.

    Field 22 of ``/proc/<pid>/stat``. The command name in field 2 can itself
    contain spaces and brackets, so the fields are counted from after its
    closing one rather than by splitting the whole line.
    """
    try:
        line = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return None
    tail = line.rpartition(")")[2].split()
    try:
        return int(tail[19])  # field 22, counting the two before the ")"
    except (IndexError, ValueError):
        return None


def _alive(pid: int, start_ticks: int | None = None) -> bool:
    """Whether the process that wrote a record is still the one holding *pid*.

    Signal 0 asks whether anything has the pid, which on its own is not the
    question: pids are handed back out, so a server that died hours ago is
    eventually impersonated by something unrelated, and its record then reads
    as a connected assistant whose last call was hours ago — which is exactly
    the wrong answer to both halves of the line. When the record says when its
    process started, that is checked too, and only an exact match counts.
    """
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass  # someone else's process, but a process
    except OSError:
        return False
    if start_ticks is None:
        return True
    current = _start_ticks(pid)
    return current is None or current == start_ticks


def announce(workspace: Path | str | None = None) -> None:
    """Say we are here. Called once, as the server starts serving."""
    global _our_file, _workspace, _started_at, _calls
    _started_at = time.time()
    _workspace = str(workspace) if workspace else ""
    _calls = 0
    directory = presence_dir()
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    _our_file = directory / f"{os.getpid()}.json"
    _write()


def touch() -> None:
    """Note that a call just came in. Cheap enough to do on every one."""
    global _calls
    _calls += 1
    _record_activity()
    _write()


def retire() -> None:
    """Take our file away on a clean exit, rather than leaving it to be reaped."""
    global _our_file
    if _our_file is None:
        return
    try:
        _our_file.unlink()
    except OSError:
        pass
    _our_file = None


def _write_json(path: Path, payload: dict) -> None:
    """Land *payload* on *path* whole. Never fatal.

    Written beside and renamed over, because a reader that catches a file
    mid-write cannot tell a torn one from a corrupt one — and the reader here
    deletes what it cannot parse, so a plain write would occasionally have the
    app reap a session that is very much alive.
    """
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(temp, path)
    except OSError:
        try:
            temp.unlink()
        except OSError:
            pass


def _record_activity() -> None:
    """Stamp the machine-wide "the notebook was just used" file."""
    directory = presence_dir()
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    _write_json(directory / _ACTIVITY_NAME, {"last_call_at": time.time()})


def last_activity() -> float:
    """When any assistant last touched the notebook, or 0 if none ever has.

    Not tied to any one session, so it still answers after the server that did
    the work has been restarted out from under it.
    """
    try:
        record = json.loads(
            (presence_dir() / _ACTIVITY_NAME).read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return 0.0
    if not isinstance(record, dict):
        return 0.0
    try:
        return float(record.get("last_call_at") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _write() -> None:
    """Never fatal: presence is a nicety, and the notebook is the point."""
    if _our_file is None:
        return
    record = {
        "pid": os.getpid(),
        # Which incarnation of that pid we are, so a recycled one is not read
        # as us still being here — see _alive.
        "start_ticks": _start_ticks(os.getpid()),
        "started_at": _started_at,
        # Zero until something is actually asked for. Stamping the clock here
        # on announce as well would make a server that has only ever connected
        # report itself as used, which is the one thing this field is read for.
        "last_call_at": time.time() if _calls else 0.0,
        "calls": _calls,
        "workspace": _workspace,
    }
    _write_json(_our_file, record)


def sessions(*, prune: bool = True) -> list[dict]:
    """Every live server, newest call first.

    Files whose process is gone are removed as they are found: a server that
    is killed rather than closed cannot clean up after itself, and a stale
    file would otherwise read as an assistant that never leaves.
    """
    directory = presence_dir()
    try:
        entries = sorted(directory.glob("*.json"))
    except OSError:
        return []

    live: list[dict] = []
    for entry in entries:
        if entry.name == _ACTIVITY_NAME:
            continue  # not a session — it outlives all of them on purpose
        try:
            record = json.loads(entry.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            record = None
        pid = record.get("pid") if isinstance(record, dict) else None
        ticks = record.get("start_ticks") if isinstance(record, dict) else None
        if not isinstance(pid, int) or not _alive(
            pid, ticks if isinstance(ticks, int) else None
        ):
            if prune:
                try:
                    entry.unlink()
                except OSError:
                    pass
            continue
        live.append(record)
    live.sort(key=last_call, reverse=True)
    return live


def last_call(record: dict) -> float:
    """When *record*'s session was last used, or 0 if it never has been.

    A missing ``calls`` is read as "it has been used": only this module writes
    the count, so a record without one predates it and its timestamp is the
    best answer there is.
    """
    if not int(record.get("calls", 1) or 0):
        return 0.0
    return float(record.get("last_call_at") or 0.0)


def _ago(seconds: float) -> str:
    if seconds < 60:
        return "just now"
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{minutes} min ago"
    hours = int(minutes // 60)
    if hours < 24:
        return f"{hours} h ago"
    return f"{int(hours // 24)} d ago"


def describe(live: list[dict], *, now: float | None = None) -> tuple[bool, str]:
    """(is anyone there, one line saying so) for the Assistants page.

    The two halves are asked of different things on purpose. *Who is connected*
    is only ever the live sessions. *When it was last used* is about the
    notebook, so it also counts work done by servers that have since been
    restarted — otherwise a client that respawns its server, as they routinely
    do, reports "not used yet" over an edit made a minute ago.
    """
    if not live:
        return False, "No assistant connected"
    now = time.time() if now is None else now
    last = max([last_call(r) for r in live] + [last_activity()])
    count = len(live)
    who = "1 assistant" if count == 1 else f"{count} assistants"
    if not last:
        return True, f"Connected · {who} · not used yet"
    if now - last <= ACTIVE_WINDOW_S:
        return True, f"Active now · {who}"
    return True, f"Connected · {who} · last used {_ago(now - last)}"
