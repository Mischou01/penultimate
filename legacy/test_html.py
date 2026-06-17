from PyQt6.QtGui import QTextDocument, QColor, QTextCharFormat, QTextCursor
from PyQt6.QtWidgets import QApplication
import sys

app = QApplication(sys.argv)
doc = QTextDocument("Hello")
# Set default text color
print("Default HTML:")
print(doc.toHtml())

cursor = QTextCursor(doc)
cursor.setPosition(0)
cursor.setPosition(5, QTextCursor.MoveMode.KeepAnchor)
fmt = QTextCharFormat()
fmt.setForeground(QColor("#ff0000"))
cursor.mergeCharFormat(fmt)

print("\nWith explicit color HTML:")
print(doc.toHtml())
