"""The files Penultimate keeps outside a notebook, and removing them.

Both uninstallers call :func:`main` — ``install.sh --uninstall`` and the
Windows one (packaging/penultimate.iss) — so they clean up the same things, and
Settings uses :func:`remove_model` to free a model's space. Notes are never
touched, wherever they are.

Saved API keys always go: left in a keyring or a file nobody will look at
again, they are a secret nobody remembers is there. Settings and models are
asked about, since a reinstall would want them back.

Run as a module (or ``penultimate remove-data``)::

    python -m src.core.app_files [--settings] [--models]
"""

from __future__ import annotations

import contextlib
import os
import shutil
import sys
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QSettings, QStandardPaths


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


def _remove_tree(path: Path | str) -> None:
    if not str(path):  # Path("") is the working directory
        return
    path = Path(path)
    shutil.rmtree(path, ignore_errors=True)
    # Qt nests its folders under the organisation name, left empty behind them.
    for parent in path.parents:
        if parent.name != "penultimate":
            break
        try:
            parent.rmdir()
        except OSError:
            break


def remove(*, settings: bool = False, models: bool = False) -> None:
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
        # The crash log and the key file; and the history kept outside the
        # notebooks, which only the setting just removed made findable.
        _remove_tree(
            QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
        )
        _remove_tree(EXTERNAL_ROOT)


def main(argv: list[str]) -> int:
    flags = {"--settings", "--models"}
    if not set(argv) <= flags:
        print("usage:" + __doc__.split("::", 1)[1].rstrip(), file=sys.stderr)
        return 2
    # The paths depend on these, and the app is not running to have set them.
    QCoreApplication.setOrganizationName("penultimate")
    QCoreApplication.setApplicationName("penultimate")
    remove(settings="--settings" in argv, models="--models" in argv)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
