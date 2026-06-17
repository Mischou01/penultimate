import sys
import re

file_path = "src/ui/main_window.py"
with open(file_path, "r") as f:
    content = f.read()

# Make sure Qt is imported
if "from PyQt6.QtCore import pyqtSignal, Qt" not in content and "from PyQt6.QtCore import Qt, pyqtSignal" not in content:
    content = content.replace("from PyQt6.QtCore import pyqtSignal", "from PyQt6.QtCore import pyqtSignal, Qt")

with open(file_path, "w") as f:
    f.write(content)
print("Added Qt import.")
