"""Tests for notebook hierarchy serialization and migration."""

from __future__ import annotations

import unittest

from src.model.notebook import Notebook
from src.model.page import Page
from src.model.section import Section


class NotebookHierarchyTests(unittest.TestCase):
    def test_add_page_creates_and_uses_section(self) -> None:
        notebook = Notebook(title="Test")

        first_page = notebook.add_page(Page(title="First"))
        self.assertEqual(len(notebook.sections), 1)
        self.assertEqual(notebook.sections[0].title, "Section 1")
        self.assertEqual(notebook.sections[0].pages[0].uid, first_page.uid)

        second_section = notebook.add_section(Section(title="Second"))
        second_page = notebook.add_page(Page(title="Second Page"), second_section.uid)

        self.assertEqual(len(notebook.sections[0].pages), 1)
        self.assertEqual(len(second_section.pages), 1)
        self.assertEqual(second_section.pages[0].uid, second_page.uid)

    def test_v1_flat_pages_migrates_to_section_1(self) -> None:
        data_v1 = {
            "version": 1,
            "uid": "nb1",
            "title": "Legacy",
            "created_at": 1.0,
            "modified_at": 2.0,
            "pages": [
                {"uid": "p1", "title": "P1", "layout": "infinite", "background": "dot_grid", "strokes": []},
                {"uid": "p2", "title": "P2", "layout": "a4", "background": "blank", "strokes": []},
            ],
        }

        notebook = Notebook.from_dict(data_v1)

        self.assertEqual(len(notebook.sections), 1)
        self.assertEqual(notebook.sections[0].title, "Section 1")
        self.assertEqual([p.uid for p in notebook.sections[0].pages], ["p1", "p2"])

    def test_v2_round_trip_keeps_sections_and_pages(self) -> None:
        notebook = Notebook(title="Round Trip")
        first_section = notebook.add_section(Section(title="Section A"))
        second_section = notebook.add_section(Section(title="Section B"))
        notebook.add_page(Page(title="A1"), first_section.uid)
        notebook.add_page(Page(title="A2"), first_section.uid)
        notebook.add_page(Page(title="B1"), second_section.uid)

        serialized = notebook.to_dict()
        restored = Notebook.from_dict(serialized)

        self.assertEqual(serialized["version"], 3)
        self.assertEqual(len(restored.sections), 2)
        self.assertEqual(restored.sections[0].title, "Section A")
        self.assertEqual(restored.sections[1].title, "Section B")
        self.assertEqual([p.title for p in restored.sections[0].pages], ["A1", "A2"])
        self.assertEqual([p.title for p in restored.sections[1].pages], ["B1"])

    def test_find_page_lookup(self) -> None:
        notebook = Notebook(title="Lookup")
        section = notebook.add_section(Section(title="Findables"))
        page = notebook.add_page(Page(title="Target"), section.uid)

        self.assertIs(notebook.find_section(section.uid), section)
        self.assertIs(notebook.find_page(section.uid, page.uid), page)
        self.assertIsNone(notebook.find_page("missing-section", page.uid))
        self.assertIsNone(notebook.find_page(section.uid, "missing-page"))

    def test_add_page_invalid_section_uid_raises(self) -> None:
        notebook = Notebook(title="Strict Add")

        with self.assertRaises(ValueError):
            notebook.add_page(Page(title="Orphan"), section_uid="missing-section")

    def test_remove_page_removes_only_target_page(self) -> None:
        notebook = Notebook(title="Delete Page")
        section = notebook.add_section(Section(title="S1"))
        page1 = notebook.add_page(Page(title="P1"), section.uid)
        page2 = notebook.add_page(Page(title="P2"), section.uid)

        removed = notebook.remove_page(section.uid, page1.uid)

        self.assertTrue(removed)
        self.assertEqual([p.uid for p in section.pages], [page2.uid])
        self.assertIsNone(notebook.find_page(section.uid, page1.uid))

    def test_remove_section_removes_only_target_section(self) -> None:
        notebook = Notebook(title="Delete Section")
        section1 = notebook.add_section(Section(title="S1"))
        section2 = notebook.add_section(Section(title="S2"))
        notebook.add_page(Page(title="P1"), section1.uid)
        notebook.add_page(Page(title="P2"), section2.uid)

        removed = notebook.remove_section(section1.uid)

        self.assertTrue(removed)
        self.assertEqual([s.uid for s in notebook.sections], [section2.uid])
        self.assertIsNone(notebook.find_section(section1.uid))

    def test_duplicate_page_appends_copy_in_same_section(self) -> None:
        notebook = Notebook(title="Duplicate")
        section = notebook.add_section(Section(title="S1"))
        page = notebook.add_page(Page(title="Original"), section.uid)

        duplicate = notebook.duplicate_page(section.uid, page.uid)

        self.assertIsNotNone(duplicate)
        if duplicate is None:
            self.fail("Expected duplicate page")
        self.assertNotEqual(duplicate.uid, page.uid)
        self.assertEqual(duplicate.title, "Original Copy")
        self.assertEqual([p.uid for p in section.pages], [page.uid, duplicate.uid])

    def test_move_page_to_section_moves_only_target_page(self) -> None:
        notebook = Notebook(title="Move")
        section1 = notebook.add_section(Section(title="S1"))
        section2 = notebook.add_section(Section(title="S2"))
        page1 = notebook.add_page(Page(title="P1"), section1.uid)
        page2 = notebook.add_page(Page(title="P2"), section1.uid)

        moved = notebook.move_page_to_section(page1.uid, section2.uid)

        self.assertEqual(moved, (section2.uid, page1.uid))
        self.assertEqual([p.uid for p in section1.pages], [page2.uid])
        self.assertEqual([p.uid for p in section2.pages], [page1.uid])

    def test_remove_empty_sections_deletes_only_empty_sections(self) -> None:
        notebook = Notebook(title="Cleanup")
        empty = notebook.add_section(Section(title="Empty"))
        filled = notebook.add_section(Section(title="Filled"))
        notebook.add_page(Page(title="P1"), filled.uid)

        removed = notebook.remove_empty_sections()

        self.assertEqual(removed, [empty.uid])
        self.assertEqual([s.uid for s in notebook.sections], [filled.uid])


if __name__ == "__main__":
    unittest.main()
