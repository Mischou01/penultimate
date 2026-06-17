import sys
import re

file_path = "src/ui/toolbar.py"
with open(file_path, "r") as f:
    content = f.read()

# Remove sidebar_toggled signal
content = re.sub(r"\s*sidebar_toggled = pyqtSignal\(\)\n", "\n", content)

# Remove the button creation and addition to layout
old_btn_code = """        self._sidebar_toggle_btn = QToolButton()
        self._sidebar_toggle_btn.setText("🕮")
        self._sidebar_toggle_btn.setToolTip("Toggle Sidebar")
        self._sidebar_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._sidebar_toggle_btn.setFixedSize(36, 36)
        self._sidebar_toggle_btn.clicked.connect(self.sidebar_toggled.emit)
        layout.addWidget(self._sidebar_toggle_btn)"""

content = content.replace(old_btn_code, "")

with open(file_path, "w") as f:
    f.write(content)
print("Removed sidebar toggle button from toolbar.")
