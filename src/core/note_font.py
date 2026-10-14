"""Notes set in the font they were written in, on every device.

A text box saves its font by name, and each run of its text carries the whole
list — ``'Adwaita Sans','Penultimate Emoji'`` from a GNOME desktop. A device
without the first name (a phone, Windows) skips to the next one it has, and
that was the emoji font: every word took its metrics, with digits twice as
wide, a 17 px space and a 101 px cap height, which threw formula limits a line
down. Lines wrapped elsewhere and the ink drawn around them pointed at nothing.

So the app brings the face its notes are mostly written in, and a list that
would still open on the emoji font gets this device's own text font in front.
"""

from __future__ import annotations

import re
from functools import cache
from pathlib import Path

from PySide6.QtGui import QFontDatabase, QFontInfo, QGuiApplication

from .emoji_font import emoji_family

_FAMILY = "Adwaita Sans"
_ASSETS = Path(__file__).resolve().parent.parent / "assets"
_FILES = ("AdwaitaSans-Regular.ttf", "AdwaitaSans-Italic.ttf")

_CSS_FAMILIES = re.compile(r"(font-family:)([^;\"]*)")


def register() -> None:
    """Load the bundled Adwaita Sans where the system has none. Requires a
    QGuiApplication, and must run before the first box is laid out."""
    if _FAMILY in QFontDatabase.families():
        return
    for name in _FILES:
        QFontDatabase.addApplicationFont(str(_ASSETS / name))
    _installed.cache_clear()


@cache
def _installed(family: str) -> bool:
    return family in QFontDatabase.families()


def led_by_installed(html: str) -> str:
    """*html* with every font list that would open on the emoji font led by a
    text font this device has. Lists that already resolve are left alone."""
    emoji = emoji_family()
    if emoji is None or emoji not in html:
        return html
    fallback = QFontInfo(QGuiApplication.font()).family()
    if not fallback or fallback == emoji:
        return html

    def lead(match: re.Match) -> str:
        names = [name.strip().strip("'\"") for name in match.group(2).split(",")]
        if emoji not in names:
            return match.group(0)
        ahead = names[: names.index(emoji)]
        if any(_installed(name) for name in ahead):
            return match.group(0)
        names.insert(len(ahead), fallback)
        return match.group(1) + ",".join(f"'{name}'" for name in names)

    return _CSS_FAMILIES.sub(lead, html)
