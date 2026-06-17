import sys
import re

file_path = "src/ui/main_window.py"
with open(file_path, "r") as f:
    content = f.read()

# Make it completely invisible again when not hovered
old_paint = """    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        if not self._is_hovered:
            # draw a faint red to see if it is there at all
            painter.fillRect(self.rect(), QColor(255, 0, 0, 50))
            return"""

new_paint = """    def paintEvent(self, event) -> None:
        if not self._is_hovered:
            return
        painter = QPainter(self)"""

content = content.replace(old_paint, new_paint)

# Let's ensure QEnterEvent is not an issue by importing it or using PyQt6 types.
# It doesn't crash on hover, but let's make sure.

with open(file_path, "w") as f:
    f.write(content)
