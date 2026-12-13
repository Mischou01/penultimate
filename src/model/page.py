"""Data model for a Page.

A page is a single drawing surface inside a notebook.
It holds strokes, text boxes, and media references.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Self

from .frame import Frame
from .media_item import MediaItem
from .stroke import Stroke
from .text_box import TextBox


class PageLayout(str, Enum):
    INFINITE = "infinite"
    SEMI_INFINITE = "semi_infinite"
    A4_INFINITE = "a4_infinite"
    A5_INFINITE = "a5_infinite"
    A4 = "a4"
    A5 = "a5"
    LETTER = "letter"
    LEGAL = "legal"


# Paper that repeats downwards forever at a template sheet's width.
COLUMN_LAYOUTS = frozenset({PageLayout.A4_INFINITE, PageLayout.A5_INFINITE})

# What a plain new page starts as. Not the dataclass default: a page read from
# a file without a layout key, or an imported one, still means Infinite.
NEW_PAGE_LAYOUT = PageLayout.A4_INFINITE


class BackgroundStyle(str, Enum):
    BLANK = "blank"
    GRID = "grid"
    DOT_GRID = "dot_grid"
    LINED = "lined"
    CORNELL = "cornell"
    SQUARES = "squares"
    MUSIC_LINES = "music_lines"
    CUSTOM = "custom"


# The paper choices as every surface offers them, in the order they are shown.
# One list so the toolbar, the canvas menu and the settings window cannot drift.
PAGE_LAYOUT_CHOICES: list[tuple[str, PageLayout]] = [
    ("Infinite", PageLayout.INFINITE),
    ("Semi-Infinite", PageLayout.SEMI_INFINITE),
    ("A4 Infinite", PageLayout.A4_INFINITE),
    ("A5 Infinite", PageLayout.A5_INFINITE),
    ("A4", PageLayout.A4),
    ("A5", PageLayout.A5),
    ("Letter", PageLayout.LETTER),
    ("Legal", PageLayout.LEGAL),
]


# The title block the scene lays out above a page's content. Mirrored from
# CanvasScene/_position_page_header_item and PageMetadataItem, which stay the
# authority — test_mcp_placement pins these against a real rendered page.
_HEADER_TOP_MARGIN = 34.0  # CanvasScene._HEADER_TOP_MARGIN
_TITLE_LINE_HEIGHT = 41.0  # one line of the 18pt DemiBold header
_CONNECTIONS_GAP = 10.0  # header bottom -> connections row
_CONNECTIONS_HEIGHT = 22.0  # PageMetadataItem._HEIGHT
_CONTENT_GAP = 24.0  # connections row -> the first note


class RulerStyle(str, Enum):
    OFF = "off"
    FLAT = "flat"
    PROTRACTOR = "protractor"
    TRIANGLE = "triangle"


# Standard page sizes in mm
PAGE_SIZES_MM: dict[PageLayout, tuple[float, float]] = {
    PageLayout.A4: (210.0, 297.0),
    PageLayout.A5: (148.0, 210.0),
    PageLayout.LETTER: (215.9, 279.4),
    PageLayout.LEGAL: (215.9, 355.6),
}

# We use 96 DPI → 1 mm ≈ 3.78 px  (for scene coordinate mapping)
MM_TO_PX = 3.7795275591

# Vertical gap between stacked sheets, in scene px.
SHEET_GAP_PX = 20.0


@dataclass
class PageLink:
    """A connection from this page to another page or section.

    Stored by uid, not by title: inline ``[[Title]]`` links break the moment a
    page is renamed, and the whole point of the chip row is that these don't.
    """

    kind: str  # "page" | "section"
    uid: str

    def to_dict(self) -> dict:
        return {"kind": self.kind, "uid": self.uid}

    @classmethod
    def from_dict(cls, d: dict) -> Self | None:
        kind, uid = d.get("kind"), d.get("uid")
        if kind not in {"page", "section"} or not isinstance(uid, str) or not uid:
            return None
        return cls(kind=kind, uid=uid)


@dataclass
class Page:
    """A single page of notes."""

    uid: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    title: str = "Untitled"
    layout: PageLayout = PageLayout.INFINITE
    background: BackgroundStyle = BackgroundStyle.DOT_GRID
    background_image_path: str | None = None
    ruler_style: RulerStyle = RulerStyle.OFF
    ruler_angle_deg: float = 0.0
    ruler_center_x: float = 120.0
    ruler_center_y: float = 110.0
    strokes: list[Stroke] = field(default_factory=list)
    text_boxes: list[TextBox] = field(default_factory=list)
    media_items: list[MediaItem] = field(default_factory=list)
    # Presentation deck: list order is the order frames are presented.
    frames: list[Frame] = field(default_factory=list)
    # Total minutes budgeted for the deck; 0.0 means untimed (no pacing bar).
    presentation_minutes: float = 0.0
    tags: list[str] = field(default_factory=list)
    links: list[PageLink] = field(default_factory=list)
    sheet_count: int = 1
    # Format of each sheet after the first, so one page can stack mixed sizes
    # (an A5 sheet under an A4). Entries missing from the tail inherit
    # ``layout``, which is what every page written before this field did.
    sheet_layouts: list[PageLayout] = field(default_factory=list)
    # Parity with Section and Notebook, which have carried this from the start.
    # 0.0 means "predates the field" — pages written before 0.3.0 have no
    # honest answer, and guessing one would be worse than admitting it.
    created_at: float = field(default_factory=time.time)
    # Stamped by whoever saves a real edit (autosave, on desktop), never by the
    # save itself — a page opened and written back unchanged was not edited.
    # 0.0 = predates the field; page_dates.edited_at falls back to the file.
    modified_at: float = field(default_factory=time.time)
    # Keys a newer version (or the phone app) wrote that this one doesn't know,
    # carried through so saving here doesn't strip them from the file.
    unknown_fields: dict = field(default_factory=dict, repr=False)
    file_path: str | None = None
    is_loaded: bool = True
    # What ``file_path`` held the last time we read or wrote it, so a save can
    # tell "nobody touched this" from "another device landed its copy here
    # while the page was open" (see src/io/sync.py). Bookkeeping, not identity:
    # kept out of equality, out of to_dict() and out of save_state_token().
    disk_stamp: tuple[int, int] | None = field(
        default=None, repr=False, compare=False
    )
    disk_digest: str | None = field(default=None, repr=False, compare=False)
    # The notebook folder this page was last read from or written to, where a
    # relative ``background_image_path`` (``assets/...``) is found.
    notebook_dir: str | None = field(default=None, repr=False, compare=False)
    # The modified_at this device last recorded itself against in
    # ``edited_on`` (or read from the file). A save that finds modified_at moved
    # past it is an edit made here, and says so.
    _edited_stamp: float | None = field(default=None, repr=False, compare=False)
    # {text box uid: html} as of that same read or write. A stamp says the file
    # changed; this says what it changed *from*, which is what lets an edit
    # that arrived while the page was open be merged rather than parked as a
    # conflict. Same bookkeeping status as the two above.
    _disk_text: dict[str, str] = field(
        default_factory=dict, repr=False, compare=False
    )
    # The same for media, {uid: disk_state()}, so a diagram an assistant
    # added or redrew can be taken into an open page too.
    _disk_media: dict[str, dict] = field(
        default_factory=dict, repr=False, compare=False
    )
    # (key, rects) for sheet_rects(), keyed on its inputs so no writer has to
    # remember to clear it. init=False keeps it out of the constructor,
    # compare=False out of equality, and to_dict names its keys explicitly.
    _sheet_rects_cache: tuple[tuple, list] | None = field(
        default=None, init=False, repr=False, compare=False
    )

    def apply_stub_fields(self, d: dict) -> None:
        """Take everything a lazy stub carries from a page file.

        The counterpart to :meth:`load_content`, which restores only drawing
        content. A field in neither keeps its constructor default and is
        written back as that default on the next save — which is how tags and
        sheet_count once went missing for real. Anything added to
        :meth:`to_dict` that is not content belongs here.
        """
        self.title = d.get("title", "Untitled")
        self.created_at = self._parse_created_at(d.get("created_at"))
        self.modified_at = self._parse_created_at(d.get("modified_at"))
        self.tags = list(d.get("tags", []) or [])
        self.links = self._parse_links(d.get("links"))
        self.sheet_count = d.get("sheet_count", 1)
        self.sheet_layouts = self._parse_sheet_layouts(d.get("sheet_layouts"))
        self._take_unknown(d)
        self._edited_stamp = self.modified_at

    def stamp_edited_on(self, device: dict) -> None:
        """Record *device* as the last to edit this page, if it has been edited
        since the file was read or last stamped."""
        if self.modified_at != self._edited_stamp:
            self.unknown_fields["edited_on"] = device
            self._edited_stamp = self.modified_at

    def _take_unknown(self, d: dict) -> None:
        self.unknown_fields = {k: v for k, v in d.items() if k not in _KNOWN_KEYS}

    def touch(self) -> None:
        """Say this page has just been edited. The counterpart to Section.touch."""
        self.modified_at = time.time()

    def note_disk_text(self, boxes: list | None = None, media: list | None = None) -> None:
        """Record the text and media the file holds — *boxes* and *media* when
        they are not ours yet."""
        source = self.text_boxes if boxes is None else boxes
        self._disk_text = {box.uid: box.html for box in source}
        held = self.media_items if media is None else media
        self._disk_media = {m.uid: m.disk_state() for m in held}

    def disk_media(self) -> dict[str, dict]:
        """What the file held for each media item when we last agreed with it."""
        return self._disk_media

    def disk_text(self) -> dict[str, str]:
        """What the file held for each text box when we last agreed with it."""
        return self._disk_text

    def load_content(self, workspace_path: str | object) -> None:
        """Load the full content of the page from file_path."""
        if self.is_loaded or not self.file_path:
            return

        import json
        from pathlib import Path

        from ..io.sync import digest_bytes, file_stamp

        path = Path(self.file_path)
        if not path.is_file():
            return

        stamp = file_stamp(path)
        try:
            raw = path.read_bytes()
        except OSError:
            return
        d = json.loads(raw)
        self.disk_stamp = stamp
        self.disk_digest = digest_bytes(raw)

        self.layout = self._parse_layout(d.get("layout", "infinite"))
        self.background = self._parse_background(d.get("background", "blank"))
        self.background_image_path = d.get("background_image_path")
        self.ruler_style = self._parse_ruler_style(d.get("ruler_style", "off"))
        self.ruler_angle_deg = self._parse_ruler_angle(d.get("ruler_angle_deg", 0.0))
        self.ruler_center_x = self._parse_ruler_center_component(
            d.get("ruler_center_x", 120.0), 120.0
        )
        self.ruler_center_y = self._parse_ruler_center_component(
            d.get("ruler_center_y", 110.0), 110.0
        )

        self.strokes = [Stroke.from_dict(sd) for sd in d.get("strokes", [])]
        self.text_boxes = [TextBox.from_dict(td) for td in d.get("text_boxes", [])]
        self.media_items = [MediaItem.from_dict(md) for md in d.get("media_items", [])]
        self.note_disk_text()
        self.frames = [Frame.from_dict(fd) for fd in d.get("frames", [])]
        self.presentation_minutes = self._parse_minutes(d.get("presentation_minutes"))
        # The whole file this time: a stub read only the header.
        self._take_unknown(d)

        self.resolve_assets(workspace_path)
        self.is_loaded = True

    def resolve_assets(self, workspace_path: str | object) -> None:
        """Point this page's media at the real files under ``assets/``.

        Media carry a workspace-relative ``asset_path``; everything that draws
        them wants an absolute one. Any page rebuilt from stored JSON — a lazy
        stub, a restored version — has to come through here.
        """
        from pathlib import Path

        wp = Path(str(workspace_path))
        self.notebook_dir = str(wp)
        for media in self.media_items:
            asset_path = media.asset_path
            if not asset_path:
                continue
            full_asset_path = wp / asset_path
            if full_asset_path.is_file():
                media.source_path = str(full_asset_path.resolve())
                try:
                    media.asset_bytes = full_asset_path.read_bytes()
                except OSError:
                    media.asset_bytes = None

    def background_image_file(self) -> str | None:
        """The custom paper image on this machine, or None."""
        from pathlib import Path

        path = self.background_image_path
        if not path or Path(path).is_absolute():
            return path  # picked before images were copied into the notebook
        if self.notebook_dir is None:
            return None
        return str(Path(self.notebook_dir) / path)

    def resolve_missing_assets(self, workspace_path: str | object) -> list:
        """Take up the media files that were not there when this page was read.

        A sync client may deliver a page before the PDF it shows. Returns the
        media that now have their file.
        """
        from pathlib import Path

        wp = Path(str(workspace_path))
        arrived = []
        for media in self.media_items:
            if media.asset_bytes or not media.asset_path:
                continue
            path = wp / media.asset_path
            try:
                media.asset_bytes = path.read_bytes()
            except OSError:
                continue
            media.source_path = str(path.resolve())
            arrived.append(media)
        return arrived

    # ── Sheets ───────────────────────────────────────────────────────
    def sheet_layout_at(self, index: int) -> PageLayout:
        """Format of the stacked sheet at ``index`` (0 is the page itself)."""
        if index <= 0:
            return self.layout
        overrides = self.sheet_layouts
        if index - 1 < len(overrides):
            return overrides[index - 1]
        return self.layout

    def sheet_rects(self) -> list[tuple[float, float, float, float]]:
        """(x, y, w, h) of each stacked sheet; empty for non-fixed layouts.

        Every sheet keeps its own true size — an A5 stacked under an A4 really
        is smaller — and narrower sheets are centred on the widest one.

        Memoised on its only three inputs: the ink path hits this twice per pen
        sample (via ``page_bounds.page_rect`` and ``sheet_rect_at_y``), which is
        ~20 us at 20 sheets for a list that only changes when a sheet is added
        or the layout switches.  Callers must not mutate the result.
        """
        key = (self.layout, self.sheet_count, tuple(self.sheet_layouts))
        cached = self._sheet_rects_cache
        if cached is not None and cached[0] == key:
            return cached[1]
        rects = self._compute_sheet_rects()
        self._sheet_rects_cache = (key, rects)
        return rects

    def _compute_sheet_rects(self) -> list[tuple[float, float, float, float]]:
        if self.layout not in PAGE_SIZES_MM:
            return []
        rects: list[tuple[float, float, float, float]] = []
        sizes: list[tuple[float, float]] = []
        for i in range(max(1, self.sheet_count)):
            w_mm, h_mm = PAGE_SIZES_MM.get(
                self.sheet_layout_at(i), PAGE_SIZES_MM[self.layout]
            )
            sizes.append((w_mm * MM_TO_PX, h_mm * MM_TO_PX))
        max_w = max(w for w, _ in sizes)
        y = 0.0
        for w, h in sizes:
            rects.append(((max_w - w) * 0.5, y, w, h))
            y += h + SHEET_GAP_PX
        return rects

    def add_sheet(self, layout: PageLayout | None = None) -> None:
        """Append a stacked sheet; ``None`` repeats the page's own format."""
        target = layout if layout in PAGE_SIZES_MM else self.layout
        # Pad first: an override list shorter than the stack would shift.
        while len(self.sheet_layouts) < self.sheet_count - 1:
            self.sheet_layouts.append(self.layout)
        self.sheet_layouts.append(target)
        self.sheet_count += 1

    def remove_last_sheet(self) -> bool:
        if self.sheet_count <= 1:
            return False
        self.sheet_count -= 1
        del self.sheet_layouts[self.sheet_count - 1 :]
        return True

    @property
    def size_px(self) -> tuple[float, float] | None:
        """Return (width, height) in pixels, or None for non-fixed layouts."""
        rects = self.sheet_rects()
        if not rects:
            return None
        return (
            max(x + w for x, _, w, _ in rects),
            max(y + h for _, y, _, h in rects),
        )

    def content_top_y(self) -> float:
        """The y this page's own content starts at, clear of the title block.

        The scene stacks a title and a connections row above every page
        (``CanvasScene._position_page_header_item``). Anything written from
        outside the app has no layout to measure, so the same stack is
        described here — a note that used a bare margin instead started
        halfway up the heading and printed straight through it.

        A title long enough to wrap makes the real header taller than the one
        line assumed here; the app never moves a box it loads, so a wrapped
        title is the one case this sits slightly high for.
        """
        return (
            _HEADER_TOP_MARGIN
            + _TITLE_LINE_HEIGHT
            + _CONNECTIONS_GAP
            + _CONNECTIONS_HEIGHT
            + _CONTENT_GAP
        )

    def content_anchor_x(self) -> tuple[float, bool]:
        """(x, centred) — the axis this page lays its content out against.

        Centred on the sheet's middle where there is a sheet, and on the spine
        at zero where the canvas runs both ways from it. Not centred only for
        the layout that grows rightwards alone, where the anchor is the page's
        left edge and the caller adds whatever margin it wants.

        The title, the connections row under it and any text written in from
        outside all measure from here, so a note sits square under its own
        heading whatever the page format is.
        """
        if self.layout == PageLayout.SEMI_INFINITE:
            return 0.0, False
        if self.layout == PageLayout.INFINITE:
            return 0.0, True
        if self.layout in COLUMN_LAYOUTS:
            template = self.layout_template_size_px
            if template is not None:
                return float(template[0]) * 0.5, True
        size = self.size_px
        if size is not None:
            return float(size[0]) * 0.5, True
        return 0.0, False

    def change_layout(self, layout: PageLayout) -> float:
        """Switch format, carrying the content along with the title's axis.

        The title is re-placed against the new format's axis on every load, but
        everything else keeps its coordinates — so without this, A4 → Infinite
        leaves the notes half a sheet to the right of their own heading. Only
        centred-to-centred moves have an offset to carry; a semi-infinite page
        has no middle to line anything up with. Returns the shift applied.
        """
        old_x, old_centred = self.content_anchor_x()
        self.layout = layout
        new_x, new_centred = self.content_anchor_x()
        dx = new_x - old_x if old_centred and new_centred else 0.0
        if dx:
            for stroke in self.strokes:
                for point in stroke.points:
                    point.x += dx
            for item in (*self.text_boxes, *self.media_items, *self.frames):
                item.x += dx
        return dx

    @property
    def layout_template_size_px(self) -> tuple[float, float] | None:
        template_source: PageLayout | None = None
        if self.layout == PageLayout.A4_INFINITE:
            template_source = PageLayout.A4
        elif self.layout == PageLayout.A5_INFINITE:
            template_source = PageLayout.A5
        elif self.layout in PAGE_SIZES_MM:
            template_source = self.layout
        if template_source is None:
            return None
        w_mm, h_mm = PAGE_SIZES_MM[template_source]
        return (w_mm * MM_TO_PX, h_mm * MM_TO_PX)

    # ── Save gating ──────────────────────────────────────────────────
    def save_state_token(self) -> tuple:
        """Cheap fingerprint of everything on this page that changes *silently*.

        Autosave rewrites the page only when the dirty flag moved or this token
        did. The dirty flag covers ink, text and media — every one of those goes
        through a scene signal — but page metadata is assigned straight onto the
        model with no signal at all (``set_ruler_center``, the background and
        layout menus, tags, links, the title, the presentation deck), so it has
        to be compared instead. Content lists appear here by length only;
        editing their contents is the dirty flag's job.

        A new field that is mutated without emitting a signal must be added
        here, or edits to it can sit unsaved until something else marks the page
        dirty.
        """
        return (
            self.uid,
            self.title,
            self.layout.value,
            self.background.value,
            self.background_image_path,
            self.ruler_style.value,
            self.ruler_angle_deg,
            self.ruler_center_x,
            self.ruler_center_y,
            self.sheet_count,
            tuple(layout.value for layout in self.sheet_layouts),
            self.created_at,
            # Not modified_at: autosave stamps it on the way to a write, so a
            # token holding it would never match again and every tick would write.
            tuple(self.tags),
            tuple((link.kind, link.uid) for link in self.links),
            self.presentation_minutes,
            tuple(
                (f.uid, f.title, f.x, f.y, f.width, f.height, f.reveal, f.notes,
                 f.duration)
                for f in self.frames
            ),
            self.is_loaded,
            len(self.strokes),
            len(self.text_boxes),
            len(self.media_items),
        )

    # ── Serialization ────────────────────────────────────────────────
    def to_dict(self) -> dict:
        return {
            "uid": self.uid,
            "title": self.title,
            "layout": self.layout.value,
            "background": self.background.value,
            "background_image_path": self.background_image_path,
            "ruler_style": self.ruler_style.value,
            "ruler_angle_deg": self.ruler_angle_deg,
            "ruler_center_x": self.ruler_center_x,
            "ruler_center_y": self.ruler_center_y,
            "sheet_count": self.sheet_count,
            "sheet_layouts": [layout.value for layout in self.sheet_layouts],
            "created_at": self.created_at,
            "modified_at": self.modified_at,
            "tags": self.tags,
            "links": [link.to_dict() for link in self.links],
            # Before the content keys, so a header-only read still sees them.
            **self.unknown_fields,
            "strokes": [s.to_dict() for s in self.strokes],
            "text_boxes": [tb.to_dict() for tb in self.text_boxes],
            "media_items": [media.to_dict() for media in self.media_items],
            "frames": [f.to_dict() for f in self.frames],
            "presentation_minutes": self.presentation_minutes,
        }

    @classmethod
    def from_dict(cls, d: dict) -> Self:
        p = cls(
            uid=d["uid"],
            title=d.get("title", "Untitled"),
            layout=cls._parse_layout(d.get("layout", "infinite")),
            background=cls._parse_background(d.get("background", "blank")),
            background_image_path=d.get("background_image_path"),
            ruler_style=cls._parse_ruler_style(d.get("ruler_style", "off")),
            ruler_angle_deg=cls._parse_ruler_angle(d.get("ruler_angle_deg", 0.0)),
            ruler_center_x=cls._parse_ruler_center_component(
                d.get("ruler_center_x", 120.0), 120.0
            ),
            ruler_center_y=cls._parse_ruler_center_component(
                d.get("ruler_center_y", 110.0), 110.0
            ),
            sheet_count=d.get("sheet_count", 1),
            sheet_layouts=cls._parse_sheet_layouts(d.get("sheet_layouts")),
            created_at=cls._parse_created_at(d.get("created_at")),
            modified_at=cls._parse_created_at(d.get("modified_at")),
            tags=d.get("tags", []),
            links=cls._parse_links(d.get("links")),
        )
        p.strokes = [Stroke.from_dict(sd) for sd in d.get("strokes", [])]
        p.text_boxes = [TextBox.from_dict(td) for td in d.get("text_boxes", [])]
        p.media_items = [MediaItem.from_dict(md) for md in d.get("media_items", [])]
        p.frames = [Frame.from_dict(fd) for fd in d.get("frames", [])]
        p.presentation_minutes = cls._parse_minutes(d.get("presentation_minutes"))
        p._take_unknown(d)
        p._edited_stamp = p.modified_at
        return p

    @staticmethod
    def _parse_background(value: str) -> BackgroundStyle:
        try:
            return BackgroundStyle(value)
        except ValueError:
            return BackgroundStyle.BLANK

    @staticmethod
    def _parse_layout(value: str) -> PageLayout:
        try:
            return PageLayout(value)
        except ValueError:
            return PageLayout.INFINITE

    @classmethod
    def _parse_links(cls, value: object) -> list[PageLink]:
        if not isinstance(value, list):
            return []
        parsed = [PageLink.from_dict(v) for v in value if isinstance(v, dict)]
        return [link for link in parsed if link is not None]

    @classmethod
    def _parse_sheet_layouts(cls, value: object) -> list[PageLayout]:
        if not isinstance(value, list):
            return []
        return [cls._parse_layout(v) for v in value if isinstance(v, str)]

    @staticmethod
    def _parse_ruler_style(value: str) -> RulerStyle:
        try:
            return RulerStyle(value)
        except ValueError:
            return RulerStyle.OFF

    @staticmethod
    def _parse_created_at(value: object) -> float:
        """Absent or unparseable reads as 0.0 — "unknown", never "just now"."""
        try:
            return max(0.0, float(value))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _parse_ruler_angle(value: object) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _parse_ruler_center_component(value: object, fallback: float) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return fallback

    @staticmethod
    def _parse_minutes(value: object) -> float:
        try:
            return max(0.0, float(value))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return 0.0


# Everything to_dict writes itself; any other key in a page file is someone
# else's and goes into Page.unknown_fields.
_KNOWN_KEYS = frozenset(Page().to_dict())
