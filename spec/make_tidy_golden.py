"""Record what the desktop writes when pages and sections are tidied, for the
phone's write path (android/format/.../io/Tidy.kt).

``spec/fixtures/tidy_edits.json`` holds, per case, the operation, the clock
and the uids it was given, and every file under the notebook that the
desktop's own model, ``file_io`` and ``trash`` code wrote or removed, run on a
fresh copy of ``fixtures/notebook`` and followed by the metadata checkpoint
autosave would make. Section renames leave the folder where it is: the phone
keeps folders stable, which the desktop reads either way (format.md §4.2).

    .venv/bin/python spec/make_tidy_golden.py
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
import uuid
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.device import set_this_device  # noqa: E402

# Pages record the device that edited them: never the machine that ran this.
set_this_device({"kind": "laptop", "name": "Spec laptop"})

HERE = Path(__file__).resolve().parent
NOTEBOOK = HERE / "fixtures" / "notebook"
OUT = HERE / "fixtures" / "tidy_edits.json"

NOW = 1795100000.25
TODAY = date(2026, 12, 13)
UIDS = ["c0ffee000001", "c0ffee000002", "c0ffee000003"]

MATHE, ANALYSIS, UEBUNGEN, PAPIER = "ead4ba21caf4", "661763841790", "e4d6bb41560f", "c809705f1c94"

CASES = [
    {"op": "rename_page", "page": "59d7882b7cec", "title": "Übung 3 – \"Kurven\""},
    {"op": "rename_section", "section": ANALYSIS, "title": "Analysis II"},
    {"op": "new_page", "section": PAPIER},
    {"op": "new_page", "section": MATHE},
    {"op": "new_page", "section": ANALYSIS},
    {"op": "duplicate_page", "page": "36a954296732"},
    {"op": "move_page", "page": "36a954296732", "section": PAPIER, "index": 1},
    {"op": "move_page", "page": "b82d2b24364e", "section": PAPIER, "index": 3},
    {"op": "move_page", "page": "3fb97adfd831", "section": PAPIER, "index": 0},
    {"op": "delete_page", "page": "c0d99a70cf43"},
    {"op": "new_section", "parent": None},
    {"op": "new_section", "parent": MATHE},
    {"op": "move_section", "section": PAPIER, "parent": None, "before": MATHE},
    {"op": "move_section", "section": MATHE, "parent": None, "before": None},
    {"op": "move_section", "section": MATHE, "parent": PAPIER, "before": None},
    {"op": "move_section", "section": ANALYSIS, "parent": None, "before": PAPIER},
    {"op": "move_section", "section": MATHE, "parent": ANALYSIS, "before": None},
    {"op": "delete_section", "section": MATHE},
    {"op": "restore", "entry": "6bea882351f5"},
    {"op": "delete_then_restore", "page": "9e04e9a6e223"},
    {"op": "delete_section_then_restore", "section": PAPIER},
]


def _tree(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and ".history" not in p.parts and ".index" not in p.parts
    }


def _locate(notebook, page_uid):
    for section in notebook.sections:
        for page in section.pages:
            if page.uid == page_uid:
                return section, page
    raise KeyError(page_uid)


def _run(case: dict, path: Path) -> None:
    from src.io.file_io import (
        delete_page_file,
        delete_section_dir,
        load_workspace,
        move_page_file,
        rename_page,
        save_page,
        save_workspace_metadata_checkpoint,
    )
    from src.io.templates import FillIns, find_template, page_from_template
    from src.core.trash_controller import TrashController
    from src.model.page import NEW_PAGE_LAYOUT, Page
    from src.model.section import Section

    nb = load_workspace(path)
    op = case["op"]
    if op == "rename_page":
        section, page = _locate(nb, case["page"])
        page.title = case["title"]
        page.touch()
        nb.touch()
        rename_page(path, section.title, page, section.uid)
    elif op == "rename_section":
        nb.find_section(case["section"]).title = case["title"]
        nb.touch()
    elif op == "new_page":
        section = nb.find_section(case["section"])
        title = f"Page {len(section.pages) + 1}"
        template = find_template(path, nb.template_for_section(section.uid))
        if template is not None:
            page = page_from_template(
                template, title, FillIns(when=TODAY, section=section.title, n=len(section.pages) + 1)
            )
        else:
            page = Page(uid=uuid.uuid4().hex[:12], title=title, layout=NEW_PAGE_LAYOUT,
                        created_at=time.time(), modified_at=time.time())
        nb.add_page(page, section_uid=section.uid)
        save_page(path, section.title, page, section.uid)
    elif op == "duplicate_page":
        section, page = _locate(nb, case["page"])
        page.load_content(path)
        duplicate = nb.duplicate_page(section.uid, page.uid)
        # Loading points source_path at this machine's copy; the file keeps what it had.
        stored = {m["uid"]: m.get("source_path") for m in json.loads(Path(page.file_path).read_text())["media_items"]}
        for media in duplicate.media_items:
            media.source_path = stored.get(media.uid)
        save_page(path, section.title, duplicate, section.uid)
    elif op == "move_page":
        old, _ = _locate(nb, case["page"])
        target = nb.find_section(case["section"])
        nb.move_page_to_section(case["page"], target.uid, case["index"])
        if old is not target:
            move_page_file(path, case["page"], old.title, target.title, old.uid, target.uid)
    elif op in ("delete_page", "delete_then_restore"):
        section, page = _locate(nb, case["page"])
        nb.remove_page(section.uid, page.uid)
        delete_page_file(path, section.title, page.uid, section.uid)
    elif op == "new_section":
        if case["parent"] is None:
            title = f"Section {len(nb.sections) + 1}"
        else:
            title = f"Subsection {len(nb.child_sections(case['parent'])) + 1}"
        section = nb.add_section(Section(uid=uuid.uuid4().hex[:12], title=title,
                                         created_at=time.time(), modified_at=time.time()))
        if case["parent"] is not None:
            nb.set_section_parent(section.uid, case["parent"])
    elif op == "move_section":
        nb.move_section(case["section"], case["parent"], case["before"])
    elif op in ("delete_section", "delete_section_then_restore"):
        doomed = nb.section_subtree(case["section"])
        nb.remove_section_tree(case["section"])
        for section in doomed:
            delete_section_dir(path, section.title, section.uid)
    save_workspace_metadata_checkpoint(path, nb)

    if op == "restore" or op.endswith("_then_restore"):
        entry = case.get("entry") or case.get("page") or case.get("section")

        class _Workspace:
            notebook = nb

        _Workspace.path = str(path)
        assert TrashController(_Workspace()).restore(entry).outcome.name == "DONE"


def build() -> dict:
    real_time, real_uuid4 = time.time, uuid.uuid4
    out = []
    try:
        for case in CASES:
            uids = iter(UIDS)
            time.time = lambda: NOW
            uuid.uuid4 = lambda: uuid.UUID(hex=next(uids) + "0" * 20)
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "notebook"
                shutil.copytree(NOTEBOOK, path)
                before = _tree(path)
                _run(case, path)
                after = _tree(path)
            out.append({
                **case,
                "written": {k: v.decode("utf-8") for k, v in sorted(after.items()) if before.get(k) != v},
                "removed": sorted(k for k in before if k not in after),
            })
    finally:
        time.time, uuid.uuid4 = real_time, real_uuid4
    return {"now": NOW, "today": TODAY.isoformat(), "uids": UIDS, "cases": out}


def main() -> None:
    OUT.write_text(json.dumps(build(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
