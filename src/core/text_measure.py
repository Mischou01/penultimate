"""How tall a text box will be, from the item that draws it.

For code that writes a box where no canvas is open: the MCP server, and the
page templates it starts from. Laid out for real rather than estimated, so
whatever a box holds — a table, a heading, a formula — takes its true room.
"""

from __future__ import annotations

from pathlib import Path

from ..model.text_box import TextBox

_app = None  # kept: Qt goes down with the last reference to it


def _qt_ready() -> bool:
    """Whether there is a Qt to lay text out with, starting one if need be."""
    global _app
    try:
        from PySide6.QtCore import QLibraryInfo
        from PySide6.QtWidgets import QApplication
    except ImportError:
        return False
    if QApplication.instance() is None:
        plugins = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath), "platforms")
        if not any(plugins.glob("*qoffscreen*")):
            return False  # Qt aborts the process over a platform it lacks
        _app = QApplication(["penultimate", "-platform", "offscreen"])
    return True


def laid_out_height(box: TextBox, point_size: float, family: str = "") -> float | None:
    """*box*'s height, in the given font where it names none; None without Qt."""
    if not _qt_ready():
        return None
    from .text_box_item import TextBoxItem

    item = TextBoxItem(TextBox.from_dict(box.to_dict()))  # an item writes to its box
    if not item.has_written_font:
        item.set_base_point_size(point_size)
        if family:
            item.set_base_family(family)
    return item.document().size().height()
