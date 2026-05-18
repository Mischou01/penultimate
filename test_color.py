import sys
from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QTextCursor, QTextCharFormat, QColor, QTextDocument
from PyQt6.QtWidgets import QGraphicsTextItem

app = QApplication(sys.argv)
item = QGraphicsTextItem()
item.setHtml('<span style="color:#000000;">Hello</span>')
print("Before clear:", item.toHtml())

cursor = QTextCursor(item.document())
cursor.select(QTextCursor.SelectionType.Document)
fmt = QTextCharFormat()
fmt.clearForeground()
cursor.mergeCharFormat(fmt)
print("After clear:", item.toHtml())
