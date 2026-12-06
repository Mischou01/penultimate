"""MainWindow's first-launch welcome: where the notes live, and the setup.

Every install comes through here, so it is the one setup screen there is: an
AppImage, the Windows build and a source checkout all open on it once. What it
asks only where the answer is not already settled — the applications menu, for
one, is offered to the AppImage alone, since install.sh and the Windows
installer have each made their own.

It used to be a bare folder picker shown before the window existed. Now the
first launch opens straight into a notebook in the default folder, and the
welcome offers to put it somewhere else instead.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QFile
from PySide6.QtWidgets import QFileDialog

from ...core import recent_notebooks
from ...core.glass_dialog import glass_options, glass_warn
from ...core.preferences import get_pref, set_pref

_MESSAGE = (
    "Your notes stay on this computer, as ordinary files in one folder. "
    "Dictation, handwriting search and the AI Studio are off for now; switch "
    "them on any time under Settings ▸ Features."
)
_ADD_TO_APPS = "Add Penultimate to your apps, with its icon, so search finds it"


class WelcomeMixin:
    def _maybe_welcome(self) -> bool:
        """Run the welcome if this is the first launch. True when it ran."""
        if not self._first_run:
            return False
        self._first_run = False
        self._run_welcome()
        return True

    def _run_welcome(self) -> None:
        from ...updater import APPIMAGE

        offer_menu = False
        if APPIMAGE:
            from ...core import desktop_entry

            offer_menu = desktop_entry.state(APPIMAGE) == "absent"
        labels = ["Check for updates once a day"]
        ticks = [bool(get_pref("update_check_on_launch"))]
        if offer_menu:
            labels.insert(0, _ADD_TO_APPS)
            ticks.insert(0, True)

        while True:
            answer, ticks = glass_options(
                self,
                "Welcome to Penultimate",
                _MESSAGE,
                detail="Your notebook folder:",
                path=self.current_workspace_path or "",
                options=list(zip(labels, ticks)),
                buttons=[
                    ("Use another folder…", "change", "ghost"),
                    ("Start", "start", "primary"),
                ],
                # Esc means "fine as it is", not "undo the welcome".
                cancel_value="start",
                # Coming back from the folder picker, the click that brings
                # the window forward landed beside the card and ended it.
                sticky=True,
            )
            if answer != "change":
                break
            self._choose_notebook_folder()

        chosen = dict(zip(labels, ticks))
        set_pref("update_check_on_launch", chosen["Check for updates once a day"])
        if offer_menu:
            set_pref("menu_entry_offered", True)
            if chosen[_ADD_TO_APPS]:
                from ...core import desktop_entry

                try:
                    desktop_entry.write(APPIMAGE)
                except OSError as exc:
                    glass_warn(self, "Could not add Penultimate to your apps", str(exc))

    def _choose_notebook_folder(self) -> None:
        """Move to a folder of the user's choosing, empty or holding notes."""
        current = self.current_workspace_path or ""
        path = QFileDialog.getExistingDirectory(
            self,
            "Where should your notes live?",
            str(Path(current).parent) if current else "",
        )
        if not path or path == current:
            return
        self._leave_current_notebook()
        if not self._load_or_init_workspace(Path(path)):
            return
        self._adopt_notebook(path)
        # The default folder was made a moment ago for this launch alone; left
        # behind, it would sit on the recent list as a second, empty notebook.
        # The trash rather than a delete, so nothing is beyond getting back.
        if current and current == self._created_notebook_folder:
            recent_notebooks.forget(current)
            QFile(current).moveToTrash()
        self._created_notebook_folder = None
