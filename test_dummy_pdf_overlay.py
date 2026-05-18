import sys
import pypdfium2 as pdfium
from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtCore import Qt

from src.core.media_item_graphics import MediaGraphicsItem
from src.model.media_item import MediaItem

def main():
    app = QApplication(sys.argv)
    item = MediaItem(kind="pdf", source_path="test.pdf")
    gfx = MediaGraphicsItem(item)
    print("Testing text overlay...")
    gfx._update_text_overlay()
    print("Text overlay done")

if __name__ == '__main__':
    main()
