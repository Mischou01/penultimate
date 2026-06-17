"""Throwaway probe: can we hide the OS cursor and paint our own for the pen?

Run it twice and, while moving the PEN over the window, count visible cursors:

    .venv/bin/python cursor_probe.py                      # native Wayland (your default)
    QT_QPA_PLATFORM=xcb .venv/bin/python cursor_probe.py  # XWayland

The window sets a BLANK cursor and paints a red circle at the stylus position.
What we need to know for each platform:
  (a) Do you see ONE cursor (just the red circle) -> painted-cursor fix is viable.
  (b) Do you see TWO (red circle + the OS arrow/dot) -> hiding the stylus
      cursor fails on that platform, so painting won't help there.
Also move the TRACKPAD/MOUSE over it for comparison.
"""
from PyQt6.QtCore import Qt, QPointF
from PyQt6.QtGui import QPainter, QColor, QPen
from PyQt6.QtWidgets import QApplication, QWidget


class Probe(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Cursor probe — move the PEN over me, count cursors")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.resize(700, 500)
        self.setCursor(Qt.CursorShape.BlankCursor)  # hide OS cursor
        self.setMouseTracking(True)
        self._pos = QPointF(350, 250)
        self._src = "none"

    def tabletEvent(self, e):
        self._pos = e.position()
        self._src = "PEN (tablet)"
        self.update()
        e.accept()

    def mouseMoveEvent(self, e):
        self._pos = e.position()
        self._src = "mouse/trackpad"
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor("#202830"))
        p.setPen(QPen(QColor("#ff4040"), 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(self._pos, 18, 18)
        p.setPen(QColor("#ffffff"))
        p.drawText(12, 24, f"last input: {self._src}  —  count the cursors you see")
        p.end()


if __name__ == "__main__":
    app = QApplication([])
    w = Probe()
    w.show()
    w.raise_()
    w.activateWindow()
    print(f"[probe] window shown on platform: {app.platformName()} — "
          f"look for a dark 700x500 window titled 'Cursor probe'. Ctrl-C here to quit.",
          flush=True)
    app.exec()
