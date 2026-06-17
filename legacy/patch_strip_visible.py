import sys

file_path = "src/ui/main_window.py"
with open(file_path, "r") as f:
    content = f.read()

old_paint = """    def paintEvent(self, event) -> None:
        if not self._is_hovered:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        
        color = QColor(120, 120, 120, 40)
        painter.fillRect(self.rect(), color)
        
        painter.setPen(QPen(QColor(120, 120, 120, 200), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        
        center_y = self.height() / 2
        center_x = self.width() / 2"""

new_paint = """    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        
        center_y = self.height() / 2
        center_x = self.width() / 2

        if not self._is_hovered:
            # Draw a subtle indicator line when not hovered so it's discoverable
            painter.setPen(QPen(QColor(150, 150, 150, 80), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(int(center_x), int(center_y - 15), int(center_x), int(center_y + 15))
            return
            
        color = QColor(120, 120, 120, 40)
        painter.fillRect(self.rect(), color)
        
        painter.setPen(QPen(QColor(120, 120, 120, 200), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))"""

content = content.replace(old_paint, new_paint)
with open(file_path, "w") as f:
    f.write(content)
print("Updated paint event.")
