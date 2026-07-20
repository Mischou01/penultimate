"""Data model for a Page.

A page is a single drawing surface inside a notebook.
It holds strokes, text boxes, and media references.
"""

from __future__ import annotations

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


class BackgroundStyle(str, Enum):
    BLANK = "blank"
    GRID = "grid"
    DOT_GRID = "dot_grid"
    LINED = "lined"
    CORNELL = "cornell"
    SQUARES = "squares"
    MUSIC_LINES = "music_lines"
    CUSTOM = "custom"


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
    sheet_count: int = 1
    file_path: str | None = None
    is_loaded: bool = True

    def load_content(self, workspace_path: str | object) -> None:
        """Load the full content of the page from file_path."""
        if self.is_loaded or not self.file_path:
            return

        import json
        from pathlib import Path

        path = Path(self.file_path)
        if not path.is_file():
            return

        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)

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
        self.frames = [Frame.from_dict(fd) for fd in d.get("frames", [])]
        self.presentation_minutes = self._parse_minutes(d.get("presentation_minutes"))

        wp = Path(str(workspace_path))
        for media in self.media_items:
            asset_path = getattr(media, "asset_path", None)
            if asset_path:
                full_asset_path = wp / asset_path
                if full_asset_path.is_file():
                    media.source_path = str(full_asset_path.resolve())
                    try:
                        media.asset_bytes = full_asset_path.read_bytes()
                    except OSError:
                        media.asset_bytes = None

        self.is_loaded = True

    @property
    def size_px(self) -> tuple[float, float] | None:
        """Return (width, height) in pixels, or None for non-fixed layouts."""
        if self.layout not in PAGE_SIZES_MM:
            return None
        w_mm, h_mm = PAGE_SIZES_MM[self.layout]
        w_px = w_mm * MM_TO_PX
        h_px = h_mm * MM_TO_PX
        gap_px = 20.0
        total_h = h_px * self.sheet_count + gap_px * (self.sheet_count - 1)
        return (w_px, total_h)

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
            "tags": self.tags,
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
            tags=d.get("tags", []),
        )
        p.strokes = [Stroke.from_dict(sd) for sd in d.get("strokes", [])]
        p.text_boxes = [TextBox.from_dict(td) for td in d.get("text_boxes", [])]
        p.media_items = [MediaItem.from_dict(md) for md in d.get("media_items", [])]
        p.frames = [Frame.from_dict(fd) for fd in d.get("frames", [])]
        p.presentation_minutes = cls._parse_minutes(d.get("presentation_minutes"))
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

    @staticmethod
    def _parse_ruler_style(value: str) -> RulerStyle:
        try:
            return RulerStyle(value)
        except ValueError:
            return RulerStyle.OFF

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
