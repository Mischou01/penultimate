import sys
from PyQt6.QtWidgets import QApplication, QGraphicsView
from PyQt6.QtCore import Qt, QTimer, QEvent
from PyQt6.QtGui import QKeyEvent
from src.core.canvas_scene import CanvasScene
from src.core.text_box_item import TextBoxItem
from src.model.text_box import TextBox

class MyTextBoxItem(TextBoxItem):
    def sceneEvent(self, event):
        if event.type() == QEvent.Type.KeyPress:
            print("sceneEvent KeyPress!")
        return super().sceneEvent(event)

app = QApplication(sys.argv)
scene = CanvasScene()
tb_model = TextBox(x=10, y=10, html="<p></p>")
item = MyTextBoxItem(tb_model)
scene.addItem(item)
item.setFocus()
item.begin_editing()

view = QGraphicsView(scene)
view.show()

def run_test():
    event1 = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier, "\t")
    QApplication.sendEvent(view.scene(), event1)
    print("After 1st tab:", repr(item.toPlainText()))
    app.quit()

QTimer.singleShot(100, run_test)
app.exec()
