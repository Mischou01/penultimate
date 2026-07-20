"""Data model for presentation frames.

A frame is a rectangle on a page that the presenter flies to, one after the
next. The page's ``frames`` list *is* the deck: order in the list is the order
they are shown, so no separate presentation object is needed.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Self

# Reveal modes: show the frame's ink at once, or redraw it at the speed it was
# originally written (see Stroke.created_at / Point.timestamp).
REVEAL_INSTANT = "instant"
REVEAL_REPLAY = "replay"
_REVEALS = {REVEAL_INSTANT, REVEAL_REPLAY}


@dataclass
class Frame:
    """One stop in a page's presentation."""

    uid: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    title: str = ""
    x: float = 0.0
    y: float = 0.0
    width: float = 0.0
    height: float = 0.0
    reveal: str = REVEAL_INSTANT
    # Presenter-only text. Nothing reads this until presenter view exists, but
    # it ships now so files written today need no migration later.
    notes: str = ""
    # Minutes this frame is budgeted. 0.0 means "share whatever the explicitly
    # budgeted frames leave over" — see plan_durations.
    duration: float = 0.0

    @property
    def rect(self) -> tuple[float, float, float, float]:
        return (self.x, self.y, self.width, self.height)

    def set_rect(self, x: float, y: float, width: float, height: float) -> None:
        self.x, self.y, self.width, self.height = x, y, width, height

    # ── Serialization ────────────────────────────────────────────────
    def to_dict(self) -> dict:
        return {
            "uid": self.uid,
            "title": self.title,
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
            "reveal": self.reveal,
            "notes": self.notes,
            "duration": self.duration,
        }

    @classmethod
    def from_dict(cls, d: dict) -> Self:
        return cls(
            uid=d.get("uid") or uuid.uuid4().hex[:12],
            title=d.get("title", ""),
            x=_number(d.get("x"), 0.0),
            y=_number(d.get("y"), 0.0),
            width=_number(d.get("width"), 0.0),
            height=_number(d.get("height"), 0.0),
            reveal=cls._parse_reveal(d.get("reveal")),
            notes=d.get("notes", ""),
            duration=max(0.0, _number(d.get("duration"), 0.0)),
        )

    @staticmethod
    def _parse_reveal(value: object) -> str:
        return value if value in _REVEALS else REVEAL_INSTANT


def _number(value: object, fallback: float) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return fallback


def plan_durations(frames: list[Frame], total_minutes: float) -> list[float]:
    """Minutes budgeted per frame, in deck order.

    A frame with an explicit ``duration`` keeps it, whatever that costs; the
    frames that left it at zero divide what remains. The presenter's explicit
    numbers are promises to themselves, so they are never scaled down to fit —
    if they already exceed the total, the rest simply get nothing and the bar
    reads over-budget from the moment those frames open. That is the honest
    signal; silently shrinking the stated times would hide the conflict.
    """
    if not frames:
        return []
    fixed = [max(0.0, f.duration) for f in frames]
    spare = max(0.0, total_minutes - sum(fixed))
    auto = sum(1 for value in fixed if value <= 0.0)
    share = spare / auto if auto else 0.0
    return [value if value > 0.0 else share for value in fixed]
