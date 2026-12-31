"""MCP server over a Penultimate workspace folder.

Speaks stdio, so any MCP client can mount the notebook: read its sections and
pages, search the text, and add to it. Every write goes through the same
``src/io`` calls the app saves with, which means it lands exactly like an edit
from another device — the running app's workspace watcher picks it up rather
than fighting it, and the sync guard in ``src/io/sync.py`` covers the case
where the page was open and dirty at the time.

Deliberately absent: deleting a page or a section, moving anything, and
everything touching ink. A notebook is the one thing here a person cannot
re-derive, so nothing offered here can take a page away.

Typed text can be changed as well as added — a note an assistant cannot
correct is one it has to write twice — but only a run of words a caller quotes
back exactly, one place on the page, and never over an equation. Connections
— the tag and link chips under a page's title — come off the same way they go
on: they are an index over notes rather than notes. Every one of those writes
is snapshotted on both sides, so what a page said before is a Restore away.

The Start page's to-do list and schedule are here too, in full: an item can
be ticked, changed or taken off as well as put on. They are plans rather than
notes, and the app itself lets them go once their day is past.

Diagrams go on as TikZ, compiled by the machine's own TeX in a sandbox (see
core/tikz_render.py), and keep their source so they can be redrawn later.

Runs without Qt, like the model and io layers it sits on. Where there is one it
is used, off screen, to measure how tall the text it writes will be.
"""

from __future__ import annotations

import argparse
import html as _html
import json
import os
import re
import shutil
import sys
import time
from collections.abc import Sequence
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .core import arrivals, mcp_presence, tikz_render
from .core.markdown_autoformat import HEADING_SCALE
from .core.text_measure import laid_out_height
from .core.text_search import search_notebook
from .io import agenda, calendars, file_io, history, templates
from .model import page_links
from .model.figure import FIGURES, KEEPS_PROPORTIONS, figure_stroke
from .model.media_item import MediaItem
from .model.notebook import Notebook
from .model.page import NEW_PAGE_LAYOUT, PAGE_LAYOUT_CHOICES, Page, PageLayout, PageLink
from .model.section import Section
from .model.text_box import TextBox
from .model.text_flatten import Flat as _Flat
from .model.text_flatten import Table, cell_text, loose_tags, tables
from .model.text_flatten import flatten as _flatten

# Where the desktop app files its QSettings. The workspace it last opened is
# what a person means by "my notes", so it is the default here too.
_SETTINGS_RELPATH = ("Penultimate", "NoteTaking.conf")
_SETTINGS_REGKEY = r"Software\Penultimate\NoteTaking"
_SETTINGS_KEY = "last_workspace_path"

# Qt writes its own paragraph margins into every text box it saves; a bare <p>
# appends with a gap the rest of the box does not have.
_P_STYLE = (
    ' style="margin-top:0px; margin-bottom:0px; margin-left:0px;'
    ' margin-right:0px; -qt-block-indent:0; text-indent:0px;"'
)
# A blank line is not an empty <p> — Qt drops those on the way back in — and a
# bare <br /> reads back as two breaks. This marker is what Qt itself writes
# for one, and the only spelling that survives the round trip.
_EMPTY_P = (
    '<p style="-qt-paragraph-type:empty; margin-top:0px; margin-bottom:0px;'
    ' margin-left:0px; margin-right:0px; -qt-block-indent:0;'
    ' text-indent:0px;"><br /></p>'
)
_TEXT_MARGIN = 60.0  # the left margin a non-centred page indents its text by
_TEXT_WIDTH = 520.0  # the width auto-width caps itself at, so text stays readable
_LINE_HEIGHT = 22.0  # this and the next only guess a height where there is no Qt
_CHARS_PER_LINE = 70
_FIGURE_SHAPES = {"axes", "rectangle", "ellipse", "triangle"}  # what model/figure makes


# ── Finding the workspace ────────────────────────────────────────────


def _setting(key: str) -> str | None:
    """One value out of the app's QSettings ini.

    Parsed by hand rather than through QSettings so this server still runs
    where Qt is not installed. Read afresh every time: the switch in
    Settings must reach a client that is already connected.
    """
    if sys.platform == "win32":
        return _registry_setting(key)
    root = os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")
    try:
        lines = Path(root, *_SETTINGS_RELPATH).read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        name, sep, value = line.partition("=")
        if sep and name.strip() == key:
            return value.strip().strip('"')
    return None


def _registry_setting(key: str) -> str | None:
    """The same, from where QSettings keeps it on Windows: the registry."""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _SETTINGS_REGKEY) as handle:
            value, _kind = winreg.QueryValueEx(handle, key)
    except OSError:
        return None
    return str(value)


def _setting_bool(key: str, default: bool = False) -> bool:
    value = _setting(key)
    if value is None:
        return default
    return value.strip().lower() in {"true", "1", "yes", "on"}


def _settings_workspace() -> str | None:
    return _setting(_SETTINGS_KEY) or None


class AccessDenied(Exception):
    """The notebook is not open to assistants, or not open for writing."""


def _check_access(*, write: bool) -> None:
    """Refuse unless the app's Assistants switch says otherwise.

    The gate lives in the app's own preferences rather than in a flag here,
    because the person deciding is at the app, not at the client's config file.
    ``PENULTIMATE_MCP_ALLOW`` is the way past it on a machine with no app
    installed to switch it on with.

    Every tool calls this before doing anything, which makes it the one place
    that sees a session is alive — including a call that is about to be
    refused, since being turned away is still being here.
    """
    mcp_presence.touch()
    if os.environ.get("PENULTIMATE_MCP_ALLOW", "").strip().lower() in {"1", "true", "yes"}:
        return
    if not _setting_bool("mcp_enabled"):
        raise AccessDenied(
            "This notebook is not open to assistants. Turn on Settings › "
            "Features › Allow access in Penultimate."
        )
    if write and _setting_bool("mcp_read_only"):
        raise AccessDenied(
            "This notebook is open to assistants read-only. Switch off "
            "Settings › Features › Read-only in Penultimate to allow writing."
        )


def resolve_workspace(explicit: str | None = None) -> Path:
    """The workspace to serve: the flag, then the env var, then the app's own.

    A path given explicitly is never fallen back from — quietly serving a
    different notebook than the one asked for is worse than refusing.
    """
    if explicit:
        path = Path(explicit).expanduser()
        if not (path / "workspace.json").is_file():
            raise FileNotFoundError(f"Not a workspace (no workspace.json): {path}")
        return path.resolve()

    tried: list[str] = []
    for candidate in (
        os.environ.get("PENULTIMATE_WORKSPACE"),
        _settings_workspace(),
    ):
        if not candidate:
            continue
        path = Path(candidate).expanduser()
        if (path / "workspace.json").is_file():
            return path.resolve()
        tried.append(str(path))
    detail = f" Tried: {', '.join(tried)}." if tried else ""
    raise FileNotFoundError(
        "No workspace found. Pass --workspace with a folder that has a "
        f"workspace.json in it, or set PENULTIMATE_WORKSPACE.{detail}"
    )


def client_command() -> list[str]:
    """The argv a client should be told to spawn.

    Absolute wherever it can be: the app is usually installed in a virtualenv
    whose ``bin`` is not on the PATH of whatever launches the client, and a
    bare name that resolves for us but not for them is the least helpful thing
    to put on a clipboard.

    The console script only exists if the install is new enough to have been
    made after this server was added, and an editable install does not grow one
    on its own. So the last resort is the interpreter we are already running,
    which can import the package by definition — never a name that nothing on
    the machine answers to, which a client can only report as "no such file".
    """
    if getattr(sys, "frozen", False):
        # One program in a build (packaging/launcher.py); an AppImage's
        # sys.executable is inside a mount that is gone once it quits.
        return [os.environ.get("APPIMAGE") or sys.executable, "--mcp"]
    candidate = Path(sys.executable).with_name("penultimate-mcp")
    if candidate.exists():
        return [str(candidate)]
    found = shutil.which("penultimate-mcp")
    if found:
        return [found]
    return [sys.executable, "-m", "src.mcp_server"]


def client_config_json(command: Sequence[str] | None = None) -> str:
    """The `mcpServers` entry for a client that keeps its servers in a file."""
    argv = list(command) if command is not None else client_command()
    entry: dict[str, Any] = {"command": argv[0]}
    if argv[1:]:
        entry["args"] = argv[1:]
    return json.dumps({"mcpServers": {"penultimate": entry}}, indent=2)


class Workspace:
    """The folder, re-read whenever it changed under us.

    The app is usually running on the same folder, so a notebook cached for the
    life of the process would answer with pages that have since moved — and
    save that stale copy back over someone's edit.
    """

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._notebook: Notebook | None = None
        self._stamp: tuple = ()

    def _fingerprint(self) -> tuple:
        # Every writer lands a file by renaming a temp over it, which touches
        # the containing directory's mtime — so watching directories catches
        # edits to page bodies as well as pages coming and going.
        stamps: list[tuple[str, float]] = []
        try:
            for child in sorted(self.path.iterdir()):
                if child.name.startswith(".") or child.name == "assets":
                    continue
                if child.name == "workspace.json" or child.is_dir():
                    stamps.append((child.name, child.stat().st_mtime))
        except OSError:
            return ()
        return tuple(stamps)

    def notebook(self) -> Notebook:
        stamp = self._fingerprint()
        if self._notebook is None or stamp != self._stamp:
            self._notebook = file_io.load_workspace(self.path)
            self._stamp = stamp
        return self._notebook

    def load(self, page: Page) -> Page:
        """Fill in a lazy stub's content. Pages arrive as stubs; text lives here."""
        page.load_content(str(self.path))
        if not page.is_loaded:
            raise ValueError(f"Could not read the content of page {page.title!r}.")
        return page


# ── Resolving what the caller named ──────────────────────────────────


def _pick(candidates: list[tuple[str, str, Any]], ref: str, kind: str) -> Any:
    """Resolve a uid-or-title against ``(uid, title, value)`` candidates.

    A client passes on whatever the person said, so a title is at least as
    likely as a uid. Exact beats substring, and an ambiguous title is an error
    naming the uids rather than a coin flip.
    """
    needle = ref.strip()
    if not needle:
        raise ValueError(f"No {kind} given.")
    folded = needle.casefold()
    exact = [c for c in candidates if c[0] == needle or c[1].casefold() == folded]
    partial = [c for c in candidates if folded in c[1].casefold()]
    for matches in (exact, partial):
        if len(matches) == 1:
            return matches[0][2]
        if len(matches) > 1:
            listing = ", ".join(f"{c[1]!r} ({c[0]})" for c in matches[:8])
            raise ValueError(f"{needle!r} matches several {kind}s: {listing}")
    raise ValueError(f"No {kind} matches {needle!r}.")


def _resolve_section(notebook: Notebook, ref: str) -> Section:
    return _pick([(s.uid, s.title, s) for s in notebook.sections], ref, "section")


def _resolve_page(
    notebook: Notebook, ref: str, section_ref: str | None = None
) -> tuple[Section, Page]:
    sections = (
        [_resolve_section(notebook, section_ref)] if section_ref else notebook.sections
    )
    candidates = [(p.uid, p.title, (s, p)) for s in sections for p in s.pages]
    return _pick(candidates, ref, "page")


def _resolve_target(notebook: Notebook, ref: str, kind: str = "") -> tuple[str, str, str]:
    """What a link points at, as ``(kind, uid, title)``.

    With no *kind* the name is looked up against pages and sections at once,
    because a caller passing on what a person said has no reason to know which
    it is. A name that is both is not guessed at — ``_pick`` says so and names
    the uids, and the caller can come back with ``kind``.
    """
    wanted = kind.strip().lower()
    if wanted not in {"", "page", "section"}:
        raise ValueError(f"A link points at a page or a section, not a {kind!r}.")
    candidates: list[tuple[str, str, Any]] = []
    if wanted in {"", "section"}:
        candidates += [
            (sec.uid, sec.title, ("section", sec.uid, sec.title))
            for sec in notebook.sections
        ]
    if wanted in {"", "page"}:
        candidates += [
            (pg.uid, pg.title, ("page", pg.uid, pg.title))
            for sec in notebook.sections
            for pg in sec.pages
        ]
    return _pick(candidates, ref, wanted or "page or section")


# ── Reading ──────────────────────────────────────────────────────────


def _stamp(ts: float | None) -> str | None:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else None


def _page_mtime(page: Page) -> float:
    from .core.page_dates import edited_at

    return edited_at(page)


def _page_summary(section: Section, page: Page) -> dict:
    return {
        "uid": page.uid,
        "title": page.title,
        "section": section.title,
        "section_uid": section.uid,
        "created": _stamp(page.created_at),
        "modified": _stamp(_page_mtime(page)),
        "tags": list(page.tags),
    }


def _link_title(notebook: Notebook, link) -> str | None:
    """What a connection chip points at. Links are stored by uid, never by title."""
    if link.kind == "section":
        match = next((s for s in notebook.sections if s.uid == link.uid), None)
        return match.title if match else None
    for section in notebook.sections:
        for page in section.pages:
            if page.uid == link.uid:
                return page.title
    return None


def _connections(notebook: Notebook, page: Page) -> dict:
    """A page's chip row, as the link tools hand it back."""
    return {
        "tags": list(page.tags),
        "links": [
            {
                "kind": link.kind,
                "uid": link.uid,
                "title": _link_title(notebook, link),
            }
            for link in page.links
        ],
    }


def _normalize_tag(value: str) -> str:
    """A tag as the app stores one: no leading #, no spaces, never empty."""
    tag = value.strip().lstrip("#").strip().replace(" ", "-")
    if not tag:
        raise ValueError("A tag needs a name.")
    return tag


def _tag_list(tags: str | list[str]) -> list[str]:
    """One tag, a list of them, or a comma-separated string — all read the same.

    Commas separate, whitespace does not: a tag with a space in it is a thing
    a person writes ("reading list"), so splitting on spaces would quietly turn
    one tag into two rather than into the hyphenated one they meant.
    """
    raw = tags.split(",") if isinstance(tags, str) else [str(t) for t in tags]
    seen: list[str] = []
    for value in raw:
        if not value.strip().lstrip("#").strip():
            continue  # a stray comma, not a request to tag nothing
        tag = _normalize_tag(value)
        if tag not in seen:
            seen.append(tag)
    if not seen:
        raise ValueError("No tags given.")
    return seen


# An equation is an inline object — a tag with no text of its own, whose model
# lives in TextBox.equations. Nothing here may cut one out and orphan it.
_OBJECT_RE = re.compile(r"(?i)<img\b")


def _occurrences(haystack: str, needle: str) -> list[int]:
    """Every place *needle* is written.

    Overlaps included: this is what decides whether an edit knows where to go,
    and a count that is short by one would send it somewhere nobody asked.
    """
    found: list[int] = []
    at = haystack.find(needle)
    while at != -1:
        found.append(at)
        at = haystack.find(needle, at + 1)
    return found


def _in_equation(html: str, flat: _Flat, at: int, length: int) -> bool:
    """Whether a run lies wholly inside one equation's LaTeX."""
    span = flat.spans[at]
    return span == flat.spans[at + length - 1] and bool(_OBJECT_RE.match(html, span[0]))


def _context(text: str, start: int, end: int, pad: int = 30) -> str:
    """A run with a little of its line either side, for a message about it."""
    head, tail = max(0, start - pad), min(len(text), end + pad)
    lead = "…" if head else ""
    trail = "…" if tail < len(text) else ""
    return lead + text[head:tail].replace("\n", " ") + trail


def _reading_order(page: Page) -> list[TextBox]:
    return sorted(page.text_boxes, key=lambda b: (round(b.y, 1), round(b.x, 1)))


def _page_text(page: Page) -> str:
    """Every text box on the page, top to bottom, with its paragraphs intact.

    A table is a "[table 1]" where it stands: its cells are read as a grid
    (_page_tables), which lines of text could not say the shape of.
    """
    texts: list[str] = []
    number = 0
    for box in _reading_order(page):
        flat = _flatten(box.html, box.equations)
        grids = tables(box.html)
        parts: list[tuple[int, str]] = []
        end = 0
        for table in grids:
            number += 1
            if table.start >= end:  # not one inside another's cell
                parts.append((table.start, f"[table {number}]"))
                end = table.end
        parts += [
            (block.html_start, flat.text[block.start : block.end])
            for block in flat.blocks
            if not any(t.start < block.html_start < t.end for t in grids)
        ]
        texts.append("\n".join(text for _, text in sorted(parts, key=lambda part: part[0])))
    return "\n\n".join(text for text in texts if text.strip())


def _page_tables(page: Page) -> list[tuple[TextBox, Table, list[list[str]]]]:
    """Every table on the page with its cells' words, numbered as _page_text does."""
    found = []
    for box in _reading_order(page):
        flat = _flatten(box.html, box.equations)
        for table in tables(box.html):
            words = [[cell_text(flat, cell) for cell in row] for row in table.rows]
            found.append((box, table, words))
    return found


# ── Writing ──────────────────────────────────────────────────────────


# The markdown an agent may write. Deliberately the same spellings the app
# autoformats as you type (core/markdown_autoformat.py), so a note written from
# outside and one typed in the app mean the same thing. Underline is the one
# addition: the editor has no typing shortcut for it, and `__x__` is otherwise
# unclaimed here (a lone `_` is italic).
_INLINE_PATTERN = re.compile(
    r"\*\*(?P<bold>\S(?:[^*]*\S)?)\*\*"
    r"|__(?P<underline>\S(?:[^_]*\S)?)__"
    r"|~~(?P<strike>\S(?:[^~]*\S)?)~~"
    r"|`(?P<code>[^`]+)`"
    r"|(?<![\w*])\*(?P<italic>\S(?:[^*]*\S)?)\*(?![\w*])"
    r"|(?<![\w_])_(?P<italic_u>\S(?:[^_]*\S)?)_(?![\w_])"
)
_INLINE_TAGS = {
    "bold": ("<span style=\" font-weight:700;\">", "</span>"),
    "italic": ("<span style=\" font-style:italic;\">", "</span>"),
    "italic_u": ("<span style=\" font-style:italic;\">", "</span>"),
    "underline": ("<span style=\" text-decoration: underline;\">", "</span>"),
    "strike": ("<span style=\" text-decoration: line-through;\">", "</span>"),
    "code": ("<span style=\" font-family:'monospace';\">", "</span>"),
}
_HEADING_PATTERN = re.compile(r"^(#{1,3})\s+(.*)$")


def _base_point_size() -> float:
    """The size the app will lay a composed paragraph out at.

    Paragraphs written here carry no size of their own, so they take the
    document default the app gives a box — the reader's own text size. A
    heading is the one thing that needs a size written on it, and it has to be
    measured against that default or it arrives no bigger than the words it
    is meant to head.
    """
    try:
        return float(_setting("text_point_size") or 16)
    except ValueError:
        return 16.0


def _inline(text: str) -> str:
    """One line of markdown as html, escaping everything that isn't a marker."""
    out: list[str] = []
    at = 0
    for match in _INLINE_PATTERN.finditer(text):
        kind = match.lastgroup
        if kind is None:
            continue
        out.append(_html.escape(text[at : match.start()]))
        open_tag, close_tag = _INLINE_TAGS[kind]
        out.append(open_tag + _html.escape(match.group(kind)) + close_tag)
        at = match.end()
    out.append(_html.escape(text[at:]))
    return "".join(out)


def _paragraphs(text: str) -> str:
    """Markdown as the html a text box stores.

    Headings carry the block's heading level *and* the size and weight the
    app's own `#` shortcut applies, so one written from here and one typed in
    the editor read back identically.
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    for line in lines:
        if not line.strip():
            out.append(_EMPTY_P)
            continue
        heading = _HEADING_PATTERN.match(line.strip())
        if heading is not None:
            level = len(heading.group(1))
            size = _base_point_size() * HEADING_SCALE[level]
            out.append(
                f"<h{level}{_P_STYLE[:-1]} font-size:{size:g}pt;"
                f' font-weight:700;">{_inline(heading.group(2))}</h{level}>'
            )
            continue
        out.append(f"<p{_P_STYLE}>{_inline(line)}</p>")
    return "".join(out)


def _append_html(html: str, text: str) -> str:
    """Add paragraphs to a text box's stored html.

    Qt wraps what it saves in <body>; anything after the closing tag is dropped
    on the way back in, so the new paragraphs go inside it.
    """
    addition = _paragraphs(text)
    close = html.lower().rfind("</body>")
    if close == -1:
        return (html + addition) if html.strip() else addition
    return html[:close] + addition + html[close:]


def _estimate_height(text: str) -> float:
    """Roughly how tall *text* is, where there is no Qt to lay it out."""
    lines = sum(1 + len(line) // _CHARS_PER_LINE for line in text.split("\n"))
    return lines * _LINE_HEIGHT + 8.0


def _box_height(box: TextBox) -> float:
    """How tall a box is. Its own height is only right once the app has had it
    open: what a tool or a template wrote since is not in it."""
    height = laid_out_height(box, _base_point_size(), _setting("note_font") or "")
    if height is None:
        return max(box.height, _estimate_height(_flatten(box.html, box.equations).text))
    return height


def _replace_run(html: str, flat: _Flat, at: int, length: int, replace: str) -> str:
    """*html* with the run of words at *at* swapped for *replace*.

    A paragraph is the unit an edit can safely stop at, which gives three cases:

    * **Inside one block** the words are swapped where they stand, and every
      bit of markup around them — a heading's size, a bold span, an ink colour
      — is left exactly as it was. The replacement is inline markdown and
      cannot start a new paragraph: there would be no telling where the one it
      is cutting into ought to end.
    * **Covering whole blocks**, those blocks are rewritten from the
      replacement, which may then be as many paragraphs and headings as it
      likes. Nothing to put back removes them.
    * **Across a break but covering neither block whole** is refused. The two
      halves want different formatting kept and no rule here can pick one.
    """
    end = at + length
    inside = [i for i, block in enumerate(flat.blocks) if block.start < end and block.end > at]
    covered = [flat.blocks[i] for i in inside]
    if not covered or at < covered[0].start or end > covered[-1].end:
        raise ValueError(
            "That run starts or ends on a paragraph break. Quote a paragraph's "
            "own words, from its first to its last."
        )
    whole = at == covered[0].start and end == covered[-1].end
    if whole and all(block.tag != "li" for block in covered):
        first, last = inside[0], inside[-1]
        # _paragraphs("") is a blank line, not nothing — and nothing is what
        # a replacement with no words in it means.
        addition = _paragraphs(replace.strip()) if replace.strip() else ""
        cut = (flat.blocks[first].html_start, flat.blocks[last].html_end)
        if not addition:
            # The blank line that separated it goes too, or what is left ends
            # on an empty paragraph nobody wrote. Not one in the next cell or
            # list, which is no line of this text.
            for start, stop in ((first - 1, last), (first, last + 1)):
                if start < 0 or stop == len(flat.blocks):
                    continue
                beside = flat.blocks[start if start < first else stop]
                wider = (flat.blocks[start].html_start, flat.blocks[stop].html_end)
                if beside.start == beside.end and not loose_tags(html[wider[0] : wider[1]]):
                    cut = wider
                    break
        if loose_tags(html[cut[0] : cut[1]]):
            raise ValueError(
                "That text runs from one table cell or list into another. Edit one at a time."
            )
    else:
        if len(covered) > 1:
            raise ValueError(
                f"That text runs across {len(covered)} paragraphs without "
                "covering either one whole. Quote whole paragraphs, or edit "
                "one at a time."
            )
        if "\n" in replace:
            raise ValueError(
                "A replacement that spans lines has to replace whole "
                "paragraphs — quote one from its first word to its last."
            )
        cut = (flat.spans[at][0], flat.spans[end - 1][1])
        # Emphasis that starts or ends in the run still does so after it.
        addition = _inline(replace) + loose_tags(html[cut[0] : cut[1]])
    if _OBJECT_RE.search(html[cut[0] : cut[1]]):
        raise ValueError(
            "There is an equation in that text, and taking it out would leave "
            "the maths behind it with nothing to draw. Edit the words either "
            "side of it instead."
        )
    return html[: cut[0]] + addition + html[cut[1] :]


def _fill_cells(
    html: str,
    table: Table,
    words: list[list[str]],
    cells: list[list[str | None]],
    row: int,
    column: int,
) -> str:
    """*html* with *cells* written into the table from *row*, *column* (from 1).

    All or nothing, and only into blank cells: what is already written there
    may have nowhere else it is kept.
    """
    if row < 1 or column < 1:
        raise ValueError("Rows and columns are counted from 1.")
    writes: list[tuple[int, int, str]] = []
    outside: list[str] = []
    written: list[str] = []
    for r, line in enumerate(cells, row - 1):
        for c, text in enumerate(line, column - 1):
            if text is None or not text.strip():
                continue
            place = f"row {r + 1}, column {c + 1}"
            if r >= len(table.rows) or c >= len(table.rows[r]):
                outside.append(place)
                continue
            start, end = table.rows[r][c]
            inner = html[start:end]
            if words[r][c] or _OBJECT_RE.search(inner) or tables(inner):
                written.append(place)
            writes.append((start, end, text.strip()))
    if outside:
        columns = max((len(line) for line in table.rows), default=0)
        raise ValueError(
            f"The table has {len(table.rows)} rows and {columns} columns, so there "
            f"is no {'; '.join(outside)}. Nothing was written."
        )
    if written:
        raise ValueError(
            f"Already written in: {'; '.join(written)}. Nothing was changed. Pass "
            "null to skip a cell, or change its words with edit_text_box."
        )
    if not writes:
        raise ValueError("Nothing to write.")
    for start, end, text in sorted(writes, reverse=True):
        html = html[:start] + _paragraphs(text) + html[end:]
    return html


def _resolve_layout(name: str) -> PageLayout:
    """A page format by the name the app's own picker shows, or its stored value."""

    def key(value: str) -> str:
        return value.strip().lower().replace("-", " ").replace("_", " ")

    wanted = key(name)
    for label, layout in PAGE_LAYOUT_CHOICES:
        if wanted in {key(label), key(layout.value)}:
            return layout
    offered = ", ".join(label for label, _ in PAGE_LAYOUT_CHOICES)
    raise ValueError(f"No page format called {name!r}. Try one of: {offered}.")


def _column_x(page: Page, width: float = _TEXT_WIDTH) -> float:
    """Where a column that wide goes: under the page's heading, not beside it.

    A fixed sheet and an infinite canvas put their heading in different
    places, and a note that ignored that sat visibly off-centre on one of
    them — so the page is asked rather than told (Page.content_anchor_x).
    """
    anchor, centered = page.content_anchor_x()
    return anchor - width * 0.5 if centered else anchor + _TEXT_MARGIN


def _new_text_box(text: str, *, x: float, y: float):
    box = TextBox(
        x=x,
        y=y,
        width=_TEXT_WIDTH,
        height=0.0,
        auto_width=False,  # a note written in from outside wraps at a fixed width
        html=_paragraphs(text),
    )
    box.height = _box_height(box)
    return box


def _bottom_box(page: Page) -> TextBox | None:
    return max(page.text_boxes, key=lambda b: (b.y + b.height, b.y)) if page.text_boxes else None


def _next_y(page: Page) -> float:
    """Below everything written, pictured or set down as a shape. Handwriting
    is not consulted."""
    bottoms = [b.y + _box_height(b) for b in page.text_boxes]
    bottoms += [m.y + m.height for m in page.media_items]
    bottoms += [
        max(p.y for p in s.points)
        for s in page.strokes
        if s.shape in _FIGURE_SHAPES and s.points and not s.parent_uid
    ]
    if not bottoms:
        # Nothing written yet: start below the page's own heading block.
        return page.content_top_y()
    return max(bottoms) + 24.0


def _tikz_scale() -> float:
    """Canvas units per TeX point, so labels read at the page's text size.

    TeX sets them at 10 pt; the app's text is _base_point_size() points at 96
    dpi on the canvas.
    """
    return _base_point_size() / 10.0 * 96.0 / 72.0


def _diagram(page: Page, uid: str) -> MediaItem:
    for media in page.media_items:
        if media.uid == uid and media.tikz_source:
            return media
    raise ValueError(f"No TikZ diagram on {page.title!r} has the uid {uid!r}.")


def _diagram_summary(media: MediaItem) -> dict:
    return {
        "uid": media.uid,
        "tikz_source": media.tikz_source,
        "x": round(media.x, 1),
        "y": round(media.y, 1),
        "width": round(media.width, 1),
        "height": round(media.height, 1),
    }


def _set_drawing(media: MediaItem, rendered: tikz_render.Rendered, source: str) -> None:
    media.asset_bytes = rendered.svg
    # A fresh picture: the stored file it named is the old one. The extension
    # is all the save needs from asset_path; it names the file by its digest.
    media.asset_sha256 = None
    media.asset_path = "assets/tikz.svg"
    media.source_path = None
    media.tikz_source = source.strip()
    media.modified_at = time.time()


def _snapshot(workspace: Workspace, label: str) -> None:
    """Record the workspace in version history under *label*. Never fatal.

    History is derived data — the pages themselves are untouched either way —
    so a failure here must not lose the write it was accompanying. Note the
    stderr: anything printed to stdout would be read as protocol.
    """
    try:
        history.snapshot(
            workspace.path, label=label, external=_setting_bool("history_external")
        )
    except Exception as exc:  # pragma: no cover - defensive, like the app's own
        print(f"Snapshot failed: {exc}", file=sys.stderr)


@contextmanager
def _assistant_edit(workspace: Workspace):
    """Bracket a write with the two snapshots that make it undoable and legible.

    The one before is what a person rewinds *to* — without it an edit made
    between autosave snapshots would have no earlier version to go back to.
    The one after is the version the history panel marks as an assistant's.
    Taken whatever the history interval says, for the same reason the app
    snapshots before a bulk delete: this is a change nobody here made.
    """
    _snapshot(workspace, history.ASSISTANT_BEFORE_LABEL)
    yield
    _snapshot(workspace, history.ASSISTANT_LABEL)


def _save_page(workspace: Workspace, section: Section, page: Page) -> dict:
    arrivals.note_written(page.uid, page.disk_text(), page.text_boxes)
    conflict = file_io.save_page(workspace.path, section.title, page, section.uid)
    result = _page_summary(section, page)
    if conflict is not None:
        # Another device's copy of this page arrived while we held it; it was
        # set aside rather than overwritten.
        result["conflict_copy"] = str(conflict)
    return result


# ── The agenda ───────────────────────────────────────────────────────


_REPEAT_WORDS = {"daily": "day", "weekly": "week", "monthly": "month", "yearly": "year"}
_AGENDA_DAYS_MAX = 31


def _clock(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _parse_time(text: str, what: str) -> int:
    minutes = agenda.parse_clock(text)
    if minutes is None:
        raise ValueError(f"{what} {text!r} is not a time of day; use HH:MM, like 14:30.")
    return minutes


def _parse_day(text: str) -> date:
    word = text.strip().lower()
    if word in ("", "today"):
        return date.today()
    if word == "tomorrow":
        return date.today() + timedelta(days=1)
    try:
        return date.fromisoformat(word)
    except ValueError:
        raise ValueError(
            f"{text!r} is not a day; use YYYY-MM-DD, 'today' or 'tomorrow'."
        ) from None


def _parse_repeat(text: str) -> str:
    word = text.strip().lower()
    word = _REPEAT_WORDS.get(word, word)
    if word in ("", "none", "never"):
        return ""
    if word not in agenda.REPEATS:
        raise ValueError(f"repeat is one of {', '.join(agenda.REPEATS)}, or empty.")
    return word


def _span(start: int, end: int) -> tuple[int, int]:
    if not 0 <= start < 24 * 60:
        raise ValueError("An event starts before midnight.")
    if end <= start:
        raise ValueError("An event ends after it starts, on the same day.")
    return start, end


def _todo_summary(todo: agenda.Todo) -> dict:
    return {"uid": todo.uid, "text": todo.text, "done": bool(todo.done_at)}


def _todo_list(plan: agenda.Agenda) -> list[dict]:
    # As the Start page shows it: what is left first, today's ticked ones under it.
    todos = sorted(plan.visible_todos(), key=lambda t: bool(t.done_at))
    return [_todo_summary(t) for t in todos]


def _event_summary(event: agenda.Event, day: date | None = None) -> dict:
    out: dict[str, Any] = {
        "uid": event.uid,
        "title": event.title,
        "day": day.isoformat() if day else event.day,
        "start": _clock(event.start),
        "end": _clock(event.end),
    }
    if event.location:
        out["location"] = event.location
    if event.notes:
        out["notes"] = event.notes
    if event.repeat in agenda.REPEATS:
        out["repeats"] = event.repeat_words()
        out["since"] = event.day
    return out


def _outside_events(root: Path, first: date, last: date) -> dict[date, list[dict]]:
    """Other calendars' events from *first* up to *last*, as the app last
    fetched them on this computer: only those it shows, read-only."""
    folder = _setting("calendar_cache_dir")
    if not folder:
        return {}
    hidden = set((_setting("calendars_hidden") or "").split(","))
    try:
        notebook = str(json.loads((root / "workspace.json").read_text(encoding="utf-8")).get("uid") or "")
    except (OSError, ValueError, AttributeError):
        notebook = ""
    listed = calendars.Calendars.from_dict(
        calendars.combine(calendars.load(folder).to_dict(), calendars.load(root).to_dict()))
    out: dict[date, list[dict]] = {}
    for account, calendar in listed.all():
        if calendar.uid in hidden or not listed.shows_in(calendar, notebook):
            continue
        try:
            cal = calendars.parse((Path(folder) / f"{account.uid}.ics").read_bytes())
            days = calendars.expand(cal, first, last, calendar=calendar)
        except Exception:  # noqa: BLE001 - a feed not fetched here, or unreadable
            continue
        for day, events in days.items():
            for event in events:
                item = {"title": event.title, "calendar": calendar.name, "read_only": True}
                if event.all_day:
                    item["all_day"] = True
                else:
                    item.update(start=_clock(event.start), end=_clock(event.end))
                if event.location:
                    item["location"] = event.location
                out.setdefault(day, []).append(item)
    return out


def _find_in(items: Sequence, ref: str, kind: str, name) -> Any:
    """The one item whose uid is *ref*, or whose text is *ref* bar case."""
    for item in items:
        if item.uid == ref:
            return item
    wanted = ref.strip().casefold()
    named = [item for item in items if name(item).strip().casefold() == wanted]
    if len(named) == 1:
        return named[0]
    if named:
        raise ValueError(
            f"More than one {kind} is called {ref!r}; pass a uid: "
            + ", ".join(item.uid for item in named)
        )
    raise ValueError(f"No {kind} {ref!r}.")


# ── The server ───────────────────────────────────────────────────────


_INSTRUCTIONS = """\
A Penultimate notebook: sections hold pages, pages hold handwriting and text
boxes. Only the text is readable here, its equations as $LaTeX$ — ink is not
transcribed, and $…$ in text you write stays plain text. Pages and
sections can be made, written on and retitled, and a new page starts from its
section's template as it would in the app; typed text can be rewritten a
quoted run at a time, the blank cells of a table filled in, and the #tags and links under a page's title come off as
readily as they go on. Diagrams can be drawn in TikZ, and redrawn from new
source later; ready-made figures (axes, a circle, a cube) go on as pen ink. The
Start page's to-do list and day schedule can be read and changed in full. Nothing here deletes a page or a section, moves anything, or
touches handwriting.
"""


def build_server(workspace: Workspace, name: str = "penultimate"):  # noqa: C901
    """Wire the tools onto a FastMCP server over *workspace*."""
    try:
        from mcp.server.fastmcp import FastMCP
    except ModuleNotFoundError as exc:  # pragma: no cover - import guard
        raise SystemExit(
            "The MCP SDK is missing. Install it with: pip install 'penultimate[mcp]'"
        ) from exc

    server = FastMCP(name, instructions=_INSTRUCTIONS)

    @server.tool()
    def list_sections() -> list[dict]:
        """List the notebook's sections, in the order the sidebar shows them."""
        _check_access(write=False)
        notebook = workspace.notebook()
        return [
            {
                "uid": section.uid,
                "title": section.title,
                "pages": len(section.pages),
                "modified": _stamp(section.modified_at),
                # Storage-only sections (daily notes) are kept out of the
                # sidebar but are still notes, so they are listed and flagged.
                "hidden": section.hidden,
                # Sections nest. A flat list read back to someone looking at
                # their sidebar would name two "Notes" and not say which.
                "parent_uid": section.parent_uid,
            }
            for section in notebook.sections
        ]

    @server.tool()
    def list_pages(section: str | None = None, limit: int = 200) -> list[dict]:
        """List pages, newest first. *section* is a section title or uid."""
        _check_access(write=False)
        notebook = workspace.notebook()
        sections = (
            [_resolve_section(notebook, section)] if section else notebook.sections
        )
        pages = [(s, p) for s in sections for p in s.pages]
        pages.sort(key=lambda pair: _page_mtime(pair[1]), reverse=True)
        return [_page_summary(s, p) for s, p in pages[: max(1, limit)]]

    @server.tool()
    def read_page(page: str, section: str | None = None) -> dict:
        """Read one page: its text, its tags and links, and what else is on it.

        Equations come back as `$LaTeX$`, where they stand in the text. A table
        is a ``[table 1]`` there, and its cells are under "tables", row by row:
        "" is a blank one, which ``fill_table`` can write in.
        *page* is a page title or uid; pass *section* to disambiguate a title
        used in more than one section.
        """
        _check_access(write=False)
        notebook = workspace.notebook()
        found_section, found_page = _resolve_page(notebook, page, section)
        workspace.load(found_page)
        summary = _page_summary(found_section, found_page)
        summary.update(
            {
                "text": _page_text(found_page),
                "tables": [
                    {"table": number, "box": box.uid, "cells": words}
                    for number, (box, _, words) in enumerate(_page_tables(found_page), 1)
                ],
                "links": [
                    {
                        "kind": link.kind,
                        "uid": link.uid,
                        "title": _link_title(notebook, link),
                    }
                    for link in found_page.links
                ],
                "text_boxes": len(found_page.text_boxes),
                "strokes": len(found_page.strokes),
                "media": len(found_page.media_items),
                "diagrams": [
                    _diagram_summary(m) for m in found_page.media_items if m.tikz_source
                ],
                "layout": found_page.layout.value,
            }
        )
        return summary

    @server.tool()
    def search_notes(query: str, limit: int = 20) -> list[dict]:
        """Full-text search across every page, with a snippet per hit."""
        _check_access(write=False)
        notebook = workspace.notebook()
        for sec in notebook.sections:
            for pg in sec.pages:
                pg.load_content(str(workspace.path))
        hits = search_notebook(notebook.sections, query, limit=max(1, limit))
        return [
            {
                "page": hit.page_title,
                "page_uid": hit.page_uid,
                "section": hit.section_title,
                "snippet": hit.snippet,
                "matches": hit.match_count,
            }
            for hit in hits
        ]

    @server.tool()
    def recent_pages(limit: int = 10) -> list[dict]:
        """The pages written to most recently, across all sections."""
        return list_pages(limit=limit)

    @server.tool()
    def list_templates() -> list[dict]:
        """The notebook's page templates, and which sections start from each.

        A template's *title* is the pattern its pages are titled by, when it
        has one: {{date}}, {{weekday}}, {{week}}, {{section}} and {{n}} (the
        page's number in its section) are filled in on each new page, some in
        other forms such as {{date:short}}. {{blank}} is left as "…" for the
        user to type over.
        """
        _check_access(write=False)
        notebook = workspace.notebook()
        return [
            {
                "uid": template.uid,
                "name": template.name,
                "title": template.title or None,
                "includes_content": template.includes_content,
                "sections": [
                    s.title for s in notebook.sections if s.default_template == template.uid
                ],
            }
            for template in templates.list_templates(workspace.path)
        ]

    @server.tool()
    def create_page(
        section: str,
        title: str = "",
        text: str = "",
        page_format: str | None = None,
        template: str | None = None,
    ) -> dict:
        """Create a page in *section*, optionally with a first note written on it.

        The page starts from the section's own template, as a page added in
        the app would; *template* (a name or uid from ``list_templates``)
        picks another, and "none" gives a plain page. Leave *title* empty to
        let a template with a title pattern name the page.

        *page_format* is the paper the page uses: "A4 Infinite" (the default)
        or "A5 Infinite", which keep a sheet's width but let it run on,
        "Infinite", "Semi-Infinite", "A4", "A5", "Letter" or "Legal". It wins
        over the template's.

        *text* is markdown: "# ", "## " and "### " head a line, and inline
        `**bold**`, `*italic*`, `__underline__`, `~~strikethrough~~` and
        `` `code` `` all read back the way the editor writes them.
        `[[Page title]]` links to that page. It goes below whatever the
        template wrote.
        """
        _check_access(write=True)
        notebook = workspace.notebook()
        found_section = _resolve_section(notebook, section)
        if template is None:
            chosen = templates.find_template(
                workspace.path, notebook.template_for_section(found_section.uid)
            )
        elif template.strip().lower() in {"none", "plain", ""}:
            chosen = None
        else:
            chosen = _pick(
                [(t.uid, t.name, t) for t in templates.list_templates(workspace.path)],
                template,
                "template",
            )
        wanted = title.strip()
        if chosen is None:
            page = Page(title=wanted or "Untitled", layout=NEW_PAGE_LAYOUT)
        else:
            fill = templates.FillIns(
                when=date.today(), section=found_section.title, n=len(found_section.pages) + 1
            )
            page = templates.page_from_template(chosen, wanted or "Untitled", fill)
            if wanted:
                page.title = wanted
        if page_format is not None and page_format.strip():
            page.layout = _resolve_layout(page_format)
        if text.strip():
            page.text_boxes.append(_new_text_box(text, x=_column_x(page), y=_next_y(page)))
        found_section.add_page(page)
        notebook.touch()
        with _assistant_edit(workspace):
            result = _save_page(workspace, found_section, page)
            # The page reaches the sidebar only once page_order names it.
            file_io.save_workspace_metadata_checkpoint(workspace.path, notebook)
        if chosen is not None:
            result["template"] = chosen.name
        return result

    @server.tool()
    def append_to_page(
        page: str,
        text: str,
        section: str | None = None,
        new_text_box: bool = False,
    ) -> dict:
        """Add paragraphs to the end of a page's text.

        They join the lowest text box on the page, so a note reads as one piece;
        pass *new_text_box* to drop them into a box of their own underneath.
        Handwriting is not considered when placing it.

        *text* is markdown: "# ", "## " and "### " head a line, and inline
        `**bold**`, `*italic*`, `__underline__`, `~~strikethrough~~` and
        `` `code` `` all read back the way the editor writes them.
        `[[Page title]]` links to that page.
        """
        _check_access(write=True)
        body = text.strip()
        if not body:
            raise ValueError("Nothing to append.")
        notebook = workspace.notebook()
        found_section, found_page = _resolve_page(notebook, page, section)
        workspace.load(found_page)
        target = None if new_text_box else _bottom_box(found_page)
        if target is None:
            found_page.text_boxes.append(
                _new_text_box(
                    body, x=_column_x(found_page), y=_next_y(found_page)
                )
            )
        else:
            target.html = _append_html(target.html, body)
            target.height = _box_height(target)
            target.modified_at = time.time()
        with _assistant_edit(workspace):
            return _save_page(workspace, found_section, found_page)

    @server.tool()
    def edit_text_box(
        page: str,
        find: str,
        replace: str = "",
        section: str | None = None,
        box: str | None = None,
    ) -> dict:
        """Rewrite words already written on a page.

        *find* is the text to change, quoted as ``read_page`` gives it back —
        the words themselves, with no markdown around them. It has to name one
        place on the page: two matches is an error naming both rather than a
        guess between them, and *box* (a uid from that message) narrows the
        search to one text box.

        *replace* is markdown, and nothing at all takes the words out.
        Whatever the edit does not cover is left alone, so a correction inside
        a heading stays a heading and the emphasis around it survives. Two
        limits follow from that: an equation (`$…$`) cannot be written over, and a
        replacement only starts new paragraphs when *find* covers whole ones
        from first word to last. Returns the box as it now reads.
        """
        _check_access(write=True)
        wanted = find.strip()
        if not wanted:
            raise ValueError("Nothing to find.")
        notebook = workspace.notebook()
        found_section, found_page = _resolve_page(notebook, page, section)
        workspace.load(found_page)
        boxes = [b for b in found_page.text_boxes if box is None or b.uid == box]
        if box is not None and not boxes:
            raise ValueError(
                f"No text box on {found_page.title!r} has the uid {box!r}."
            )
        hits = [
            (target, flat, at)
            for target, flat in ((b, _flatten(b.html, b.equations)) for b in boxes)
            for at in _occurrences(flat.text, wanted)
        ]
        # A letter inside an equation is not a second place the word is written.
        hits = [hit for hit in hits if not _in_equation(hit[0].html, *hit[1:], len(wanted))] or hits
        if not hits:
            raise ValueError(f"Nothing written on {found_page.title!r} reads {wanted!r}.")
        if len(hits) > 1:
            listing = "; ".join(
                f"{_context(flat.text, at, at + len(wanted))!r} in box {target.uid}"
                for target, flat, at in hits[:6]
            )
            raise ValueError(
                f"{wanted!r} is written {len(hits)} times on this page: "
                f"{listing}. Quote more of the line, or pass the box it is in."
            )
        target, flat, at = hits[0]
        target.html = _replace_run(target.html, flat, at, len(wanted), replace)
        target.height = _box_height(target)
        target.modified_at = time.time()
        with _assistant_edit(workspace):
            result = _save_page(workspace, found_section, found_page)
        result["box"] = target.uid
        result["text"] = _flatten(target.html, target.equations).text
        return result

    @server.tool()
    def fill_table(
        page: str,
        cells: list[list[str | None]],
        row: int,
        column: int = 1,
        table: int = 1,
        section: str | None = None,
    ) -> dict:
        """Write into the blank cells of a table that is on a page.

        *cells* is a block of rows, put down with its top left corner at *row*
        and *column*: ``[["Q1", "A1"], ["Q2", "A2"]]`` at row 2 fills two rows
        under the headings. Both count from 1, a heading row included, and so
        does *table*, numbered as ``read_page`` lists them. null or "" skips a
        cell.

        A cell is markdown, as in ``append_to_page``, and may be several
        lines. Only blank cells are written: if one is not, or is outside the
        table, nothing is. Use ``edit_text_box`` to change words already in a
        cell. Rows and columns cannot be added. Returns the table's cells.
        """
        _check_access(write=True)
        notebook = workspace.notebook()
        found_section, found_page = _resolve_page(notebook, page, section)
        workspace.load(found_page)
        on_page = _page_tables(found_page)
        if not 1 <= table <= len(on_page):
            raise ValueError(
                f"No table {table} on {found_page.title!r}: tables on it: {len(on_page)}."
            )
        target, grid, words = on_page[table - 1]
        target.html = _fill_cells(target.html, grid, words, cells, row, column)
        target.height = _box_height(target)
        target.modified_at = time.time()
        with _assistant_edit(workspace):
            result = _save_page(workspace, found_section, found_page)
        result["table"] = table
        result["cells"] = _page_tables(found_page)[table - 1][2]
        return result

    @server.tool()
    def add_tikz(
        page: str,
        source: str,
        section: str | None = None,
        width: float | None = None,
    ) -> dict:
        """Draw a TikZ diagram onto a page, below what is already there.

        *source* is a ``tikzpicture`` environment, or only the commands that
        go inside one; another environment (``tikzcd``, ``axis``) works when
        its package is loaded. ``\\usetikzlibrary{…}`` and ``\\usepackage{…}``
        lines may come first, each on a line of its own. amsmath and amssymb
        are always loaded; the other packages offered are pgfplots, tikz-cd,
        circuitikz, tikz-3dplot, chemfig, siunitx, mathtools, bm, amsfonts
        and xcolor, when the machine's TeX has them. A picture may not read
        or write files, so data goes inline (``coordinates {…}``).

        Labels come out the size of the page's text. *width* (canvas units;
        the text column is 520) scales the drawing instead. Plain black
        follows the theme, so it stays readable on a dark page. Returns the
        diagram's uid for ``edit_tikz``; a TeX error comes back with the line
        it is on.
        """
        _check_access(write=True)
        rendered = tikz_render.render(source)
        notebook = workspace.notebook()
        found_section, found_page = _resolve_page(notebook, page, section)
        workspace.load(found_page)
        scale = _tikz_scale()
        w = width if width and width > 0 else min(rendered.width_pt * scale, _TEXT_WIDTH)
        h = rendered.height_pt * w / rendered.width_pt
        media = MediaItem(
            kind="image",
            x=_column_x(found_page, w),
            y=_next_y(found_page),
            width=w,
            height=h,
        )
        _set_drawing(media, rendered, source)
        found_page.media_items.append(media)
        with _assistant_edit(workspace):
            result = _save_page(workspace, found_section, found_page)
        result["diagram"] = _diagram_summary(media)
        return result

    @server.tool()
    def edit_tikz(
        page: str,
        diagram: str,
        source: str,
        section: str | None = None,
        width: float | None = None,
    ) -> dict:
        """Redraw a TikZ diagram from new source, where it already stands.

        *diagram* is its uid, as ``add_tikz`` or ``read_page`` gives it, and
        ``read_page`` returns the source it was last drawn from. The drawing
        keeps the scale it is shown at — a diagram somebody enlarged stays
        enlarged — unless *width* says otherwise. *source* takes the same form
        as in ``add_tikz``.
        """
        _check_access(write=True)
        rendered = tikz_render.render(source)
        notebook = workspace.notebook()
        found_section, found_page = _resolve_page(notebook, page, section)
        workspace.load(found_page)
        media = _diagram(found_page, diagram)
        if width and width > 0:
            w = width
        else:
            old = tikz_render.svg_size(media.asset_bytes or b"")
            scale = media.width / old[0] if old else _tikz_scale()
            w = rendered.width_pt * scale
        media.width = w
        media.height = rendered.height_pt * w / rendered.width_pt
        _set_drawing(media, rendered, source)
        with _assistant_edit(workspace):
            result = _save_page(workspace, found_section, found_page)
        result["diagram"] = _diagram_summary(media)
        return result

    @server.tool()
    def add_figure(
        page: str,
        figure: str,
        section: str | None = None,
        width: float | None = None,
        height: float | None = None,
        color: str = "#000000",
        filled: bool = False,
    ) -> dict:
        """Place a ready-made figure on a page, below what is already there.

        *figure* is one of: axes_3d, axes_2d, rectangle, ellipse (a circle
        unless stretched), triangle, right_triangle, rhombus, trapezoid,
        parallelogram, pentagon, hexagon, star, cube, cylinder, cone, sphere.
        It is pen ink, so it can be erased, resized and recoloured in the app.
        For anything labelled or exact, use ``add_tikz``.

        *width* and *height* are canvas units (the text column is 520); with
        only one of them the figure keeps its proportions, and a pentagon,
        hexagon, star or sphere always does. *color* is ``#rrggbb``; black
        follows the theme. *filled* tints the inside, which axes don't have.
        """
        _check_access(write=True)
        kind = figure.strip().lower().replace(" ", "_").replace("-", "_")
        if kind not in FIGURES:
            raise ValueError(f"no figure called {figure!r}; there are: {', '.join(FIGURES)}")
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ValueError(f"{color!r} is not a colour like #1b2865")
        for size in (width, height):
            if size is not None and not 12 <= size <= 4000:
                raise ValueError("width and height go from 12 to 4000")
        natural_w, natural_h = FIGURES[kind][1]
        if width and height and kind not in KEEPS_PROPORTIONS:
            w, h = width, height
        else:
            scale = min(
                [size / natural for size, natural in ((width, natural_w), (height, natural_h)) if size],
                default=1.0,
            )
            w, h = natural_w * scale, natural_h * scale
        notebook = workspace.notebook()
        found_section, found_page = _resolve_page(notebook, page, section)
        workspace.load(found_page)
        x, y = _column_x(found_page, w), _next_y(found_page)
        stroke = figure_stroke(
            kind, x, y, w, h, color=color.lower(), filled=filled and not kind.startswith("axes")
        )
        found_page.strokes.append(stroke)
        with _assistant_edit(workspace):
            result = _save_page(workspace, found_section, found_page)
        result["figure"] = {
            "uid": stroke.uid, "kind": kind, "x": round(x, 1), "y": round(y, 1),
            "width": round(w, 1), "height": round(h, 1),
        }
        return result

    @server.tool()
    def rename_page(page: str, new_title: str, section: str | None = None) -> dict:
        """Retitle a page."""
        _check_access(write=True)
        title = new_title.strip()
        if not title:
            raise ValueError("A page needs a title.")
        notebook = workspace.notebook()
        found_section, found_page = _resolve_page(notebook, page, section)
        found_page.title = title
        with _assistant_edit(workspace):
            file_io.rename_page(
                workspace.path, found_section.title, found_page, found_section.uid
            )
        return _page_summary(found_section, found_page)

    @server.tool()
    def create_section(title: str) -> dict:
        """Add a section to the notebook."""
        _check_access(write=True)
        name = title.strip()
        if not name:
            raise ValueError("A section needs a title.")
        notebook = workspace.notebook()
        section = notebook.add_section(Section(title=name))
        with _assistant_edit(workspace):
            file_io.save_workspace_metadata_checkpoint(workspace.path, notebook)
        return {"uid": section.uid, "title": section.title, "pages": 0}

    # ── Connections ──────────────────────────────────────────────────
    # The chip row under a page's title: links to other pages and sections,
    # and #tags. They are what the graph view draws, so wiring pages up here
    # is what makes a notebook navigable rather than just full.

    def _edit_connections(page_ref: str, section_ref: str | None, mutate) -> dict:
        """Load a page, let *mutate* change its chips, save it if anything moved.

        A no-op write is skipped rather than saved: it would take two history
        snapshots and mark the page as touched by an assistant for a change
        that isn't one.
        """
        notebook = workspace.notebook()
        found_section, found_page = _resolve_page(notebook, page_ref, section_ref)
        workspace.load(found_page)
        def chips() -> tuple:
            return (
                tuple(found_page.tags),
                tuple((link.kind, link.uid) for link in found_page.links),
            )

        before = chips()
        note = mutate(notebook, found_page)
        after = chips()
        result = _page_summary(found_section, found_page)
        if after != before:
            with _assistant_edit(workspace):
                result = _save_page(workspace, found_section, found_page)
        result.update(_connections(notebook, found_page))
        result["changed"] = after != before
        if note:
            result["note"] = note
        return result

    @server.tool()
    def link_page(
        page: str,
        to: str,
        kind: str = "",
        section: str | None = None,
    ) -> dict:
        """Link *page* to another page or section, as a chip under its title.

        *to* is a title or uid; pass *kind* ("page" or "section") only when a
        name is both. The link is one-way — it appears on *page* and points at
        *to* — so link both ways if both should show it. Returns the page's
        whole chip row, so you can see what it now carries.
        """
        _check_access(write=True)

        def mutate(notebook: Notebook, target_page: Page) -> str:
            link_kind, uid, title = _resolve_target(notebook, to, kind)
            if uid == target_page.uid:
                raise ValueError("A page cannot link to itself.")
            if any(
                link.kind == link_kind and link.uid == uid
                for link in target_page.links
            ):
                return f"Already linked to {title!r}."
            target_page.links.append(PageLink(kind=link_kind, uid=uid))
            return ""

        return _edit_connections(page, section, mutate)

    @server.tool()
    def unlink_page(
        page: str,
        to: str,
        kind: str = "",
        section: str | None = None,
    ) -> dict:
        """Take a link off *page*. Only the chip goes; nothing written is touched."""
        _check_access(write=True)

        def mutate(notebook: Notebook, target_page: Page) -> str:
            link_kind, uid, title = _resolve_target(notebook, to, kind)
            keep = [
                link
                for link in target_page.links
                if not (link.kind == link_kind and link.uid == uid)
            ]
            if len(keep) == len(target_page.links):
                return f"There was no link to {title!r}."
            target_page.links = keep
            return ""

        return _edit_connections(page, section, mutate)

    @server.tool()
    def tag_page(page: str, tags: str | list[str], section: str | None = None) -> dict:
        """Add #tags to a page. Takes one tag, a list, or a comma-separated string.

        A leading "#" is optional and spaces inside a tag become hyphens, so
        "#reading list" and "reading-list" are the same tag. Only commas
        separate — "quantum mechanics" is one tag, not two.
        """
        _check_access(write=True)
        wanted = _tag_list(tags)

        def mutate(_notebook: Notebook, target_page: Page) -> str:
            already = [t for t in wanted if t in target_page.tags]
            target_page.tags.extend(t for t in wanted if t not in target_page.tags)
            return f"Already tagged: {', '.join(already)}." if already else ""

        return _edit_connections(page, section, mutate)

    @server.tool()
    def untag_page(page: str, tags: str | list[str], section: str | None = None) -> dict:
        """Take #tags off a page. Only the chips go; nothing written is touched."""
        _check_access(write=True)
        wanted = _tag_list(tags)

        def mutate(_notebook: Notebook, target_page: Page) -> str:
            missing = [t for t in wanted if t not in target_page.tags]
            target_page.tags = [t for t in target_page.tags if t not in wanted]
            return f"Not tagged: {', '.join(missing)}." if missing else ""

        return _edit_connections(page, section, mutate)

    @server.tool()
    def backlinks(page: str, section: str | None = None) -> list[dict]:
        """The pages that link *to* this one, which the page itself does not list.

        Links are stored on the page that points, under its title or in its
        text, so this is the only way to ask what points here. A page linking
        to the section this page is in counts, and says so.
        """
        _check_access(write=False)
        notebook = workspace.notebook()
        found_section, found_page = _resolve_page(notebook, page, section)
        wanted = {("page", found_page.uid), ("section", found_section.uid)}
        by_title: dict[str, str] = {}
        for sec in notebook.sections:
            for pg in sec.pages:
                by_title.setdefault(pg.title.strip(), pg.uid)
        found: list[dict] = []
        for sec in notebook.sections:
            for pg in sec.pages:
                if pg.uid == found_page.uid:
                    continue
                pg.load_content(str(workspace.path))
                if any(
                    found_page.uid
                    in page_links.linked_uids(box.html, lambda title: by_title.get(title, ""))
                    for box in pg.text_boxes
                ):
                    found.append({**_page_summary(sec, pg), "via": "text"})
                    continue
                for link in pg.links:
                    if (link.kind, link.uid) in wanted:
                        entry = _page_summary(sec, pg)
                        entry["via"] = (
                            "page" if link.kind == "page" else f"section {found_section.title!r}"
                        )
                        found.append(entry)
                        break
        return found

    @server.tool()
    def tagged_pages(tag: str, limit: int = 100) -> list[dict]:
        """Every page carrying *tag*, newest first. The other half of tagging."""
        _check_access(write=False)
        wanted = _normalize_tag(tag).casefold()
        pages = [
            (sec, pg)
            for sec in workspace.notebook().sections
            for pg in sec.pages
            if any(t.casefold() == wanted for t in pg.tags)
        ]
        pages.sort(key=lambda pair: _page_mtime(pair[1]), reverse=True)
        return [_page_summary(s, p) for s, p in pages[: max(1, limit)]]

    # ── The agenda ───────────────────────────────────────────────────
    # The Start page's to-do list and schedule, in agenda.json. The app
    # rereads the file when it changes and merges it with what it holds.

    def _load_agenda() -> agenda.Agenda:
        try:
            return agenda.load(workspace.path, strict=True)
        except (OSError, ValueError) as exc:
            raise ValueError(f"The agenda could not be read, so it was left alone: {exc}") from exc

    def _edit_agenda(mutate):
        plan = _load_agenda()
        result = mutate(plan)
        agenda.save(workspace.path, plan)
        return result

    @server.tool()
    def read_agenda(day: str = "today", days: int = 1) -> dict:
        """The Start page's to-do list, and the schedule for *days* days from *day*.

        The to-dos are one running list rather than a day's: an item stays
        until it is ticked, and a ticked one shows for the rest of that day.
        *day* is YYYY-MM-DD, "today" or "tomorrow"; *days* goes up to 31.
        Times are 24-hour HH:MM. Events from the user's other calendars are
        under "other_calendars": read-only, and not changed by the event tools.
        """
        _check_access(write=False)
        plan = _load_agenda()
        first = _parse_day(day)
        span = min(max(1, days), _AGENDA_DAYS_MAX)
        outside = _outside_events(workspace.path, first, first + timedelta(days=span))
        schedule = []
        for d in (first + timedelta(days=i) for i in range(span)):
            entry = {
                "day": d.isoformat(),
                "weekday": d.strftime("%A"),
                "events": [_event_summary(e, d) for e in plan.events_on(d)],
            }
            if d in outside:
                entry["other_calendars"] = outside[d]
            schedule.append(entry)
        return {"today": date.today().isoformat(), "todos": _todo_list(plan), "schedule": schedule}

    @server.tool()
    def add_todo(text: str | list[str]) -> dict:
        """Add to-dos to the top of the list. Takes one item, or several in the order they should read."""
        _check_access(write=True)
        items = [text] if isinstance(text, str) else list(text)
        items = [item.strip() for item in items if item.strip()]
        if not items:
            raise ValueError("A to-do needs some text.")

        def mutate(plan: agenda.Agenda) -> dict:
            # Each goes above the last, so the last one is added first.
            added = [_todo_summary(plan.add_todo(item)) for item in reversed(items)][::-1]
            return {"added": added, "todos": _todo_list(plan)}

        return _edit_agenda(mutate)

    @server.tool()
    def update_todo(todo: str, text: str | None = None, done: bool | None = None) -> dict:
        """Tick a to-do off (or back on) with *done*, or reword it with *text*.

        *todo* is its uid or its exact text. Returns the whole list.
        """
        _check_access(write=True)
        if text is None and done is None:
            raise ValueError("Pass text, done, or both.")
        if text is not None and not text.strip():
            raise ValueError("A to-do needs some text; remove_todo takes one off.")

        def mutate(plan: agenda.Agenda) -> dict:
            found = _find_in(plan.visible_todos(), todo, "to-do", lambda t: t.text)
            if text is not None:
                plan.rename_todo(found.uid, text.strip())
            if done is not None and done != bool(found.done_at):
                plan.set_done(found.uid, done)
            return {"todos": _todo_list(plan)}

        return _edit_agenda(mutate)

    @server.tool()
    def remove_todo(todo: str) -> dict:
        """Take a to-do off the list without ticking it. *todo* is its uid or exact text."""
        _check_access(write=True)

        def mutate(plan: agenda.Agenda) -> dict:
            found = _find_in(plan.visible_todos(), todo, "to-do", lambda t: t.text)
            plan.remove_todo(found.uid)
            return {"removed": _todo_summary(found), "todos": _todo_list(plan)}

        return _edit_agenda(mutate)

    @server.tool()
    def add_event(
        title: str,
        start: str,
        end: str = "",
        day: str = "today",
        location: str = "",
        notes: str = "",
        repeat: str = "",
        every: int = 1,
    ) -> dict:
        """Put an event on the schedule.

        *start* and *end* are times of day (HH:MM); without *end* it lasts an
        hour. *day* is YYYY-MM-DD, "today" or "tomorrow". *repeat* is "day",
        "week", "month" or "year", every *every* of them from *day* on.
        """
        _check_access(write=True)
        name = title.strip()
        if not name:
            raise ValueError("An event needs a title.")
        begin = _parse_time(start, "start")
        finish = _parse_time(end, "end") if end.strip() else min(begin + 60, 24 * 60)
        begin, finish = _span(begin, finish)
        event = agenda.Event(
            day=_parse_day(day).isoformat(),
            start=begin,
            end=finish,
            title=name,
            location=location.strip(),
            notes=notes.strip(),
            repeat=_parse_repeat(repeat),
            every=max(1, every),
        )

        def mutate(plan: agenda.Agenda) -> dict:
            plan.events.append(event)
            return _event_summary(event)

        return _edit_agenda(mutate)

    @server.tool()
    def update_event(
        event: str,
        title: str | None = None,
        start: str | None = None,
        end: str | None = None,
        day: str | None = None,
        location: str | None = None,
        notes: str | None = None,
        repeat: str | None = None,
        every: int | None = None,
    ) -> dict:
        """Change an event; only what is passed changes.

        *event* is its uid or exact title. A new *start* without an *end*
        keeps the event's length. For a repeating event every occurrence
        changes, and *day* moves the first one.
        """
        _check_access(write=True)
        given = (title, start, end, day, location, notes, repeat, every)
        if all(value is None for value in given):
            raise ValueError("Pass at least one thing to change.")

        def mutate(plan: agenda.Agenda) -> dict:
            found = _find_in(plan.events, event, "event", lambda e: e.title)
            changes: dict[str, Any] = {}
            if title is not None:
                if not title.strip():
                    raise ValueError("An event needs a title.")
                changes["title"] = title.strip()
            begin = found.start if start is None else _parse_time(start, "start")
            if end is not None:
                finish = _parse_time(end, "end")
            else:
                finish = min(begin + found.end - found.start, 24 * 60)
            changes["start"], changes["end"] = _span(begin, finish)
            if day is not None:
                changes["day"] = _parse_day(day).isoformat()
            if location is not None:
                changes["location"] = location.strip()
            if notes is not None:
                changes["notes"] = notes.strip()
            if repeat is not None:
                changes["repeat"] = _parse_repeat(repeat)
            if every is not None:
                changes["every"] = max(1, every)
            plan.update_event(found.uid, **changes)
            return _event_summary(next(e for e in plan.events if e.uid == found.uid))

        return _edit_agenda(mutate)

    @server.tool()
    def remove_event(event: str, day: str = "") -> dict:
        """Take an event off the schedule. *event* is its uid or exact title.

        For a repeating event, pass *day* to leave out just that occurrence;
        without it the whole series goes.
        """
        _check_access(write=True)

        def mutate(plan: agenda.Agenda) -> dict:
            found = _find_in(plan.events, event, "event", lambda e: e.title)
            if day.strip() and found.repeat in agenda.REPEATS:
                skipped = _parse_day(day)
                if not found.occurs_on(skipped):
                    raise ValueError(f"{found.title!r} does not happen on {skipped.isoformat()}.")
                plan.skip_day(found.uid, skipped)
                return {"skipped": _event_summary(found, skipped)}
            plan.remove_event(found.uid)
            return {"removed": _event_summary(found)}

        return _edit_agenda(mutate)

    return server


def main() -> int:
    parser = argparse.ArgumentParser(
        description="MCP server exposing a Penultimate workspace over stdio"
    )
    parser.add_argument(
        "--workspace",
        default=None,
        help="Workspace folder to serve (default: $PENULTIMATE_WORKSPACE, "
        "else the folder the app last opened)",
    )
    args = parser.parse_args()
    try:
        path = resolve_workspace(args.workspace)
    except FileNotFoundError as exc:
        parser.error(str(exc))
    mcp_presence.announce(path)
    try:
        build_server(Workspace(path)).run()
    finally:
        mcp_presence.retire()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
