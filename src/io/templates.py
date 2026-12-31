"""Page templates: a page's setup, and optionally its content, to start new pages from.

They live in the notebook's own ``.templates/`` folder, so they travel with it
wherever it syncs. Dot-directories are never read as sections.

A template can carry fill-ins — ``{{date}}``, ``{{section}}``, ``{{date:short}}``
and the rest of :data:`PARTS` — in its title or its text boxes, and each new
page gets them filled in. Doubled braces because single ones turn up in
ordinary notes (code, sets).
"""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass
from datetime import date
from html import escape, unescape
from pathlib import Path

from ..model.page import PAGE_SIZES_MM, BackgroundStyle, Page, PageLayout
from ..model.text_box import TextBox
from .file_io import _atomic_write_json, _save_page_assets
from .trash import trash_template

TEMPLATES_DIR = ".templates"

# A section's default_template set to this means "plain pages", and stops a
# parent section's template reaching it. Empty means "whatever the parent has".
NO_TEMPLATE = "none"

# What makes a page *that* page rather than a kind of page.
_IDENTITY_KEYS = ("uid", "title", "created_at", "modified_at", "tags", "links")
_CONTENT_KEYS = ("strokes", "text_boxes", "media_items", "frames", "presentation_minutes")

# What a fill-in can be: its name in the app, and the formats it is offered in,
# the plain one first.
PARTS: dict[str, tuple[str, tuple[str, ...]]] = {
    "date": ("Date", ("", "long", "numeric", "short")),
    "weekday": ("Weekday", ("", "short")),
    "week": ("Week", ("", "number")),
    "section": ("Section", ("",)),
    "n": ("Number", ("", "two")),
    "blank": ("Blank", ("",)),
}
# What a blank reads as on the new page, waiting to be typed over.
BLANK = "…"

FILL_IN = re.compile(rf"\{{\{{\s*({'|'.join(PARTS)})(?::(\w+))?\s*\}}\}}")


@dataclass
class PageTemplate:
    uid: str
    name: str
    includes_content: bool
    body: dict
    # A new page's title, when the template has an opinion about it.
    title: str = ""


@dataclass(frozen=True)
class FillIns:
    """What the ``{{…}}`` markers in a template become on one new page."""

    when: date
    section: str = ""
    n: int = 1

    @classmethod
    def today(cls) -> FillIns:
        return cls(when=date.today())

    def value(self, part: str, form: str = "") -> str:
        when = self.when
        week = when.isocalendar().week
        values = {
            "date": f"{when.day} {when:%b %Y}",
            "date:long": f"{when.day} {when:%B}",
            "date:numeric": f"{when:%d.%m.%Y}",
            "date:short": f"{when.day} {when:%b}",
            "weekday": f"{when:%A}",
            "weekday:short": f"{when:%a}",
            "week": f"Week {week}",
            "week:number": str(week),
            "section": self.section,
            "n": str(self.n),
            "n:two": f"{self.n:02d}",
            "blank": BLANK,
        }
        # A format a newer version wrote still fills in, as the plain one.
        return values.get(f"{part}:{form}", values[part])

    def expand(self, text: str, *, html: bool = False) -> str:
        def fill(match: re.Match) -> str:
            value = self.value(match.group(1), match.group(2) or "")
            return escape(value, quote=False) if html else value

        return FILL_IN.sub(fill, text)


def marker(part: str, form: str = "") -> str:
    """The text that stands for a fill-in in a file."""
    return f"{{{{{part}:{form}}}}}" if form else f"{{{{{part}}}}}"


def has_fill_ins(text: str) -> bool:
    return bool(FILL_IN.search(text or ""))


def title_pattern(title: str, written: date, section: str) -> str:
    """*title* with the day it was written, and its section, as fill-ins.

    "" for a title with no date in it: it would name every page the same.
    """
    if has_fill_ins(title):
        return title
    fill = FillIns(when=written)
    for form in PARTS["date"][1]:
        # Not inside a longer number: "4 Jan" is not in "14 Jan".
        found = re.search(rf"(?<!\d){re.escape(fill.value('date', form))}(?!\d)", title)
        if found:
            pattern = title[: found.start()] + marker("date", form) + title[found.end() :]
            return pattern.replace(section, marker("section")) if section else pattern
    return ""


def name_for(title: str, pattern: str) -> str:
    """What to call a template saved from a page: its title, less the date."""
    words = FILL_IN.split(pattern)[0] if pattern else title
    words = re.sub(r"(\s+(from|of|on|for))?[\s\-–—:,(|/]*$", "", words)
    return words.strip() or title


def _dir(workspace_path: Path | str) -> Path:
    return Path(workspace_path) / TEMPLATES_DIR


def list_templates(workspace_path: Path | str | None) -> list[PageTemplate]:
    if not workspace_path or not _dir(workspace_path).is_dir():
        return []
    found = []
    for path in _dir(workspace_path).glob("*.json"):
        try:
            data = json.loads(path.read_bytes())
            found.append(
                PageTemplate(
                    uid=path.stem,
                    name=str(data["name"]),
                    includes_content=bool(data.get("includes_content")),
                    body=dict(data["page"]),
                    title=str(data.get("title") or ""),
                )
            )
        except (OSError, ValueError, KeyError, TypeError):
            continue  # half-synced or hand-edited: not worth failing a menu over
    return sorted(found, key=lambda template: template.name.casefold())


def find_template(workspace_path: Path | str | None, uid: str) -> PageTemplate | None:
    """The notebook's template *uid*; None if it has gone."""
    if not uid or uid == NO_TEMPLATE:
        return None
    for template in list_templates(workspace_path):
        if template.uid == uid:
            return template
    return None


def save_template(
    workspace_path: Path | str,
    page: Page,
    name: str,
    *,
    include_content: bool = True,
    ink: bool = True,
    title: str | None = None,
    uid: str = "",
) -> PageTemplate:
    """Write *page* as a template: a new one, or over the one called *uid*.

    *title* is what its pages are called; left out, the page's own title if
    that has a fill-in in it.
    """
    if include_content and page.media_items:
        assets = Path(workspace_path) / "assets"
        assets.mkdir(exist_ok=True)
        _save_page_assets(assets, page)
    body = page.to_dict()
    for key in _IDENTITY_KEYS + (() if include_content else _CONTENT_KEYS):
        body.pop(key, None)
    if not ink:
        body.pop("strokes", None)
    if title is None:
        title = page.title if has_fill_ins(page.title) else ""
    template = PageTemplate(uid or uuid.uuid4().hex[:12], name, include_content, body, title)
    payload = {"name": name, "includes_content": include_content, "page": body}
    if title:
        payload["title"] = title
    _atomic_write_json(
        _dir(workspace_path) / f"{template.uid}.json", payload, separators=(",", ":")
    )
    return template


def rename_template(workspace_path: Path | str, uid: str, name: str) -> bool:
    path = _dir(workspace_path) / f"{uid}.json"
    try:
        data = json.loads(path.read_bytes())
        data["name"] = name
        _atomic_write_json(path, data, separators=(",", ":"))
    except (OSError, ValueError, TypeError):
        return False
    return True


def duplicate_template(workspace_path: Path | str, uid: str) -> str:
    """A copy of template *uid*; the copy's uid, or "" if it could not be made."""
    try:
        data = json.loads((_dir(workspace_path) / f"{uid}.json").read_bytes())
        data["name"] = f"{data['name']} copy"
        copy = uuid.uuid4().hex[:12]
        _atomic_write_json(_dir(workspace_path) / f"{copy}.json", data, separators=(",", ":"))
    except (OSError, ValueError, KeyError, TypeError):
        return ""
    return copy


def remove_template(
    workspace_path: Path | str, uid: str, *, sections: list[str], rules: list[dict]
) -> bool:
    """Move a template to the trash. False if it could not be, and is still there."""
    try:
        path = _dir(workspace_path) / f"{uid}.json"
        if not trash_template(workspace_path, path, sections=sections, rules=rules):
            return False
        path.unlink()
    except OSError:
        return False
    return True


def put_back_template(workspace_path: Path | str, uid: str, data: dict) -> None:
    """Write a template from the trash again, unless one with its uid is there."""
    path = _dir(workspace_path) / f"{uid}.json"
    if not path.exists():
        _atomic_write_json(path, data, separators=(",", ":"))


def delete_template(workspace_path: Path | str, uid: str) -> bool:
    try:
        (_dir(workspace_path) / f"{uid}.json").unlink()
    except OSError:
        return False
    return True


def page_from_template(
    template: PageTemplate, title: str, fill: FillIns | None = None
) -> Page:
    """A new page shaped like *template*.

    *title* is used unless the template brings a title of its own. Item uids
    are kept, as Duplicate Page keeps them: ink on a media card points at the
    card's uid, and item lookups never cross pages.
    """
    fill = fill or FillIns(when=date.today())
    body = json.loads(json.dumps(template.body))  # the template stays untouched
    for box in body.get("text_boxes") or ():
        if isinstance(box, dict) and isinstance(box.get("html"), str):
            box["html"] = fill.expand(box["html"], html=True)
    page = Page.from_dict(
        {
            **body,
            "uid": uuid.uuid4().hex[:12],
            "title": fill.expand(template.title) if template.title else title,
        }
    )
    page.created_at = page.modified_at = time.time()
    return page


# ── Editing one ──────────────────────────────────────────────────────
#
# A template is edited as a page of its own. On it, a hint is ordinary text in
# a box marked as one; in the file, the box is empty and the text is its hint.


def template_page(template: PageTemplate) -> Page:
    """*template* as a page to edit: fill-ins left as they are, hints as text."""
    page = Page.from_dict(
        {**json.loads(json.dumps(template.body)), "uid": f"template-{template.uid}", "title": template.title}
    )
    for box in page.text_boxes:
        if box.hint and not box.plain_text().strip():
            box.html = f"<p>{escape(box.hint, quote=False)}</p>"
    return page


def page_as_template(page: Page) -> Page:
    """A copy of an edited template page, the way the file holds it."""
    copy = Page.from_dict(json.loads(json.dumps(page.to_dict())))
    kept = []
    for box in copy.text_boxes:
        if box.hint:
            words = " ".join(unescape(box.plain_text()).split())
            if not words:
                continue
            box.hint, box.html, box.equations, box.auto_width = words, "", {}, False
        kept.append(box)
    copy.text_boxes = kept
    # to_dict() leaves out the bytes of pictures already in the notebook.
    for theirs, ours in zip(copy.media_items, page.media_items, strict=True):
        theirs.asset_bytes = ours.asset_bytes
    return copy


# ── Onto a page that exists ──────────────────────────────────────────


def is_blank(page: Page) -> bool:
    """Whether nothing has been written or placed on *page*."""
    return not (
        page.strokes
        or page.media_items
        or page.frames
        or any(box.plain_text().strip() for box in page.text_boxes)
    )


_PAGE_SETUP = (
    "layout", "background", "background_image_path", "ruler_style", "ruler_angle_deg",
    "ruler_center_x", "ruler_center_y", "sheet_count", "sheet_layouts", *_CONTENT_KEYS,
)


def fill_page(page: Page, source: Page) -> None:
    """Make a blank *page* what *source* is. Its uid, tags and title stay."""
    for name in _PAGE_SETUP:
        setattr(page, name, getattr(source, name))
    page.touch()


_BELOW_GAP = 40.0


def _extent(page: Page) -> tuple[float, float] | None:
    """The top and bottom of what is on *page*; None when it is empty."""
    ys = [p.y for s in page.strokes if not s.parent_uid for p in s.points]
    for item in (*page.text_boxes, *page.media_items):
        if not getattr(item, "parent_uid", None):
            ys += (item.y, item.y + item.height)
    return (min(ys), max(ys)) if ys else None


def place_below(page: Page, source: Page) -> list[tuple[str, object]]:
    """What is on *source*, as (list name, item) to add under what *page* holds.

    Moved, given uids of its own and lined up with the page's axis; nothing is
    added here. A page of fixed sheets gets the sheets it needs.
    """
    extent = _extent(source)
    if extent is None:
        return []
    top, bottom = extent
    held = _extent(page)
    at = held[1] + _BELOW_GAP if held else page.content_top_y()
    if page.layout in PAGE_SIZES_MM:
        height = bottom - top
        sheets = page.sheet_rects()
        last_y, last_h = sheets[-1][1], sheets[-1][3]
        if at + height > last_y + last_h - _BELOW_GAP and held:
            page.add_sheet()
            at = page.sheet_rects()[-1][1] + _BELOW_GAP
        while at + height > sum(page.sheet_rects()[-1][1::2]):
            page.add_sheet()
    dy = at - top
    ours, ours_centred = page.content_anchor_x()
    theirs, theirs_centred = source.content_anchor_x()
    dx = ours - theirs if ours_centred and theirs_centred else 0.0

    uids = {m.uid: uuid.uuid4().hex[:12] for m in source.media_items}
    placed: list[tuple[str, object]] = []
    for name in ("media_items", "strokes", "text_boxes"):
        for item in getattr(source, name):
            item.uid = uids.get(item.uid) or uuid.uuid4().hex[:12]
            parent = getattr(item, "parent_uid", None)
            if parent:
                item.parent_uid = uids.get(parent)
            elif name == "strokes":
                for point in item.points:
                    point.x += dx
                    point.y += dy
            else:
                item.x += dx
                item.y += dy
            placed.append((name, item))
    return placed


# ── Starters ─────────────────────────────────────────────────────────
#
# Written into a notebook's .templates/ the first time it is opened, as
# ordinary templates: they rename, go and get replaced like the user's own.
# Fixed uids, so two devices that both seed before syncing write the same files.

_HEADING = "<p style='margin:0'><b>{}</b></p>"
_BOX_WIDTH = 600.0


def _starter_page(
    layout: PageLayout, background: BackgroundStyle, blocks: list[tuple[str, float]]
) -> Page:
    """A page with *blocks* stacked down it: (html, distance to the next one's top)."""
    page = Page(layout=layout, background=background)
    anchor, centred = page.content_anchor_x()
    x = anchor - _BOX_WIDTH * 0.5 if centred else anchor + 40.0
    y = page.content_top_y()
    for html, step in blocks:
        # Roughly right; the app measures the real height when the page opens.
        height = 24.0 * max(1, html.count("<p") + html.count("<tr")) + 6.0
        page.text_boxes.append(
            TextBox(x=x, y=y, width=_BOX_WIDTH, height=height, auto_width=False, html=html)
        )
        y += step
    return page


def _qa_table(rows: int) -> str:
    cell = "padding:14px 12px 14px 0;border-bottom:1px solid #e0ddd6"
    head = "".join(
        f"<td width='50%' style='{cell}'><b>{label}</b></td>"
        for label in ("Question", "Answer")
    )
    body = f"<tr><td style='{cell}'>&nbsp;</td><td style='{cell}'>&nbsp;</td></tr>" * rows
    return (
        "<table width='100%' cellspacing='0' cellpadding='0' "
        f"style='border-collapse:collapse'><tr>{head}</tr>{body}</table>"
    )


def _starters() -> list[tuple[str, str, str, Page]]:
    """(slug, name, title pattern, page) for each starter."""
    h = _HEADING.format
    return [
        (
            "lecture",
            "Lecture",
            "{{section}} {{n}} — {{date}}",
            _starter_page(
                PageLayout.A4_INFINITE,
                BackgroundStyle.LINED,
                [
                    (h("Topic"), 70.0),
                    (h("Summary"), 140.0),
                    (h("Key terms"), 160.0),
                    (h("Notes"), 0.0),
                ],
            ),
        ),
        (
            "revision",
            "Revision sheet",
            "Revision — {{section}}",
            _starter_page(
                PageLayout.A4_INFINITE,
                BackgroundStyle.DOT_GRID,
                [
                    (h("Topic"), 70.0),
                    (h("Content"), 370.0),
                    (h("Key formulas"), 200.0),
                    (h("Worked example"), 280.0),
                    (h("Mistakes I keep making"), 160.0),
                    (h("Questions to ask"), 0.0),
                ],
            ),
        ),
        (
            "qa",
            "Q&A",
            "{{section}} — Q&A",
            _starter_page(
                PageLayout.A4_INFINITE, BackgroundStyle.BLANK, [(_qa_table(12), 0.0)]
            ),
        ),
        (
            "project",
            "Project",
            "",
            _starter_page(
                PageLayout.INFINITE,
                BackgroundStyle.DOT_GRID,
                [
                    (h("Goal"), 100.0),
                    (h("Next actions") + "<p style='margin:0'>☐&nbsp;</p>" * 3, 190.0),
                    (h("Open questions"), 140.0),
                    (h("Log") + "<p style='margin:0'>{{date}} — </p>", 0.0),
                ],
            ),
        ),
    ]


def seed_starters(workspace_path: Path | str | None) -> bool:
    """Give a notebook the starters, once: never again after .templates exists,
    so a starter someone removed stays removed."""
    if not workspace_path or not Path(workspace_path).is_dir() or _dir(workspace_path).exists():
        return False
    try:
        _write_starters(workspace_path)
    except OSError:
        return False  # a read-only notebook just goes without
    return True


def _write_starters(workspace_path: Path | str) -> None:
    for slug, name, title, page in _starters():
        body = page.to_dict()
        for key in _IDENTITY_KEYS:
            body.pop(key, None)
        payload = {"name": name, "includes_content": True, "page": body}
        if title:
            payload["title"] = title
        _atomic_write_json(
            _dir(workspace_path) / f"starter-{slug}.json", payload, separators=(",", ":")
        )
