import sys
from PyQt6.QtWidgets import QApplication, QGraphicsScene, QGraphicsView, QGraphicsTextItem
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeyEvent

app = QApplication(sys.argv)
scene = QGraphicsScene()
item = QGraphicsTextItem("Test")
scene.addItem(item)
item.setTextInteractionFlags(Qt.TextInteractionFlag.TextEditorInteraction)
item.setFocus()

print("Before:", item.textCursor().blockFormat().indent(), repr(item.toPlainText()))

event = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier)
item.keyPressEvent(event)

print("After:", item.textCursor().blockFormat().indent(), repr(item.toPlainText()))
