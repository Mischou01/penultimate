import sys

file_path = "src/ui/main_window.py"
with open(file_path, "r") as f:
    content = f.read()

old_init = """    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedWidth(12)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._is_hovered = False
        self._is_sidebar_visible = True
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)"""

new_init = """    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedWidth(12)
        from PyQt6.QtWidgets import QSizePolicy
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._is_hovered = False
        self._is_sidebar_visible = True
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)"""

if old_init in content:
    content = content.replace(old_init, new_init)
    with open(file_path, "w") as f:
        f.write(content)
    print("Patched SidebarHoverStrip size policy.")
else:
    print("Could not find __init__ in main_window.py")
