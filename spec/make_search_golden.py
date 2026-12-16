"""Record what the desktop finds, for android/format/.../search/Search.kt.

``spec/fixtures/search.json`` holds the hits ``core/text_search.py`` returns
over the fixture notebook (with its ``.index/``) and over a handful of made-up
pages, plus what ``fold`` and ``html_to_text`` make of awkward text. Offsets
count characters, so nothing here goes beyond the Basic Multilingual Plane,
where Kotlin counts the same.

    .venv/bin/python spec/make_search_golden.py

With ``--notebook <folder> --out <file>`` it searches a notebook of yours
instead, for words taken from its own pages; check the phone against that with
``./gradlew :format:test -Dsearch=<file>``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

HERE = Path(__file__).resolve().parent
NOTEBOOK = HERE / "fixtures" / "notebook"
OUT = HERE / "fixtures" / "search.json"

NOTEBOOK_QUERIES = ["ableitung", " Ableitung ", "ableitnug", "v(t)=5t", "e", "der", "die ", "a4", "übung", "zzz", "", "  "]

# Title, text boxes as html, handwriting as (text, rect).
PAGES = [
    ("Lineare Algebra", ["<p>Die lineare Abbildung ist <b>linear</b>.</p><p>Linear!</p>"], [("linear maps", [1, 2, 3, 4])]),
    ("Kapitel 3", [], [("Chapter 3 : linear", [10.5, 20, 100, 20]), ("maps .", [10, 45, 60, 20])]),
    ("Eigenwerte", [], [("Eigenvolues und", [0, 0, 50, 10]), ("Eigenvektoren", [0, 20, 50, 10])]),
    ("für Straße", ["<p>Größe &amp; Maß &lt;b&gt; &#252;ber</p>"], [("Große fur die Strasse", None)]),
    ("Langer Text", ["<p>" + "wort " * 30 + "Ziel" + " ende" * 30 + "</p>"], [("x² + ½ = Σς Ⅷ", [1, 1])]),
    ("ziel im Titel", [], []),
    ("ΑΣ", ["<head><style>p { color: red }</style></head><body><p>a<br/>b</p><ul><li>c</li><li>d</li></ul>￼e&nbsp;f g</body>"], [("", [0, 0, 1, 1]), ("red", [5, 6, 7, 8])]),
]
MADE_QUERIES = [
    "linear", "LINEAR", "chapter 3: linear maps", "linearmaps", "lin ear", "eigenvalues", "eigenvectoren", "und eigen",
    "straße", "strasse", "größe", "über", "für", "ziel", "wort", "x2", "x²", "σσ", "ας", "red", "a b", "c d", "e f g", "<b>", "titel",
    "eigenwelten", "chaptre 3 linaer maps", "!", "...", "maps",
]
FOLDS = ["Chapter 3 : linear maps .", "Größe", "für", "x² ½ Ⅷ", "ΑΣ ς", "ﬁn", "Ǆ", "ä", "µ", "ÅÉî", "①", "_-…", "日本語 ７", "ıİ"]
PLAINS = ["", "<p></p>", "a < b", "<P>x</P><DIV>y</DIV >z", "<style>\n.x{}\n</style>t", "<h1>H</h1><h2>I</h2>\n\n j", "&amp;lt; &#x41;&#66;", "a  b", "<img src='x'/>￼ t", "<table><tr><td>1</td><td>2</td></tr></table>"]


def _hit(hit) -> dict:
    return {
        "page": hit.page_uid, "section": hit.section_title, "title": hit.page_title, "kind": hit.kind, "box": hit.text_box_uid,
        "snippet": hit.snippet, "start": hit.snippet_match_start, "len": hit.snippet_match_len, "count": hit.match_count,
        "rect": list(hit.ink_rect) if hit.ink_rect else None, "approximate": hit.approximate,
    }


def _search(folder: Path, queries) -> list[dict]:
    from src.core.text_search import search_notebook
    from src.io import ink_index
    from src.io.file_io import load_workspace

    notebook = load_workspace(folder)
    for section in notebook.sections:
        for page in section.pages:
            page.load_content(str(folder))
    reader = ink_index.reader(folder)
    if queries is None:
        # Every 25th word the notebook holds, and the same with a letter dropped.
        words: dict[str, None] = {}
        for section in notebook.sections:
            for page in section.pages:
                for text in [page.title, *(b.plain_text() for b in page.text_boxes), *(str(line.get("text")) for line in reader(page.uid))]:
                    words.update(dict.fromkeys(w for w in text.split() if max(w) < "\ud800"))
        picked = list(words)[::25]
        queries = picked + [w[:2] + w[3:] for w in picked if len(w) > 5]
    return [{"query": q, "hits": [_hit(h) for h in search_notebook(notebook.sections, q, ink=reader)]} for q in queries]


def build() -> dict:
    from src.core.text_search import fold, html_to_text, search_notebook
    from src.model.text_box import TextBox

    pages = []
    ink = {}
    for n, (title, boxes, lines) in enumerate(PAGES):
        uid = f"made{n}"
        pages.append(SimpleNamespace(uid=uid, title=title, text_boxes=[TextBox(uid=f"{uid}-{i}", html=h) for i, h in enumerate(boxes)]))
        ink[uid] = [{"text": text, "rect": rect} for text, rect in lines]
    made = [SimpleNamespace(uid="s", title="Made up", pages=pages)]

    return {
        "notebook": _search(NOTEBOOK, NOTEBOOK_QUERIES),
        "pages": [{"uid": p.uid, "title": p.title, "boxes": [{"uid": b.uid, "html": b.html} for b in p.text_boxes], "ink": ink[p.uid]} for p in pages],
        "made": [{"query": q, "hits": [_hit(h) for h in search_notebook(made, q, ink=ink.get)]} for q in MADE_QUERIES],
        "fold": [{"text": t, "folded": fold(t)[0], "from": fold(t)[1]} for t in FOLDS],
        "plain": [{"html": h, "text": html_to_text(h)} for h in PLAINS],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--notebook", type=Path)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    if args.notebook and args.out == OUT:
        parser.error("--notebook needs --out: the fixture holds nothing of yours")
    made = {"folder": str(args.notebook), "notebook": _search(args.notebook, None)} if args.notebook else build()
    args.out.write_text(json.dumps(made, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(args.out)
