import sys
from PyQt6.QtWidgets import QApplication
from src.core.media_item_graphics import MediaGraphicsItem
from src.model.media_item import MediaItem

app = QApplication(sys.argv)

item = MediaItem(uid="1", kind="pdf", source_path="test.pdf", x=0, y=0, width=100, height=100, rotation=0, page_index=0)

# Create a small dummy pdf
with open("test.pdf", "wb") as f:
    f.write(b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] >>\nendobj\nxref\n0 4\n0000000000 65535 f\n0000000009 00000 n\n0000000058 00000 n\n0000000115 00000 n\ntrailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n188\n%%EOF\n")

graphics_item = MediaGraphicsItem(item)
print("Graphics item initialized successfully")
print("Pixmap size:", graphics_item.pixmap().size())
print("Text from page:", graphics_item.select_all_pdf_text())
print("Success!")
