import pypdfium2 as pdfium

doc = pdfium.PdfDocument("tests/fixtures/sample.pdf")
page = doc[0]
textpage = page.get_textpage()
print(textpage.count_chars())
for i in range(min(5, textpage.count_chars())):
    print(i, textpage.get_charbox(i))
print("text:", textpage.get_text_range(0, 5))
