import sys
from PyQt6.QtWidgets import QApplication, QGraphicsScene, QGraphicsView
from PyQt6.QtCore import Qt
from src.core.text_box_item import TextBoxItem
from src.model.text_box import TextBox

class MockScene(QGraphicsScene):
    def request_navigation(self, nav_type, target):
        print(f"Navigation requested: {nav_type} -> {target}")

app = QApplication(sys.argv)
scene = MockScene()
view = QGraphicsView(scene)

tb = TextBox()
tb.html = "Hello [[World]] and #test"
tb.x = 10
tb.y = 10
tb.width = 200

item = TextBoxItem(tb)
scene.addItem(item)
view.show()

# Simulate a hit
print("Ready")
