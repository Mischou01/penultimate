"""The desktop side of the format contract: the fixtures in ``spec/fixtures/``
are what the desktop writes, and it still reads them the way
``<fixture>.expected.json`` records. The Kotlin ``:format`` tests check the
Android side against the same files.

    .venv/bin/python -m pytest spec
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

import make_fixtures
from src.io import sync
from src.model.page import Page

FIXTURES = make_fixtures.FIXTURES
NAMES = sorted(make_fixtures.BUILDERS)
NOTEBOOK = FIXTURES / "notebook"
CONTENT_KEYS = ("strokes", "text_boxes", "media_items", "frames", "presentation_minutes")

needs_qt = pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None, reason="PySide6 is needed to write text box html"
)


def page_files(workspace: Path) -> list[Path]:
    return sorted(
        path
        for path in workspace.glob("*/*.page")
        if not path.parent.name.startswith(".")
        and path.parent.name != "assets"
        and not sync.is_conflict_name(path.name)
    )


@pytest.mark.parametrize("name", NAMES)
def test_desktop_reads_what_expected_json_says(name):
    expected = json.loads((FIXTURES / f"{name}.expected.json").read_text(encoding="utf-8"))
    assert make_fixtures.describe(FIXTURES / name) == expected


@pytest.mark.parametrize("path", page_files(NOTEBOOK), ids=lambda p: p.parent.name + "/" + p.name)
def test_page_written_back_is_byte_identical(path):
    raw = path.read_bytes()
    again = json.dumps(Page.from_dict(json.loads(raw)).to_dict(), separators=(",", ":"))
    assert again.encode("utf-8") == raw


@pytest.mark.parametrize("path", page_files(NOTEBOOK), ids=lambda p: p.parent.name + "/" + p.name)
def test_content_keys_come_last(path):
    """A page is listed from its header alone, cut at ``,"strokes":``."""
    raw = path.read_bytes()
    keys = list(json.loads(raw))
    assert keys[-len(CONTENT_KEYS):] == list(CONTENT_KEYS)
    header = sync.page_header(raw)
    assert header is not None
    assert list(header) == keys[: -len(CONTENT_KEYS)]


def test_metadata_files_keep_their_spelling():
    """workspace.json and section.json: indent 2. agenda.json: indent 1. ASCII only."""
    for path in [NOTEBOOK / "workspace.json", *NOTEBOOK.glob("*/section.json")]:
        raw = path.read_text(encoding="ascii")
        assert json.dumps(json.loads(raw), indent=2) == raw, path
    agenda = (NOTEBOOK / "agenda.json").read_text(encoding="ascii")
    assert json.dumps(json.loads(agenda), indent=1) == agenda


def test_assets_are_named_by_their_sha256():
    import hashlib

    for path in (NOTEBOOK / "assets").iterdir():
        assert path.stem == hashlib.sha256(path.read_bytes()).hexdigest(), path.name


@needs_qt
def test_text_box_html_is_what_qt_writes_back():
    for path in page_files(NOTEBOOK):
        for box in json.loads(path.read_bytes())["text_boxes"]:
            assert make_fixtures.qt_html(box["html"]) == box["html"], (path.name, box["uid"])


# Goldens beside the fixtures that other scripts write (checked in test_phone_goldens.py).
OTHER_GENERATORS = {Path("agenda_parse.json"), Path("history_snapshot.json"), Path("ink_edits.json"), Path("highlight_edits.json"), Path("selection_edits.json"), Path("calendar_expand.json"), Path("tidy_edits.json"), Path("capture_pages.json"), Path("text_edits.json"), Path("search.json"), Path("graph.json"), Path("paper_sheets.json")}


@needs_qt
def test_fixtures_are_current(tmp_path):
    """Regenerating changes nothing; when it does, the format moved: run
    ``spec/make_fixtures.py`` and commit the result with the change."""
    make_fixtures.build(tmp_path)
    fresh = {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    committed = {
        p.relative_to(FIXTURES): p.read_bytes()
        for p in FIXTURES.rglob("*")
        if p.is_file() and p.relative_to(FIXTURES) not in OTHER_GENERATORS
    }
    assert sorted(fresh) == sorted(committed)
    for rel, data in fresh.items():
        assert data == committed[rel], rel
