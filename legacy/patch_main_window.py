import sys

file_path = "src/ui/main_window.py"
with open(file_path, "r") as f:
    content = f.read()

# Imports injection
imports_to_add = """from PyQt6.QtGui import QPainter, QPainterPath, QPen, QColor
from PyQt6.QtCore import pyqtSignal

class SidebarHoverStrip(QWidget):
    toggled = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedWidth(12)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._is_hovered = False
        self._is_sidebar_visible = True
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)

    def set_sidebar_visible(self, visible: bool) -> None:
        self._is_sidebar_visible = visible
        self.update()

    def enterEvent(self, event) -> None:
        self._is_hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._is_hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.toggled.emit()
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:
        if not self._is_hovered:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        
        color = QColor(120, 120, 120, 40)
        painter.fillRect(self.rect(), color)
        
        painter.setPen(QPen(QColor(120, 120, 120, 200), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        
        center_y = self.height() / 2
        center_x = self.width() / 2
        
        path = QPainterPath()
        if self._is_sidebar_visible:
            path.moveTo(center_x + 2, center_y - 5)
            path.lineTo(center_x - 2, center_y)
            path.lineTo(center_x + 2, center_y + 5)
        else:
            path.moveTo(center_x - 2, center_y - 5)
            path.lineTo(center_x + 2, center_y)
            path.lineTo(center_x - 2, center_y + 5)
            
        painter.drawPath(path)
"""

if "class SidebarHoverStrip" not in content:
    # insert before MainWindow class
    parts = content.split("class MainWindow(QMainWindow):")
    content = parts[0] + imports_to_add + "\n\nclass MainWindow(QMainWindow):" + parts[1]

# Now, add it to layout
old_layout = """        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._sidebar)
        body.addWidget(self._view, stretch=1)
        root_layout.addLayout(body)"""

new_layout = """        self._hover_strip = SidebarHoverStrip()
        self._hover_strip.toggled.connect(self._on_sidebar_toggled)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._sidebar)
        body.addWidget(self._hover_strip)
        body.addWidget(self._view, stretch=1)
        root_layout.addLayout(body)"""

content = content.replace(old_layout, new_layout)

# Replace the connection to toolbar
old_conn = "self._toolbar.sidebar_toggled.connect(self._on_sidebar_toggled)"
new_conn = "# self._toolbar.sidebar_toggled removed"
content = content.replace(old_conn, new_conn)

# Update sidebar toggled logic
old_toggle_logic = """    def _on_sidebar_toggled(self) -> None:
        self._sidebar.setVisible(not self._sidebar.isVisible())"""

new_toggle_logic = """    def _on_sidebar_toggled(self) -> None:
        is_visible = not self._sidebar.isVisible()
        self._sidebar.setVisible(is_visible)
        self._hover_strip.set_sidebar_visible(is_visible)"""

content = content.replace(old_toggle_logic, new_toggle_logic)

with open(file_path, "w") as f:
    f.write(content)
print("Added hover strip to main window.")
