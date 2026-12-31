"""Notifications outside the window: notify-send on Linux, the tray elsewhere."""

from __future__ import annotations

import html
import os
import shutil
import signal
import sys
from dataclasses import dataclass
from typing import Protocol

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Signal
from PySide6.QtWidgets import QApplication, QSystemTrayIcon


class Notice(Protocol):
    """What can be shown. Showing another with the same key is a new one."""

    key: str
    title: str
    text: str


@dataclass(frozen=True)
class ConflictNotice:
    """Pages that wait for a choice between two versions."""

    title: str
    text: str
    key: str = "conflicts"


class _NotifySend(QObject):
    """Linux: libnotify's own command. It waits for the click and prints it."""

    clicked = Signal(object)  # the Notice

    def __init__(self, exe: str, parent: QObject) -> None:
        super().__init__(parent)
        self._exe = exe
        self._open: dict[str, QProcess] = {}

    def show(self, notice: Notice) -> None:
        self._run(notice, ["--action=default=Open"])

    def _run(self, notice: Notice, extra: list[str]) -> None:
        process = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        if getattr(sys, "frozen", False):
            # The packaged app points this at its own libraries, which the
            # system's command must not load.
            original = env.value("LD_LIBRARY_PATH_ORIG")
            env.remove("LD_LIBRARY_PATH")
            if original:
                env.insert("LD_LIBRARY_PATH", original)
        process.setProcessEnvironment(env)

        def finished(code: int, _status) -> None:
            if self._open.get(notice.key) is process:
                del self._open[notice.key]
            if code == 0 and bytes(process.readAllStandardOutput()).strip() == b"default":
                self.clicked.emit(notice)
            elif code == 1 and extra and b"nknown option" in bytes(process.readAllStandardError()):
                self._run(notice, [])  # libnotify before 0.8 has no actions
            process.deleteLater()

        process.finished.connect(finished)
        self._open[notice.key] = process
        process.start(self._exe, [
            "--app-name=Penultimate", "--icon=penultimate",
            "--hint=string:desktop-entry:penultimate", *extra,
            "--", notice.title, html.escape(notice.text, quote=False),
        ])

    def withdraw(self, key: str) -> None:
        process = self._open.pop(key, None)
        if process is not None and process.processId():
            os.kill(process.processId(), signal.SIGINT)  # it takes its notification down with it

    def stop(self) -> None:
        running = list(self._open.values())
        for key in list(self._open):
            self.withdraw(key)
        for process in running:
            process.waitForFinished(300)


class _Tray(QObject):
    """Windows, and desktops with a tray: the icon is there only while a notification is."""

    clicked = Signal(object)

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._icon = QSystemTrayIcon(QApplication.windowIcon(), self)
        self._icon.messageClicked.connect(self._on_clicked)
        self._shown: Notice | None = None

    def show(self, notice: Notice) -> None:
        self._shown = notice
        self._icon.show()
        self._icon.showMessage(notice.title, notice.text, QApplication.windowIcon())

    def _on_clicked(self) -> None:
        if self._shown is not None:
            self.clicked.emit(self._shown)
            self.withdraw(self._shown.key)

    def withdraw(self, key: str) -> None:
        if self._shown is not None and self._shown.key == key:
            self.stop()

    def stop(self) -> None:
        self._shown = None
        self._icon.hide()


def _notify_send() -> str | None:
    return shutil.which("notify-send") if sys.platform.startswith("linux") else None


def available() -> bool:
    """Whether this computer can show any."""
    return _notify_send() is not None or (
        QSystemTrayIcon.isSystemTrayAvailable() and QSystemTrayIcon.supportsMessages()
    )


class Notifier(QObject):
    """The one way out, whichever this computer has; without any it stays quiet."""

    clicked = Signal(object)  # the Notice

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._way: _NotifySend | _Tray | None = None

    def show(self, notice: Notice) -> None:
        if self._way is None:
            if not available():
                return
            exe = _notify_send()
            self._way = _NotifySend(exe, self) if exe else _Tray(self)
            self._way.clicked.connect(self.clicked)
        self._way.withdraw(notice.key)
        self._way.show(notice)

    def withdraw(self, key: str) -> None:
        if self._way is not None:
            self._way.withdraw(key)

    def stop(self) -> None:
        if self._way is not None:
            self._way.stop()
