"""Build ``spec/fixtures/`` with the desktop's own model and save code.

The fixtures are the contract between the desktop app and the Android app: the
desktop writes them here, ``test_fixtures.py`` checks the desktop still reads
and writes them the same way, and the Kotlin ``:format`` tests read the same
files and compare what they load with ``<fixture>.expected.json``.

Run from the repository root after a change to the file format:

    QT_QPA_PLATFORM=offscreen .venv/bin/python spec/make_fixtures.py

Everything is deterministic (fixed clock, fixed ids), so regenerating without a
format change leaves the files byte-for-byte as they are.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import os
import shutil
import struct
import sys
import tempfile
import time
import uuid
import zlib
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.device import set_this_device  # noqa: E402

# Pages record the device that edited them: never the machine that ran this.
set_this_device({"kind": "laptop", "name": "Spec laptop"})
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

FIXTURES = Path(__file__).resolve().parent / "fixtures"
CLOCK = 1795000000.0  # 2026-11-18, the fixed "now" every timestamp is taken from
TODAY = date(2026, 11, 23)  # the day agenda.json is written and read as of


def uid(label: str, length: int = 12) -> str:
    """A stable hex id, so a fixture does not churn when one is added."""
    return hashlib.sha256(label.encode()).hexdigest()[:length]


def stamp(day: date, hour: int = 12) -> float:
    return datetime(day.year, day.month, day.day, hour, tzinfo=timezone.utc).timestamp()


# ── Deterministic clock and ids for the desktop code we call ─────────────


class _Frozen:
    def __enter__(self):
        counter = itertools.count(1)
        self._time, self._uuid4 = time.time, uuid.uuid4
        time.time = lambda: CLOCK
        uuid.uuid4 = lambda: uuid.UUID(int=next(counter) << 80)
        return self

    def __exit__(self, *exc):
        time.time, uuid.uuid4 = self._time, self._uuid4


# ── Assets, written by hand so the bytes never depend on a library version ──


def tiny_png(width: int = 16, height: int = 12, rgb=(201, 100, 66)) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows, 9))
        + chunk(b"IEND", b"")
    )


def tiny_pdf(page_texts: list[str]) -> bytes:
    """An A4 PDF with one line of text per page."""
    n = len(page_texts)
    objects: list[bytes] = []
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode())
    font_ref = 3 + 2 * n
    for i, text in enumerate(page_texts):
        content_ref = 4 + 2 * i
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 {font_ref} 0 R >> >> "
            f"/Contents {content_ref} 0 R >>".encode()
        )
        stream = f"BT /F1 14 Tf 72 770 Td ({text}) Tj ET".encode()
        objects.append(
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream"
        )
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)


# ── Ink ──────────────────────────────────────────────────────────────────


def handwriting(label: str, x0: float, y0: float, *, width: float = 140.0, n: int = 24):
    """Points of a plausible joined-up scribble: wavy, with pressure and time."""
    from src.model.stroke import Point

    seed = int(uid(label), 16)
    points = []
    for i in range(n):
        t = i / (n - 1)
        wobble = math.sin(t * 9.0 + seed % 7) * 9.0 + math.sin(t * 23.0) * 3.0
        points.append(
            Point(
                x=x0 + t * width,
                y=y0 + wobble,
                pressure=round(0.35 + 0.5 * abs(math.sin(t * 5.0 + seed % 3)), 4),
                timestamp=round(i * 0.012, 3),
            )
        )
    return points


def shape_strokes():
    """One stroke per snapped shape the desktop draws from fixed geometry."""
    from src.model.stroke import Point

    def pts(*xy, pressure=0.6):
        return [Point(x, y, pressure, 0.0) for x, y in xy]

    return [
        stroke("s:shape:double_arrow", pts((300, 500), (420, 540)), color="#3d3929", shape="double_arrow"),
        stroke("s:shape:axes", pts((300, 560), (300, 680), (440, 680)), color="#3d3929", shape="axes", base_width=1.5),
        stroke("s:shape:axes_2d", pts((200, 560), (200, 620), (260, 620), (200, 680), (140, 620)), color="#3d3929",
               shape="axes", base_width=1.5),
        stroke("s:shape:axes_3d", pts((78, 560), (78, 662), (180, 662), (60, 680)), color="#3d3929", shape="axes",
               base_width=1.5),
        stroke("s:shape:triangle", pts((480, 680), (540, 580), (600, 680)), color="#c96442", shape="triangle"),
        stroke("s:shape:rectangle", pts((620, 580), (720, 580), (720, 660), (620, 660)), color="#c96442",
               shape="rectangle", filled=True),
        stroke("s:shape:curve", pts((300, 720), (340, 690), (390, 740), (440, 700)), color="#6f8f68", shape="curve"),
        stroke("s:shape:curved_arrow", pts((480, 720), (520, 700), (560, 760), (620, 730), pressure=0.9),
               color="#6f8f68", shape="curved_arrow", base_width=3.0),
    ]


def stroke(label: str, points, **fields):
    from src.model.stroke import Stroke

    return Stroke(uid=uid(label), points=points, created_at=CLOCK - 600, **fields)


# ── Text boxes: html as the desktop writes it ────────────────────────────

_QT_APP = None


def qt_html(fragment: str) -> str:
    """*fragment* as a text box writes it to the file.

    The same steps a box takes: the document font is the written font (Adwaita
    Sans at 10 pt, see TextBoxItem._keep_written_font), list markers are
    repaired on load, and equation_html() writes the result.
    """
    global _QT_APP
    from PySide6.QtGui import QFont, QGuiApplication, QTextCursor, QTextDocument

    from src.core import text_commands
    from src.core.math_object import equation_html

    if _QT_APP is None:
        _QT_APP = QGuiApplication.instance() or QGuiApplication([])
    doc = QTextDocument()
    font = QFont()
    font.setFamilies(["Adwaita Sans", "Penultimate Emoji"])
    font.setPointSizeF(10.0)
    doc.setDefaultFont(font)
    doc.setHtml(fragment)
    # Typed text has no paragraph spacing; Qt gives an imported <p> 12 px.
    block = doc.begin()
    while block.isValid():
        if block.blockFormat().topMargin() or block.blockFormat().bottomMargin():
            cursor = QTextCursor(block)
            fmt = block.blockFormat()
            fmt.setTopMargin(0.0)
            fmt.setBottomMargin(0.0)
            cursor.setBlockFormat(fmt)
        block = block.next()
    text_commands.match_list_markers(doc)
    return equation_html(doc)


def equation(latex: str) -> dict:
    from src.core.math_model import from_latex

    return from_latex(latex).to_dict()


EQN_IMG = '<img src="eqn:{}" />'
EQN_IMG_MIDDLE = '<img src="eqn:{}" style="vertical-align: middle;" />'


def text_box(label: str, x: float, y: float, fragment: str, **fields):
    from src.model.text_box import TextBox

    return TextBox(
        uid=uid(label),
        x=x,
        y=y,
        html=qt_html(fragment),
        created_at=CLOCK - 500,
        modified_at=CLOCK - 400,
        **fields,
    )


# ── The main notebook ────────────────────────────────────────────────────


def build_notebook(target: Path) -> None:
    from src.io import agenda, file_io, ink_index, templates
    from src.model.frame import Frame
    from src.model.media_item import MediaItem
    from src.model.notebook import Notebook
    from src.model.page import (
        BackgroundStyle,
        Page,
        PageLayout,
        PageLink,
        RulerStyle,
    )
    from src.model.section import Section
    from src.model.stroke import Point

    def page(label: str, title: str, **fields) -> Page:
        return Page(
            uid=uid(label),
            title=title,
            created_at=CLOCK - 86400,
            modified_at=CLOCK - 3600,
            **fields,
        )

    def section(label: str, title: str, **fields) -> Section:
        return Section(
            uid=uid(label), title=title, created_at=CLOCK - 864000, modified_at=CLOCK - 7200, **fields
        )

    template_uid = uid("template:stunde")

    # Mathe: ink, equations, a PDF worksheet with highlights.
    integral = page(
        "page:integral",
        "Integralrechnung",
        layout=PageLayout.A4_INFINITE,
        background=BackgroundStyle.DOT_GRID,
        tags=["klausur", "analysis"],
    )
    eq = {
        "e1a2b3c4": equation(r"\frac{d}{dx}x^{2}=2x"),
        "e5d6e7f8": equation(r"\int_{0}^{8}v(t)\,dt"),
        "e9a0b1c2": equation(r"\sqrt[3]{a^{2}+b^{2}}"),
        "e3d4e5f6": equation(r"\lim_{x\to 0}\frac{\sin x}{x}=1"),
        "e7a8b9c0": equation(r"\overbrace{a+b}^{n}\overset{!}{=}\boxed{E=mc^{2}}"),
        "e1b2c3d4": equation(r"A\xrightarrow{\Delta}B"),
        "e5b6c7d8": equation(r"|x|=\begin{cases}x&x>0\\-x&x\le 0\end{cases}"),
    }
    integral.text_boxes = [
        text_box(
            "tb:integral:intro",
            48.0,
            140.0,
            "<p>Die Geschwindigkeit <b>v(t)</b> ist die momentane Änderungsrate der Strecke.</p>"
            "<p>Ableitung: " + EQN_IMG.format("e1a2b3c4") + " und Weg: "
            + EQN_IMG_MIDDLE.format("e5d6e7f8") + "</p>"
            "<p>" + EQN_IMG_MIDDLE.format("e9a0b1c2") + "</p>"
            "<p>Grenzwert " + EQN_IMG.format("e3d4e5f6") + " ✓ 🎉</p>"
            "<p>" + EQN_IMG_MIDDLE.format("e7a8b9c0") + " " + EQN_IMG.format("e1b2c3d4") + "</p>"
            "<p>" + EQN_IMG_MIDDLE.format("e5b6c7d8") + "</p>",
            width=420.0,
            height=160.0,
            auto_width=False,
            equations=eq,
        ),
    ]
    worksheet = tiny_pdf(["Ableitung von v(t)", "Integral von a(t)"])
    integral.media_items = [
        MediaItem(
            uid=uid("media:integral:pdf0"),
            kind="pdf",
            x=40.0,
            y=340.0,
            width=714.0,
            height=1010.0,
            asset_bytes=worksheet,
            pdf_source_uid=uid("pdfsource:blatt7"),
            pdf_page_count=2,
            page_index=0,
            highlights=[
                {"page": 0, "color": "#ffd34d", "start": 0, "end": 9,
                 "rects": [[0.121, 0.0855, 0.1612, 0.0189]]},
                {"page": 0, "color": "#ff0000", "start": 13, "end": 17,
                 "rects": [[0.3401, 0.0855, 0.0702, 0.0189]]},
            ],
            created_at=CLOCK - 3000,
            modified_at=CLOCK - 2000,
        ),
        MediaItem(
            uid=uid("media:integral:pdf1"),
            kind="pdf",
            x=40.0,
            y=1370.0,
            width=714.0,
            height=1010.0,
            asset_bytes=worksheet,
            pdf_source_uid=uid("pdfsource:blatt7"),
            pdf_page_count=2,
            page_index=1,
            created_at=CLOCK - 3000,
            modified_at=CLOCK - 3000,
        ),
    ]
    integral.strokes = [
        stroke("s:integral:1", handwriting("s:integral:1", 60.0, 700.0), color="#c96442", base_width=2.5),
        stroke("s:integral:2", handwriting("s:integral:2", 220.0, 700.0, width=90.0), color="#c96442", base_width=2.5),
        # Pure black is theme ink: drawn light on a dark theme.
        stroke("s:integral:3", handwriting("s:integral:3", 60.0, 760.0, n=40), color="#000000", base_width=1.8),
        stroke(
            "s:integral:hl",
            handwriting("s:integral:hl", 72.0, 365.0, width=180.0, n=6),
            color="#ffd34d",
            base_width=14.0,
            tool="highlighter",
        ),
    ]
    integral.links = [
        PageLink("page", uid("page:kinematik")),
        PageLink("section", uid("section:uebungen")),
    ]

    tafel = page("page:tafel", "Tafelbild", layout=PageLayout.INFINITE, background=BackgroundStyle.BLANK)
    tafel.media_items = [
        MediaItem(
            uid=uid("media:tafel:photo"),
            kind="image",
            x=-200.0,
            y=120.0,
            width=400.0,
            height=300.0,
            rotation=-3.5,
            asset_bytes=tiny_png(),
            asset_path="photo.png",
            created_at=CLOCK - 5000,
            modified_at=CLOCK - 5000,
        ),
        MediaItem(
            uid=uid("media:tafel:tikz"),
            kind="pdf",
            x=240.0,
            y=120.0,
            width=200.0,
            height=120.0,
            asset_bytes=tiny_pdf(["TikZ"]),
            tikz_source="\\begin{tikzpicture}\\draw (0,0) -- (2,1);\\end{tikzpicture}",
            created_at=CLOCK - 5000,
            modified_at=CLOCK - 4000,
        ),
    ]
    tafel.strokes = [
        stroke("s:tafel:dot", [handwriting("s:tafel:dot", 10.0, 10.0, n=2)[0]], color="#2f8a4c", base_width=4.0),
        # A quick tap: several samples on one spot, drawn as a dot all the same.
        stroke("s:tafel:tap", [Point(40.0, 10.0, p, 0.0) for p in (0.2, 0.7, 0.5)], color="#2f8a4c", base_width=4.0),
        stroke(
            "s:tafel:line",
            handwriting("s:tafel:line", 0.0, 500.0, width=300.0, n=2),
            color="#3d3929",
            base_width=2.0,
            shape="line",
            line_style="dashed",
        ),
        stroke(
            "s:tafel:arrow",
            handwriting("s:tafel:arrow", 0.0, 560.0, width=200.0, n=5),
            color="#3d3929",
            shape="arrow",
            line_style="dotted",
        ),
        stroke(
            "s:tafel:circle",
            [
                Point(100.0 + 40.0 * math.cos(a / 12 * 2 * math.pi), 700.0 + 40.0 * math.sin(a / 12 * 2 * math.pi))
                for a in range(13)
            ],
            color="#6f8f68",
            shape="ellipse",
            filled=True,
            fill_color="#6f8f68",
            rotation=15.0,
        ),
        *shape_strokes(),
    ]

    # Analysis (nested under Mathe): lists, checklist, table.
    kurven = page("page:kurven", "Kurvendiskussion", layout=PageLayout.SEMI_INFINITE, background=BackgroundStyle.GRID)
    kurven.text_boxes = [
        text_box(
            "tb:kurven:lists",
            40.0,
            140.0,
            "<p><span style=\"font-size:14pt; font-weight:600;\">Vorgehen</span></p>"
            "<ul><li>Nullstellen</li><li>Extrema<ul><li>notwendig: f'(x)=0</li>"
            "<li>hinreichend: f''(x)≠0</li></ul></li><li>Wendepunkte</li></ul>"
            "<ol><li>erste</li><li>zweite</li></ol>",
        ),
        text_box(
            "tb:kurven:styles",
            40.0,
            420.0,
            "<p><b>fett</b> <i>kursiv</i> <u>unterstrichen</u> <s>durch</s> "
            "<span style=\"color:#2f8a4c;\">grün</span> "
            "<span style=\"background-color:#fff176;\">markiert</span> "
            "<a href=\"https://example.org/\">Link</a></p>",
            rotation=2.0,
        ),
        text_box(
            "tb:kurven:table",
            40.0,
            560.0,
            "<table border=\"1\" cellspacing=\"0\" cellpadding=\"4\">"
            "<tr><td>x</td><td>1</td><td>2</td><td>3</td></tr>"
            "<tr><td>f(x)</td><td>1</td><td>4</td><td>9</td></tr></table>",
            auto_width=False,
            width=300.0,
        ),
    ]

    # Übungen: the umlaut makes its folder name NFKD on disk.
    kinematik = page(
        "page:kinematik",
        "Kinematik",
        layout=PageLayout.A4,
        background=BackgroundStyle.LINED,
        sheet_count=3,
        sheet_layouts=[PageLayout.A5, PageLayout.A4],
        ruler_style=RulerStyle.PROTRACTOR,
        ruler_angle_deg=30.0,
        ruler_center_x=300.0,
        ruler_center_y=400.0,
        presentation_minutes=10.0,
    )
    kinematik.frames = [
        Frame(uid=uid("frame:k1"), title="Aufgabe 1", x=0.0, y=0.0, width=794.0, height=560.0),
        Frame(
            uid=uid("frame:k2"),
            title="Lösung",
            x=0.0,
            y=560.0,
            width=794.0,
            height=560.0,
            reveal="replay",
            notes="Langsam vorrechnen",
            duration=4.0,
        ),
    ]
    kinematik.text_boxes = [
        text_box(
            "tb:kinematik:checklist",
            60.0,
            140.0,
            "<ul><li class=\"unchecked\">Aufgabe 1</li><li class=\"checked\">Aufgabe 2</li></ul>"
            "<p>" + EQN_IMG_MIDDLE.format("f1a2b3c4") + "</p>",
            equations={
                "f1a2b3c4": equation(r"\begin{pmatrix}1&2\\3&4\end{pmatrix}\cdot\vec{v}"),
                "f5a6b7c8": equation(r"\sum_{k=1}^{n}k=\frac{n(n+1)}{2}"),
            },
        ),
    ]

    # One page per remaining paper choice, and an untimed "old" page.
    layouts = [
        page("page:layout:a5inf", "A5 Infinite · Cornell", layout=PageLayout.A5_INFINITE, background=BackgroundStyle.CORNELL),
        page("page:layout:a5", "A5 · Squares", layout=PageLayout.A5, background=BackgroundStyle.SQUARES),
        page("page:layout:letter", "Letter · Music", layout=PageLayout.LETTER, background=BackgroundStyle.MUSIC_LINES),
        page("page:layout:legal", "Legal · Blank", layout=PageLayout.LEGAL, background=BackgroundStyle.BLANK, sheet_count=2),
    ]
    old = page("page:old", "Alte Notiz")
    old.created_at = 0.0
    old.modified_at = 0.0

    mathe = section("section:mathe", "Mathe", default_template=template_uid)
    mathe.pages = [integral, tafel]
    analysis = section("section:analysis", "Analysis", parent_uid=mathe.uid)
    analysis.pages = [kurven]
    uebungen = section("section:uebungen", "Übungen", default_template=templates.NO_TEMPLATE)
    uebungen.pages = [kinematik]
    layout_section = section("section:layouts", "Papier")
    layout_section.pages = layouts
    archive = section("section:archiv", "Archiv", hidden=True)
    archive.pages = [old]

    notebook = Notebook(uid=uid("notebook"), title="Fixture", created_at=CLOCK - 8640000, modified_at=CLOCK - 60)
    notebook.sections = [mathe, analysis, uebungen, layout_section, archive]
    for sec in notebook.sections:
        for p in sec.pages:
            p.file_path = None
    file_io.save_workspace(target, notebook)

    # A deleted page, kept in the trash.
    gone = page("page:deleted", "Gelöschte Seite")
    gone.text_boxes = [text_box("tb:deleted", 40.0, 140.0, "<p>weg</p>")]
    uebungen.pages.append(gone)
    file_io.save_page(target, uebungen.title, gone, uebungen.uid)
    file_io.save_workspace_metadata_checkpoint(target, notebook)
    file_io.delete_page_file(target, uebungen.title, gone.uid, uebungen.uid)
    uebungen.pages.remove(gone)
    file_io.save_workspace_metadata_checkpoint(target, notebook)

    # A template with fill-ins, which Mathe's new pages start from.
    vorlage = page("page:vorlage", "Stunde {{date}}", layout=PageLayout.A4_INFINITE)
    vorlage.text_boxes = [text_box("tb:vorlage", 48.0, 140.0, "<p>{{weekday}} · {{section}} · Nr. {{n}}</p>")]
    saved = templates.save_template(target, vorlage, "Stunde", include_content=True)
    (target / templates.TEMPLATES_DIR / f"{saved.uid}.json").rename(
        target / templates.TEMPLATES_DIR / f"{template_uid}.json"
    )

    # The handwriting index the desktop leaves for other devices.
    lines = [
        {"kind": "text", "text": "Ableitung", "rect": [60.0, 688.5, 140.0, 22.25], "conf": 0.912,
         "strokes": [uid("s:integral:1")]},
        {"kind": "text", "text": "v(t) = 5t", "rect": [60.0, 748.0, 140.0, 24.0], "conf": 0.874,
         "strokes": [uid("s:integral:3")]},
    ]
    ink = [s for s in integral.strokes if s.tool == "pen"]
    ink_index.write_entry(
        target,
        ink_index.make_entry(
            integral, lines, model="ppocrv6-medium-rec/fp32/lines2-latin",
            fingerprint=ink_index.stroke_fingerprint(ink),
        ),
    )

    # Today's to-dos and schedule, written as of TODAY.
    plan = agenda.Agenda(
        todos=[
            agenda.Todo("Physik-Arbeitsblatt fertig machen", uid=uid("todo:1", 32), edited=CLOCK - 100, rank=1.0),
            agenda.Todo("Referat: Quellen sammeln", uid=uid("todo:2", 32), edited=CLOCK - 90, rank=-2.5),
            agenda.Todo("Erledigt heute", done_at=stamp(TODAY, 9), uid=uid("todo:3", 32), edited=stamp(TODAY, 9), rank=3.0),
            agenda.Todo("Gestern erledigt (fällt weg)", done_at=stamp(date(2026, 11, 22)), uid=uid("todo:4", 32), edited=CLOCK),
        ],
        events=[
            agenda.Event("2026-11-23", 480, 570, "Mathe · Klausurvorbereitung", uid=uid("event:1", 32), edited=CLOCK,
                         location="Raum 204", notes="Taschenrechner"),
            agenda.Event("2026-09-07", 600, 690, "Physik", uid=uid("event:2", 32), edited=CLOCK, repeat="week",
                         skip=("2026-11-02", "2026-11-30")),
            agenda.Event("2026-10-15", 900, 960, "Elternabend", uid=uid("event:3", 32), edited=CLOCK, repeat="month", every=2),
            agenda.Event("2026-11-20", 600, 660, "Vorbei (fällt weg)", uid=uid("event:4", 32), edited=CLOCK),
        ],
    )
    file_io._atomic_write_json(agenda.path_for(target), plan.to_dict(today=TODAY), indent=1)


# ── Edge cases: files another writer (or an older app) might leave ──────


def _write(path: Path, payload, **dump) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, **dump), encoding="utf-8")


COMPACT = {"separators": (",", ":")}


def build_edge_cases(target: Path) -> None:
    algebra = uid("edge:section:algebra")
    kind, mitte = uid("edge:section:kind"), uid("edge:section:mitte")
    lose = uid("edge:section:cycle-a")
    cycle_b = uid("edge:section:cycle-b")
    p_old, p_listed, p_unlisted, p_pretty, p_numbers, p_dup = (
        uid("edge:page:old"), uid("edge:page:listed"), uid("edge:page:unlisted"),
        uid("edge:page:pretty"), uid("edge:page:numbers"), uid("edge:page:dup"),
    )

    _write(target / "workspace.json", {
        "version": 3,
        "uid": uid("edge:notebook"),
        "title": "Edge cases",
        "created_at": 0.0,
        "modified_at": CLOCK,
        "section_order": [cycle_b, algebra, kind, mitte, uid("edge:section:missing")],
        "future_field": {"kept": True},
    }, indent=2)

    # Renamed on another device: the folder still says Maths, the section says Algebra.
    _write(target / "Maths" / "section.json", {
        "uid": algebra,
        "title": "Algebra",
        "created_at": CLOCK - 1000,
        "modified_at": CLOCK - 500,
        "hidden": False,
        "parent_uid": uid("edge:section:gone"),  # a parent that no longer exists
        "default_template": "",
        "page_order": [p_listed, uid("edge:page:no-file"), p_old, p_pretty, p_numbers],
        "colour": "#c96442",
    }, indent=2)
    # A second copy of the same section a sync brought in: merged into one.
    _write(target / "Algebra-2" / "section.json", {
        "uid": algebra, "title": "Algebra", "page_order": [p_dup],
    }, indent=2)

    # Kind sits in Mitte, whose own parent is gone, and is listed first: only
    # Mitte comes back to the top level, Kind stays inside it.
    _write(target / "Kind" / "section.json", {"uid": kind, "title": "Kind", "parent_uid": mitte, "page_order": []}, indent=2)
    _write(target / "Mitte" / "section.json", {"uid": mitte, "title": "Mitte", "parent_uid": uid("edge:section:deleted"),
                                               "page_order": []}, indent=2)

    # Two sections that name each other as parent.
    _write(target / "A" / "section.json", {"uid": lose, "title": "A", "parent_uid": cycle_b, "page_order": []}, indent=2)
    _write(target / "B" / "section.json", {"uid": cycle_b, "title": "B", "parent_uid": lose, "page_order": []}, indent=2)

    def page_header(page_uid: str, title: str, **extra) -> dict:
        return {"uid": page_uid, "title": title, **extra}

    # Written before layout, background, auto_width, pressure and timestamps existed.
    _write(target / "Maths" / f"{p_old}.page", {
        **page_header(p_old, "Uralt"),
        "tags": None,
        "strokes": [{"uid": uid("edge:s:old"), "color": "#000000", "base_width": 3,
                     "points": [[0, 0], [10.5, 4], [20, 8.25]]}],
        "text_boxes": [{"uid": uid("edge:tb:old"), "x": 10, "y": 20, "html": "<p>nur ein <b>Fragment</b></p>"}],
        "media_items": [
            {"uid": uid("edge:m:video"), "kind": "video", "x": 0, "y": 0, "width": 0, "height": -5,
             "asset_path": "assets/missing.png", "page_index": "x", "pdf_page_count": 0},
        ],
        "mystery": [1, 2, 3],
    }, **COMPACT)

    _write(target / "Maths" / f"{p_listed}.page", {
        **page_header(p_listed, "Gelistet", layout="a4", background="hexagons", ruler_style="laser",
                      sheet_count=2, sheet_layouts=["a5", 7, "nonsense"], links=[{"kind": "page", "uid": p_old},
                      {"kind": "frame", "uid": "x"}, "junk"], created_at="gestern", modified_at=-5),
        "strokes": [], "text_boxes": [], "media_items": [],
        "frames": [{"title": "ohne uid", "x": "1", "reveal": "fly", "duration": -3}],
        "presentation_minutes": "zehn",
    }, **COMPACT)

    # Not in page_order: goes after the listed ones, by file name.
    _write(target / "Maths" / f"{p_unlisted}.page", {
        **page_header(p_unlisted, "Nicht gelistet"),
        "strokes": [], "text_boxes": [], "media_items": [],
    }, **COMPACT)

    # Pretty-printed by some other tool: no compact header to cut.
    _write(target / "Maths" / f"{p_pretty}.page", {
        **page_header(p_pretty, "Hübsch formatiert", layout="infinite"),
        "strokes": [], "text_boxes": [], "media_items": [],
    }, indent=4, ensure_ascii=False)

    # Numbers whose spelling a writer must keep: exponents, -0.0, long fractions.
    _write(target / "Maths" / f"{p_numbers}.page", {
        **page_header(p_numbers, "Zahlen", layout="infinite", background="blank", created_at=1e-05,
                      modified_at=1795000000.123456),
        "strokes": [{"uid": uid("edge:s:numbers"), "color": "#3d3929", "base_width": 0.30000000000000004,
                     "tool": "pen", "rotation": -0.0, "created_at": 1e+16,
                     "points": [[1e-07, -0.0, 0.5, 0.0], [123456789.12345679, 2.5e-05, 1.0, 0.016666666666666666]]}],
        "text_boxes": [], "media_items": [],
    }, **COMPACT)

    # The page in the duplicate folder.
    _write(target / "Algebra-2" / f"{p_dup}.page", {
        **page_header(p_dup, "Aus dem Duplikat"), "strokes": [], "text_boxes": [], "media_items": [],
    }, **COMPACT)

    # Conflict copies: never read as pages.
    for name in (
        f"{p_listed}.sync-conflict-20261101-101010-ABCDEFG.page",
        f"{p_listed}.penultimate-conflict-20261101-101010.page",
        f"{p_listed} (conflicted copy 2026-11-01).page",
        f"{p_listed}_conflict-20261101-101010.page",
    ):
        _write(target / "Maths" / name, {**page_header(p_listed, "KONFLIKT"), "strokes": [], "text_boxes": [],
                                         "media_items": []}, **COMPACT)

    # A folder without section.json: its page is recovered under the folder's name.
    _write(target / "Lose Seiten" / f"{uid('edge:page:loose')}.page", {
        **page_header(uid("edge:page:loose"), "Lose"), "strokes": [], "text_boxes": [], "media_items": [],
    }, **COMPACT)

    # Places that look like sections but never are.
    _write(target / "assets" / "stray.page", {"uid": "stray", "title": "assets is not a section"})
    _write(target / ".trash" / "stray.page", {"uid": "stray2", "title": "dot-folders are not sections"})


# ── What the desktop makes of a fixture ──────────────────────────────────


NEW_UID = "<new>"  # in expected.json: the reader made up an id, any fresh one will do


def describe(workspace: Path) -> dict:
    """Everything the desktop reads out of *workspace*, as plain JSON.

    The Kotlin loader must arrive at the same thing. Media ``source_path`` is
    left out: it is wherever this machine found the file.
    """
    from src.io import agenda, file_io, sync

    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / workspace.name
        shutil.copytree(workspace, copy)
        notebook = file_io.load_workspace(copy)
        sections = []
        for sec in notebook.sections:
            pages = []
            for p in sec.pages:
                p.load_content(copy)
                d = p.to_dict()
                for media in d["media_items"]:
                    del media["source_path"]
                # An item the file gave no uid gets a fresh random one on load.
                on_disk = json.loads(Path(p.file_path).read_bytes())
                for key in ("frames", "media_items"):
                    written = {item.get("uid") for item in on_disk.get(key) or [] if isinstance(item, dict)}
                    for item in d[key]:
                        if item["uid"] not in written:
                            item["uid"] = NEW_UID
                pages.append(d)
            sections.append({
                "uid": sec.uid,
                "title": sec.title,
                "created_at": sec.created_at,
                "modified_at": sec.modified_at,
                "hidden": sec.hidden,
                "parent_uid": sec.parent_uid,
                "default_template": sec.default_template,
                "pages": pages,
            })
        agenda_file = agenda.path_for(copy)
        described = {
            "today": TODAY.isoformat(),
            "uid": notebook.uid,
            "title": notebook.title,
            "created_at": notebook.created_at,
            "modified_at": notebook.modified_at,
            "sections": sections,
            "agenda": agenda.load(copy).to_dict(today=TODAY) if agenda_file.is_file() else None,
            "conflict_copies": sorted(
                str(path.relative_to(copy))
                for path in copy.rglob("*.page")
                if sync.is_conflict_name(path.name)
            ),
        }
    # Through JSON once, so tuples compare equal to the lists a file holds.
    return json.loads(json.dumps(described))


BUILDERS = {"notebook": build_notebook, "edge_cases": build_edge_cases}


def build(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    with _Frozen():
        for name, builder in BUILDERS.items():
            target = out / name
            if target.exists():
                shutil.rmtree(target)
            target.mkdir()
            builder(target)
            expected = describe(target)
            (out / f"{name}.expected.json").write_text(
                json.dumps(expected, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
            )


if __name__ == "__main__":
    build(FIXTURES)
    print(f"wrote {FIXTURES.relative_to(ROOT)}")
