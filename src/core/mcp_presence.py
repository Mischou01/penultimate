"""Who is connected over MCP right now, and when they last touched anything.

The server is a separate program, started by whichever client wants it, with
no channel back to a running app — so presence is left on disk instead. Each
server writes one small file while it lives and rewrites it on every call; the
app reads the directory and asks the operating system which of those processes
are still there.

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


def _alive(pid: int) -> bool:
    """Whether *pid* still exists. Signal 0 checks without delivering."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # someone else's process, but a process
    except OSError:
        return False
    return True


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
    if _our_file is None:
        return
    _calls += 1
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


def _write() -> None:
    """Never fatal: presence is a nicety, and the notebook is the point."""
    if _our_file is None:
        return
    record = {
        "pid": os.getpid(),
        "started_at": _started_at,
        "last_call_at": time.time(),
        "calls": _calls,
        "workspace": _workspace,
    }
    try:
        _our_file.write_text(json.dumps(record), encoding="utf-8")
    except OSError:
        pass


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
        try:
            record = json.loads(entry.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            record = None
        pid = record.get("pid") if isinstance(record, dict) else None
        if not isinstance(pid, int) or not _alive(pid):
            if prune:
                try:
                    entry.unlink()
                except OSError:
                    pass
            continue
        live.append(record)
    live.sort(key=lambda r: float(r.get("last_call_at", 0.0)), reverse=True)
    return live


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
    """(is anyone there, one line saying so) for the Assistants page."""
    if not live:
        return False, "No assistant connected"
    now = time.time() if now is None else now
    last = max(float(r.get("last_call_at", 0.0)) for r in live)
    count = len(live)
    who = "1 assistant" if count == 1 else f"{count} assistants"
    if now - last <= ACTIVE_WINDOW_S:
        return True, f"Active now · {who}"
    return True, f"Connected · {who} · last used {_ago(now - last)}"
