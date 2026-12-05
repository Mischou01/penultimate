"""Help & About's Danger zone: uninstalling, with or without the notebooks.

Nothing is removed while the app runs. Once every prompt is past, a helper
(``penultimate remove-data``) is started that waits for this process to end
and only then removes things: the settings the app writes as it closes would
otherwise outlive their own removal, and Windows cannot delete a program that
is still running. A close that gets cancelled starts no helper at all.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from ...core import recent_notebooks
from ...core.app_files import holds_only_notebook, inventory, size_text, tree_bytes
from ...core.glass_dialog import glass_countdown, glass_danger, glass_warn

_WAIT_S = 10
_HOLD_MS = 3000
_LAST_CHANCE_S = 10


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


class RemoveAppMixin:
    def _known_notebooks(self) -> list[tuple[str, str]]:
        """Every notebook this computer has opened that is still there: ``(name, path)``."""
        found: list[tuple[str, str]] = []
        seen: set[str] = set()
        current = self.current_workspace_path
        entries = recent_notebooks.entries(current)
        if current and not any(e["current"] for e in entries):
            entries = [{"name": Path(current).name, "path": current, "missing": False}, *entries]
        for entry in entries:
            path = os.path.normpath(entry["path"])
            if entry["missing"] or path in seen or not recent_notebooks.is_notebook(path):
                continue
            seen.add(path)
            found.append((entry["name"], path))
        return found

    def _on_remove_app_requested(self, everything: bool) -> None:
        if everything:
            args = self._confirm_remove_everything()
        else:
            args = self._confirm_uninstall()
        if args is None:
            return
        if not glass_countdown(
            self,
            lambda left: f"Removing Penultimate in {left} s",
            "Penultimate closes first, then everything listed goes. Cancel "
            "now to keep it all.",
            seconds=_LAST_CHANCE_S,
        ):
            return
        self._remove_after_quit(args)

    def _confirm_uninstall(self) -> list[str] | None:
        notebooks = self._known_notebooks()
        kept = "\n".join(path for _name, path in notebooks) or "None found."
        source = self._source_note()
        ok, _states = glass_danger(
            self,
            "Uninstall Penultimate?",
            "Once Penultimate has closed, everything below is removed from this "
            "computer. Your notebooks and their history stay where they are.",
            listing=inventory(history=False),
            detail=f"Your notebooks stay at:\n{kept}" + (f"\n\n{source}" if source else ""),
            checks=[
                "I know my settings, sign-ins and downloaded models go for good",
                "I know where my notebooks are kept",
            ],
            verify="uninstall",
            verify_label="Type uninstall to confirm",
            wait_s=_WAIT_S,
            confirm="Uninstall",
        )
        if not ok:
            return None
        return ["--settings", "--models", "--keep-history", "--program"]

    def _confirm_remove_everything(self) -> list[str] | None:
        notebooks = self._known_notebooks()
        removable = [(n, p) for n, p in notebooks if holds_only_notebook(p)]
        left = [(n, p) for n, p in notebooks if (n, p) not in removable]
        pages = sum(self._notebook_page_count(Path(p)) for _n, p in removable)
        listing = [
            (
                f"Notebook “{name}”",
                f"{path} · {_plural(self._notebook_page_count(Path(path)), 'page')}"
                f" · {size_text(tree_bytes(path))}",
            )
            for name, path in removable
        ] + inventory(history=True)
        notes = []
        if left:
            notes.append(
                "Left in place, because their folders hold other files too: "
                + ", ".join(path for _n, path in left)
                + ". Delete those notebooks yourself if you want them gone."
            )
        source = self._source_note()
        if source:
            notes.append(source)
        count = _plural(len(removable), "notebook")
        checks = ["I know this app cannot undo any of it"]
        if removable:
            checks.insert(0, f"I know this takes {count} and their {_plural(pages, 'page')}")
        verify = f"delete {count}" if removable else "remove everything"
        ok, states = glass_danger(
            self,
            "Remove Penultimate and every notebook?",
            "Once Penultimate has closed, the app and everything below are "
            "removed. Copies on kDrive or Google Drive are not touched, so a "
            "device that syncs with them can bring a notebook back.",
            listing=listing,
            detail="\n\n".join(notes),
            checks=checks,
            verify=verify,
            verify_label=f"Type {verify} to confirm",
            options=[("Erase for good instead of using the trash", False)],
            wait_s=_WAIT_S,
            hold_ms=_HOLD_MS,
            confirm="Hold to remove everything",
        )
        if not ok:
            return None
        args = ["--settings", "--models", "--program"]
        for _name, path in removable:
            args += ["--notebook", path]
        if states and states[0]:
            args.append("--erase")
        return args

    @staticmethod
    def _source_note() -> str:
        from ...updater import FROZEN, install_location

        if FROZEN:
            return ""
        return (
            f"This copy runs from its source code at {install_location()}, which stays. "
            "To remove the rest, run ./install.sh --uninstall there afterwards, "
            "then delete the folder."
        )

    def _remove_after_quit(self, args: list[str]) -> None:
        if not self.close():
            glass_warn(
                self,
                "Nothing was removed",
                "Penultimate didn't close, so nothing was removed.",
            )
            return
        _start_remover([*args, "--waitpid", str(os.getpid())])
        from PySide6.QtWidgets import QApplication

        QApplication.quit()


def _start_remover(args: list[str]) -> None:
    """Start ``remove-data`` on its own, to outlive this process."""
    from ...updater import APPIMAGE, FROZEN, install_location

    if APPIMAGE:
        command, cwd = [APPIMAGE, "remove-data", *args], None
    elif FROZEN:
        command, cwd = [sys.executable, "remove-data", *args], None
    else:
        command, cwd = [sys.executable, "-m", "src.core.app_files", *args], str(install_location())
    if sys.platform == "win32":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
        subprocess.Popen(command, cwd=cwd, creationflags=flags, close_fds=True)
    else:
        subprocess.Popen(
            command,
            cwd=cwd,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
