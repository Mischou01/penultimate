"""Where API keys live: the system keyring, a private file the user agreed to,
or the environment. Never QSettings.

No dependency does the keyring part. On Windows it is the Credential Manager,
reached over ctypes. On Linux it is ``secret-tool`` (libsecret), which talks to
GNOME Keyring or KWallet over the Secret Service. The key goes in on stdin, so
it never shows up in a process listing. PySide6's QtDBus cannot unpack the
Secret Service's replies, so it cannot replace that command.

With neither, a key can go in ``key_file()``: plain JSON that only the owner
can read, like ``gh``'s or ssh's own. It is not encrypted, so ``set_key`` only
writes it when the caller passes ``allow_file``, after asking the user. Neither
keyring keeps out other programs running as the same user (CVE-2018-19358).
What a keyring adds over the file is encryption at rest, so the prompt warns
about copies of the file, not about other programs.

Nothing in this module logs or formats a key. ``scrub`` exists so error text
that echoes a request cannot carry one onto the screen either.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from .providers import Provider

SERVICE = "penultimate"

# Every key_source() call would otherwise start a secret-tool process, and the
# panel asks before each request.
_cache: dict[str, str] = {}


class _SecretTool:
    def __init__(self, exe: str):
        self._exe = exe

    def _run(self, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess | None:
        try:
            # Generous: a locked keyring puts up its unlock prompt first.
            return subprocess.run(
                [self._exe, *args], input=stdin, capture_output=True, text=True, timeout=60
            )
        except (OSError, subprocess.SubprocessError):
            return None

    def get(self, name: str) -> str:
        done = self._run("lookup", "service", SERVICE, "provider", name)
        return done.stdout.strip() if done is not None and done.returncode == 0 else ""

    def set(self, name: str, key: str) -> bool:
        done = self._run(
            "store", f"--label=Penultimate: {name} API key",
            "service", SERVICE, "provider", name, stdin=key,
        )
        return done is not None and done.returncode == 0

    def delete(self, name: str) -> None:
        self._run("clear", "service", SERVICE, "provider", name)


class _WinCred:
    _GENERIC = 1
    _PERSIST_LOCAL_MACHINE = 2

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        class CREDENTIAL(ctypes.Structure):
            _fields_ = [
                ("Flags", wintypes.DWORD),
                ("Type", wintypes.DWORD),
                ("TargetName", wintypes.LPWSTR),
                ("Comment", wintypes.LPWSTR),
                ("LastWritten", wintypes.FILETIME),
                ("CredentialBlobSize", wintypes.DWORD),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                ("Persist", wintypes.DWORD),
                ("AttributeCount", wintypes.DWORD),
                ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR),
                ("UserName", wintypes.LPWSTR),
            ]

        self._ct = ctypes
        self._CREDENTIAL = CREDENTIAL
        api = ctypes.WinDLL("advapi32", use_last_error=True)
        self._read = api.CredReadW
        self._read.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
            ctypes.POINTER(ctypes.POINTER(CREDENTIAL)),
        ]
        self._read.restype = wintypes.BOOL
        self._write = api.CredWriteW
        self._write.argtypes = [ctypes.POINTER(CREDENTIAL), wintypes.DWORD]
        self._write.restype = wintypes.BOOL
        self._delete = api.CredDeleteW
        self._delete.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        self._delete.restype = wintypes.BOOL
        self._free = api.CredFree
        self._free.argtypes = [ctypes.c_void_p]

    @staticmethod
    def _target(name: str) -> str:
        return f"{SERVICE}/{name}"

    def get(self, name: str) -> str:
        ct = self._ct
        found = ct.POINTER(self._CREDENTIAL)()
        if not self._read(self._target(name), self._GENERIC, 0, ct.byref(found)):
            return ""
        try:
            cred = found.contents
            return ct.string_at(cred.CredentialBlob, cred.CredentialBlobSize).decode("utf-8")
        finally:
            self._free(found)

    def set(self, name: str, key: str) -> bool:
        ct = self._ct
        blob = key.encode("utf-8")
        buffer = (ct.c_ubyte * len(blob)).from_buffer_copy(blob)
        cred = self._CREDENTIAL()
        cred.Type = self._GENERIC
        cred.TargetName = self._target(name)
        cred.UserName = name
        cred.CredentialBlobSize = len(blob)
        cred.CredentialBlob = ct.cast(buffer, ct.POINTER(ct.c_ubyte))
        cred.Persist = self._PERSIST_LOCAL_MACHINE
        return bool(self._write(ct.byref(cred), 0))

    def delete(self, name: str) -> None:
        self._delete(self._target(name), self._GENERIC, 0)


def _vault():
    """The system's own secret store, or None when this machine has none."""
    if sys.platform == "win32":
        try:
            return _WinCred()
        except (OSError, AttributeError):
            return None
    exe = shutil.which("secret-tool")
    return _SecretTool(exe) if exe else None


def key_file() -> Path:
    from ..platform_paths import app_data_dir

    return app_data_dir() / "api-keys.json"


def _read_file() -> dict[str, str]:
    try:
        data = json.loads(key_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, str)} if isinstance(data, dict) else {}


def _write_file(keys: dict[str, str]) -> bool:
    path = key_file()
    try:
        if not keys:
            path.unlink(missing_ok=True)
            return True
        tmp = path.with_name(path.name + ".tmp")
        tmp.unlink(missing_ok=True)
        # Created 0600 rather than chmod-ed after, so it is never readable by
        # others, not even for a moment.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(keys, f)
        os.replace(tmp, path)
    except OSError:
        return False
    return True


def _stored(provider: Provider) -> tuple[str, str | None]:
    """The stored key and where it came from: ``"keyring"``, ``"file"`` or None."""
    cached = _cache.get(provider.id)
    if cached is not None:
        return cached, "keyring"
    vault = _vault()
    if vault is not None:
        try:
            key = vault.get(provider.id)
        except Exception:
            key = ""
        if key:
            _cache[provider.id] = key
            return key, "keyring"
    key = _read_file().get(provider.id, "")
    return key, "file" if key else None


def get_key(provider: Provider) -> str:
    key, _ = _stored(provider)
    if key:
        return key
    return os.environ.get(provider.key_env, "") if provider.key_env else ""


def key_source(provider: Provider) -> str | None:
    """``"keyring"``, ``"file"``, ``"env"``, ``"none-needed"`` or None when
    there is no key."""
    if not provider.needs_key:
        return "none-needed"
    _, source = _stored(provider)
    if source:
        return source
    if provider.key_env and os.environ.get(provider.key_env):
        return "env"
    return None


def set_key(provider: Provider, key: str, *, allow_file: bool = False) -> bool:
    """Store *key*, or forget it when empty.

    The keyring comes first. The private file is used only with *allow_file*,
    and False without it means there was nowhere safe to put the key: ask the
    user, then call again.
    """
    key = key.strip()
    _cache.pop(provider.id, None)
    vault = _vault()
    keys = _read_file()
    if not key:
        if vault is not None:
            try:
                vault.delete(provider.id)
            except Exception:
                pass
        return keys.pop(provider.id, None) is None or _write_file(keys)
    if vault is not None:
        try:
            if vault.set(provider.id, key):
                if keys.pop(provider.id, None) is not None:
                    _write_file(keys)
                _cache[provider.id] = key
                return True
        except Exception:
            pass
    if not allow_file:
        return False
    keys[provider.id] = key
    return _write_file(keys)


def forget_all() -> None:
    """Every key this app saved (sync's tokens and calendar links too), from the keyring and the file. For uninstalling."""
    from ..preferences import get_pref
    from .providers import PRESETS, load

    from ..cloud_sync_controller import keyring_entries
    from ..preferences import get_pref_set

    calendar_links = [Provider(name, "Calendar link", "ical", "") for name in get_pref_set("calendar_secrets")]
    for provider in (*PRESETS, *load(str(get_pref("ai_providers"))), *keyring_entries().values(), *calendar_links):
        set_key(provider, "")
    key_file().unlink(missing_ok=True)


def scrub(text: str, provider: Provider) -> str:
    key = get_key(provider)
    if key and len(key) > 6:
        text = text.replace(key, "••••")
    return text
