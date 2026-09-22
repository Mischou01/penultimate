"""Pure detection helpers for Obsidian-style markdown autoformatting.

These functions are intentionally free of any Qt dependency so they can be
unit-tested in isolation. ``core/text_markdown.py`` calls them on each
keystroke and translates the returned descriptors into ``QTextCursor`` edits.

Three kinds of triggers are detected:

* *Inline emphasis* (:func:`detect_inline_emphasis`) fires when the user types
  the closing delimiter of ``**bold**``, ``*italic*`` / ``_italic_``,
  ``~~strike~~`` or ``` `code` ```. The caller passes the block text up to and
  including the just-typed character.
* *Block prefixes* (:func:`detect_block_trigger`) fire when the user presses
  space after a line-leading ``#`` / ``##`` / ``###`` (headings) or ``>``
  (blockquote).
* *List prefixes* (:func:`detect_auto_list_trigger`) fire on space after a
  line-leading ``-`` / ``*``, ``1.``, ``[]`` or ``[x]``.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "InlineMatch",
    "detect_inline_emphasis",
    "detect_block_trigger",
    "detect_auto_list_trigger",
    "is_horizontal_rule",
    "HEADING_SCALE",
]

# Heading level -> font-size multiplier applied on top of the base point size.
HEADING_SCALE: dict[int, float] = {1: 1.8, 2: 1.5, 3: 1.25}

# Block text (with the line-leading prefix only) -> semantic kind.
_BLOCK_TRIGGERS: dict[str, str] = {
    "#": "h1",
    "##": "h2",
    "###": "h3",
    ">": "quote",
}


@dataclass(frozen=True)
class InlineMatch:
    """Describes an inline emphasis span ready to be reformatted.

    Offsets are relative to the start of the text passed to
    :func:`detect_inline_emphasis`.
    """

    kind: str  # "bold" | "italic" | "strikethrough" | "code"
    start: int  # offset of the opening delimiter
    inner_start: int  # offset where the inner content begins
    inner_end: int  # offset where the inner content ends
    marker_len: int  # length of one delimiter run (1 or 2)


def _valid_inner(inner: str) -> bool:
    """Emphasis content must be non-empty and not be flanked by whitespace."""
    return bool(inner) and not inner[0].isspace() and not inner[-1].isspace()


def _match_single(
    text: str, marker: str, kind: str, *, require_word_boundary: bool
) -> InlineMatch | None:
    """Match a single-character delimiter (``*``, ``_`` or `` ` ``)."""
    close = len(text) - 1  # index of the closing delimiter
    open_idx = text.rfind(marker, 0, close)
    if open_idx == -1:
        return None
    # The opening delimiter must be a lone marker, never part of a run such as
    # the second ``*`` of ``**`` (which belongs to bold, not italic).
    if open_idx > 0 and text[open_idx - 1] == marker:
        return None
    if require_word_boundary and open_idx > 0 and not text[open_idx - 1].isspace():
        return None
    inner = text[open_idx + 1 : close]
    if marker in inner or not _valid_inner(inner):
        return None
    return InlineMatch(kind, open_idx, open_idx + 1, close, 1)


def _match_double(text: str, marker: str, kind: str) -> InlineMatch | None:
    """Match a two-character delimiter run (``**`` or ``~~``)."""
    close = len(text) - 2  # index where the closing run starts
    open_idx = text.rfind(marker, 0, close)
    if open_idx == -1:
        return None
    inner = text[open_idx + 2 : close]
    if not _valid_inner(inner):
        return None
    # Reject runs of three or more markers (e.g. ``***``), which are ambiguous.
    if inner[0] == marker[0] or inner[-1] == marker[0]:
        return None
    return InlineMatch(kind, open_idx, open_idx + 2, close, 2)


def detect_inline_emphasis(text: str) -> InlineMatch | None:
    """Return the emphasis span just completed by the final character of *text*.

    *text* is the current block's content up to (and including) the cursor,
    i.e. the just-typed closing delimiter is ``text[-1]``. Returns ``None`` when
    no complete span ends at the cursor.
    """
    if len(text) < 2:
        return None
    last = text[-1]
    second_last = text[-2]

    if last == "`":
        return _match_single(text, "`", "code", require_word_boundary=False)
    if last == "~" and second_last == "~":
        return _match_double(text, "~~", "strikethrough")
    if last == "*" and second_last == "*":
        return _match_double(text, "**", "bold")
    if last == "*":
        return _match_single(text, "*", "italic", require_word_boundary=False)
    if last == "_":
        return _match_single(text, "_", "italic", require_word_boundary=True)
    return None


def detect_block_trigger(block_text: str) -> str | None:
    """Return the block kind for a line-leading prefix, or ``None``.

    *block_text* is the block content immediately before the space the user just
    pressed. Only an exact, isolated prefix (``#``, ``##``, ``###`` or ``>``)
    triggers; anything else (including mid-line text) is ignored.
    """
    return _BLOCK_TRIGGERS.get(block_text)


def is_horizontal_rule(block_text: str) -> bool:
    """True when an entire line is ``---``, ``***`` or ``___`` (a thematic break)."""
    stripped = block_text.strip()
    return stripped in {"---", "***", "___"}


def _list_trigger_prefix_length(text: str) -> tuple[str, int] | None:
    if text in {"-", "*"}:
        return ("bullet", 1)
    if text in {"[]", "[ ]"}:
        return ("checklist", len(text))
    if text in {"[x]", "[X]"}:
        return ("checklist_done", len(text))
    if text.endswith(".") and text[:-1].isdigit() and text[:-1]:
        return ("numbered", len(text))
    return None


def detect_auto_list_trigger(
    block_text: str, typed_text: str
) -> tuple[str, int] | None:
    """(list action, prefix length) when *typed_text* completes a list prefix.

    *block_text* is the line up to the caret, before *typed_text* goes in.
    """
    if typed_text != " ":
        return None
    if block_text.endswith(" "):
        return None
    return _list_trigger_prefix_length(block_text)
