"""Tests for directory-backed workspace persistence."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from src.io.file_io import (
    load_workspace,
    save_workspace,
    save_workspace_metadata_checkpoint,
)
from src.model.notebook import Notebook
from src.model.page import Page
from src.model.section import Section


class WorkspaceFileIOTests(unittest.TestCase):
    def test_save_and_load_workspace_preserves_section_and_page_order(self) -> None:
        notebook = Notebook(title="Order")
        section_b = notebook.add_section(Section(uid="sec-b", title="B"))
        section_a = notebook.add_section(Section(uid="sec-a", title="A"))
        notebook.add_page(Page(uid="p2", title="P2"), section_b.uid)
        notebook.add_page(Page(uid="p1", title="P1"), section_b.uid)
        notebook.add_page(Page(uid="p3", title="P3"), section_a.uid)

        with tempfile.TemporaryDirectory() as tmp_dir:
            workspace = Path(tmp_dir)
            save_workspace(workspace, notebook)

            restored = load_workspace(workspace)

            self.assertEqual([s.uid for s in restored.sections], ["sec-b", "sec-a"])
            self.assertEqual(
                [p.uid for p in restored.sections[0].pages],
                ["p2", "p1"],
            )
            self.assertEqual(restored.sections[0].pages[0].is_loaded, False)
            self.assertEqual(
                Path(restored.sections[0].pages[0].file_path or ""),
                (workspace / "sec-b" / "p2.page").resolve(),
            )

    def test_load_workspace_missing_workspace_json_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            workspace = Path(tmp_dir)
            with self.assertRaises(FileNotFoundError):
                load_workspace(workspace)

    def test_load_workspace_uses_sorted_fallback_for_unordered_items(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            workspace = Path(tmp_dir)
            (workspace / "workspace.json").write_text(
                json.dumps(
                    {
                        "version": 4,
                        "uid": "nb1",
                        "title": "NB",
                        "created_at": 1.0,
                        "modified_at": 1.0,
                        "section_order": ["sec-z"],
                    }
                ),
                encoding="utf-8",
            )

            for section_uid in ("sec-b", "sec-a"):
                section_dir = workspace / section_uid
                section_dir.mkdir()
                (section_dir / "section.json").write_text(
                    json.dumps(
                        {
                            "uid": section_uid,
                            "title": section_uid,
                            "created_at": 1.0,
                            "modified_at": 1.0,
                            "page_order": ["missing-page"],
                        }
                    ),
                    encoding="utf-8",
                )
                (section_dir / "b.page").write_text(
                    json.dumps({"uid": "b", "title": "B"}),
                    encoding="utf-8",
                )
                (section_dir / "a.page").write_text(
                    json.dumps({"uid": "a", "title": "A"}),
                    encoding="utf-8",
                )

            restored = load_workspace(workspace)

            self.assertEqual([s.uid for s in restored.sections], ["sec-a", "sec-b"])
            self.assertEqual([p.uid for p in restored.sections[0].pages], ["a", "b"])

    def test_metadata_checkpoint_updates_metadata_without_page_body_rewrite(
        self,
    ) -> None:
        notebook = Notebook(uid="nb1", title="One")
        section = notebook.add_section(Section(uid="sec-1", title="Section"))
        page = notebook.add_page(Page(uid="p1", title="Original"), section.uid)

        with tempfile.TemporaryDirectory() as tmp_dir:
            workspace = Path(tmp_dir)
            save_workspace(workspace, notebook)

            notebook.title = "Two"
            section.title = "Renamed"
            section.pages = [page, Page(uid="p2", title="Unsaved")]
            save_workspace_metadata_checkpoint(workspace, notebook)

            workspace_dict = json.loads((workspace / "workspace.json").read_text())
            section_dict = json.loads(
                (workspace / "sec-1" / "section.json").read_text()
            )
            page_dict = json.loads((workspace / "sec-1" / "p1.page").read_text())

            self.assertEqual(workspace_dict["title"], "Two")
            self.assertEqual(workspace_dict["section_order"], ["sec-1"])
            self.assertEqual(section_dict["title"], "Renamed")
            self.assertEqual(section_dict["page_order"], ["p1", "p2"])
            self.assertEqual(page_dict["title"], "Original")


if __name__ == "__main__":
    unittest.main()
