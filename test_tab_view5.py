import sys
from PyQt6.QtWidgets import QApplication, QGraphicsView
from PyQt6.QtCore import Qt, QTimer, QEvent
from PyQt6.QtGui import QKeyEvent
from src.core.canvas_scene import CanvasScene
from src.core.text_box_item import TextBoxItem
from src.model.text_box import TextBox

app = QApplication(sys.argv)
scene = CanvasScene()
tb_model = TextBox(x=10, y=10, html="<p></p>")
item = TextBoxItem(tb_model)
scene.addItem(item)
item.setFocus()
item.begin_editing()

view = QGraphicsView(scene)
view.show()

def run_test():
    print("Is editing?", item.is_editing())
    app.quit()

QTimer.singleShot(100, run_test)
app.exec()
