"""Data model for editable rich-text boxes on a page."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Self


@dataclass
class TextBox:
    uid: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    x: float = 0.0
    y: float = 0.0
    width: float = 220.0
    height: float = 80.0
    rotation: float = 0.0
    html: str = ""
    parent_uid: str | None = None
    # While true the box widens to fit what is typed (up to a cap) instead of
    # wrapping at a fixed width. Dragging a side handle is what turns it off, so
    # a width the user chose is never overwritten. Boxes restored from a file
    # written before this existed default to off — their width is already set.
    auto_width: bool = True
    # Interactive equations keyed by id; each value is a serialised math model
    # tree (see core.math_model). The HTML carries an <img src="eqn:id"> marker
    # at each equation's position.
    equations: dict[str, dict] = field(default_factory=dict)
    # Grey words shown while the box is empty, from a page template. A box with
    # one is kept although nothing is written in it.
    hint: str = ""
    created_at: float = field(default_factory=time.time)
    modified_at: float = field(default_factory=time.time)
    # (html, plain text) of the last plain_text() call. init=False keeps it out
    # of the constructor, compare=False out of equality, and to_dict names its
    # keys explicitly — so it never reaches a file.
    _plain_cache: tuple[str, str] | None = field(
        default=None, init=False, repr=False, compare=False
    )

    def plain_text(self) -> str:
        """Searchable text for this box, memoised against the html it came from.

        Whole-notebook search re-derives this for every box of every page on
        every settled keystroke — four regex passes and an unescape each,
        ~69 ms per keystroke on a 200-page notebook. Keying on the html value
        means an assignment anywhere invalidates it without cooperation.
        """
        from ..core.text_search import html_to_text

        cached = self._plain_cache
        if cached is not None and cached[0] == self.html:
            return cached[1]
        text = html_to_text(self.html)
        self._plain_cache = (self.html, text)
        return text

    def to_dict(self) -> dict:
        data = {
            "uid": self.uid,
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
            "rotation": self.rotation,
            "html": self.html,
            "parent_uid": self.parent_uid,
            "auto_width": self.auto_width,
            "created_at": self.created_at,
            "modified_at": self.modified_at,
        }
        if self.equations:
            data["equations"] = self.equations
        if self.hint:
            data["hint"] = self.hint
        return data

    @classmethod
    def from_dict(cls, data: dict) -> Self:
        return cls(
            uid=data["uid"],
            x=float(data.get("x", 0.0)),
            y=float(data.get("y", 0.0)),
            width=float(data.get("width", 220.0)),
            height=float(data.get("height", 80.0)),
            rotation=float(data.get("rotation", 0.0)),
            html=data.get("html", ""),
            parent_uid=data.get("parent_uid"),
            auto_width=bool(data.get("auto_width", False)),
            equations=dict(data.get("equations", {})),
            hint=str(data.get("hint") or ""),
            created_at=float(data.get("created_at", 0.0)),
            modified_at=float(data.get("modified_at", 0.0)),
        )
