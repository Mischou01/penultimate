from PyQt6.QtCore import QEvent
from PyQt6.QtWidgets import QApplication
import sys

try:
    print("QEvent.Type(198):", QEvent.Type(198))
    print("QEvent.Type(1):", QEvent.Type(1))
except Exception as e:
    print("Error creating QEvent.Type:", e)
