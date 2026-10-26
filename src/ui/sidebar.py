"""Sidebar — notebook / page tree navigation."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import (
    QEvent,
    QPoint,
    QRect,
    QRectF,
    QSettings,
    QSignalBlocker,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QCursor, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QHBoxLayout,
    QHeaderView,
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

from ..core.island import MARGIN, paint_island
from ..core.glass_menu import SHADOW_PAD, GlassMenu, add_glass_submenu, popup_below
from ..core import recent_notebooks
from ..core.sliding_pill import (
    HoverPill,
    SlidingPill,
    hover_colors,
    paint_pill,
    spring_curve,
)
from ..core.smooth_scroll import attach_smooth_scrolling
from ..model.notebook import Notebook
from ..model.page import Page
from ..model.section import Section
from ..io.templates import NO_TEMPLATE, PageTemplate


_ROLE_KIND = Qt.ItemDataRole.UserRole
_ROLE_SECTION_UID = Qt.ItemDataRole.UserRole + 1
_ROLE_PAGE_UID = Qt.ItemDataRole.UserRole + 2

_KIND_SECTION = "section"
_KIND_PAGE = "page"

_NO_TEMPLATES_HINT = "No templates yet — save a page as one"

_INNER_PAD = 8  # breathing room between the island's edge and its contents
_ROW_RADIUS = 10.0
_TREE_INDENT = 14  # one nesting step; the panel is 232px wide and pays for each
_PROXY_ALPHA = 0.5  # how much of the pill is left when it stands in for a row


def _faded(color: QColor) -> QColor:
    faded = QColor(color)
    faded.setAlpha(int(color.alpha() * _PROXY_ALPHA))
    return faded


class _ElidingLabel(QLabel):
    """A label that shrinks instead of forcing its row wider than the panel.

    A plain QLabel reports its full text width as its minimum, which pushed the
    open-pages rows past the viewport and summoned a horizontal scrollbar.
    """

    def minimumSizeHint(self):  # noqa: N802 (Qt override)
        hint = super().minimumSizeHint()
        hint.setWidth(24)
        return hint

    def sizeHint(self):  # noqa: N802 (Qt override)
        hint = super().sizeHint()
        hint.setWidth(24)  # the layout stretches us; never widen the row
        return hint

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        metrics = QFontMetrics(self.font())
        text = metrics.elidedText(
            self.text(), Qt.TextElideMode.ElideRight, self.width()
        )
        p.setPen(self.palette().color(self.foregroundRole()))
        p.drawText(self.rect(), int(self.alignment()), text)
        p.end()


class _NotebookButton(QPushButton):
    """The notebook's name at the top of the sidebar, and the door to the others.

    The name is elided here rather than left to the style: a button clips its
    label instead of shortening it, and the chevron has to survive the cut.
    """

    _CHEVRON = "  ▾"

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(parent)
        self._name = ""
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setText(text)

    def name(self) -> str:
        """The full title, which :meth:`text` no longer is."""
        return self._name

    def setText(self, text: str) -> None:  # noqa: N802 (Qt override)
        self._name = text or ""
        self._relabel()

    def minimumSizeHint(self):  # noqa: N802 (Qt override)
        hint = super().minimumSizeHint()
        hint.setWidth(24)
        return hint

    def sizeHint(self):  # noqa: N802 (Qt override)
        hint = super().sizeHint()
        hint.setWidth(24)  # the layout stretches us; never widen the sidebar
        return hint

    def resizeEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(a0)
        self._relabel()

    def _relabel(self) -> None:
        metrics = QFontMetrics(self.font())
        # Whatever the chevron and the button's own padding are not using.
        room = max(0, self.width() - metrics.horizontalAdvance(self._CHEVRON) - 22)
        elided = metrics.elidedText(self._name, Qt.TextElideMode.ElideRight, room)
        # No mnemonics here, so an "&" in a notebook name is a literal one.
        super().setText(elided.replace("&", "&&") + self._CHEVRON)


class _PillTreeWidget(QTreeWidget):
    """A tree whose selection is a pill that slides between rows.

    Qt paints an item view's row background twice — once across the indent strip
    left of the label, once across the label itself — and a stylesheet can only
    reach both through the same ``::item`` rule, so a rounded background comes
    out as two lozenges stuck together. Painting the selection ourselves, under
    the rows, sidesteps that entirely and buys the same sliding lozenge the
    sidebar's view toggle uses.
    """

    _DURATION_MS = 280

    # A row asked for in the other half of a split, rather than in this one.
    open_beside_clicked = Signal(QTreeWidgetItem)
    # A drag landed and the rows are where it put them.
    dropped = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self._fill = QColor(120, 110, 95, 60)
        self._edge = QColor(255, 255, 255, 60)
        self._hover_fill, self._hover_edge = hover_colors(False)
        self._pill: QRectF | None = None
        self._pill_proxy = False  # the pill is on an ancestor, not on the row
        self._menu_row: QRectF | None = None  # the row a context menu is acting on
        self._hover = HoverPill(self, lambda r: self.viewport().update(r))
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(self._DURATION_MS)
        self._anim.setEasingCurve(spring_curve())
        self._anim.valueChanged.connect(self._on_anim_tick)
        self.itemSelectionChanged.connect(lambda: self.sync_pill())
        self.itemExpanded.connect(lambda _: self.sync_pill(animate=False))
        self.itemCollapsed.connect(lambda _: self.sync_pill(animate=False))
        self.verticalScrollBar().valueChanged.connect(
            lambda _: self.sync_pill(animate=False)
        )

    def clear(self) -> None:
        self._hover.clear()
        super().clear()

    def set_pill_colors(
        self, fill: QColor, edge: QColor, hover: QColor, hover_edge: QColor
    ) -> None:
        self._fill = QColor(fill)
        self._edge = QColor(edge)
        self._hover_fill = QColor(hover)
        self._hover_edge = QColor(hover_edge)
        self.viewport().update()

    def _row_rect(self, item: QTreeWidgetItem) -> QRectF | None:
        rect = self.visualItemRect(item)
        if not rect.isValid() or rect.height() <= 0:
            return None
        # Span the full row, under the expand arrow — the rows paint on top.
        return QRectF(1, rect.y(), self.viewport().width() - 2, rect.height())

    def _selected_row_rect(self) -> QRectF | None:
        """Where the pill belongs, and whether it is standing in for a row.

        Folding a section away used to take the highlight with it, leaving
        nothing on screen to say which section the open page belongs to. So
        when the selected row is not showing, the pill climbs to the innermost
        section still on screen and waits there — the one that was folded, or
        the one that holds it — dimmer, because it is pointing at the page
        rather than claiming to be it.
        """
        item = self.currentItem()
        if item is None or not item.isSelected():
            return None
        rect = self._row_rect(item)
        if rect is not None:
            self._pill_proxy = False
            return rect

        parent = item.parent()
        while parent is not None:
            stand_in = self._row_rect(parent)
            if stand_in is not None:
                self._pill_proxy = True
                return stand_in
            parent = parent.parent()
        return None

    def _on_anim_tick(self, value) -> None:
        self._pill = value
        self.viewport().update()

    def sync_pill(self, animate: bool = True) -> None:
        rect = self._selected_row_rect()
        self._anim.stop()
        if rect is None:
            self._pill = None
            self.viewport().update()
            return
        if animate and self._pill is not None:
            self._anim.setStartValue(self._pill)
            self._anim.setEndValue(rect)
            self._anim.start()
        else:
            self._pill = rect
            self.viewport().update()

    @staticmethod
    def _is_descendant(item: QTreeWidgetItem, of: QTreeWidgetItem) -> bool:
        cursor = item.parent()
        while cursor is not None:
            if cursor is of:
                return True
            cursor = cursor.parent()
        return False

    def dragMoveEvent(self, e) -> None:  # noqa: N802 (Qt override)
        """Refuse the drop that would swallow the thing being dropped.

        Dragging a section into one of its own subsections has no answer — the
        branch would become its own parent — and Qt will happily do it. Saying
        no with the cursor is the only warning there is room for.

        Anywhere in the subtree counts, not just onto a row in it: dropped
        *between* two of its own subsections a section lands inside itself just
        the same.
        """
        super().dragMoveEvent(e)
        dragged = self.currentItem()
        target = self.itemAt(e.position().toPoint())
        if (
            dragged is None
            or target is None
            or dragged.data(0, _ROLE_KIND) != _KIND_SECTION
        ):
            return
        onto = (
            self.dropIndicatorPosition()
            == QTreeWidget.DropIndicatorPosition.OnItem
        )
        if self._is_descendant(target, dragged) or (target is dragged and onto):
            e.ignore()

    def dropEvent(self, e) -> None:  # noqa: N802 (Qt override)
        # Qt carries out an internal move as take + insert, which the model
        # reports as rows removed and inserted — never rowsMoved — so the drop
        # itself is the only reliable cue that the tree was rearranged.
        super().dropEvent(e)
        self.dropped.emit()

    def mousePressEvent(self, e) -> None:  # noqa: N802 (Qt override)
        # Selection is what opens a page, and Qt's default right-press moves the
        # current row there — so right-clicking a row to rename or delete it
        # opened it first. Swallowing the press would also lose the context-menu
        # event Qt synthesises from it, so let the view have the press and put
        # the selection back before anyone hears about it. Auto-scroll is off
        # for the put-back: scrolling to an open page in a folded section
        # unfolds it, shifting the rows so the menu lands on a different one.
        if e.button() == Qt.MouseButton.RightButton:
            current = self.currentItem()
            blocker = QSignalBlocker(self)
            super().mousePressEvent(e)
            self.setAutoScroll(False)
            self.setCurrentItem(current)
            self.setAutoScroll(True)
            del blocker
            return
        # Middle-click means "over there" — the second half of a split, opened
        # without first losing the page you are reading. The press never
        # reaches the view, so the selection stays where it is and the
        # highlight follows the pane once the page has actually landed.
        if e.button() == Qt.MouseButton.MiddleButton:
            item = self.itemAt(e.pos())
            if item is not None:
                self.open_beside_clicked.emit(item)
                e.accept()
                return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e) -> None:  # noqa: N802 (Qt override)
        super().mouseMoveEvent(e)
        item = self.itemAt(e.pos())
        self._hover.move_to(self._row_rect(item) if item is not None else None)

    def mark_menu_row(self, item: QTreeWidgetItem | None) -> None:
        """Hold the hover lozenge on the row a context menu is acting on.

        A popup takes the mouse grab, so the view is sent a Leave the instant
        the menu is up and the highlight leaves the row — exactly when it is
        the only thing saying *which* row the menu is about. Passing ``None``
        hands the lozenge back to the pointer.
        """
        self._menu_row = self._row_rect(item) if item is not None else None
        if self._menu_row is None:
            # The grab ate the Enter on the way out too, and hover only moves
            # on a mouse move: put it back on whatever is under the pointer.
            under = self.itemAt(self.viewport().mapFromGlobal(QCursor.pos()))
            self._hover.move_to(self._row_rect(under) if under is not None else None)
        self.viewport().update()

    def leaveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().leaveEvent(a0)
        self._hover.move_to(None)

    def resizeEvent(self, e) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(e)
        self.sync_pill(animate=False)

    def paintEvent(self, e) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        hover = self._menu_row if self._menu_row is not None else self._hover.rect
        # A row already wearing the selection pill needs no second lozenge —
        # unless the pill is only standing in for a page folded away inside it,
        # which says nothing about the row itself.
        if hover is not None and (hover != self._pill or self._pill_proxy):
            paint_pill(
                p,
                hover.adjusted(0.5, 0.5, -0.5, -0.5),
                _ROW_RADIUS,
                self._hover_fill,
                self._hover_edge,
            )
        if self._pill is not None:
            fill, edge = self._fill, self._edge
            if self._pill_proxy:
                fill, edge = _faded(fill), _faded(edge)
            paint_pill(
                p,
                self._pill.adjusted(0.5, 0.5, -0.5, -0.5),
                _ROW_RADIUS,
                fill,
                edge,
            )
        p.end()
        super().paintEvent(e)


class _HoverListWidget(QListWidget):
    """Open-tabs list wearing the shared springing hover lozenge.

    Every row is covered by an item widget, so the viewport never sees mouse
    moves — hover is caught by filtering the row widgets' Enter events
    instead. The widget's geometry *is* the row rect, so no lookup needed.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._hover_fill, self._hover_edge = hover_colors(False)
        self._hover = HoverPill(self, lambda r: self.viewport().update(r))
        self._menu_row: QRectF | None = None
        self.verticalScrollBar().valueChanged.connect(
            lambda _: self._hover.move_to(None)
        )

    def set_hover_colors(self, fill: QColor, edge: QColor) -> None:
        self._hover_fill = QColor(fill)
        self._hover_edge = QColor(edge)
        self.viewport().update()

    def clear(self) -> None:
        self._hover.clear()
        super().clear()

    def setItemWidget(self, item, widget) -> None:  # noqa: N802 (Qt override)
        super().setItemWidget(item, widget)
        if widget is not None:
            widget.installEventFilter(self)

    def _place_item_widgets(self) -> None:
        """Sit every row widget back on its row.

        Qt places an item widget once, when it is set, and never again — not
        when the view is resized, not when a scrollbar appears and takes the
        width away, not when the view is finally shown. The tabs are built
        while the sidebar is still folded, so without this the rows keep
        whatever width the list had then and carry their close button off the
        right edge, until closing a tab happens to rebuild the list.
        """
        for index in range(self.count()):
            item = self.item(index)
            widget = self.itemWidget(item)
            if widget is not None:
                widget.setGeometry(self.visualItemRect(item))

    def updateGeometries(self) -> None:  # noqa: N802 (Qt override)
        super().updateGeometries()
        self._place_item_widgets()

    def showEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().showEvent(a0)
        self._place_item_widgets()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt override)
        if event.type() == QEvent.Type.Enter and obj.parent() is self.viewport():
            self._hover.move_to(QRectF(obj.geometry()).adjusted(1.0, 0.0, -1.0, 0.0))
        return super().eventFilter(obj, event)

    def mark_menu_row(self, item) -> None:
        """Keep the lozenge on the row a context menu is acting on.

        Same bargain as the tree's: the popup's grab pulls the highlight off
        the row the click meant. ``None`` gives it back to the pointer.
        """
        rect = None
        if item is not None:
            row = self.visualItemRect(item)
            if row.isValid() and row.height() > 0:
                rect = QRectF(row).adjusted(1.0, 0.0, -1.0, 0.0)
        self._menu_row = rect
        if rect is None:
            self._hover.move_to(None)
        self.viewport().update()

    def leaveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().leaveEvent(a0)
        self._hover.move_to(None)

    def paintEvent(self, e) -> None:  # noqa: N802 (Qt override)
        hover = self._menu_row if self._menu_row is not None else self._hover.rect
        if hover is not None:
            p = QPainter(self.viewport())
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            paint_pill(
                p,
                hover.adjusted(0.5, 0.5, -0.5, -0.5),
                _ROW_RADIUS,
                self._hover_fill,
                self._hover_edge,
            )
            p.end()
        super().paintEvent(e)


class Sidebar(QWidget):
    """Left sidebar showing pages in the current notebook."""

    page_selected = Signal(str, str)  # section_uid, page_uid
    no_page_selected = Signal()
    new_page_requested = Signal(str)  # section_uid
    new_section_requested = Signal()
    new_subsection_requested = Signal(str)  # parent section_uid
    move_section_requested = Signal(str, str)  # section_uid, parent_uid ("" = top)
    delete_page_requested = Signal(str, str)  # section_uid, page_uid
    delete_section_requested = Signal(str)  # section_uid
    duplicate_page_requested = Signal(str, str)  # section_uid, page_uid
    move_page_requested = Signal(str, str)  # page_uid, target_section_uid
    print_page_requested = Signal(str, str)  # section_uid, page_uid
    print_section_requested = Signal(str)  # section_uid
    delete_empty_sections_requested = Signal()
    save_template_requested = Signal(str, str)  # section_uid, page_uid
    # section_uid, the page to insert after, template uid
    new_page_from_template_requested = Signal(str, str, str)
    rename_template_requested = Signal(str)  # template uid
    delete_template_requested = Signal(str)  # template uid
    # section_uid, template uid ("" = follow the parent, "none" = plain pages)
    section_template_requested = Signal(str, str)
    open_trash_requested = Signal()
    open_conflicts_requested = Signal()
    page_history_requested = Signal(str, str)  # section_uid, page_uid
    page_renamed = Signal(str, str, str)  # section_uid, page_uid, new_title
    section_renamed = Signal(str, str)  # section_uid, new_title
    open_pages_changed = Signal()  # the set of open tabs changed (add/close/prune)
    open_beside_requested = Signal(str, str)  # section_uid, page_uid
    switch_notebook_requested = Signal(str)  # a path off the recent list
    forget_notebook_requested = Signal(str)  # drop it from the list, not from disk
    delete_notebook_requested = Signal(str)  # the folder itself, off the disk
    rename_notebook_requested = Signal()  # this notebook's own name

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sidebarRoot")
        self.setFixedWidth(232)  # island is this minus the shadow margins
        self._island_tint = QColor(250, 249, 245)
        self._island_dark = False
        self._notebook: Notebook | None = None
        # Asked each time a menu opens: templates arrive by sync like pages do.
        self._template_source: Callable[[], list[PageTemplate]] = list
        self._workspace_path: str | None = None
        self._sync_blocked = False
        # Open "tabs" — pages the user has opened this session (session tabs).
        self._open_pages: list[tuple[str, str]] = []  # (section_uid, page_uid)
        self._active_open: tuple[str, str] | None = None
        self._build_ui()

        settings = QSettings("Penultimate", "NoteTaking")
        saved_mode = settings.value("sidebar_view_mode", "notebook")
        self._set_view_mode("pages" if saved_mode == "pages" else "notebook")

    def _build_ui(self) -> None:
        pad = MARGIN + _INNER_PAD
        layout = QVBoxLayout(self)
        layout.setContentsMargins(pad, pad, pad, pad)
        layout.setSpacing(10)

        # One island, not a stack of cards: the header, the tree and the
        # buttons are sections of a single panel.
        header = QWidget(self)
        header.setObjectName("sidebarHeader")
        title_layout = QVBoxLayout(header)
        title_layout.setContentsMargins(0, 0, 0, 0)
        title_layout.setSpacing(8)
        # The name of the notebook you are in is also the way out of it: the
        # list of the others hangs off this button rather than off the burger
        # menu, where switching notebooks had nothing to do with its neighbours.
        self._title = _NotebookButton("Notebook", header)
        self._title.setObjectName("sidebarTitle")
        self._title.setToolTip("Switch notebook")
        self._title.clicked.connect(lambda: self.open_notebook_menu())
        title_layout.addWidget(self._title)

        # View toggle: notebook tree <-> open page tabs. The two buttons are
        # transparent — the only chrome is the pill sliding between them inside
        # this recessed track.
        segment = QWidget(header)
        segment.setObjectName("sidebarSegment")
        tabs_row = QHBoxLayout(segment)
        tabs_row.setContentsMargins(3, 3, 3, 3)
        tabs_row.setSpacing(0)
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
        title_layout.addWidget(segment)
        layout.addWidget(header)

        # The checked segment is drawn by a pill that slides between the two.
        self._view_pill = SlidingPill(segment, self._checked_tab_rect, radius=10.0)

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
        self._open_list = _HoverListWidget()
        self._open_list.setObjectName("openPagesList")
        self._open_list.setFrameShape(QListWidget.Shape.NoFrame)
        self._open_list.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        self._open_list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        attach_smooth_scrolling(self._open_list, px_per_notch=55.0, smoothing=0.25)
        self._open_list.itemClicked.connect(self._on_open_item_clicked)
        self._open_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._open_list.customContextMenuRequested.connect(
            self._open_pages_context_menu
        )
        pages_view_layout.addWidget(self._open_list)
        self._tab_pill = SlidingPill(
            self._open_list.viewport(), self._active_tab_row_rect, radius=10.0
        )
        self._open_list.verticalScrollBar().valueChanged.connect(
            lambda _: self._tab_pill.sync(animate=False)
        )

        self._stack.addWidget(self._tree_view)
        self._stack.addWidget(self._pages_view)

        # Section/page tree
        self._tree = _PillTreeWidget()
        self._tree.setObjectName("sidebarTree")
        self._tree.setHeaderHidden(True)
        self._tree.setFrameShape(QTreeWidget.Shape.NoFrame)
        self._tree.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        # Let the column track the viewport so long titles elide instead of
        # spawning a horizontal scrollbar across the bottom of the panel.
        self._tree.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._tree.header().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        # Shallower than the style's default: every level of nesting is width
        # taken off the titles, and there are only 232px of sidebar to spend.
        self._tree.setIndentation(_TREE_INDENT)
        attach_smooth_scrolling(self._tree, px_per_notch=55.0, smoothing=0.25)
        self._tree.setDragDropMode(QTreeWidget.DragDropMode.InternalMove)
        self._tree.setDefaultDropAction(Qt.DropAction.MoveAction)
        self._tree.setSelectionMode(QTreeWidget.SelectionMode.SingleSelection)
        self._tree.setEditTriggers(
            QTreeWidget.EditTrigger.DoubleClicked
            | QTreeWidget.EditTrigger.EditKeyPressed
        )
        self._tree.itemSelectionChanged.connect(self._on_selection_changed)
        self._tree.open_beside_clicked.connect(self._on_open_beside_clicked)
        self._tree.itemChanged.connect(self._on_item_changed)
        self._tree.itemExpanded.connect(
            lambda item: self._record_section_expansion(item, expanded=True)
        )
        self._tree.itemCollapsed.connect(
            lambda item: self._record_section_expansion(item, expanded=False)
        )
        self._tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._tree.customContextMenuRequested.connect(self._open_context_menu)
        self._tree.dropped.connect(self._on_tree_dropped)
        tree_view_layout.addWidget(self._tree)

        buttons = QWidget(self)
        buttons.setObjectName("sidebarButtons")
        btn_row = QHBoxLayout(buttons)
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.setSpacing(8)
        add_section_btn = QPushButton("+ Section")
        add_section_btn.setObjectName("sidebarBtn")
        add_section_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_section_btn.clicked.connect(self.new_section_requested.emit)
        btn_row.addWidget(add_section_btn, 1)

        add_page_btn = QPushButton("+ Page")
        add_page_btn.setObjectName("sidebarBtn")
        add_page_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_page_btn.clicked.connect(self.request_new_page)
        btn_row.addWidget(add_page_btn, 1)

        tree_view_layout.addWidget(buttons)

        # Only shown once something is actually in the trash: a permanent row
        # would cost sidebar height every day to answer a question asked twice
        # a year.
        self._trash_btn = QPushButton("Recently Deleted")
        self._trash_btn.setObjectName("sidebarTrashBtn")
        self._trash_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._trash_btn.clicked.connect(self.open_trash_requested.emit)
        self._trash_btn.hide()
        tree_view_layout.addWidget(self._trash_btn)

        # Same bargain, and rarer still: only there when a page came back from
        # another device in a shape that could not be merged. Shorter than the
        # "From another device" group it leads to, because the sidebar is 232px
        # wide and a two-digit count has to fit too — that a copy is the other
        # device's page rather than an old one of yours is spelled out in the
        # history panel, where the choice is actually made.
        self._conflicts_btn = QPushButton("Copies From Elsewhere")
        self._conflicts_btn.setObjectName("sidebarTrashBtn")
        self._conflicts_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._conflicts_btn.clicked.connect(self.open_conflicts_requested.emit)
        self._conflicts_btn.hide()
        tree_view_layout.addWidget(self._conflicts_btn)

    def set_trash_count(self, count: int) -> None:
        """Show the trash entry point, labelled with *count*, or hide it at 0."""
        self._trash_btn.setVisible(count > 0)
        self._trash_btn.setText(f"Recently Deleted  ({count})")

    def set_conflict_count(self, count: int) -> None:
        """Show the unresolved-copies entry point, or hide it at 0."""
        self._conflicts_btn.setVisible(count > 0)
        self._conflicts_btn.setText(f"Copies From Elsewhere  ({count})")

    # ── Floating island ──────────────────────────────────────────────
    def set_island_theme(self, tint: QColor, dark: bool) -> None:
        self._island_tint = QColor(tint)
        self._island_dark = dark
        self.update()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        rect = QRectF(self.rect()).adjusted(
            MARGIN + 0.5, MARGIN + 0.5, -MARGIN - 0.5, -MARGIN - 0.5
        )
        paint_island(p, rect, self._island_tint, self._island_dark)
        p.end()

    # ── View toggle / open tabs ──────────────────────────────────────
    def _checked_tab_rect(self) -> QRect | None:
        for btn in (self._notebook_tab_btn, self._pages_tab_btn):
            if btn.isChecked():
                return btn.geometry()
        return None

    def _active_tab_row_rect(self) -> QRect | None:
        if self._active_open is None:
            return None
        # Read the row off the open page, not off currentItem: arrowing through
        # the list moves the cursor without opening anything, and the pill must
        # never claim a page is open when it is not.
        item = self._open_row_for(self._active_open)
        if item is None:
            return None
        rect = self._open_list.visualItemRect(item)
        if not rect.isValid() or rect.height() <= 0:
            return None
        # visualItemRect spans the full viewport, so the pill's stroke would sit
        # right on the edge and read as clipped. Hold it off by a hair.
        return rect.adjusted(1, 0, -1, 0)

    def set_pill_colors(
        self, fill: QColor, edge: QColor, hover: QColor, hover_edge: QColor
    ) -> None:
        self._view_pill.set_colors(fill, edge)
        self._tab_pill.set_colors(fill, edge)
        self._tree.set_pill_colors(fill, edge, hover, hover_edge)
        self._open_list.set_hover_colors(hover, hover_edge)

    def tour_targets(self) -> dict[str, QWidget]:
        """Widgets the guided tour can spotlight, by key."""
        return {
            "sidebar": self,
            "sidebar.tabs": self._notebook_tab_btn.parentWidget(),
            "sidebar.tree": self._tree,
            "sidebar.open_pages": self._open_list,
        }

    def _set_view_mode(self, mode: str) -> None:
        mode = "pages" if mode == "pages" else "notebook"
        if mode == "pages":
            self._stack.setCurrentWidget(self._pages_view)
            self._pages_tab_btn.setChecked(True)
        else:
            self._stack.setCurrentWidget(self._tree_view)
            self._notebook_tab_btn.setChecked(True)
        self._view_pill.sync()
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
        self._active_open = pair
        if pair in self._open_pages:
            # Same tabs, a different one active. Moving the highlight is all
            # this needs: rebuilding the list here built a row widget per open
            # page on every single page switch. Titles and pages that have gone
            # are picked up by refresh() and rename_page, which both rebuild.
            self._highlight_open_row(pair)
            return
        self._open_pages.append(pair)
        self._refresh_open_list()
        self.open_pages_changed.emit()

    def _open_row_for(self, pair: tuple[str, str]) -> QListWidgetItem | None:
        token = f"{pair[0]}|{pair[1]}"
        for index in range(self._open_list.count()):
            item = self._open_list.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == token:
                return item
        return None

    def _highlight_open_row(self, pair: tuple[str, str]) -> None:
        item = self._open_row_for(pair)
        if item is None:
            # The row is missing, so the list is behind the tabs it describes.
            self._refresh_open_list()
            return
        self._open_list.blockSignals(True)
        try:
            self._open_list.setCurrentItem(item)
        finally:
            self._open_list.blockSignals(False)
        self._tab_pill.sync()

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
        self._tab_pill.sync()

    def _make_open_row(
        self, section_uid: str, page_uid: str, title: str
    ) -> QWidget:
        row = QWidget()
        row.setObjectName("openTabRow")
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(10, 5, 6, 5)
        row_layout.setSpacing(6)
        label = _ElidingLabel(title or "Untitled")
        label.setObjectName("openTabLabel")
        label.setToolTip(title or "Untitled")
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

    def _close_other_open_pages(self, keep: tuple[str, str]) -> None:
        """Leave one tab standing.

        Closing the rest one at a time would hand the selection to a
        neighbouring tab on the way past, opening pages nobody asked for, and
        rebuild the list once per tab.
        """
        if keep not in self._open_pages or len(self._open_pages) == 1:
            return
        self._open_pages = [keep]
        self._refresh_open_list()
        self.open_pages_changed.emit()
        if self._active_open != keep:
            self.select_page(*keep)

    def _close_all_open_pages(self) -> None:
        """Empty the tab strip. The pages themselves are untouched."""
        if not self._open_pages:
            return
        self._open_pages = []
        self._active_open = None
        self._refresh_open_list()
        self.open_pages_changed.emit()
        self._tree.blockSignals(True)
        self._tree.setCurrentItem(None)
        self._tree.blockSignals(False)
        self.no_page_selected.emit()

    def show_no_page(self) -> None:
        """Leave the current page with its tab still open: the Start page."""
        self._active_open = None
        self._refresh_open_list()
        self._tree.blockSignals(True)
        self._tree.setCurrentItem(None)
        self._tree.blockSignals(False)
        self.no_page_selected.emit()

    def _open_pages_context_menu(self, pos: QPoint) -> None:
        item = self._open_list.itemAt(pos)
        if item is None:
            return
        token = item.data(Qt.ItemDataRole.UserRole)
        if not token or "|" not in token:
            return
        section_uid, page_uid = token.split("|", 1)
        pair = (section_uid, page_uid)
        menu = GlassMenu(self)
        beside_action = menu.addAction("Open Beside")
        beside_action.triggered.connect(
            lambda _=False, s=section_uid, p=page_uid: (
                self.open_beside_requested.emit(s, p)
            )
        )
        menu.addSeparator()
        close_action = menu.addAction("Close Tab")
        close_action.triggered.connect(
            lambda _=False, s=section_uid, p=page_uid: self._close_open_page(s, p)
        )
        others_action = menu.addAction("Close Others")
        others_action.setEnabled(len(self._open_pages) > 1)
        others_action.triggered.connect(
            lambda _=False, keep=pair: self._close_other_open_pages(keep)
        )
        all_action = menu.addAction("Close All Tabs")
        all_action.triggered.connect(lambda _=False: self._close_all_open_pages())
        self._open_list.mark_menu_row(item)
        try:
            menu.exec(self._open_list.viewport().mapToGlobal(pos))
        finally:
            self._open_list.mark_menu_row(None)

    def set_notebook_title(self, title: str) -> None:
        """Put a new name on the button without rebuilding the whole tree."""
        self._title.setText(title)
        self._title.setToolTip(f"{title} — switch notebook")

    def load_notebook(self, notebook: Notebook) -> None:
        self._notebook = notebook
        self._title.setText(notebook.title)
        self._open_pages = []
        self._active_open = None
        self.refresh()

    # ── Notebook switcher ────────────────────────────────────────────
    def set_workspace_path(self, path: str | None) -> None:
        """Which folder is on screen — the one the switcher marks as current."""
        self._workspace_path = path or None

    def open_notebook_menu(self, at: QPoint | None = None) -> None:
        """The notebooks you have been in, and the name of the one you are in.

        Opening and creating one live in the burger menu with the rest of the
        notebook actions; a second copy here would be a second place to keep
        right. Renaming is the exception, and belongs here rather than there:
        this button *is* the notebook's name, so the way to change it should
        hang off the name and not off a menu about notebooks in general.
        """
        entries = recent_notebooks.entries(self._workspace_path)
        menu = GlassMenu(self)
        menu.setToolTipsVisible(True)  # the paths are the point of the tooltips

        def hand_off(emit):
            """Let go of the menu's grab before anything modal can open.

            A ``Qt.Popup`` holds the mouse and keyboard the whole time it is
            up, and every one of these actions can end in a dialog — which
            would come up unable to take a single click.
            """
            menu.hide()
            QTimer.singleShot(0, emit)

        for entry in entries:
            action = menu.addAction(entry["name"])
            if entry["current"]:
                # Where you are, marked rather than offered as somewhere to go.
                action.setCheckable(True)
                action.setChecked(True)
                action.setEnabled(False)
                action.setToolTip(f"Open now — {entry['path']}")
                continue
            if entry["missing"]:
                action.setToolTip(
                    f"{entry['path']}\nNot there at the moment — a drive that "
                    "is not plugged in, or a folder that has moved."
                )
                font = action.font()
                font.setItalic(True)
                action.setFont(font)
            else:
                action.setToolTip(entry["path"])
            action.triggered.connect(
                lambda _=False, p=entry["path"]: hand_off(
                    lambda: self.switch_notebook_requested.emit(p)
                )
            )

        # Forgetting lives in its own submenu rather than as a row per
        # notebook: this list is for switching, and one stray click on the way
        # to a notebook should not be able to rearrange it.
        droppable = [entry for entry in entries if not entry["current"]]
        if not droppable:
            # Said rather than left blank: on a first run this menu is the
            # notebook you are in and nothing else, which reads as broken.
            # Same idiom as the "No other sections" row on Move to Section.
            hint = menu.addAction("No other notebooks yet")
            hint.setEnabled(False)
        if droppable:
            menu.addSeparator()
            forget_menu = add_glass_submenu(menu, "Remove from list")
            forget_menu.setToolTipsVisible(True)
            for entry in droppable:
                action = forget_menu.addAction(entry["name"])
                action.setToolTip(f"Forget {entry['path']} — the folder stays put")
                action.triggered.connect(
                    lambda _=False, p=entry["path"]: hand_off(
                        lambda: self.forget_notebook_requested.emit(p)
                    )
                )

            # Kept apart from forgetting, and one level further in: the two
            # read alike in a menu and could not be less alike in effect.
            delete_menu = add_glass_submenu(menu, "Delete notebook…")
            delete_menu.setToolTipsVisible(True)
            for entry in droppable:
                action = delete_menu.addAction(entry["name"])
                action.setToolTip(f"{entry['path']} — the folder and everything in it")
                action.triggered.connect(
                    lambda _=False, p=entry["path"]: hand_off(
                        lambda: self.delete_notebook_requested.emit(p)
                    )
                )

        menu.addSeparator()
        rename_action = menu.addAction("Rename this notebook…")
        rename_action.setToolTip(
            f"Rename “{self._title.name()}” — the folder on disk keeps its name"
        )
        rename_action.triggered.connect(
            lambda _=False: hand_off(self.rename_notebook_requested.emit)
        )

        # Built fresh every time, because the list is; so it goes with the close.
        menu.aboutToHide.connect(menu.deleteLater)
        if at is None:
            popup_below(menu, self._title)
        else:
            menu.popup(at - QPoint(SHADOW_PAD, SHADOW_PAD))

    # ── Section collapse persistence ─────────────────────────────────
    _COLLAPSED_SECTIONS_KEY = "sidebar_collapsed_sections"

    def _collapsed_section_uids(self) -> set[str]:
        raw = QSettings("Penultimate", "NoteTaking").value(
            self._COLLAPSED_SECTIONS_KEY, []
        )
        if isinstance(raw, str):  # QSettings returns a lone element as str
            return {raw} if raw else set()
        return {str(uid) for uid in (raw or [])}

    def _record_section_expansion(self, item: QTreeWidgetItem, expanded: bool) -> None:
        if item.data(0, _ROLE_KIND) != _KIND_SECTION:
            return
        uid = item.data(0, _ROLE_SECTION_UID)
        if not uid:
            return
        collapsed = self._collapsed_section_uids()
        if expanded:
            collapsed.discard(uid)
        else:
            collapsed.add(uid)
        QSettings("Penultimate", "NoteTaking").setValue(
            self._COLLAPSED_SECTIONS_KEY, sorted(collapsed)
        )

    def refresh(self) -> None:
        self._sync_blocked = True
        self._tree.blockSignals(True)
        self._tree.clear()
        if self._notebook:
            # Read here and not only on load: another device may have renamed
            # the notebook, and a refresh is what follows that arriving.
            self._title.setText(self._notebook.title)
            collapsed_uids = self._collapsed_section_uids()
            # Two passes: a section's parent may be listed after it (a merge
            # from another device settles order later than it settles nesting),
            # so every row exists before any of them is hung off another.
            items: dict[str, QTreeWidgetItem] = {}
            visible: list[Section] = []
            for section in self._notebook.sections:
                if section.hidden:
                    continue  # storage-only section (e.g. daily notes)
                visible.append(section)
                section_item = QTreeWidgetItem([section.title])
                section_item.setData(0, _ROLE_KIND, _KIND_SECTION)
                section_item.setData(0, _ROLE_SECTION_UID, section.uid)
                section_item.setFlags(
                    section_item.flags()
                    | Qt.ItemFlag.ItemIsEditable
                    | Qt.ItemFlag.ItemIsDragEnabled
                    | Qt.ItemFlag.ItemIsDropEnabled
                )
                items[section.uid] = section_item

                for page in section.pages:
                    page_item = QTreeWidgetItem([page.title])
                    page_item.setData(0, _ROLE_KIND, _KIND_PAGE)
                    page_item.setData(0, _ROLE_SECTION_UID, section.uid)
                    page_item.setData(0, _ROLE_PAGE_UID, page.uid)
                    page_item.setFlags(
                        (
                            page_item.flags()
                            | Qt.ItemFlag.ItemIsEditable
                            | Qt.ItemFlag.ItemIsDragEnabled
                        )
                        # A page holds nothing, so nothing may be dropped into
                        # one: without this a section dragged over a page row
                        # disappears inside it.
                        & ~Qt.ItemFlag.ItemIsDropEnabled
                    )
                    section_item.addChild(page_item)

            for section in visible:
                item = items[section.uid]
                parent_item = items.get(section.parent_uid or "")
                if parent_item is None:
                    self._tree.addTopLevelItem(item)
                else:
                    parent_item.addChild(item)

            for section in visible:
                items[section.uid].setExpanded(section.uid not in collapsed_uids)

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
                self._reveal(item)
                self._tree.setCurrentItem(item)
                return

    @staticmethod
    def _reveal(item: QTreeWidgetItem) -> None:
        """Open every section between *item* and the top so it can be seen."""
        parent = item.parent()
        while parent is not None:
            if not parent.isExpanded():
                parent.setExpanded(True)
            parent = parent.parent()

    def select_section(self, section_uid: str) -> None:
        for item in self._iter_items():
            if item.data(0, _ROLE_KIND) != _KIND_SECTION:
                continue
            if item.data(0, _ROLE_SECTION_UID) == section_uid:
                self._reveal(item)
                self._tree.setCurrentItem(item)
                return

    def select_first_page(self) -> bool:
        for item in self._iter_items():
            if item.data(0, _ROLE_KIND) != _KIND_PAGE:
                continue
            self._reveal(item)
            self._tree.setCurrentItem(item)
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

    def _on_open_beside_clicked(self, item: QTreeWidgetItem) -> None:
        if item.data(0, _ROLE_KIND) != _KIND_PAGE:
            return
        section_uid = item.data(0, _ROLE_SECTION_UID)
        page_uid = item.data(0, _ROLE_PAGE_UID)
        if section_uid and page_uid:
            self.open_beside_requested.emit(section_uid, page_uid)

    def _on_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if column != 0:
            return
        if self._sync_blocked:
            return
        self._sync_model_from_tree()

    def _on_tree_dropped(self) -> None:
        if self._sync_blocked:
            return
        self._sync_model_from_tree()

    def _sync_model_from_tree(self) -> None:  # noqa: C901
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
                    # Where the row sits is where the section sits: dropping one
                    # onto another is the whole of "nest this in that".
                    if section.parent_uid != nearest_section_uid:
                        section.parent_uid = nearest_section_uid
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

    def request_new_page(self) -> None:
        """Add a page to whichever section the sidebar is pointing at.

        Public because the + Page button is no longer the only way in: the
        shortcut and the spoken command both need somebody to answer "which
        section?", and the answer lives in the tree's selection.
        """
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

    def _section_menu_order(self) -> list[tuple[Section, int]]:
        """Every section a menu may offer, depth-first, with its nesting depth."""
        if self._notebook is None:
            return []
        out: list[tuple[Section, int]] = []

        def walk(parent_uid: str | None, depth: int) -> None:
            for section in self._notebook.child_sections(parent_uid):
                if section.hidden:
                    continue
                out.append((section, depth))
                walk(section.uid, depth + 1)

        walk(None, 0)
        return out

    @staticmethod
    def _menu_label(section: Section, depth: int) -> str:
        # Nesting shown the only way a flat menu can: by moving the name right.
        return ("    " * depth) + section.title

    def _add_move_section_menu(self, menu: QMenu, section_uid: str) -> None:
        """Add the "Move Section" submenu: into another, or back out to the top."""
        if self._notebook is None:
            return
        move_menu = add_glass_submenu(menu, "Move to")
        section = self._notebook.find_section(section_uid)

        top_action = move_menu.addAction("Top level")
        top_action.setEnabled(section is not None and section.parent_uid is not None)
        top_action.triggered.connect(
            lambda checked=False, uid=section_uid: (
                self.move_section_requested.emit(uid, "")
            )
        )

        offered = [
            (candidate, depth)
            for candidate, depth in self._section_menu_order()
            if candidate.uid != section_uid
            and candidate.uid != (section.parent_uid if section else None)
            and self._notebook.can_reparent_section(section_uid, candidate.uid)
        ]
        if not offered:
            return
        move_menu.addSeparator()
        for candidate, depth in offered:
            action = move_menu.addAction(self._menu_label(candidate, depth))
            action.triggered.connect(
                lambda checked=False, uid=section_uid, target=candidate.uid: (
                    self.move_section_requested.emit(uid, target)
                )
            )

    def set_template_source(self, source: Callable[[], list[PageTemplate]]) -> None:
        """Where the template menus get their list of the notebook's templates."""
        self._template_source = source

    def _add_page_template_menu(
        self, menu: QMenu, section_uid: str, page_uid: str
    ) -> None:
        sub = add_glass_submenu(menu, "Template")
        save = sub.addAction("Save as Template…")
        save.triggered.connect(
            lambda checked=False: self.save_template_requested.emit(section_uid, page_uid)
        )
        templates = self._template_source()
        sub.addSeparator()
        if not templates:
            sub.addAction(_NO_TEMPLATES_HINT).setEnabled(False)
            return
        heading = sub.addAction("New page below from")
        heading.setEnabled(False)
        for template in templates:
            action = sub.addAction(template.name)
            action.triggered.connect(
                lambda checked=False, uid=template.uid: (
                    self.new_page_from_template_requested.emit(section_uid, page_uid, uid)
                )
            )
        sub.addSeparator()
        for title, signal in (
            ("Rename a Template", self.rename_template_requested),
            ("Remove a Template", self.delete_template_requested),
        ):
            pick = add_glass_submenu(sub, title)
            for template in templates:
                action = pick.addAction(f"{template.name}…")
                action.triggered.connect(
                    lambda checked=False, uid=template.uid, signal=signal: signal.emit(uid)
                )

    def _add_section_template_menu(self, menu: QMenu, section_uid: str) -> None:
        """Which template this section's new pages start from."""
        if self._notebook is None:
            return
        section = self._notebook.find_section(section_uid)
        if section is None:
            return
        templates = self._template_source()
        sub = add_glass_submenu(menu, "Template for New Pages")
        choices: list[tuple[str, str]] = []
        if section.parent_uid:
            inherited = self._notebook.template_for_section(section.parent_uid)
            name = next((t.name for t in templates if t.uid == inherited), "")
            choices.append((f"Same as parent ({name or 'plain'})", ""))
            choices.append(("Plain page", NO_TEMPLATE))
        else:
            choices.append(("Plain page", ""))
        choices += [(t.name, t.uid) for t in templates]
        current = section.default_template
        if not section.parent_uid and current == NO_TEMPLATE:
            current = ""
        for label, value in choices:
            action = sub.addAction(label)
            action.setCheckable(True)
            action.setChecked(value == current)
            action.triggered.connect(
                lambda checked=False, v=value: (
                    self.section_template_requested.emit(section_uid, v)
                )
            )
        if not templates:
            sub.addSeparator()
            sub.addAction(_NO_TEMPLATES_HINT).setEnabled(False)

    def _tree_context_menu(self, item: QTreeWidgetItem | None) -> GlassMenu:
        """What right-clicking *item* offers (``None`` = the blank space)."""
        menu = GlassMenu(self)

        if item is None:
            action = menu.addAction("New Section")
            action.triggered.connect(self.new_section_requested.emit)
            # Sweeping the whole notebook's leftovers is not something the row
            # you clicked has any say in, so it lives out here on the blank
            # space — and only while there is actually something to sweep.
            if self._notebook is not None and self._notebook.empty_section_uids():
                menu.addSeparator()
                cleanup_action = menu.addAction("Delete Empty Sections…")
                cleanup_action.triggered.connect(
                    self.delete_empty_sections_requested.emit
                )
        else:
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

                    subsection_action = menu.addAction("New Subsection")
                    subsection_action.triggered.connect(
                        lambda checked=False, uid=section_uid: (
                            self.new_subsection_requested.emit(uid)
                        )
                    )

                    rename_action = menu.addAction("Rename")
                    rename_action.triggered.connect(
                        lambda checked=False, it=item: self._tree.editItem(it, 0)
                    )

                    self._add_move_section_menu(menu, section_uid)

                    self._add_section_template_menu(menu, section_uid)

                    menu.addSeparator()
                    print_action = menu.addAction("Print or Export…")
                    print_action.triggered.connect(
                        lambda checked=False, uid=section_uid: (
                            self.print_section_requested.emit(uid)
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
                    beside_action = menu.addAction("Open Beside")
                    beside_action.triggered.connect(
                        lambda checked=False, sid=section_uid, pid=page_uid: (
                            self.open_beside_requested.emit(sid, pid)
                        )
                    )

                    menu.addSeparator()
                    rename_action = menu.addAction("Rename")
                    rename_action.triggered.connect(
                        lambda checked=False, it=item: self._tree.editItem(it, 0)
                    )

                    duplicate_action = menu.addAction("Duplicate Page")
                    duplicate_action.triggered.connect(
                        lambda checked=False, sid=section_uid, pid=page_uid: (
                            self.duplicate_page_requested.emit(sid, pid)
                        )
                    )

                    self._add_page_template_menu(menu, section_uid, page_uid)

                    move_menu = add_glass_submenu(menu, "Move to")
                    moved = False
                    for section, depth in self._section_menu_order():
                        if section.uid == section_uid:
                            continue
                        action = move_menu.addAction(self._menu_label(section, depth))
                        action.triggered.connect(
                            lambda checked=False, pid=page_uid, target_uid=section.uid: (
                                self.move_page_requested.emit(pid, target_uid)
                            )
                        )
                        moved = True
                    if not moved:
                        disabled_action = move_menu.addAction("No other sections")
                        disabled_action.setEnabled(False)

                    menu.addSeparator()
                    history_action = menu.addAction("Page History…")
                    history_action.triggered.connect(
                        lambda checked=False, sid=section_uid, pid=page_uid: (
                            self.page_history_requested.emit(sid, pid)
                        )
                    )

                    print_action = menu.addAction("Print or Export…")
                    print_action.triggered.connect(
                        lambda checked=False, sid=section_uid, pid=page_uid: (
                            self.print_page_requested.emit(sid, pid)
                        )
                    )

                    menu.addSeparator()
                    delete_action = menu.addAction("Delete Page…")
                    delete_action.triggered.connect(
                        lambda checked=False, sid=section_uid, pid=page_uid: (
                            self.delete_page_requested.emit(sid, pid)
                        )
                    )

        return menu

    def _open_context_menu(self, pos: QPoint) -> None:
        item = self._tree.itemAt(pos)
        menu = self._tree_context_menu(item)
        if menu.isEmpty():
            return
        # The menu is about *this* row, and the pointer is about to be grabbed
        # away from it — say so by leaving the hover lozenge behind.
        self._tree.mark_menu_row(item)
        try:
            menu.exec(self._tree.viewport().mapToGlobal(pos))
        finally:
            self._tree.mark_menu_row(None)
