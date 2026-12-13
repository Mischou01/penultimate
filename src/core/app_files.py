"""The files Penultimate keeps outside a notebook, and removing them.

Both uninstallers call :func:`main` — ``install.sh --uninstall`` and the
Windows one (packaging/penultimate.iss) — so they clean up the same things, and
Settings uses :func:`remove_model` to free a model's space. Notes are only
touched when named outright, by Settings' Remove everything.

Saved API keys always go: left in a keyring or a file nobody will look at
again, they are a secret nobody remembers is there. Settings and models are
asked about, since a reinstall would want them back.

Run as a module (or ``penultimate remove-data``)::

    python -m src.core.app_files [--settings] [--models] [--keep-history]
        [--notebook PATH]... [--erase] [--program] [--waitpid PID]
"""

from __future__ import annotations

import argparse
import contextlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QFile, QSettings, QStandardPaths


def _hf_hub_cache() -> Path:
    """huggingface_hub's cache, found the way it finds it, without importing it."""
    for name in ("HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE"):
        if os.environ.get(name):
            return Path(os.environ[name]).expanduser()
    home = os.environ.get("HF_HOME") or Path(
        os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    ) / "huggingface"
    return Path(home).expanduser() / "hub"


def model_repos() -> dict[str, str]:
    from .handwriting import MODEL_REPO as handwriting
    from .speech import MODEL_REPO as speech

    return {"speech": speech, "handwriting": handwriting}


def _model_dirs(repo: str) -> list[Path]:
    # The cache is shared with every other program that uses huggingface_hub,
    # so only this repo's own folders go, never the cache as a whole.
    name = "models--" + repo.replace("/", "--")
    cache = _hf_hub_cache()
    return [cache / name, cache / ".locks" / name]


def model_bytes(repo: str) -> int:
    """How much the downloaded model takes up; 0 when it is not here."""
    blobs = _model_dirs(repo)[0] / "blobs"
    try:
        return sum(f.stat().st_size for f in blobs.iterdir() if f.is_file())
    except OSError:
        return 0


def remove_model(repo: str) -> None:
    for path in _model_dirs(repo):
        shutil.rmtree(path, ignore_errors=True)


def _remove_settings() -> None:
    settings = QSettings("Penultimate", "NoteTaking")
    settings.clear()
    settings.sync()
    if sys.platform == "win32":
        import winreg

        # clear() empties the registry key but leaves it, and its parent.
        for key in (r"Software\Penultimate\NoteTaking", r"Software\Penultimate"):
            with contextlib.suppress(OSError):
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
    else:
        path = Path(settings.fileName())
        path.unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            path.parent.rmdir()


def _remove_tree(path: Path | str, keep: tuple[str, ...] = ()) -> None:
    if not str(path):  # Path("") is the working directory
        return
    path = Path(path)
    if keep and path.is_dir():
        for child in path.iterdir():
            if child.name in keep:
                continue
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
    else:
        shutil.rmtree(path, ignore_errors=True)
    # Qt nests its folders under the organisation name, left empty behind them.
    for parent in path.parents:
        if parent.name != "penultimate":
            break
        try:
            parent.rmdir()
        except OSError:
            break


# What a notebook folder holds besides its section folders. Anything else in
# it is somebody else's, and the folder is then not ours to remove whole.
_NOTEBOOK_FILES = {
    "workspace.json", "agenda.json", "calendars.json", "assets",
    ".index", ".templates", ".trash", ".history", ".studio",
    ".DS_Store", "Thumbs.db", "desktop.ini", ".stfolder", ".stignore", ".stversions",
}


def holds_only_notebook(path: Path | str) -> bool:
    """True if every entry in *path* is the notebook's own.

    A notebook made in a folder that already held other things (Documents, a
    project, a synced folder with photos in it) keeps those, so removing the
    folder whole would take them along.
    """
    from ..io.sync import is_conflict_name

    root = Path(path)
    if not (root / "workspace.json").is_file():
        return False
    home = Path.home().resolve()
    resolved = root.resolve()
    if resolved == home or resolved in home.parents or resolved.parent == resolved:
        return False
    try:
        for entry in root.iterdir():
            if entry.name in _NOTEBOOK_FILES:
                continue
            if entry.is_dir() and not entry.is_symlink() and (entry / "section.json").is_file():
                continue
            # A sync client's copy of the notebook's own metadata.
            if is_conflict_name(entry.name) and entry.name.startswith(("workspace", "agenda")):
                continue
            return False
    except OSError:
        return False
    return True


def tree_bytes(path: Path | str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            with contextlib.suppress(OSError):
                total += os.lstat(os.path.join(root, name)).st_size
    return total


def remove_notebook(path: Path | str, *, erase: bool = False) -> bool:
    """Trash (or with *erase*, delete) a notebook folder. True when it went.

    Refuses a folder that holds anything but the notebook: see
    :func:`holds_only_notebook`.
    """
    if not holds_only_notebook(path):
        return False
    if erase:
        shutil.rmtree(path, ignore_errors=True)
        return not Path(path).exists()
    return _trash(path)


def _trash(path: Path | str) -> bool:
    return QFile(str(path)).moveToTrash()


def remove_program() -> None:
    """Take this copy of the program itself away: the last step of uninstalling.

    The AppImage deletes its file and menu entry. The Windows build hands over
    to its own uninstaller, which must find nothing of the program running, so
    it is started and left to it. A source install only loses its menu entry:
    the checkout and its environment are install.sh's to remove.
    """
    from ..updater import APPIMAGE, INSTALLED
    from . import desktop_entry

    if APPIMAGE:
        with contextlib.suppress(OSError):
            desktop_entry.remove(APPIMAGE)
        Path(APPIMAGE).unlink(missing_ok=True)
    elif INSTALLED:
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
        subprocess.Popen(
            [str(Path(sys.executable).parent / "unins000.exe"),
             "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"],
            creationflags=flags,
            close_fds=True,
        )
    elif sys.platform != "win32":
        with contextlib.suppress(OSError):
            desktop_entry.remove(str(Path(sys.prefix) / "bin" / "penultimate"))


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes

        # os.kill(pid, 0) is not a probe on Windows: it sends Ctrl+C.
        handle = ctypes.windll.kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return False
        try:
            return ctypes.windll.kernel32.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A process that has quit but not yet been collected by its parent still
    # answers kill(0); on Linux its state says it is done.
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        return stat.rsplit(")", 1)[1].split()[0] not in ("Z", "X")
    except (OSError, IndexError):
        return True


def wait_for_exit(pid: int, limit_s: float = 120.0) -> bool:
    """True once *pid* has quit; False if it is still running after *limit_s*."""
    deadline = time.monotonic() + limit_s
    while _alive(pid):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.2)
    return True


def remove(
    *,
    settings: bool = False,
    models: bool = False,
    history: bool = True,
    notebooks: tuple[str, ...] = (),
    erase: bool = False,
    program: bool = False,
) -> None:
    from ..io.history import EXTERNAL_ROOT
    from ..updater import installer_path
    from .ai import secrets

    # The list of providers is in the settings, so the keys go before they do.
    secrets.forget_all()
    _remove_tree(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation))
    installer_path().unlink(missing_ok=True)
    if models:
        for repo in model_repos().values():
            remove_model(repo)
    if settings:
        _remove_settings()
        # The crash log, the key file and sync's records; and the history kept
        # outside the notebooks, unless it is to stay with them.
        _remove_tree(
            QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation),
            keep=() if history else ("history",),
        )
        if history:
            _remove_tree(EXTERNAL_ROOT)
    for path in notebooks:
        remove_notebook(path, erase=erase)
    if program:
        remove_program()


def size_text(n: int) -> str:
    for unit, step in (("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if n >= step:
            return f"{n / step:.1f} {unit}" if n < 10 * step else f"{n / step:.0f} {unit}"
    return f"{n} bytes"


def inventory(*, history: bool) -> list[tuple[str, str]]:
    """What uninstalling takes from this computer, as ``(what, where)`` lines.

    Shown before anything happens, so the lines say where things are and how
    big; what is not here (a model never downloaded) is left off.
    """
    from ..io.history import EXTERNAL_ROOT
    from ..updater import APPIMAGE, INSTALLED

    def sized(path: Path) -> str:
        return f"{path} · {size_text(tree_bytes(path))}"

    lines: list[tuple[str, str]] = []
    if APPIMAGE:
        lines.append(("The app", f"{APPIMAGE} · {size_text(Path(APPIMAGE).stat().st_size)}"))
        lines.append(("Its menu entry and icon", ""))
    elif INSTALLED:
        lines.append(("The app", sized(Path(sys.executable).parent)))
    else:
        lines.append(("The menu entry", ""))
    lines.append(("Settings", QSettings("Penultimate", "NoteTaking").fileName()))
    lines.append(("Saved keys and sign-ins", "kDrive, Google Drive and assistant keys"))
    data = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation))
    if data.is_dir():
        lines.append(("Crash log and sync records", sized(data)))
    cache = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation))
    if cache.is_dir():
        lines.append(("Cache", sized(cache)))
    for kind, repo in model_repos().items():
        size = model_bytes(repo)
        if size:
            lines.append((f"The {kind} model", f"{_model_dirs(repo)[0]} · {size_text(size)}"))
    if history and EXTERNAL_ROOT.is_dir():
        lines.append(("Page history kept outside notebooks", sized(EXTERNAL_ROOT)))
    return lines


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="penultimate remove-data", add_help=False)
    parser.add_argument("--settings", action="store_true")
    parser.add_argument("--models", action="store_true")
    parser.add_argument("--keep-history", action="store_true")
    parser.add_argument("--notebook", action="append", default=[])
    parser.add_argument("--erase", action="store_true")
    parser.add_argument("--program", action="store_true")
    parser.add_argument("--waitpid", type=int, default=0)
    try:
        args = parser.parse_args(argv)
    except SystemExit:
        print("usage:" + __doc__.split("::", 1)[1].rstrip(), file=sys.stderr)
        return 2
    # Settings the app writes as it closes would outlive their own removal.
    if args.waitpid and not wait_for_exit(args.waitpid):
        print("Penultimate is still running; nothing was removed.", file=sys.stderr)
        return 1
    # The paths depend on these, and the app is not running to have set them.
    QCoreApplication.setOrganizationName("penultimate")
    QCoreApplication.setApplicationName("penultimate")
    remove(
        settings=args.settings,
        models=args.models,
        history=not args.keep_history,
        notebooks=tuple(args.notebook),
        erase=args.erase,
        program=args.program,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
