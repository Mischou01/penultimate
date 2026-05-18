import pypdfium2
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtWidgets import QApplication

app = QApplication([])
doc = pypdfium2.PdfDocument(b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] >>\nendobj\nxref\n0 4\n0000000000 65535 f\n0000000009 00000 n\n0000000058 00000 n\n0000000115 00000 n\ntrailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n188\n%%EOF\n")
print(len(doc))
page = doc[0]
bitmap = page.render(scale=4.0)
pil_image = bitmap.to_pil()
data = pil_image.convert("RGBA").tobytes("raw", "RGBA")
qimg = QImage(data, pil_image.width, pil_image.height, QImage.Format.Format_RGBA8888)
# IMPORTANT: Need to keep a reference to `data` or copy QImage.
qimg = qimg.copy() 
print(qimg.width(), qimg.height())
