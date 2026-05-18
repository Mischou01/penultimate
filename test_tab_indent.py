import sys
from PyQt6.QtWidgets import QApplication, QGraphicsTextItem
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeyEvent

app = QApplication(sys.argv)
item = QGraphicsTextItem("Test")
item.setTextInteractionFlags(Qt.TextInteractionFlag.TextEditorInteraction)

print("Before:", item.textCursor().blockFormat().indent(), repr(item.toPlainText()))

event = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier)
item.keyPressEvent(event)

print("After:", item.textCursor().blockFormat().indent(), repr(item.toPlainText()))
