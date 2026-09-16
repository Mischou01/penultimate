"""Page templates: a page's setup, and optionally its content, to start new pages from.

They live in the notebook's own ``.templates/`` folder, so they travel with it
wherever it syncs. Dot-directories are never read as sections.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from ..model.page import Page
from .file_io import _atomic_write_json

TEMPLATES_DIR = ".templates"

# What makes a page *that* page rather than a kind of page.
_IDENTITY_KEYS = ("uid", "title", "created_at", "modified_at", "tags", "links")
_CONTENT_KEYS = ("strokes", "text_boxes", "media_items", "frames", "presentation_minutes")


@dataclass
class PageTemplate:
    uid: str
    name: str
    includes_content: bool
    body: dict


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
                )
            )
        except (OSError, ValueError, KeyError, TypeError):
            continue  # half-synced or hand-edited: not worth failing a menu over
    return sorted(found, key=lambda template: template.name.casefold())


def save_template(
    workspace_path: Path | str, page: Page, name: str, *, include_content: bool
) -> PageTemplate:
    body = page.to_dict()
    for key in _IDENTITY_KEYS + (() if include_content else _CONTENT_KEYS):
        body.pop(key, None)
    template = PageTemplate(uuid.uuid4().hex[:12], name, include_content, body)
    _atomic_write_json(
        _dir(workspace_path) / f"{template.uid}.json",
        {"name": name, "includes_content": include_content, "page": body},
        separators=(",", ":"),
    )
    return template


def delete_template(workspace_path: Path | str, uid: str) -> bool:
    try:
        (_dir(workspace_path) / f"{uid}.json").unlink()
    except OSError:
        return False
    return True


def page_from_template(template: PageTemplate, title: str) -> Page:
    page = Page.from_dict({**template.body, "uid": uuid.uuid4().hex[:12], "title": title})
    page.created_at = page.modified_at = time.time()
    return page
