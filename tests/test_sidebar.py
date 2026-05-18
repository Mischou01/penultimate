"""Tests for sidebar helper behavior."""

from __future__ import annotations

import unittest

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from src.model.notebook import Notebook
from src.model.page import Page
from src.model.section import Section
from src.ui.sidebar import Sidebar


class SidebarTests(unittest.TestCase):
    _app: QApplication | None = None

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._app = QApplication.instance() or QApplication([])

    def test_update_page_title_updates_item_without_rename_signal(self) -> None:
        notebook = Notebook(title="NB")
        section = notebook.add_section(Section(title="S1"))
        page = notebook.add_page(Page(title="P1"), section.uid)

        sidebar = Sidebar()
        sidebar.load_notebook(notebook)

        emissions: list[tuple[str, str, str]] = []
        sidebar.page_renamed.connect(lambda s, p, t: emissions.append((s, p, t)))

        updated = sidebar.update_page_title(section.uid, page.uid, "Renamed")

        self.assertTrue(updated)
        self.assertEqual(emissions, [])
        renamed_item_text = None
        for item in sidebar._iter_items():
            if item.data(0, Qt.ItemDataRole.UserRole + 2) == page.uid:
                renamed_item_text = item.text(0)
                break
        self.assertEqual(renamed_item_text, "Renamed")

    def test_update_page_title_returns_false_for_missing_item(self) -> None:
        notebook = Notebook(title="NB")
        section = notebook.add_section(Section(title="S1"))
        notebook.add_page(Page(title="P1"), section.uid)

        sidebar = Sidebar()
        sidebar.load_notebook(notebook)

        self.assertFalse(sidebar.update_page_title(section.uid, "missing", "X"))

    def test_sync_model_emits_move_after_notebook_sync(self) -> None:
        notebook = Notebook(title="NB")
        source = notebook.add_section(Section(title="Source"))
        target = notebook.add_section(Section(title="Target"))
        moved_page = notebook.add_page(Page(title="Move me"), source.uid)

        sidebar = Sidebar()
        sidebar.load_notebook(notebook)

        source_item = sidebar._tree.topLevelItem(0)
        target_item = sidebar._tree.topLevelItem(1)
        self.assertIsNotNone(source_item)
        self.assertIsNotNone(target_item)
        if source_item is None or target_item is None:
            return

        page_item = source_item.child(0)
        self.assertIsNotNone(page_item)
        if page_item is None:
            return

        source_item.removeChild(page_item)
        target_item.addChild(page_item)

        emissions: list[tuple[str, str, str | None]] = []

        def _on_move(page_uid: str, target_section_uid: str) -> None:
            located_section_uid: str | None = None
            for section in notebook.sections:
                if any(page.uid == page_uid for page in section.pages):
                    located_section_uid = section.uid
                    break
            emissions.append((page_uid, target_section_uid, located_section_uid))

        sidebar.move_page_requested.connect(_on_move)

        sidebar._sync_model_from_tree()

        self.assertEqual(len(emissions), 1)
        emitted_page_uid, emitted_target_uid, located_uid = emissions[0]
        self.assertEqual(emitted_page_uid, moved_page.uid)
        self.assertEqual(emitted_target_uid, target.uid)
        self.assertEqual(located_uid, source.uid)

    def test_selecting_section_with_pages_selects_first_page(self) -> None:
        notebook = Notebook(title="NB")
        section = notebook.add_section(Section(title="S1"))
        first_page = notebook.add_page(Page(title="P1"), section.uid)
        notebook.add_page(Page(title="P2"), section.uid)

        sidebar = Sidebar()
        sidebar.load_notebook(notebook)

        selected: list[tuple[str, str]] = []
        no_page_calls: list[bool] = []
        sidebar.page_selected.connect(lambda s, p: selected.append((s, p)))
        sidebar.no_page_selected.connect(lambda: no_page_calls.append(True))

        sidebar.select_section(section.uid)

        self.assertTrue(selected)
        self.assertEqual(selected[-1], (section.uid, first_page.uid))
        self.assertEqual(no_page_calls, [])

    def test_selecting_empty_section_emits_no_page_selected(self) -> None:
        notebook = Notebook(title="NB")
        section = notebook.add_section(Section(title="Empty"))

        sidebar = Sidebar()
        sidebar.load_notebook(notebook)

        no_page_calls: list[bool] = []
        selected: list[tuple[str, str]] = []
        sidebar.no_page_selected.connect(lambda: no_page_calls.append(True))
        sidebar.page_selected.connect(lambda s, p: selected.append((s, p)))

        sidebar.select_section(section.uid)

        self.assertEqual(selected, [])
        self.assertEqual(no_page_calls, [True])


if __name__ == "__main__":
    unittest.main()
