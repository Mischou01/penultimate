import sys
from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QGraphicsTextItem

app = QApplication(sys.argv)
item = QGraphicsTextItem()
item.setHtml('<p>Hello</p>')
item.setDefaultTextColor(QColor("#ff0000"))
print("After default color:", item.toHtml())
