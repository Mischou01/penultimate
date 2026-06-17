import sys

file_path = "src/ui/main_window.py"
with open(file_path, "r") as f:
    content = f.read()

old_layout = """        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._sidebar)
        body.addWidget(self._hover_strip)
        body.addWidget(self._view, stretch=1)
        root_layout.addLayout(body)"""

new_layout = """        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._hover_strip)
        body.addWidget(self._sidebar)
        body.addWidget(self._view, stretch=1)
        root_layout.addLayout(body)"""

if old_layout in content:
    content = content.replace(old_layout, new_layout)
    with open(file_path, "w") as f:
        f.write(content)
    print("Changed layout order.")
else:
    print("Old layout not found.")
