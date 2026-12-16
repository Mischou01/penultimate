"""Record what the desktop writes after a text box is typed in and formatted,
for the phone's text editing (android/format/.../html/TextEdit.kt).

``spec/fixtures/text_edits.json`` holds two lists. ``written``: html, and how
Qt writes it back after reading it, for the phone's own reader and writer.
``edits``: a box's html, the keys and commands it was given, and the html, the
plain text and the caret the desktop's own ``TextBoxItem`` ends up with.

Positions count UTF-16 units, one for each end of a line, a line break (U+2028)
and a formula (U+FFFC).

    .venv/bin/python spec/make_text_edit_golden.py
    # a notebook of your own, kept out of the repo:
    .venv/bin/python spec/make_text_edit_golden.py --notebook ~/notes/Q13 --out /tmp/q13_text_edits.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

HERE = Path(__file__).resolve().parent
OUT = HERE / "fixtures" / "text_edits.json"

BODY = "<body style=\" font-family:'Adwaita Sans','Penultimate Emoji'; font-size:10pt; font-weight:400; font-style:normal;\">"
P = '<p style=" margin-top:0px; margin-bottom:0px; margin-left:0px; margin-right:0px; -qt-block-indent:0; text-indent:0px;">'
LIST = ' style="margin-top: 0px; margin-bottom: 0px; margin-left: 0px; margin-right: 0px; -qt-list-indent: {};"'
EQN = '<img src="eqn:e1a2b3c4" />'
BIG_EQN = '<span style=" font-size:14pt;"><img src="eqn:e5d6e7f8" style="vertical-align: middle;" /></span>'


HEAD = '<head><meta name="qrichtext" content="1" /><style type="text/css">\np, li { white-space: pre-wrap; }\n</style></head>'


def doc(*blocks: str) -> str:
    return f"<html>{HEAD}{BODY}{''.join(blocks)}</body></html>"


def p(text: str) -> str:
    return f"{P}{text}</p>"


EMPTY = doc()
TWO = doc(p("Erste Zeile"), p("Zweite Zeile"))
STYLED = doc(p('Das ist <span style=" font-weight:700;">fett</span> und <span style=" color:#c0392b;">rot &amp; &lt;gut&gt;</span>.'),
             p('<span style=" font-size:16pt;">Groß</span> und klein'))
BULLETS = doc(p("Vorher"), f"<ul{LIST.format(1)}><li>Eins</li><li>Zwei</li><li>Drei</li></ul>", p("Nachher"))
MATHS = doc(p(f"Sei {EQN} die Änderungsrate,<br />dann gilt"), p(BIG_EQN), p("Ende"))
CHECKS = doc(p("Einkauf"), p("☐ Milch"), p("☑ Brot"))
HEADING = doc('<h2 style=" margin-top:0px;"><span style=" font-size:15pt; font-weight:700;">Titel</span></h2>', p("Text"))

# What Qt makes of html it reads, whole documents and fragments alike.
WRITTEN = {
    "empty": EMPTY,
    "by hand": doc("<p>Mine</p><p>Zwei <b>fett</b>, <i>kursiv</i>, <u>unter</u>, <s>durch</s></p>",
                   "<ul><li>eins</li><li>zwei<ul><li>tief</li></ul></li></ul><ol><li>a</li></ol><h4>Vier</h4><p>Ende</p>"),
    "rule": doc(p("oben"), "<hr />", p("unten")),
    "two tables": doc("<table><tr><td>a</td></tr></table>", "<table><tr><td>b</td></tr></table>"),
    "empty line before a table": doc(p("a"), '<p style="-qt-paragraph-type:empty;"><br /></p>', "<table><tr><td>b</td></tr></table>"),
    "item with a plain line inside its list": doc(f"<ul{LIST.format(1)}><li>a</li>", p("mitten"), "<li>b</li></ul>"),
    "named place": doc(p('vor <a name="hier"></a>nach')),
    "styles": STYLED,
    "maths": MATHS,
    "bullets": BULLETS,
    "nested lists": doc(f"<ul{LIST.format(1)}><li>a<ul type=\"circle\"{LIST.format(2)}><li>b</li><li>c</li></ul></li><li>d</li></ul>",
                        f"<ol start=\"3\"{LIST.format(1)}><li>e</li><li>f<ol type=\"a\"{LIST.format(2)}><li>g</li></ol></li></ol>"),
    "list styles": doc(f'<ul{LIST.format(1)}><li style=" font-size:14pt; font-weight:700;"><span style=" font-size:14pt; font-weight:700;">a</span> b</li>'
                       '<li class="checked">c</li><li class="unchecked">d</li></ul>'),
    "headings": doc("<h1>Groß</h1><h2>Mittel <i>kursiv</i></h2>",
                    '<h3 style=" margin-top:6px;"><span style=" font-size:12.5pt; font-weight:700;">Drei</span></h3>'),
    "empty lines": doc('<p style="-qt-paragraph-type:empty; margin-top:0px; font-size:14pt; font-weight:700;"><br /></p>', p("x"),
                       '<p style="-qt-paragraph-type:empty; margin-top:0px;"><br /></p>'),
    "indents and margins": doc('<p align="center" style=" margin-top:12px; margin-left:18px; -qt-block-indent:2; text-indent:8px;">Mitte</p>',
                               '<p align="right">rechts</p><p align="justify">Block</p>'),
    "colours": doc(p('<span style=" color:#2f8a4c; background-color:rgba(255,221,0,0.352941);">a</span>'
                     '<span style=" background-color:#fff176;">b</span><span style=" color:rgba(10,20,30,0.5);">c</span>')),
    "links": doc(p('vor <a href="https://example.org/?a=1&amp;b=2"><span style=" text-decoration: underline; color:#1f5fa8;">Link</span></a> nach')),
    "code": doc(p('so: <span style=" font-family:\'monospace\'; background-color:rgba(135,131,120,0.156863);">x = 1</span> fertig')),
    "decorations": doc(p('<span style=" text-decoration: underline line-through;">beides</span>'
                         '<span style=" vertical-align:super;">2</span><span style=" vertical-align:sub;">i</span>')),
    "table": doc(p("davor"), '<table border="1" style=" border-color:#8a8678; border-style:solid; border-collapse:collapse;" width="100%" cellspacing="0" cellpadding="6">'
                 f"<tr><td>{p('a')}</td><td>{p('b')}</td></tr><tr><td></td><td>{p('d')}</td></tr></table>", p("danach")),
    "spaces": doc(p("zwei  Leerzeichen\tTab   "), p("&nbsp;hart&#8232;weich")),
}

# (html, what is done to it). See `run` for the commands.
EDITS = {
    "type into an empty box": (EMPTY, [["type", "Hallo Welt"]]),
    "type inside a word": (TWO, [["caret", 5], ["type", "n<&>\"'"]]),
    "return splits": (TWO, [["caret", 5], ["return"], ["type", "x"]]),
    "return at the start": (TWO, [["caret", 12], ["return"]]),
    "returns on empty lines": (TWO, [["caret", 11], ["return"], ["return"], ["type", "y"]]),
    "backspace": (TWO, [["caret", 5], ["back"], ["back"]]),
    "backspace joins": (TWO, [["caret", 12], ["back"]]),
    "delete across lines": (TWO, [["select", 3, 17], ["back"]]),
    "type over lines": (STYLED, [["select", 8, 32], ["type", "neu"]]),
    "delete everything": (STYLED, [["select", 0, 44], ["back"], ["type", "weiter"]]),
    "type after bold": (STYLED, [["caret", 12], ["type", "er"]]),
    "type before bold": (STYLED, [["caret", 8], ["type", "sehr "]]),
    "type at a line's start": (STYLED, [["caret", 30], ["type", "Sehr "]]),
    "join takes the first line's format": (HEADING, [["caret", 6], ["back"]]),
    "join onto an empty line": (doc('<p style="-qt-paragraph-type:empty;"><br /></p>', "<h1>Titel</h1>"), [["caret", 1], ["back"], ["type", "x"]]),
    # Character style
    "bold a word": (TWO, [["select", 0, 5], ["bold"]]),
    "unbold a word": (STYLED, [["select", 8, 12], ["bold"]]),
    "unbold a word selected backwards": (STYLED, [["select", 12, 8], ["bold"]]),
    "bold twice, selected backwards": (TWO, [["select", 5, 1], ["italic"], ["bold"], ["bold"]]),
    "unbold from a bold word on": (STYLED, [["select", 8, 20], ["bold"]]),
    "bold from a plain word on": (STYLED, [["select", 4, 12], ["bold"]]),
    "unbold from the end of the line above": (doc(p("oben"), p('<span style=" font-weight:700;">fett</span>')), [["select", 4, 9], ["bold"]]),
    "bold what comes next": (TWO, [["caret", 5], ["bold"], ["type", " fett"], ["bold"], ["type", " nicht"]]),
    "italic, underline, strike": (TWO, [["select", 0, 5], ["italic"], ["select", 2, 8], ["underline"], ["select", 4, 14], ["strike"]]),
    "colour and back": (TWO, [["select", 0, 11], ["color", "#c0392b"], ["select", 6, 11], ["color", "auto"]]),
    "highlight and off": (TWO, [["select", 0, 11], ["highlight", "#ffdd00"], ["select", 6, 11], ["highlight", None]]),
    "bold on an empty line": (EMPTY, [["bold"], ["type", "fett"], ["return"], ["type", "auch"]]),
    "colour over a formula": (MATHS, [["select", 2, 9], ["color", "#1f5fa8"]]),
    # Markdown
    "bold markdown": (EMPTY, [["type", "Das ist **wichtig** hier"]]),
    "italic markdown": (EMPTY, [["type", "so *schräg* und _so_ auch"]]),
    "strike markdown": (EMPTY, [["type", "~~weg~~ da"]]),
    "code markdown": (EMPTY, [["type", "nimm `x=1` so"]]),
    "no markdown in a sum": (EMPTY, [["type", "2 * 3 * 4 und a_b_c"]]),
    "heading": (EMPTY, [["type", "# Titel"], ["return"], ["type", "Text"]]),
    "second heading on a line with words": (TWO, [["caret", 12], ["type", "## "]]),
    "quote": (EMPTY, [["type", "> Zitat"], ["return"], ["type", "Text"]]),
    "return inside a heading": (HEADING, [["caret", 2], ["return"]]),
    # Lists
    "bullet list": (EMPTY, [["type", "- eins"], ["return"], ["type", "zwei"], ["return"], ["return"], ["type", "Schluss"]]),
    "numbered list": (EMPTY, [["type", "1. eins"], ["return"], ["type", "zwei"]]),
    "numbered from three": (EMPTY, [["type", "3. drei"], ["return"], ["type", "vier"]]),
    "a list after a list": (BULLETS, [["caret", 22], ["type", "- "]]),
    "nest and back": (BULLETS, [["caret", 12], ["tab"], ["caret", 17], ["tab"], ["caret", 12], ["untab"]]),
    "nest twice": (BULLETS, [["caret", 12], ["tab"], ["tab"]]),
    "backspace leaves the list": (BULLETS, [["caret", 12], ["back"]]),
    "backspace on a nested item": (BULLETS, [["caret", 12], ["tab"], ["back"]]),
    "return in the middle of a list": (BULLETS, [["caret", 14], ["return"]]),
    "return on an emptied item": (BULLETS, [["select", 12, 16], ["back"], ["return"], ["type", "mitten"]]),
    "delete an item": (BULLETS, [["select", 11, 16], ["back"]]),
    "delete the whole list": (BULLETS, [["select", 7, 21], ["back"]]),
    "bullet the selection": (TWO, [["select", 2, 14], ["list", "bullet"]]),
    "number one line": (TWO, [["caret", 12], ["list", "numbered"]]),
    "bullet an indented line": (TWO, [["caret", 12], ["tab"], ["list", "bullet"]]),
    "bold list item": (BULLETS, [["select", 7, 11], ["bold"], ["caret", 11], ["return"], ["type", "neu"]]),
    "checklist": (EMPTY, [["type", "[] Milch"], ["return"], ["type", "[x] Brot"]]),
    "checklist by command": (TWO, [["select", 0, 14], ["list", "check"]]),
    "tick": (CHECKS, [["tick", 8], ["tick", 16]]),
    # Indents
    "indent a line": (TWO, [["caret", 0], ["tab"], ["tab"], ["untab"]]),
    "backspace on an indented line": (TWO, [["caret", 12], ["tab"], ["back"], ["back"]]),
    "tab inside a line": (TWO, [["caret", 5], ["tab"], ["type", "x"]]),
    "indent two lines": (TWO, [["select", 2, 14], ["tab"]]),
    # Formulas and line breaks
    "type after a formula": (MATHS, [["caret", 5], ["type", "x"]]),
    "type beside a lone formula": (MATHS, [["caret", 36], ["type", " x"]]),
    "delete a formula": (MATHS, [["caret", 5], ["back"]]),
    "delete a line break": (MATHS, [["caret", 25], ["back"]]),
    "return after a formula": (MATHS, [["caret", 5], ["return"], ["type", "y"]]),
}


def units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def run(item, steps: list[list]) -> None:
    """Give *item* the keys and commands a person would."""
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent, QTextCharFormat, QTextCursor, QTextListFormat

    from src.core import restyle, text_commands

    def key(code, text="", mods=Qt.KeyboardModifier.NoModifier):
        item.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, code, mods, text))

    for step in steps:
        name, args = step[0], step[1:]
        cursor = item.textCursor()
        fmt = QTextCharFormat()
        if name == "type":
            for ch in args[0]:
                key(Qt.Key.Key_Space if ch == " " else 0, ch)
        elif name == "return":
            key(Qt.Key.Key_Return, "\r")
        elif name == "back":
            key(Qt.Key.Key_Backspace)
        elif name in ("tab", "untab"):
            # Two quick Tabs on an empty line insert a table; the phone has no such gesture.
            item._last_tab_keypress_monotonic = 0.0
            key(Qt.Key.Key_Tab if name == "tab" else Qt.Key.Key_Backtab)
        elif name in ("caret", "select"):
            cursor.setPosition(args[0])
            if name == "select":
                cursor.setPosition(args[1], QTextCursor.MoveMode.KeepAnchor)
            item.setTextCursor(cursor)
        elif name == "bold":
            text_commands.set_char_style(item, bold=item._shown_char_format().fontWeight() != 700)
        elif name == "italic":
            text_commands.set_char_style(item, italic=not item._shown_char_format().fontItalic())
        elif name == "underline":
            text_commands.set_char_style(item, underline=not item._shown_char_format().fontUnderline())
        elif name == "strike":
            fmt.setFontStrikeOut(not item._shown_char_format().fontStrikeOut())
            text_commands.merge_char_format(cursor, fmt)
            item.setTextCursor(cursor)
        elif name == "color":
            text_commands.set_char_color(item, args[0])
        elif name == "highlight":
            restyle.set_highlight(cursor, args[0])
            item.setTextCursor(cursor)
        elif name == "list":
            if args[0] == "check":
                text_commands.insert_checklist(item)
            else:
                text_commands.insert_list(item, QTextListFormat.Style.ListDisc if args[0] == "bullet" else QTextListFormat.Style.ListDecimal)
        elif name == "tick":
            item._toggle_checkbox_block(item.document().findBlock(args[0]))
        else:
            raise ValueError(name)


def build(notebook: Path | None = None) -> dict:
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from src.core import note_font
    from src.core.text_box_item import TextBoxItem
    from src.model.text_box import TextBox

    note_font.register()
    kept = []

    def opened(html: str) -> TextBoxItem:
        kept.append(TextBoxItem(TextBox(html=html, auto_width=False, width=400.0)))
        return kept[-1]

    def saved(html: str) -> str:
        """*html* as a text box saves it once it has been read from a file."""
        return opened(html).toHtml()

    written = dict(WRITTEN)
    if notebook is not None:
        for file in sorted(notebook.rglob("*.page")):
            if any(part.startswith(".") for part in file.relative_to(notebook).parts):
                continue
            for box in json.loads(file.read_text(encoding="utf-8")).get("text_boxes", []):
                written[f"{file.stem}/{box['uid']}"] = box["html"]

    edits = []
    for name, (html, steps) in EDITS.items():
        item = opened(html)
        item.begin_editing()
        cursor = item.textCursor()
        cursor.setPosition(0)
        item.setTextCursor(cursor)
        run(item, steps)
        edits.append({
            "name": name, "html": html, "steps": steps,
            "written": saved(item.toHtml()),
            "text": item.document().toRawText().replace(" ", "\n"),
            "caret": item.textCursor().position(),
        })
    result = {
        "written": [{"name": n, "html": h, "written": saved(h)} for n, h in written.items()],
        "edits": edits,
    }
    app.processEvents()
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--notebook", type=Path)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    args.out.write_text(json.dumps(build(args.notebook), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(args.out)
    sys.stdout.flush()
    # Qt tearing down a scene-less item's timers at exit can crash; the file is written.
    os._exit(0)


if __name__ == "__main__":
    main()
