from PyQt6.QtWidgets import QApplication, QComboBox, QVBoxLayout, QWidget, QListView
from PyQt6.QtCore import Qt
import sys

app = QApplication(sys.argv)
w = QWidget()
l = QVBoxLayout(w)
c = QComboBox()
c.addItems(["Dot Grid", "Grid", "Lines", "Cornell"])
view = QListView()
c.setView(view)
view.parentWidget().setStyleSheet("background: transparent; border: none;")
view.parentWidget().setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint)
view.parentWidget().setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

c.setStyleSheet("""
QComboBox QAbstractItemView {
    border: 1px solid red;
    border-radius: 10px;
    background: white;
    outline: none;
}
QComboBox QAbstractItemView::item {
    border-radius: 5px;
    padding: 4px;
}
""")
l.addWidget(c)
w.show()
