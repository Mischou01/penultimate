import sys
from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeyEvent
from src.core.canvas_scene import CanvasScene
from src.core.text_box_item import TextBoxItem
from src.model.text_box import TextBox

app = QApplication(sys.argv)
scene = CanvasScene()
tb_model = TextBox(x=10, y=10, html="<p>Test</p>")
item = TextBoxItem(tb_model)
scene.addItem(item)
item.setFocus()
item.begin_editing()

# Press tab
event1 = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier)
item.keyPressEvent(event1)
print("After 1st tab:", repr(item.toPlainText()))

# Press tab again
event2 = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier)
item.keyPressEvent(event2)
print("After 2nd tab:", repr(item.toPlainText()))
print("Cursor in table?", item.textCursor().currentTable() is not None)
