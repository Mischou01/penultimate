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
    # Interactive equations keyed by id; each value is a serialised math model
    # tree (see core.math_model). The HTML carries an <img src="eqn:id"> marker
    # at each equation's position.
    equations: dict[str, dict] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    modified_at: float = field(default_factory=time.time)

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
            "created_at": self.created_at,
            "modified_at": self.modified_at,
        }
        if self.equations:
            data["equations"] = self.equations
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
            equations=dict(data.get("equations", {})),
            created_at=float(data.get("created_at", 0.0)),
            modified_at=float(data.get("modified_at", 0.0)),
        )
