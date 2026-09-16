"""When a page was made and last changed, said the way each surface needs it."""

from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path
from typing import Any


def format_when(when: float, *, now: float | None = None) -> str:
    """A moment at the precision that is actually useful.

    Today's moments are a time of day — that is how you tell this morning's
    draft from the one after lunch. Older ones get the date instead, and the
    year once it is not this one.
    """
    now = time.time() if now is None else now
    stamp = datetime.fromtimestamp(when)
    today = datetime.fromtimestamp(now).date()
    days = (today - stamp.date()).days
    if days <= 0:
        return stamp.strftime("Today, %H:%M")
    if days == 1:
        return stamp.strftime("Yesterday, %H:%M")
    if days < 7:
        return stamp.strftime("%A, %H:%M")
    if stamp.year != today.year:
        return stamp.strftime("%d %b %Y, %H:%M")
    return stamp.strftime("%d %b, %H:%M")


def edited_at(page: Any) -> float:
    """The page's own stamp, or its file's for a page saved before it had one."""
    if page.modified_at:
        return page.modified_at
    try:
        return Path(page.file_path).stat().st_mtime if page.file_path else 0.0
    except OSError:
        return 0.0


def dates_tooltip(page: Any, *, now: float | None = None) -> str:
    lines = []
    if page.created_at:
        lines.append(f"Created  {format_when(page.created_at, now=now)}")
    edited = edited_at(page)
    if edited:
        lines.append(f"Edited  {format_when(edited, now=now)}")
    return "\n".join(lines)
