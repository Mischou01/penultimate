import sys
from PyQt6.QtWidgets import QApplication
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
scene.insert_text_table(2)
print("Contains table?", "table" in item.toHtml().lower())
print(item.toHtml())
