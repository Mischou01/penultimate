"""Data model for media objects placed on a page."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Self


@dataclass
class MediaItem:
    uid: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    kind: str = "image"  # "image" or "pdf"
    x: float = 0.0
    y: float = 0.0
    width: float = 320.0
    height: float = 220.0
    rotation: float = 0.0
    source_path: str | None = None
    asset_path: str | None = None
    asset_sha256: str | None = None
    pdf_source_uid: str | None = None
    pdf_page_count: int = 1
    page_index: int = 0
    # The TikZ a diagram was drawn from, so it can be read back and redrawn.
    tikz_source: str | None = None
    # Text marked on a PDF's pages (see core/pdf_highlights.py).
    highlights: list[dict] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    modified_at: float = field(default_factory=time.time)
    asset_bytes: bytes | None = field(default=None, repr=False, compare=False)

    def to_dict(self) -> dict:
        state = {
            "uid": self.uid,
            "kind": self.kind,
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
            "rotation": self.rotation,
            "source_path": self.source_path,
            "asset_path": self.asset_path,
            "asset_sha256": self.asset_sha256,
            "pdf_source_uid": self.pdf_source_uid,
            "pdf_page_count": self.pdf_page_count,
            "page_index": self.page_index,
            "tikz_source": self.tikz_source,
            "created_at": self.created_at,
            "modified_at": self.modified_at,
        }
        if self.highlights:
            state["highlights"] = self.highlights
        return state

    def disk_state(self) -> dict:
        """What the file says about this item, minus the local path to its asset.

        ``source_path`` is wherever this machine found the file, so two copies
        of one unchanged item can disagree on it.
        """
        state = self.to_dict()
        del state["source_path"]
        return state

    @classmethod
    def from_dict(cls, data: dict) -> Self:
        kind = data.get("kind", "image")
        if kind not in {"image", "pdf"}:
            kind = "image"

        try:
            page_index = int(data.get("page_index", 0))
        except (TypeError, ValueError):
            page_index = 0

        try:
            pdf_page_count = int(data.get("pdf_page_count", 1))
        except (TypeError, ValueError):
            pdf_page_count = 1

        return cls(
            uid=data.get("uid") or uuid.uuid4().hex[:12],
            kind=kind,
            x=float(data.get("x", 0.0)),
            y=float(data.get("y", 0.0)),
            width=max(1.0, float(data.get("width", 320.0))),
            height=max(1.0, float(data.get("height", 220.0))),
            rotation=float(data.get("rotation", 0.0)),
            source_path=data.get("source_path"),
            asset_path=data.get("asset_path"),
            asset_sha256=data.get("asset_sha256"),
            pdf_source_uid=data.get("pdf_source_uid"),
            pdf_page_count=max(1, pdf_page_count),
            page_index=max(0, page_index),
            tikz_source=data.get("tikz_source") or None,
            highlights=[h for h in data.get("highlights") or [] if isinstance(h, dict)],
            created_at=float(data.get("created_at", 0.0)),
            modified_at=float(data.get("modified_at", 0.0)),
        )
