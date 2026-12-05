"""Record where Qt cuts the lines of text boxes, for the phone's port of its line
layout (android/render/.../text/QtLineLayout.kt and QtBreaks.kt).

For every paragraph, ``spec/render/text.json`` holds its text as Qt holds it
(U+2028 for a line break, U+FFFC for a formula), Qt's own measure of each
UTF-16 unit (advance, ascent, descent, in 1/64 px), so the port is checked on
its rules alone, not on how another platform measures the font; and, at
several box widths, Qt's lines: start, length with trailing spaces, ascent,
descent, height and natural width.

The text comes from the spec notebook's text boxes and from paragraphs written
here to cover what wraps differently elsewhere: hyphens, slashes and URLs,
quotes, numbers, tabs, line breaks, mixed sizes and monospace.

    QT_QPA_PLATFORM=offscreen .venv/bin/python spec/make_text_golden.py
    # a notebook of your own, kept out of the repo:
    QT_QPA_PLATFORM=offscreen .venv/bin/python spec/make_text_golden.py --notebook ~/notes/Q13 --out /tmp/q13_text.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.device import set_this_device  # noqa: E402

# Pages record the device that edited them: never the machine that ran this.
set_this_device({"kind": "laptop", "name": "Spec laptop"})
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

HERE = Path(__file__).resolve().parent
OUT = HERE / "render" / "text.json"
WIDTHS = (70, 120, 190, 280, 400, 560)

HEAD = '<head><meta name="qrichtext" content="1" /><meta charset="utf-8" /><style type="text/css">\np, li { white-space: pre-wrap; }\n</style></head>'
BODY = "<body style=\" font-family:'Adwaita Sans'; font-size:10pt; font-weight:400; font-style:normal;\">"
P = '<p style=" margin-top:0px; margin-bottom:0px; margin-left:0px; margin-right:0px; -qt-block-indent:0; text-indent:0px;">'
EMPTY = '<p style="-qt-paragraph-type:empty; margin-top:0px; margin-bottom:0px; margin-left:0px; margin-right:0px; -qt-block-indent:0; text-indent:0px;{}"><br /></p>'

PARAGRAPHS = [
    "Säuren in Wasser reagieren zu sauren Lösungen. Diese enthalten Oxonium-Ionen und Hydroxid-Ionen im Gleichgewicht.",
    "Websites ausdrucken als PDF, auf Stick (+ Code + Seminar-Arbeit) und abgeben; Menschenrechte/-würde, Gleichheit, Freiheit.",
    "Quelle: http://www.physics.uwyo.edu/~rudim/ArchHistExSci56_2002.pdf und https://example.org/a/b?c=d&e=f#g",
    "Er sagte: „Das ist ‚schön‘ und “quoted” text“, dann (siehe [1], {2}) weiter... Wirklich?! Ja!",
    "Preise: 3,50 € bzw. $12.99 oder 25 %; Temperatur −3 °C bis +4,5 °C; Seite 12–14, 1/2, 3.14159, 1,000,000.",
    "zwei Halb-Ellipsen, an der x-Achse gespiegelt mit Abstand 2 voneinander (zylinder-förmig) — ein Gedankenstrich - und ein Minus.",
    "Ein sehrsehrsehrlangeswortohnejedeMöglichkeitzumUmbrechenmittendrinwasnun und danach normal weiter.",
    "a) Bildung\tdes Nitrosyl-Ions:\tHNO2 + H3O+ → NO+ + 2 H2O\tfertig",
    "-> Menschenrechte, gleichheit, Freiheit, ... => Folgerung <=> Äquivalenz | Strich _unter_ *Stern* ~Tilde~",
    "Erste Zeile<br />zweite Zeile nach einem Umbruch<br /><br />und eine nach einer leeren",
    "Text mit <span style=\" font-size:16pt;\">großer Schrift</span> mittendrin und <span style=\" font-size:7pt;\">kleiner</span> danach.",
    "Normal <span style=\" font-family:'monospace';\">\\begin{equation} \\mathrm{St} = \\frac{fD}{U} \\approx 0.2 \\end{equation}</span> normal.",
    "<b>Fett gedruckt</b> und <i>kursiv gesetzt, ff fi fl</i> und <b><i>beides zusammen</i></b> sowie unterstrichen.",
    "Doppelte  Leerzeichen   und Leerzeichen am Ende   ",
    "   Leerzeichen am Anfang einer Zeile, dann Text.",
    "non\u00a0breaking\u00a0spaces\u00a0hold\u00a0these\u00a0words\u00a0together and these not",
]


def html_for(paragraphs: list[str], extra: str = "") -> str:
    blocks = [P + p + "</p>" for p in paragraphs]
    blocks.insert(3, EMPTY.format(" font-size:16pt;"))
    blocks.insert(6, EMPTY.format(""))
    return f"<html>{HEAD}{BODY}\n" + "\n".join(blocks) + extra + "</body></html>"


def q64(v: float) -> int:
    return round(v * 64)


def block_data(block, device) -> dict:
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QFontMetrics, QFontMetricsF, QTextCharFormat, QTextDocument, QTextLayout

    text = block.text()
    units = text.encode("utf-16-le")
    n = len(units) // 2
    adv, asc, desc, rb, obj = [0] * n, [0] * n, [0] * n, [0] * n, []
    layout = block.layout()
    it = block.begin()
    while not it.atEnd():
        frag = it.fragment()
        it += 1
        fmt = frag.charFormat()
        start = frag.position() - block.position()
        ftext = frag.text()
        fm = QFontMetricsF(fmt.font(), device)
        if fmt.isImageFormat():
            # A formula: room held by a blank image resource (desktop math_object.py),
            # placed as QTextDocumentLayout::resizeInlineObject places it.
            image = block.document().resource(QTextDocument.ResourceType.ImageResource, QUrl(fmt.toImageFormat().name()))
            for k in range(len(ftext)):
                i = start + k
                obj.append(i)
                line = layout.lineForTextPosition(i)
                adv[i] = q64(line.cursorToX(i + 1)[0] - line.cursorToX(i)[0])
                height = image.height() * (adv[i] / 64) / image.width() if image is not None and image.width() > 0 else 0.0
                align = fmt.verticalAlignment()
                if align == QTextCharFormat.VerticalAlignment.AlignMiddle:
                    half_x = QFontMetrics(fmt.font()).xHeight() / 2.0
                    asc[i], desc[i] = q64((height + half_x) / 2), q64((height - half_x) / 2)
                elif align == QTextCharFormat.VerticalAlignment.AlignBaseline:
                    d = QFontMetricsF(fmt.font()).descent()
                    asc[i], desc[i] = q64(height - d), q64(d)
                else:
                    asc[i], desc[i] = q64(height), 0
            continue
        # Each unit's advance as Qt shapes the fragment: from its caret position to
        # the next (kerning sits on the left glyph of a pair, as HarfBuzz puts it).
        shaped = QTextLayout(ftext, fmt.font(), device)
        shaped.beginLayout()
        while (made := shaped.createLine()).isValid():  # a line break starts another line
            made.setLineWidth(1e7)
        shaped.endLayout()
        units_here = len(ftext.encode("utf-16-le")) // 2
        for k in range(units_here):
            line = shaped.lineForTextPosition(k)
            adv[start + k] = q64(line.cursorToX(k + 1)[0]) - q64(line.cursorToX(k)[0])
        u = 0
        for ch in ftext:
            i = start + u
            asc[i], desc[i] = q64(fm.ascent()), q64(fm.descent())
            # How far the glyph reaches past its advance (a negative right bearing).
            rb[i] = q64(max(0.0, -fm.rightBearing(ch)))
            if ord(ch) > 0xFFFF:
                asc[i + 1], desc[i + 1] = asc[i], desc[i]
                u += 2
            else:
                u += 1
    empty = QFontMetricsF(block.charFormat().font(), device)
    return {
        "text": text, "adv": adv, "asc": asc, "desc": desc, "rb": rb, "obj": obj,
        "empty": [q64(empty.ascent()), q64(empty.descent())],
        "indent": q64(block.blockFormat().textIndent()),
    }


def lines_of(block) -> dict:
    layout = block.layout()
    out = []
    for i in range(layout.lineCount()):
        line = layout.lineAt(i)
        out.append([line.textStart(), line.textLength(), q64(line.ascent()), q64(line.descent()),
                    q64(line.height()), q64(line.naturalTextWidth())])
    widths = [q64(layout.lineAt(i).width()) for i in range(layout.lineCount())]
    return {"width": widths[-1] + (q64(block.blockFormat().textIndent()) if len(widths) == 1 else 0), "lines": out}


def box_cases(name: str, box, device, widths) -> list[dict]:
    from src.core.text_box_item import TextBoxItem

    item = TextBoxItem(box)
    doc = item.document()
    doc.size()  # lays the document out
    blocks = []
    block = doc.begin()
    while block.isValid():
        blocks.append(block)
        block = block.next()
    data = [block_data(b, device) for b in blocks]
    for d in data:
        d["runs"] = []
    for w in widths:
        if w is not None:
            doc.setTextWidth(w)
            doc.size()
        for d, b in zip(data, blocks):
            d["runs"].append(lines_of(b))
    return [{"name": name, "blocks": data}]


def tab_stop(device) -> int:
    from src.core.text_box_item import TextBoxItem
    from src.model.text_box import TextBox

    item = TextBoxItem(TextBox(html=f"<html>{HEAD}{BODY}{P}\tx</p></body></html>", width=500, auto_width=False))
    line = item.document().begin().layout().lineAt(0)
    return q64(line.cursorToX(1)[0])


def build(notebook: Path | None) -> dict:
    from PySide6.QtWidgets import QApplication

    _app = QApplication.instance() or QApplication([])
    from src.core import note_font, text_dpi
    from src.io.file_io import load_workspace
    from src.model.text_box import TextBox

    note_font.register()
    device = text_dpi.layout_device()
    cases = box_cases("written here", TextBox(html=html_for(PARAGRAPHS), width=560, auto_width=False), device, WIDTHS)
    sources = [notebook] if notebook else [HERE / "fixtures" / "notebook", HERE / "fixtures" / "edge_cases"]
    for folder in sources:
        os.chdir(folder)
        book = load_workspace(folder)
        for section in book.sections:
            for page in section.pages:
                page.load_content(folder)
                for tb in page.text_boxes:
                    # None: the width the desktop gives the box itself.
                    widths = (None,) if notebook else (None, *WIDTHS)
                    cases += box_cases(f"{section.title} › {page.title} · {tb.uid}", tb, device, widths)
    return {"tab_stop": tab_stop(device), "cases": cases}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--notebook", type=Path)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    data = build(args.notebook.resolve() if args.notebook else None)
    args.out.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n")
    lines = sum(len(r["lines"]) for c in data["cases"] for b in c["blocks"] for r in b["runs"])
    print(f"wrote {args.out}: {len(data['cases'])} boxes, {lines} lines, tab stop {data['tab_stop'] / 64} px")


if __name__ == "__main__":
    main()
