"""Which device this is, as a page records who last edited it (``edited_on``).

``{"kind": "laptop" | "desktop", "name": "<host name>"}``. The phone writes
``"phone"`` or ``"tablet"``. History and sync show it as an icon and a name, so
a version can say which device it came from.
"""
from __future__ import annotations

import socket
import sys
from pathlib import Path

_override: dict | None = None
_cached: dict | None = None


def this_device() -> dict:
    if _override is not None:
        return dict(_override)
    global _cached
    if _cached is None:
        _cached = {"kind": "laptop" if _has_battery() else "desktop", "name": _name()}
    return dict(_cached)


def set_this_device(device: dict | None) -> None:
    """Pin the answer (tests, and the spec generators, whose files must not
    carry the name of whichever machine ran them)."""
    global _override
    _override = dict(device) if device is not None else None


def _name() -> str:
    try:
        return socket.gethostname().split(".")[0] or "Computer"
    except OSError:
        return "Computer"


def _has_battery() -> bool:
    if sys.platform == "win32":
        return _windows_battery()
    try:
        for supply in Path("/sys/class/power_supply").iterdir():
            kind = (supply / "type").read_text().strip()
            # A mouse or a pen reports a battery too, scoped to the device.
            scope = (supply / "scope").read_text().strip() if (supply / "scope").exists() else ""
            if kind == "Battery" and scope != "Device":
                return True
    except OSError:
        pass
    return False


def _windows_battery() -> bool:
    try:
        import ctypes

        class _Status(ctypes.Structure):
            _fields_ = [
                ("ACLineStatus", ctypes.c_byte),
                ("BatteryFlag", ctypes.c_byte),
                ("BatteryLifePercent", ctypes.c_byte),
                ("SystemStatusFlag", ctypes.c_byte),
                ("BatteryLifeTime", ctypes.c_ulong),
                ("BatteryFullLifeTime", ctypes.c_ulong),
            ]

        status = _Status()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
            return False
        return (status.BatteryFlag & 0xFF) != 128  # 128: no system battery
    except Exception:  # noqa: BLE001 - a guess at the icon is never worth a crash
        return False
