"""Whether a process is still there, and which incarnation of its pid it is.

``os.kill(pid, 0)`` is the POSIX way to ask, and on Windows it is not a
question at all: signal 0 is ``CTRL_C_EVENT`` there, so the probe would send
Ctrl+C to the very process being asked about. Windows is asked through
kernel32 instead.

Kept free of Qt — the MCP server and the updater both use it, and neither
imports Qt.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _QUERY_LIMITED_INFORMATION = 0x1000
    _STILL_ACTIVE = 259

    def _windows_start(pid: int) -> int | None:
        """*pid*'s creation time as a FILETIME, or None if it is not running."""
        handle = _kernel32.OpenProcess(_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        try:
            code = wintypes.DWORD()
            if (
                not _kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
                or code.value != _STILL_ACTIVE
            ):
                return None
            times = [wintypes.FILETIME() for _ in range(4)]
            if not _kernel32.GetProcessTimes(handle, *map(ctypes.byref, times)):
                return None
            return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        finally:
            _kernel32.CloseHandle(handle)


def start_ticks(pid: int) -> int | None:
    """When *pid* was started, in the platform's own units, or None if unknowable.

    On Linux, field 22 of ``/proc/<pid>/stat``. The command name in field 2 can
    itself contain spaces and brackets, so the fields are counted from after
    its closing one rather than by splitting the whole line.
    """
    if sys.platform == "win32":
        return _windows_start(pid)
    try:
        line = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return None
    tail = line.rpartition(")")[2].split()
    try:
        return int(tail[19])  # field 22, counting the two before the ")"
    except (IndexError, ValueError):
        return None


def alive(pid: int) -> bool:
    """Whether anything holds *pid*."""
    if sys.platform == "win32":
        return _windows_start(pid) is not None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True
