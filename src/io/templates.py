"""Page templates: a page's setup, and optionally its content, to start new pages from.

They live in the notebook's own ``.templates/`` folder, so they travel with it
wherever it syncs. Dot-directories are never read as sections.

A template can carry fill-ins — ``{{date}}``, ``{{weekday}}``, ``{{section}}``,
``{{n}}`` — in its title or its text boxes, and each new page gets them filled
in. Doubled braces because single ones turn up in ordinary notes (code, sets).
"""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from ..model.page import BackgroundStyle, Page, PageLayout
from ..model.text_box import TextBox
from .file_io import _atomic_write_json

TEMPLATES_DIR = ".templates"

# A section's default_template set to this means "plain pages", and stops a
# parent section's template reaching it. Empty means "whatever the parent has".
NO_TEMPLATE = "none"

# What makes a page *that* page rather than a kind of page.
_IDENTITY_KEYS = ("uid", "title", "created_at", "modified_at", "tags", "links")
_CONTENT_KEYS = ("strokes", "text_boxes", "media_items", "frames", "presentation_minutes")

_FILL_IN = re.compile(r"\{\{\s*(date|weekday|section|n)\s*\}\}")


@dataclass
class PageTemplate:
    uid: str
    name: str
    includes_content: bool
    body: dict
    # A new page's title, when the template has an opinion about it. Only kept
    # when it has a fill-in: a fixed title would make every page the same one.
    title: str = ""


@dataclass(frozen=True)
class FillIns:
    """What the ``{{…}}`` markers in a template become on one new page."""

    when: date
    section: str = ""
    n: int = 1

    def expand(self, text: str) -> str:
        values = {
            "date": f"{self.when.day} {self.when:%b %Y}",
            "weekday": f"{self.when:%A}",
            "section": self.section,
            "n": str(self.n),
        }
        return _FILL_IN.sub(lambda match: values[match.group(1)], text)


def has_fill_ins(text: str) -> bool:
    return bool(_FILL_IN.search(text or ""))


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
    workspace_path: Path | str, page: Page, name: str, *, include_content: bool
) -> PageTemplate:
    body = page.to_dict()
    for key in _IDENTITY_KEYS + (() if include_content else _CONTENT_KEYS):
        body.pop(key, None)
    title = page.title if has_fill_ins(page.title) else ""
    template = PageTemplate(uuid.uuid4().hex[:12], name, include_content, body, title)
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
            box["html"] = fill.expand(box["html"])
    page = Page.from_dict(
        {
            **body,
            "uid": uuid.uuid4().hex[:12],
            "title": fill.expand(template.title) if template.title else title,
        }
    )
    page.created_at = page.modified_at = time.time()
    return page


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
