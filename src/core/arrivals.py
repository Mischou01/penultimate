"""Telling an assistant's words from synced ones when text turns up on a page.

Both reach an open page the same way: its file changed. So the MCP server
leaves word here of the lines it is about to write, and the app looks each new
line up. Anything it does not find came with sync. By line, since a phone and
an assistant can both have added to one text box by the time the app looks.

Only hashes are kept, beside the presence files and for as long: what this
machine's assistants wrote since login. Free of Qt, for the server.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from difflib import SequenceMatcher
from pathlib import Path
from typing import NamedTuple

from ..model.text_flatten import flatten
from . import mcp_presence

_MAX_LINES = 2000


class Run(NamedTuple):
    """Neighbouring new lines from one writer, as [start, end) of the text."""

    start: int
    end: int
    by_assistant: bool


def _key(line: str) -> str:
    # Letters and digits only: an equation, a link chip or a checkbox is one
    # character on the canvas and something else in the html.
    words = "".join(filter(str.isalnum, line))
    return hashlib.sha256(words.encode("utf-8")).hexdigest()[:24] if words else ""


def _record(page_uid: str) -> Path:
    name = hashlib.sha256(page_uid.encode("utf-8")).hexdigest()[:32]
    return mcp_presence.presence_dir() / "wrote" / f"{name}.json"


def written(page_uid: str) -> frozenset[str]:
    """The lines assistants on this machine wrote on a page."""
    try:
        keys = json.loads(_record(page_uid).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return frozenset()
    return frozenset(k for k in keys if isinstance(k, str)) if isinstance(keys, list) else frozenset()


def note_written(page_uid: str, before: dict[str, str], boxes: Iterable) -> None:
    """Leave word of what *boxes* say that the file, *before*, does not yet.

    Called ahead of the write, or the app could see the file change first.
    """
    keys: list[str] = []
    for box in boxes:
        old = before.get(box.uid, "")
        if box.html != old:
            known = set(flatten(old).text.split("\n"))
            keys += [_key(line) for line in flatten(box.html).text.split("\n") if line not in known]
    if not keys:
        return
    path = _record(page_uid)
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError:
        return
    held = written(page_uid).difference(keys)
    mcp_presence.write_json(path, [*held, *dict.fromkeys(keys)][-_MAX_LINES:])


def runs(before: str | None, after: str, wrote: frozenset[str]) -> list[Run]:
    """The lines of *after* that are new or changed since *before*."""
    old = [] if before is None else before.split("\n")
    lines = after.split("\n")
    fresh = {
        i
        for tag, _a, _b, start, end in SequenceMatcher(None, old, lines, autojunk=False).get_opcodes()
        if tag in ("insert", "replace")
        for i in range(start, end)
    }
    found: list[Run] = []
    at = 0
    for i, line in enumerate(lines):
        start, end = at, at + len(line)
        at = end + 1
        if i not in fresh or not line.strip():
            continue
        key = _key(line)
        last = found[-1] if found else None
        by_assistant = key in wrote or (not key and last is not None and last.by_assistant)
        if last is not None and last.by_assistant == by_assistant and not after[last.end : start].strip():
            found[-1] = Run(last.start, end, by_assistant)
        else:
            found.append(Run(start, end, by_assistant))
    return found
