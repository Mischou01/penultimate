from PyQt6.QtWidgets import QApplication, QGraphicsScene, QGraphicsTextItem
from PyQt6.QtGui import QColor, QTextCursor, QTextCharFormat
import sys

app = QApplication(sys.argv)
scene = QGraphicsScene()
item = QGraphicsTextItem("Hello")
scene.addItem(item)
item.setDefaultTextColor(QColor("#00ff00"))

print("Default Text Color HTML:")
print(item.toHtml())

cursor = item.textCursor()
cursor.setPosition(0)
cursor.setPosition(5, QTextCursor.MoveMode.KeepAnchor)
fmt = QTextCharFormat()
fmt.setForeground(QColor("#ff0000"))
cursor.mergeCharFormat(fmt)

print("\nWith explicit color HTML:")
print(item.toHtml())
