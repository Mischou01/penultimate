import pypdfium2 as pdfium
doc = pdfium.PdfDocument("dummy.pdf")
page = doc[0]
textpage = page.get_textpage()
doc.close()
print(textpage.count_chars())
try:
    print(textpage.get_charbox(0))
except Exception as e:
    print("Error:", e)
