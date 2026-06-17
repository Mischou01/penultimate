"""Sidebar — notebook / page tree navigation."""

from __future__ import annotations

from PyQt6.QtCore import QPoint, QSettings, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.rounded_menu import RoundedMenu, add_rounded_submenu
from ..core.smooth_scroll import attach_smooth_scrolling
from ..model.notebook import Notebook
from ..model.page import Page
from ..model.section import Section


_ROLE_KIND = Qt.ItemDataRole.UserRole
_ROLE_SECTION_UID = Qt.ItemDataRole.UserRole + 1
_ROLE_PAGE_UID = Qt.ItemDataRole.UserRole + 2

_KIND_SECTION = "section"
_KIND_PAGE = "page"


class Sidebar(QWidget):
    """Left sidebar showing pages in the current notebook."""

    page_selected = pyqtSignal(str, str)  # section_uid, page_uid
    no_page_selected = pyqtSignal()
    new_page_requested = pyqtSignal(str)  # section_uid
    new_section_requested = pyqtSignal()
    delete_page_requested = pyqtSignal(str, str)  # section_uid, page_uid
    delete_section_requested = pyqtSignal(str)  # section_uid
    duplicate_page_requested = pyqtSignal(str, str)  # section_uid, page_uid
    move_page_requested = pyqtSignal(str, str)  # page_uid, target_section_uid
    export_page_requested = pyqtSignal(str, str)  # section_uid, page_uid
    export_section_requested = pyqtSignal(str)  # section_uid
    delete_empty_sections_requested = pyqtSignal()
    page_renamed = pyqtSignal(str, str, str)  # section_uid, page_uid, new_title
    section_renamed = pyqtSignal(str, str)  # section_uid, new_title
    open_pages_changed = pyqtSignal()  # the set of open tabs changed (add/close/prune)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sidebarRoot")
        self.setFixedWidth(222)
        self._notebook: Notebook | None = None
        self._sync_blocked = False
        # Open "tabs" — pages the user has opened this session (session tabs).
        self._open_pages: list[tuple[str, str]] = []  # (section_uid, page_uid)
        self._active_open: tuple[str, str] | None = None
        self._build_ui()

        settings = QSettings("Penultimate", "NoteTaking")
        saved_mode = settings.value("sidebar_view_mode", "notebook")
        self._set_view_mode("pages" if saved_mode == "pages" else "notebook")

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        title_card = QFrame(self)
        title_card.setObjectName("sidebarTitleCard")
        title_layout = QVBoxLayout(title_card)
        title_layout.setContentsMargins(10, 8, 10, 8)
        title_layout.setSpacing(8)
        self._title = QLabel("Notebook")
        self._title.setObjectName("sidebarTitle")
        title_layout.addWidget(self._title)

        # View toggle: notebook tree <-> open page tabs
        tabs_row = QHBoxLayout()
        tabs_row.setContentsMargins(0, 0, 0, 0)
        tabs_row.setSpacing(6)
        self._view_group = QButtonGroup(self)
        self._view_group.setExclusive(True)
        self._notebook_tab_btn = QPushButton("Notebook")
        self._notebook_tab_btn.setObjectName("sidebarTab")
        self._notebook_tab_btn.setCheckable(True)
        self._notebook_tab_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._notebook_tab_btn.clicked.connect(
            lambda: self._set_view_mode("notebook")
        )
        self._pages_tab_btn = QPushButton("Pages")
        self._pages_tab_btn.setObjectName("sidebarTab")
        self._pages_tab_btn.setCheckable(True)
        self._pages_tab_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pages_tab_btn.clicked.connect(lambda: self._set_view_mode("pages"))
        self._view_group.addButton(self._notebook_tab_btn)
        self._view_group.addButton(self._pages_tab_btn)
        tabs_row.addWidget(self._notebook_tab_btn)
        tabs_row.addWidget(self._pages_tab_btn)
        title_layout.addLayout(tabs_row)
        layout.addWidget(title_card)

        # Swappable body: notebook tree view vs open-pages list view
        self._stack = QStackedWidget(self)
        layout.addWidget(self._stack, stretch=1)

        self._tree_view = QWidget()
        tree_view_layout = QVBoxLayout(self._tree_view)
        tree_view_layout.setContentsMargins(0, 0, 0, 0)
        tree_view_layout.setSpacing(8)

        self._pages_view = QWidget()
        pages_view_layout = QVBoxLayout(self._pages_view)
        pages_view_layout.setContentsMargins(0, 0, 0, 0)
        pages_view_layout.setSpacing(0)
        self._open_list = QListWidget()
        self._open_list.setObjectName("openPagesList")
        self._open_list.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        attach_smooth_scrolling(self._open_list, px_per_notch=55.0, smoothing=0.25)
        self._open_list.itemClicked.connect(self._on_open_item_clicked)
        self._open_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._open_list.customContextMenuRequested.connect(
            self._open_pages_context_menu
        )
        pages_view_layout.addWidget(self._open_list)

        self._stack.addWidget(self._tree_view)
        self._stack.addWidget(self._pages_view)

        # Section/page tree
        self._tree = QTreeWidget()
        self._tree.setObjectName("sidebarTree")
        self._tree.setHeaderHidden(True)
        self._tree.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        attach_smooth_scrolling(self._tree, px_per_notch=55.0, smoothing=0.25)
        self._tree.setDragDropMode(QTreeWidget.DragDropMode.InternalMove)
        self._tree.setDefaultDropAction(Qt.DropAction.MoveAction)
        self._tree.setSelectionMode(QTreeWidget.SelectionMode.SingleSelection)
        self._tree.setEditTriggers(
            QTreeWidget.EditTrigger.DoubleClicked
            | QTreeWidget.EditTrigger.EditKeyPressed
        )
        self._tree.itemSelectionChanged.connect(self._on_selection_changed)
        self._tree.itemChanged.connect(self._on_item_changed)
        self._tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._tree.customContextMenuRequested.connect(self._open_context_menu)
        tree_model = self._tree.model()
        if tree_model is not None:
            tree_model.rowsMoved.connect(self._on_rows_moved)
        tree_view_layout.addWidget(self._tree)

        buttons_card = QFrame(self)
        buttons_card.setObjectName("sidebarButtonsCard")
        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(10, 8, 10, 8)
        btn_row.setSpacing(8)
        add_section_btn = QPushButton("+ Section")
        add_section_btn.setObjectName("sidebarBtn")
        add_section_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_section_btn.clicked.connect(self.new_section_requested.emit)
        btn_row.addWidget(add_section_btn)

        add_page_btn = QPushButton("+ Page")
        add_page_btn.setObjectName("sidebarBtn")
        add_page_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_page_btn.clicked.connect(self._request_new_page)
        btn_row.addWidget(add_page_btn)

        btn_row.addStretch()
        buttons_card.setLayout(btn_row)
        tree_view_layout.addWidget(buttons_card)

    # ── View toggle / open tabs ──────────────────────────────────────
    def _set_view_mode(self, mode: str) -> None:
        mode = "pages" if mode == "pages" else "notebook"
        if mode == "pages":
            self._stack.setCurrentWidget(self._pages_view)
            self._pages_tab_btn.setChecked(True)
        else:
            self._stack.setCurrentWidget(self._tree_view)
            self._notebook_tab_btn.setChecked(True)
        settings = QSettings("Penultimate", "NoteTaking")
        settings.setValue("sidebar_view_mode", mode)

    def open_pages_state(self) -> list[tuple[str, str]]:
        """Return the current open tabs as (section_uid, page_uid) pairs."""
        return list(self._open_pages)

    def restore_open_pages(self, pairs: list[tuple[str, str]]) -> None:
        """Seed the open tabs (e.g. from persisted session) without selecting."""
        self._open_pages = [tuple(pair) for pair in pairs]
        if self._active_open not in self._open_pages:
            self._active_open = None
        self._refresh_open_list()

    def _register_open(self, section_uid: str, page_uid: str) -> None:
        pair = (section_uid, page_uid)
        changed = pair not in self._open_pages
        if changed:
            self._open_pages.append(pair)
        self._active_open = pair
        self._refresh_open_list()
        if changed:
            self.open_pages_changed.emit()

    def _close_open_page(self, section_uid: str, page_uid: str) -> None:
        pair = (section_uid, page_uid)
        if pair not in self._open_pages:
            return
        index = self._open_pages.index(pair)
        was_active = self._active_open == pair
        self._open_pages.remove(pair)
        if was_active:
            self._active_open = None
        self._refresh_open_list()
        self.open_pages_changed.emit()
        if was_active:
            if self._open_pages:
                neighbor = self._open_pages[min(index, len(self._open_pages) - 1)]
                self.select_page(*neighbor)
            else:
                self._tree.blockSignals(True)
                self._tree.setCurrentItem(None)
                self._tree.blockSignals(False)
                self.no_page_selected.emit()

    def _refresh_open_list(self) -> None:
        if self._notebook is None:
            self._open_list.clear()
            return

        # Drop tabs whose page no longer exists.
        self._open_pages = [
            pair
            for pair in self._open_pages
            if self._notebook.find_page(pair[0], pair[1]) is not None
        ]
        if self._active_open not in self._open_pages:
            self._active_open = None

        self._open_list.blockSignals(True)
        self._open_list.clear()
        for section_uid, page_uid in self._open_pages:
            page = self._notebook.find_page(section_uid, page_uid)
            title = page.title if page is not None else "Untitled"
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, f"{section_uid}|{page_uid}")
            self._open_list.addItem(item)
            row = self._make_open_row(section_uid, page_uid, title)
            item.setSizeHint(row.sizeHint())
            self._open_list.setItemWidget(item, row)
            if (section_uid, page_uid) == self._active_open:
                self._open_list.setCurrentItem(item)
        self._open_list.blockSignals(False)

    def _make_open_row(
        self, section_uid: str, page_uid: str, title: str
    ) -> QWidget:
        row = QWidget()
        row.setObjectName("openTabRow")
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(8, 5, 6, 5)
        row_layout.setSpacing(6)
        label = QLabel(title or "Untitled")
        label.setObjectName("openTabLabel")
        row_layout.addWidget(label, 1)
        close_btn = QPushButton("✕")
        close_btn.setObjectName("openTabClose")
        close_btn.setFixedSize(18, 18)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(
            lambda _=False, s=section_uid, p=page_uid: self._close_open_page(s, p)
        )
        row_layout.addWidget(close_btn, 0)
        return row

    def _on_open_item_clicked(self, item: QListWidgetItem) -> None:
        token = item.data(Qt.ItemDataRole.UserRole)
        if not token or "|" not in token:
            return
        section_uid, page_uid = token.split("|", 1)
        self.select_page(section_uid, page_uid)

    def cycle_open_pages(self, forward: bool = True) -> None:
        if not self._open_pages:
            return
        if self._active_open is None:
            self.select_page(*self._open_pages[0])
            return
        try:
            idx = self._open_pages.index(self._active_open)
        except ValueError:
            idx = 0
        new_idx = (idx + (1 if forward else -1)) % len(self._open_pages)
        self.select_page(*self._open_pages[new_idx])

    def close_active_open_page(self) -> None:
        if self._active_open is not None:
            self._close_open_page(*self._active_open)

    def _open_pages_context_menu(self, pos: QPoint) -> None:
        item = self._open_list.itemAt(pos)
        if item is None:
            return
        token = item.data(Qt.ItemDataRole.UserRole)
        if not token or "|" not in token:
            return
        section_uid, page_uid = token.split("|", 1)
        menu = RoundedMenu(self)
        close_action = menu.addAction("Close Tab")
        close_action.triggered.connect(
            lambda _=False, s=section_uid, p=page_uid: self._close_open_page(s, p)
        )
        menu.exec(self._open_list.viewport().mapToGlobal(pos))

    def load_notebook(self, notebook: Notebook) -> None:
        self._notebook = notebook
        self._title.setText(notebook.title)
        self._open_pages = []
        self._active_open = None
        self.refresh()

    def refresh(self) -> None:
        self._sync_blocked = True
        self._tree.blockSignals(True)
        self._tree.clear()
        if self._notebook:
            for section in self._notebook.sections:
                if getattr(section, "hidden", False):
                    continue  # storage-only section (e.g. daily notes)
                section_item = QTreeWidgetItem([section.title])
                section_item.setData(0, _ROLE_KIND, _KIND_SECTION)
                section_item.setData(0, _ROLE_SECTION_UID, section.uid)
                section_item.setFlags(
                    section_item.flags()
                    | Qt.ItemFlag.ItemIsEditable
                    | Qt.ItemFlag.ItemIsDragEnabled
                    | Qt.ItemFlag.ItemIsDropEnabled
                )
                self._tree.addTopLevelItem(section_item)

                for page in section.pages:
                    page_item = QTreeWidgetItem([page.title])
                    page_item.setData(0, _ROLE_KIND, _KIND_PAGE)
                    page_item.setData(0, _ROLE_SECTION_UID, section.uid)
                    page_item.setData(0, _ROLE_PAGE_UID, page.uid)
                    page_item.setFlags(
                        page_item.flags()
                        | Qt.ItemFlag.ItemIsEditable
                        | Qt.ItemFlag.ItemIsDragEnabled
                    )
                    section_item.addChild(page_item)

                section_item.setExpanded(True)

        self._tree.blockSignals(False)
        self._sync_blocked = False
        self._refresh_open_list()

    def select_page(self, section_uid: str, page_uid: str) -> None:
        for item in self._iter_items():
            kind = item.data(0, _ROLE_KIND)
            if kind != _KIND_PAGE:
                continue
            if (
                item.data(0, _ROLE_SECTION_UID) == section_uid
                and item.data(0, _ROLE_PAGE_UID) == page_uid
            ):
                self._tree.setCurrentItem(item)
                return

    def select_section(self, section_uid: str) -> None:
        for item in self._iter_items():
            if item.data(0, _ROLE_KIND) != _KIND_SECTION:
                continue
            if item.data(0, _ROLE_SECTION_UID) == section_uid:
                self._tree.setCurrentItem(item)
                return

    def select_first_page(self) -> bool:
        top_count = self._tree.topLevelItemCount()
        for i in range(top_count):
            section_item = self._tree.topLevelItem(i)
            if section_item and section_item.childCount() > 0:
                self._tree.setCurrentItem(section_item.child(0))
                return True
        return False

    def update_page_title(self, section_uid: str, page_uid: str, title: str) -> bool:
        """Update a page row title without syncing back through rename signals."""
        for item in self._iter_items():
            if item.data(0, _ROLE_KIND) != _KIND_PAGE:
                continue
            if (
                item.data(0, _ROLE_SECTION_UID) == section_uid
                and item.data(0, _ROLE_PAGE_UID) == page_uid
            ):
                if item.text(0) == title:
                    return True
                self._sync_blocked = True
                self._tree.blockSignals(True)
                try:
                    item.setText(0, title)
                finally:
                    self._tree.blockSignals(False)
                    self._sync_blocked = False
                self._refresh_open_list()
                return True
        return False

    def _on_selection_changed(self) -> None:
        item = self._tree.currentItem()
        if item is None:
            self.no_page_selected.emit()
            return

        if item.data(0, _ROLE_KIND) == _KIND_PAGE:
            section_uid = item.data(0, _ROLE_SECTION_UID)
            page_uid = item.data(0, _ROLE_PAGE_UID)
            if section_uid and page_uid:
                self._register_open(section_uid, page_uid)
                self.page_selected.emit(section_uid, page_uid)
            return

        if item.data(0, _ROLE_KIND) == _KIND_SECTION and item.childCount() > 0:
            first_page = item.child(0)
            if first_page is not None and first_page.data(0, _ROLE_KIND) == _KIND_PAGE:
                self._tree.setCurrentItem(first_page)
                return

        self.no_page_selected.emit()

    def _on_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if column != 0:
            return
        if self._sync_blocked:
            return
        self._sync_model_from_tree()

    def _on_rows_moved(self, *_args) -> None:
        if self._sync_blocked:
            return
        self._sync_model_from_tree()

    def _sync_model_from_tree(self) -> None:
        notebook = self._notebook
        if notebook is None:
            return

        sections_by_uid = {s.uid: s for s in notebook.sections}
        pages_by_uid = {
            p.uid: p for section in notebook.sections for p in section.pages
        }

        parsed_sections: list[Section] = []
        parsed_section_uids: set[str] = set()
        section_pages: dict[str, list[Page]] = {}
        represented_page_uids: set[str] = set()
        orphan_page_items: list[QTreeWidgetItem] = []
        seen_page_uids: set[str] = set()
        pending_moves: list[tuple[str, str]] = []

        def append_section(section: Section) -> None:
            if section.uid in parsed_section_uids:
                return
            parsed_sections.append(section)
            parsed_section_uids.add(section.uid)
            section_pages.setdefault(section.uid, [])

        def append_page(section_uid: str, page: Page) -> None:
            pages = section_pages.setdefault(section_uid, [])
            if page not in pages:
                pages.append(page)

        def walk_item(item: QTreeWidgetItem, nearest_section_uid: str | None) -> None:
            kind = item.data(0, _ROLE_KIND)

            next_nearest = nearest_section_uid
            if kind == _KIND_SECTION:
                section_uid = item.data(0, _ROLE_SECTION_UID)
                section = sections_by_uid.get(section_uid)
                if section is not None:
                    if section.title != item.text(0):
                        section.title = item.text(0)
                        self.section_renamed.emit(section_uid, section.title)
                    append_section(section)
                    next_nearest = section.uid
            elif kind == _KIND_PAGE:
                page_uid = item.data(0, _ROLE_PAGE_UID)
                page = pages_by_uid.get(page_uid)
                if page is not None and page.uid not in seen_page_uids:
                    seen_page_uids.add(page.uid)
                    represented_page_uids.add(page.uid)
                    old_title = page.title
                    if old_title != item.text(0):
                        page.title = item.text(0)
                        self.page_renamed.emit(
                            item.data(0, _ROLE_SECTION_UID) or next_nearest or "",
                            page.uid,
                            page.title,
                        )
                    if next_nearest is None:
                        orphan_page_items.append(item)
                    else:
                        old_section_uid = item.data(0, _ROLE_SECTION_UID)
                        if old_section_uid and old_section_uid != next_nearest:
                            # Keep page in source section until move handler runs,
                            # so persistence can resolve old_location correctly.
                            pending_moves.append((page.uid, next_nearest))
                            append_page(old_section_uid, page)
                        else:
                            target_section_uid = old_section_uid or next_nearest
                            append_page(target_section_uid, page)
                            item.setData(0, _ROLE_SECTION_UID, target_section_uid)

            for i in range(item.childCount()):
                child = item.child(i)
                if child is not None:
                    walk_item(child, next_nearest)

        for i in range(self._tree.topLevelItemCount()):
            top = self._tree.topLevelItem(i)
            if top is not None:
                walk_item(top, None)

        final_sections = list(parsed_sections)
        for section in notebook.sections:
            if section.uid not in parsed_section_uids:
                final_sections.append(section)
                section_pages.setdefault(section.uid, [])

        if orphan_page_items:
            if not final_sections:
                fallback_section = Section(title="Recovered")
                final_sections.append(fallback_section)
                section_pages[fallback_section.uid] = []
            else:
                fallback_section = final_sections[0]
            for item in orphan_page_items:
                page_uid = item.data(0, _ROLE_PAGE_UID)
                page = pages_by_uid.get(page_uid)
                if page is None:
                    continue
                append_page(fallback_section.uid, page)
                item.setData(0, _ROLE_SECTION_UID, fallback_section.uid)

        for section in notebook.sections:
            for page in section.pages:
                if page.uid in represented_page_uids:
                    continue
                append_page(section.uid, page)

        for section in final_sections:
            section.pages = section_pages.get(section.uid, [])

        notebook.sections = final_sections
        notebook.touch()
        for page_uid, target_section_uid in pending_moves:
            self.move_page_requested.emit(page_uid, target_section_uid)

    def _request_new_page(self) -> None:
        section_uid = self._selected_section_uid()
        if section_uid:
            self.new_page_requested.emit(section_uid)

    def _selected_section_uid(self) -> str | None:
        item = self._tree.currentItem()
        if item is not None:
            kind = item.data(0, _ROLE_KIND)
            if kind == _KIND_SECTION:
                return item.data(0, _ROLE_SECTION_UID)
            if kind == _KIND_PAGE:
                return item.data(0, _ROLE_SECTION_UID)

        top = self._tree.topLevelItem(0)
        if top is not None:
            return top.data(0, _ROLE_SECTION_UID)
        return None

    def _iter_items(self) -> list[QTreeWidgetItem]:
        items: list[QTreeWidgetItem] = []

        def walk(item: QTreeWidgetItem) -> None:
            items.append(item)
            for i in range(item.childCount()):
                child = item.child(i)
                if child is not None:
                    walk(child)

        top_count = self._tree.topLevelItemCount()
        for i in range(top_count):
            top = self._tree.topLevelItem(i)
            if top is None:
                continue
            walk(top)
        return items

    def _open_context_menu(self, pos: QPoint) -> None:
        item = self._tree.itemAt(pos)
        menu = RoundedMenu(self)

        cleanup_action = menu.addAction("Delete Empty Sections…")
        cleanup_action.triggered.connect(self.delete_empty_sections_requested.emit)

        if item is None:
            menu.addSeparator()
            action = menu.addAction("New Section")
            action.triggered.connect(self.new_section_requested.emit)
        else:
            menu.addSeparator()
            kind = item.data(0, _ROLE_KIND)
            if kind == _KIND_SECTION:
                section_uid = item.data(0, _ROLE_SECTION_UID)
                if section_uid:
                    new_page_action = menu.addAction("New Page")
                    new_page_action.triggered.connect(
                        lambda checked=False, uid=section_uid: (
                            self.new_page_requested.emit(uid)
                        )
                    )

                    rename_action = menu.addAction("Rename")
                    rename_action.triggered.connect(
                        lambda checked=False, it=item: self._tree.editItem(it, 0)
                    )

                    menu.addSeparator()
                    export_action = menu.addAction("Export Section as PDF…")
                    export_action.triggered.connect(
                        lambda checked=False, uid=section_uid: (
                            self.export_section_requested.emit(uid)
                        )
                    )

                    menu.addSeparator()
                    delete_action = menu.addAction("Delete Section…")
                    delete_action.triggered.connect(
                        lambda checked=False, uid=section_uid: (
                            self.delete_section_requested.emit(uid)
                        )
                    )
            elif kind == _KIND_PAGE:
                section_uid = item.data(0, _ROLE_SECTION_UID)
                page_uid = item.data(0, _ROLE_PAGE_UID)
                if section_uid and page_uid:
                    duplicate_action = menu.addAction("Duplicate Page")
                    duplicate_action.triggered.connect(
                        lambda checked=False, sid=section_uid, pid=page_uid: (
                            self.duplicate_page_requested.emit(sid, pid)
                        )
                    )

                    move_menu = add_rounded_submenu(menu, "Move to Section")
                    if self._notebook is not None:
                        moved = False
                        for section in self._notebook.sections:
                            if section.uid == section_uid:
                                continue
                            action = move_menu.addAction(section.title)
                            action.triggered.connect(
                                lambda checked=False, pid=page_uid, target_uid=section.uid: (
                                    self.move_page_requested.emit(pid, target_uid)
                                )
                            )
                            moved = True
                        if not moved:
                            disabled_action = move_menu.addAction("No other sections")
                            disabled_action.setEnabled(False)

                    rename_action = menu.addAction("Rename")
                    rename_action.triggered.connect(
                        lambda checked=False, it=item: self._tree.editItem(it, 0)
                    )

                    menu.addSeparator()
                    export_action = menu.addAction("Export Page as PDF…")
                    export_action.triggered.connect(
                        lambda checked=False, sid=section_uid, pid=page_uid: (
                            self.export_page_requested.emit(sid, pid)
                        )
                    )

                    menu.addSeparator()
                    delete_action = menu.addAction("Delete Page…")
                    delete_action.triggered.connect(
                        lambda checked=False, sid=section_uid, pid=page_uid: (
                            self.delete_page_requested.emit(sid, pid)
                        )
                    )

        if menu.isEmpty():
            return
        menu.exec(self._tree.viewport().mapToGlobal(pos))
