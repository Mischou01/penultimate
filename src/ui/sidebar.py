"""Sidebar — notebook / page tree navigation."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import (
    QEasingCurve,
    QElapsedTimer,
    QEvent,
    QMimeData,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSettings,
    QSignalBlocker,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QDrag,
    QFontMetrics,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRegion,
)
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

from ..core import motion
from ..core.accent import accent
from ..core.island import MARGIN, paint_island
from ..core.glass_menu import SHADOW_PAD, GlassMenu, add_glass_submenu, popup_above, popup_below
from ..core import recent_notebooks
from ..core.sliding_pill import (
    HoverPill,
    SlidingPill,
    hover_colors,
    paint_pill,
    spring_curve,
)
from ..core.morph_overlay import finish_running
from ..core.smooth_scroll import attach_smooth_scrolling
from ..model.notebook import Notebook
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
_MAP_HEIGHT = 128  # the page map under the tree
_DRAG_MIME = "application/x-penultimate-sidebar-row"
_EDGE_ZONE_PX = 44  # how near the tree's top or bottom a drag starts scrolling
_EDGE_MAX_PX_S = 900.0
_SPRING_MS = 650  # how long a drag rests on a folded section before it opens
_FOLD_MS = 240  # a section's pages sliding in or out
_FLASH_MS = 900  # the glow on a row that a drop just landed on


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


class _ChevronButton(QPushButton):
    """A button that is only an arrow, pointing up at the menu it opens."""

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().paintEvent(a0)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(
            self.palette().color(self.foregroundRole()), 1.6, Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin,
        ))
        c = QRectF(self.rect()).center()
        p.drawPolyline([c + QPointF(-4, 2), c + QPointF(0, -2), c + QPointF(4, 2)])
        p.end()


def _literal(text: str) -> str:
    """*text* for a menu row: a lone "&" would underline the next letter."""
    return text.replace("&", "&&")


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
    # A row was dropped somewhere it can go; the plan is one of
    #   ("page", page_uid, section_uid, index)          index -1 = last
    #   ("section", section_uid, parent_uid, before_uid)  "" = top / last
    drop_requested = Signal(tuple)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self._fill = QColor(120, 110, 95, 60)
        self._edge = QColor(255, 255, 255, 60)
        self._hover_fill, self._hover_edge = hover_colors(False)
        self._pill: QRectF | None = None
        self._pill_proxy = False  # the pill is on an ancestor, not on the row
        self._menu_row: QRectF | None = None  # the row a context menu is acting on
        self._press_item: QTreeWidgetItem | None = None
        self._press_pos = QPoint()
        self._fold_on_release: QTreeWidgetItem | None = None
        self._drag_item: QTreeWidgetItem | None = None
        self._drop_hint: tuple[str, QTreeWidgetItem | None] | None = None
        self._pending_drop: tuple | None = None
        # Spring-loading: a folded section held under a drag fills up, then
        # opens; the ones opened that way and not dropped into close again.
        self._spring_item: QTreeWidgetItem | None = None
        self._spring_progress = 0.0
        self._spring_opened: list[QTreeWidgetItem] = []
        self._spring = QVariantAnimation(self)
        self._spring.setDuration(_SPRING_MS)
        self._spring.setStartValue(0.0)
        self._spring.setEndValue(1.0)
        self._spring.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._spring.valueChanged.connect(self._on_spring_tick)
        self._spring.finished.connect(self._spring_open)
        # The row a drop just landed on glows and fades, so the eye finds it.
        self._flash_item: QTreeWidgetItem | None = None
        self._flash_level = 0.0
        self._flash = QVariantAnimation(self)
        self._flash.setDuration(_FLASH_MS)
        self._flash.setStartValue(1.0)
        self._flash.setEndValue(0.0)
        self._flash.setEasingCurve(QEasingCurve.Type.InCubic)
        self._flash.valueChanged.connect(self._on_flash_tick)
        # Edge scrolling while dragging: Qt's own asks QCursor (stale under a
        # Wayland drag), wakes only 16px from the edge and steps a row at a
        # time. This one runs off the last drag position, on a clock.
        self._edge_pos: QPoint | None = None
        self._edge_carry = 0.0
        self._edge_clock = QElapsedTimer()
        self._edge_timer = QTimer(self)
        self._edge_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._edge_timer.setInterval(16)
        self._edge_timer.timeout.connect(self._edge_tick)
        self._hover = HoverPill(self, lambda r: self.viewport().update(r))
        self._anim = QVariantAnimation(self)
        motion.timed(self._anim, self._DURATION_MS)
        self._anim.setEasingCurve(spring_curve())
        self._anim.valueChanged.connect(self._on_anim_tick)
        self.itemSelectionChanged.connect(lambda: self.sync_pill())
        # Our own slide rather than setAnimated(): Qt's measures its snapshot
        # in device pixels, so on a scaled display the pages are drawn over the
        # rows below them, and near the end of the list it finishes in a jump.
        self._fold = QVariantAnimation(self)
        motion.timed(self._fold, _FOLD_MS)
        self._fold.setStartValue(0.0)
        self._fold.setEndValue(1.0)
        self._fold.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fold.valueChanged.connect(lambda _: self.viewport().update())
        self._fold.finished.connect(self._end_fold)
        self._fold_item: QTreeWidgetItem | None = None
        self._fold_pages: QPixmap | None = None  # what is sliding away, if closing
        self._fold_full = 0  # height of the pages
        self._fold_shown = 0  # as much of it as could be on screen
        self._fold_scrolled = 0  # how far the shorter list scrolled itself back
        self.itemExpanded.connect(lambda item: self._on_folded(item, opened=True))
        self.itemCollapsed.connect(lambda item: self._on_folded(item, opened=False))
        self.verticalScrollBar().valueChanged.connect(
            lambda _: self.sync_pill(animate=False)
        )

    def clear(self) -> None:
        self._end_fold()
        self._hover.clear()
        self._spring.stop()
        self._spring_item = None
        self._spring_opened = []
        self._flash.stop()
        self._flash_item = None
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

    # ── Folding ───────────────────────────────────────────────────────
    def _on_folded(self, item: QTreeWidgetItem, opened: bool) -> None:
        stood_in = self._pill_proxy
        sliding = self._start_fold(item, opened)
        self._selected_row_rect()  # settles _pill_proxy for the new layout
        # The pill springs between a page and the section standing in for it;
        # on a row that merely moves, it is carried along by the slide.
        self.sync_pill(animate=not sliding or self._pill_proxy != stood_in)

    def _start_fold(self, item: QTreeWidgetItem, opened: bool) -> bool:
        self._end_fold()
        row = self.visualItemRect(item)
        if (
            not self.isVisible()
            or self._fold.duration() == 0
            or not self.viewport().rect().intersects(row)
        ):
            return False
        scroll = self.verticalScrollBar().value()
        blocker = QSignalBlocker(self)
        if not opened:
            item.setExpanded(True)  # a moment longer, to take their picture
        last = item
        while last.isExpanded() and last.childCount() > 0:
            last = last.child(last.childCount() - 1)
        self._fold_full = self.visualItemRect(last).bottom() - row.bottom()
        self._fold_shown = min(self._fold_full, self.viewport().height())
        if not opened:
            if self._fold_shown > 0:
                self._fold_pages = self._picture_below(row, self._fold_shown)
            item.setExpanded(False)
        del blocker
        if self._fold_shown <= 0:
            return False
        self._fold_scrolled = scroll - self.verticalScrollBar().value()
        self._fold_item = item
        self._fold.start()
        return True

    def _end_fold(self) -> None:
        self._fold.stop()
        self._fold_item = None
        self._fold_pages = None
        self.viewport().update()

    def _picture_below(self, row: QRect, height: int) -> QPixmap:
        top, width = row.bottom() + 1, self.viewport().width()
        ratio = self.devicePixelRatioF()
        picture = QPixmap(round(width * ratio), round(height * ratio))
        picture.setDevicePixelRatio(ratio)
        picture.fill(Qt.GlobalColor.transparent)
        p = QPainter(picture)
        p.setFont(self.font())
        p.translate(0, -top)
        self.drawTree(p, QRegion(0, top, width, height))
        p.end()
        return picture

    def _fold_frame(self) -> tuple[int, int, int]:
        """``(top, lead, gap)``: where the pages start once settled, how far
        the rows above still are from their place, and how far it is open."""
        assert self._fold_item is not None
        done = float(self._fold.currentValue())
        openness = done if self._fold_pages is None else 1.0 - done
        top = self.visualItemRect(self._fold_item).bottom() + 1
        lead = round(-self._fold_scrolled * (1.0 - done))
        return top, lead, round(self._fold_shown * openness)

    def _fold_shift(self, y: float) -> int:
        """How far from its settled place the row at *y* is drawn right now."""
        if self._fold_item is None:
            return 0
        top, lead, gap = self._fold_frame()
        if y < top:
            return lead
        if self._fold_pages is not None:
            return lead + gap
        if y < top + self._fold_full:
            return lead + gap - self._fold_shown
        return lead + gap - self._fold_full

    def _paint_fold(self, p: QPainter) -> None:
        top, lead, gap = self._fold_frame()
        width, height = self.viewport().width(), self.viewport().height()
        seam = top + lead

        def rows(y: int, tall: int, shift: int) -> None:
            if tall <= 0:
                return
            p.save()
            p.setClipRect(0, y, width, tall)
            p.translate(0, shift)
            self.drawTree(p, QRegion(0, y - shift, width, tall))
            p.restore()

        rows(0, seam, lead)
        if self._fold_pages is None:
            rows(seam, gap, self._fold_shift(top))
            below = self._fold_shift(top + self._fold_full)
        else:
            p.save()
            p.setClipRect(0, seam, width, gap)
            p.drawPixmap(0, seam + gap - self._fold_shown, self._fold_pages)
            p.restore()
            below = self._fold_shift(top)
        rows(seam + gap, height - seam - gap, below)

    @staticmethod
    def _is_descendant(item: QTreeWidgetItem, of: QTreeWidgetItem) -> bool:
        cursor = item.parent()
        while cursor is not None:
            if cursor is of:
                return True
            cursor = cursor.parent()
        return False

    # ── Drag and drop ─────────────────────────────────────────────────
    # Qt's own internal move rearranged the rows and left the model to be read
    # back out of whatever shape they ended up in: a page let go between two
    # sections had no section, and was handed to the first one in the notebook
    # without its file moving. Every drop is now planned up front as one
    # model move, the tree is rebuilt from the model, and the indicator shows
    # the plan rather than Qt's guess.

    def startDrag(self, supportedActions) -> None:  # noqa: N802 (Qt override)
        # Qt drags the *selection*, which is the open page, not the row
        # grabbed. Drag the row that was pressed.
        item = self._press_item
        if item is None or not item.flags() & Qt.ItemFlag.ItemIsDragEnabled:
            return
        rect = self.visualItemRect(item)
        mime = QMimeData()
        mime.setData(_DRAG_MIME, b"")
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(self._drag_pixmap(item, rect))
        drag.setHotSpot(self._press_pos - rect.topLeft())
        self._drag_item = item
        self._pending_drop = None
        self._spring_opened = []
        self.setAutoScroll(False)  # ours: see _edge_tick
        try:
            drag.exec(Qt.DropAction.MoveAction)
        finally:
            self._drag_item = None
            self._stop_edge_scroll()
            self.setAutoScroll(True)
            self._set_drop_hint(None)
        plan, self._pending_drop = self._pending_drop, None
        self._close_sprung(plan[2] if plan else "")
        if plan is not None:
            # After the drag has wound down: applying it rebuilds every row,
            # the dragged one included.
            QTimer.singleShot(0, lambda: self.drop_requested.emit(plan))

    def dragEnterEvent(self, e) -> None:  # noqa: N802 (Qt override)
        super().dragEnterEvent(e)
        if e.source() is self and self._drag_item is not None:
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e) -> None:  # noqa: N802 (Qt override)
        super().dragMoveEvent(e)
        pos = e.position().toPoint()
        planned = self._plan_drop(pos)
        self._set_drop_hint(planned[1] if planned else None)
        self._edge_pos = pos
        if self._edge_speed(pos) and not self._edge_timer.isActive():
            self._edge_carry = 0.0
            self._edge_clock.start()
            self._edge_timer.start()
        if planned is None:
            e.ignore()
        else:
            e.acceptProposedAction()

    def dragLeaveEvent(self, e) -> None:  # noqa: N802 (Qt override)
        super().dragLeaveEvent(e)
        self._stop_edge_scroll()
        self._set_drop_hint(None)

    def dropEvent(self, e) -> None:  # noqa: N802 (Qt override)
        self._stop_edge_scroll()
        planned = self._plan_drop(e.position().toPoint())
        self._set_drop_hint(None)
        self._pending_drop = planned[0] if planned else None
        # Ignored, so Qt neither moves the rows nor removes the dragged one.
        e.ignore()

    def _edge_speed(self, pos: QPoint) -> float:
        """Rows per second, as px/s: negative up, positive down, 0 in between.

        Gentle at the zone's inner edge so a pass through it barely nudges,
        quick at the very edge so a long branch is crossed in a second.
        """
        height = self.viewport().height()
        zone = min(_EDGE_ZONE_PX, height / 4)
        if zone <= 0:
            return 0.0
        if pos.y() < zone:
            depth = (zone - max(pos.y(), 0)) / zone
            return -_EDGE_MAX_PX_S * (0.12 + 0.88 * depth * depth)
        if pos.y() > height - zone:
            depth = (min(pos.y(), height) - (height - zone)) / zone
            return _EDGE_MAX_PX_S * (0.12 + 0.88 * depth * depth)
        return 0.0

    def _edge_tick(self) -> None:
        pos = self._edge_pos
        speed = self._edge_speed(pos) if pos is not None else 0.0
        if not speed or self._drag_item is None:
            self._stop_edge_scroll()
            return
        dt = min(self._edge_clock.restart(), 50) / 1000.0
        bar = self.verticalScrollBar()
        travel = speed * dt + self._edge_carry
        step = int(travel)
        self._edge_carry = travel - step
        if not step:
            return
        before = bar.value()
        bar.setValue(before + step)
        if bar.value() != before:
            # The rows moved under a still pointer: so did what it is over.
            planned = self._plan_drop(pos)
            self._set_drop_hint(planned[1] if planned else None)

    def _stop_edge_scroll(self) -> None:
        self._edge_timer.stop()
        self._edge_pos = None

    def _set_drop_hint(self, hint) -> None:
        if hint == self._drop_hint:
            return
        self._drop_hint = hint
        self.viewport().update()
        where, item = hint if hint else (None, None)
        folded = (
            where == "into"
            and item is not None
            and not item.isExpanded()
            and item.childCount() > 0
        )
        if not folded:
            self._spring.stop()
            self._spring_item = None
            self._spring_progress = 0.0
        elif item is not self._spring_item:
            self._spring.stop()
            self._spring_item = item
            self._spring_progress = 0.0
            self._spring.start()

    def _on_spring_tick(self, value) -> None:
        self._spring_progress = float(value)
        self.viewport().update()

    def _spring_open(self) -> None:
        item = self._spring_item
        if item is None or self._drag_item is None:
            return
        self._spring_item = None
        self._spring_progress = 0.0
        self._spring_opened.append(item)
        item.setExpanded(True)

    def _close_sprung(self, kept_uid: str) -> None:
        """Fold back what the drag opened, except the way to where it landed."""
        opened, self._spring_opened = self._spring_opened, []
        kept = next(
            (i for i in self._section_items() if i.data(0, _ROLE_SECTION_UID) == kept_uid),
            None,
        )
        for item in reversed(opened):
            if kept is not None and (kept is item or self._is_descendant(kept, item)):
                continue
            item.setExpanded(False)

    def _section_items(self) -> list[QTreeWidgetItem]:
        out: list[QTreeWidgetItem] = []

        def walk(item: QTreeWidgetItem) -> None:
            if item.data(0, _ROLE_KIND) == _KIND_SECTION:
                out.append(item)
                for i in range(item.childCount()):
                    walk(item.child(i))

        for i in range(self.topLevelItemCount()):
            walk(self.topLevelItem(i))
        return out

    def flash(self, item: QTreeWidgetItem) -> None:
        self._flash_item = item
        self._flash.stop()
        self._flash.start()

    def _on_flash_tick(self, value) -> None:
        self._flash_level = float(value)
        if self._flash_level <= 0.0:
            self._flash_item = None
        self.viewport().update()

    def _drag_pixmap(self, item: QTreeWidgetItem, rect: QRect) -> QPixmap:
        """The row as a small floating card, rather than a grab of the view."""
        dpr = self.devicePixelRatioF()
        width = max(60, self.viewport().width() - rect.left() - 4)
        card = QPixmap(round(width * dpr), round(rect.height() * dpr))
        card.setDevicePixelRatio(dpr)
        card.fill(Qt.GlobalColor.transparent)
        p = QPainter(card)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        # See-through, so the row under it, the marker and the rows parting
        # stay in view. A wash of the accent, not the palette's Base: the
        # sidebar is glass, and its Base is black behind a clear stylesheet.
        wash = QColor(accent("bg"))
        wash.setAlphaF(0.45)
        p.setPen(QPen(QColor(accent("border")), 1.2))
        p.setBrush(wash)
        p.drawRoundedRect(
            QRectF(0.6, 0.6, width - 1.2, rect.height() - 1.2),
            _ROW_RADIUS,
            _ROW_RADIUS,
        )
        p.setPen(palette.color(palette.ColorRole.Text))
        p.setFont(self.font())
        text_rect = QRect(10, 0, width - 18, rect.height())
        p.drawText(
            text_rect,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            QFontMetrics(self.font()).elidedText(
                item.text(0), Qt.TextElideMode.ElideRight, text_rect.width()
            ),
        )
        p.end()
        return card

    def _plan_drop(self, pos: QPoint):
        if self._drag_item is None:
            return None
        target = self.itemAt(pos)
        if target is None:
            return self.plan_for(self._drag_item, None, 0.0)
        rect = self.visualItemRect(target)
        frac = (pos.y() - rect.top()) / max(1, rect.height())
        return self.plan_for(self._drag_item, target, frac)

    def plan_for(
        self,
        dragged: QTreeWidgetItem,
        target: QTreeWidgetItem | None,
        frac: float,
    ) -> tuple[tuple, tuple[str, QTreeWidgetItem | None]] | None:
        """What dropping *dragged* at *frac* down *target*'s row would do.

        Returns ``(plan, hint)`` — see ``drop_requested`` for the plan, and the
        hint is how the indicator draws it — or None where there is no answer.
        """
        if dragged.data(0, _ROLE_KIND) == _KIND_PAGE:
            return self._plan_page(dragged, target, frac)
        return self._plan_section(dragged, target, frac)

    @staticmethod
    def _plan_page(dragged, target, frac):
        if target is None or target is dragged:
            return None
        page_uid = dragged.data(0, _ROLE_PAGE_UID)
        section_uid = target.data(0, _ROLE_SECTION_UID)
        if target.data(0, _ROLE_KIND) == _KIND_PAGE:
            holder = target.parent()
            if holder is None:
                return None
            # Pages are listed ahead of subsections, so a page row's place
            # among its siblings is its place in section.pages.
            index = holder.indexOfChild(target)
            if frac >= 0.5:
                return ("page", page_uid, section_uid, index + 1), ("after", target)
            return ("page", page_uid, section_uid, index), ("before", target)
        # Anywhere on a section's row means into it: a page cannot sit between
        # two sections, which is how one used to end up in the wrong one.
        return ("page", page_uid, section_uid, -1), ("into", target)

    def _plan_section(self, dragged, target, frac):
        uid = dragged.data(0, _ROLE_SECTION_UID)
        if target is None:
            return ("section", uid, "", ""), ("end", None)
        if target is dragged or self._is_descendant(target, dragged):
            return None  # a branch cannot become its own parent
        if target.data(0, _ROLE_KIND) == _KIND_PAGE:
            holder = target.parent()
            if holder is None or holder is dragged:
                return None
            holder_uid = holder.data(0, _ROLE_SECTION_UID)
            return ("section", uid, holder_uid, ""), ("into", holder)

        target_uid = target.data(0, _ROLE_SECTION_UID)
        parent = target.parent()
        parent_uid = parent.data(0, _ROLE_SECTION_UID) if parent is not None else ""
        if frac < 0.25:
            return ("section", uid, parent_uid, target_uid), ("before", target)
        # The bottom edge of an open section with rows under it is the top of
        # its contents, so it reads as "into" rather than "after all of that".
        open_below = target.isExpanded() and target.childCount() > 0
        if frac > 0.75 and not open_below:
            before = self._next_section_sibling(target, skip=dragged)
            return ("section", uid, parent_uid, before), ("after", target)
        return ("section", uid, target_uid, ""), ("into", target)

    def _next_section_sibling(
        self, item: QTreeWidgetItem, skip: QTreeWidgetItem
    ) -> str:
        parent = item.parent()
        if parent is not None:
            siblings = [parent.child(i) for i in range(parent.childCount())]
        else:
            siblings = [
                self.topLevelItem(i) for i in range(self.topLevelItemCount())
            ]
        for sibling in siblings[siblings.index(item) + 1 :]:
            if sibling is not skip and sibling.data(0, _ROLE_KIND) == _KIND_SECTION:
                return sibling.data(0, _ROLE_SECTION_UID)
        return ""

    def _last_visible_row(self, item: QTreeWidgetItem) -> QTreeWidgetItem:
        while item.isExpanded() and item.childCount() > 0:
            item = item.child(item.childCount() - 1)
        return item

    def _paint_drop_hint(self, p: QPainter) -> None:
        where, item = self._drop_hint
        colour = QColor(accent("border"))
        right = self.viewport().width() - 4
        if where == "into":
            top = self.visualItemRect(item)
            bottom = self.visualItemRect(self._last_visible_row(item))
            if not top.isValid():
                return
            block = QRectF(1.5, top.top() + 0.5, self.viewport().width() - 3, 0)
            block.setBottom((bottom if bottom.isValid() else top).bottom() - 0.5)
            fill = QColor(colour)
            fill.setAlphaF(0.12)
            p.setPen(QPen(colour, 1.5))
            p.setBrush(fill)
            p.drawRoundedRect(block, _ROW_RADIUS, _ROW_RADIUS)
            if item is self._spring_item and self._spring_progress > 0.0:
                # The fill sweeping across is the countdown to it opening.
                path = QPainterPath()
                path.addRoundedRect(block, _ROW_RADIUS, _ROW_RADIUS)
                p.save()
                p.setClipPath(path)
                fill.setAlphaF(0.22)
                sweep = QRectF(block)
                sweep.setWidth(block.width() * self._spring_progress)
                p.fillRect(sweep, fill)
                p.restore()
            return
        if where == "end":
            last = self.topLevelItem(self.topLevelItemCount() - 1)
            rect = self.visualItemRect(self._last_visible_row(last)) if last else None
            y, left = (rect.bottom() if rect and rect.isValid() else 2), 4
        else:
            rect = self.visualItemRect(item)
            if not rect.isValid():
                return
            if where == "after" and item.data(0, _ROLE_KIND) == _KIND_SECTION:
                rect = self.visualItemRect(self._last_visible_row(item))
            y = rect.top() if where == "before" else rect.bottom()
            left = self.visualItemRect(item).left()
        pen = QPen(colour, 2.0)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawLine(QPointF(left + 2, y), QPointF(right, y))
        p.setBrush(colour)
        p.drawEllipse(QPointF(left + 2, y), 3.0, 3.0)

    def mousePressEvent(self, e) -> None:  # noqa: N802 (Qt override)
        # Selection is what opens a page, and Qt's default right-press moves the
        # current row there — so right-clicking a row to rename or delete it
        # opened it first. Swallowing the press would also lose the context-menu
        # event Qt synthesises from it, so let the view have the press and put
        # the selection back before anyone hears about it. Auto-scroll is off
        # for the put-back: scrolling to an open page in a folded section
        # unfolds it, shifting the rows so the menu lands on a different one.
        if e.button() == Qt.MouseButton.LeftButton:
            self._press_pos = e.position().toPoint()
            self._press_item = self.itemAt(self._press_pos)
            self._fold_on_release = None
            item = self._press_item
            # A section's row folds it, as its arrow does. Selecting it would
            # open its first page, and a press meant for the arrow that lands
            # a few pixels over on the name swapped the page out from under you.
            if item is not None and item.data(0, _ROLE_KIND) == _KIND_SECTION:
                self._press_keeping_selection(e)  # still arms a drag of the row
                self.sync_pill(animate=False)
                self._fold_on_release = item
                return
        if e.button() == Qt.MouseButton.RightButton:
            self._press_keeping_selection(e)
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

    def _press_keeping_selection(self, e) -> None:
        """Let Qt have the press, then put the selection back unannounced."""
        current = self.currentItem()
        blocker = QSignalBlocker(self)
        # Folding by the arrow is left to the release, like the rest of the
        # row: done in here, nobody would hear of it and it was forgotten.
        self.setItemsExpandable(False)
        super().mousePressEvent(e)
        self.setItemsExpandable(True)
        self.setAutoScroll(False)
        self.setCurrentItem(current)
        self.setAutoScroll(True)
        del blocker

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802 (Qt override)
        item, self._fold_on_release = self._fold_on_release, None
        super().mouseReleaseEvent(e)
        if (
            item is not None
            and e.button() == Qt.MouseButton.LeftButton
            and self.itemAt(e.position().toPoint()) is item
            and self.state() != QAbstractItemView.State.EditingState
        ):
            item.setExpanded(not item.isExpanded())

    def mouseDoubleClickEvent(self, e) -> None:  # noqa: N802 (Qt override)
        # The first click already folded the section; the second renames it
        # and must not fold it back on its release.
        self._fold_on_release = None
        super().mouseDoubleClickEvent(e)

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

        def placed(rect: QRectF) -> QRectF:
            shift = self._fold_shift(rect.center().y())
            return rect.adjusted(0.5, 0.5 + shift, -0.5, -0.5 + shift)

        # A row already wearing the selection pill needs no second lozenge —
        # unless the pill is only standing in for a page folded away inside it,
        # which says nothing about the row itself.
        if hover is not None and (hover != self._pill or self._pill_proxy):
            paint_pill(
                p,
                placed(hover),
                _ROW_RADIUS,
                self._hover_fill,
                self._hover_edge,
            )
        if self._pill is not None:
            fill, edge = self._fill, self._edge
            # Springing between a page and its section, it makes its own way.
            springing = self._anim.state() == QVariantAnimation.State.Running
            pill = (
                self._pill.adjusted(0.5, 0.5, -0.5, -0.5)
                if springing
                else placed(self._pill)
            )
            if self._pill_proxy:
                fill, edge = _faded(fill), _faded(edge)
            paint_pill(
                p,
                pill,
                _ROW_RADIUS,
                fill,
                edge,
            )
        if self._flash_item is not None:
            rect = self._row_rect(self._flash_item)
            if rect is not None:
                glow = QColor(accent("border"))
                edge = QColor(glow)
                glow.setAlphaF(0.30 * self._flash_level)
                edge.setAlphaF(0.85 * self._flash_level)
                paint_pill(p, placed(rect), _ROW_RADIUS, glow, edge)
        if self._fold_item is not None:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            self._paint_fold(p)
        p.end()
        if self._fold_item is None:
            super().paintEvent(e)
        if self._drop_hint is not None:
            p = QPainter(self.viewport())
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            self._paint_drop_hint(p)
            p.end()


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
    # section_uid, parent_uid ("" = top), sibling to go ahead of ("" = last)
    move_section_requested = Signal(str, str, str)
    delete_page_requested = Signal(str, str)  # section_uid, page_uid
    delete_section_requested = Signal(str)  # section_uid
    duplicate_page_requested = Signal(str, str)  # section_uid, page_uid
    # page_uid, target section_uid, index among its pages (-1 = last)
    move_page_requested = Signal(str, str, int)
    print_page_requested = Signal(str, str)  # section_uid, page_uid
    print_section_requested = Signal(str)  # section_uid
    publish_page_requested = Signal(str, str)  # section_uid, page_uid
    publish_section_requested = Signal(str)  # section_uid
    delete_empty_sections_requested = Signal()
    save_template_requested = Signal(str, str)  # section_uid, page_uid
    # section_uid, the page to insert after, template uid
    new_page_from_template_requested = Signal(str, str, str)
    template_edit_requested = Signal(str)  # template uid
    templates_requested = Signal()  # the gallery of all of them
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
        # Closed sections standing open only to show a row inside them.
        self._peeked: set[str] = set()
        self._revealing = False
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
            lambda: self._set_view_mode("notebook", animate=True)
        )
        self._pages_tab_btn = QPushButton("Pages")
        self._pages_tab_btn.setObjectName("sidebarTab")
        self._pages_tab_btn.setCheckable(True)
        self._pages_tab_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pages_tab_btn.clicked.connect(
            lambda: self._set_view_mode("pages", animate=True)
        )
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
        # Under both views: the page map, once the window hands one over.
        self._map_slot = QVBoxLayout()
        self._map_slot.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(self._map_slot)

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
        self._tree.setDropIndicatorShown(False)  # the tree paints its own
        self._tree.setSelectionMode(QTreeWidget.SelectionMode.SingleSelection)
        self._tree.setExpandsOnDoubleClick(False)  # a single click folds a section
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
        self._tree.drop_requested.connect(self._on_drop_requested)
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
        self._add_page_btn = add_page_btn

        # The two halves touch: one button, and the choice behind it.
        page_btns = QHBoxLayout()
        page_btns.setSpacing(0)
        add_page_btn.setProperty("half", "left")
        page_btns.addWidget(add_page_btn, 1)
        self._page_menu_btn = _ChevronButton()
        self._page_menu_btn.setObjectName("sidebarBtn")
        self._page_menu_btn.setProperty("half", "right")
        self._page_menu_btn.setFixedWidth(28)
        self._page_menu_btn.setToolTip("New page from a template")
        self._page_menu_btn.setAccessibleName("New page from a template")
        self._page_menu_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._page_menu_btn.clicked.connect(self._open_new_page_menu)
        page_btns.addWidget(self._page_menu_btn)
        btn_row.addLayout(page_btns, 1)

        tree_view_layout.addWidget(buttons)

        # Always there, empty or not: hidden while empty, it could not be found
        # by anyone looking for something that never reached the trash.
        self._trash_btn = QPushButton("Recently Deleted")
        self._trash_btn.setObjectName("sidebarTrashBtn")
        self._trash_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._trash_btn.clicked.connect(self.open_trash_requested.emit)
        tree_view_layout.addWidget(self._trash_btn)

        # Only there when needed: sync merges pages, so this shows when one came back that could not be merged (a first sync onto
        # a different copy, or another sync tool's conflict file). That a copy
        # is the other device's page rather than an old one of yours is spelled
        # out in the history panel, where the choice is actually made.
        self._conflicts_btn = QPushButton("Unmerged Copies")
        self._conflicts_btn.setObjectName("sidebarTrashBtn")
        self._conflicts_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._conflicts_btn.clicked.connect(self.open_conflicts_requested.emit)
        self._conflicts_btn.hide()
        tree_view_layout.addWidget(self._conflicts_btn)

    def set_page_map(self, widget: QWidget) -> None:
        widget.setFixedHeight(_MAP_HEIGHT)
        self._map_slot.addWidget(widget)

    def set_trash_count(self, count: int) -> None:
        """Label the way into the trash with *count*, or with none at 0."""
        self._trash_btn.setText(f"Recently Deleted  ({count})" if count else "Recently Deleted")

    def set_conflict_count(self, count: int) -> None:
        """Show the unresolved-copies entry point, or hide it at 0."""
        self._conflicts_btn.setVisible(count > 0)
        self._conflicts_btn.setText(f"Unmerged Copies  ({count})")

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

    def hint_targets(self) -> dict[str, QWidget]:
        """Widgets a hint can open beside, by key."""
        return {
            "sidebar": self,
            "sidebar.title": self._title,
            "sidebar.tabs": self._notebook_tab_btn.parentWidget(),
            "sidebar.tree": self._tree,
            "sidebar.open_pages": self._open_list,
            "sidebar.add_page": self._add_page_btn,
        }

    def page_row_rect(self, page_uid: str) -> QRect | None:
        """A page's row in the tree, in the sidebar's coordinates; None while
        it is folded away, scrolled out of view or on the other tab."""
        tree = self._tree
        if not tree.isVisible():
            return None
        for item in self._iter_items():
            if item.data(0, _ROLE_KIND) == _KIND_PAGE and item.data(0, _ROLE_PAGE_UID) == page_uid:
                rect = tree.visualItemRect(item)
                if rect.isEmpty() or not tree.viewport().rect().contains(rect.center()):
                    return None
                return QRect(tree.viewport().mapTo(self, rect.topLeft()), rect.size())
        return None

    def reveal_page(self, page_uid: str) -> None:
        """Show a page's row in the tree without opening the page."""
        self._set_view_mode("notebook")
        for item in self._iter_items():
            if item.data(0, _ROLE_KIND) == _KIND_PAGE and item.data(0, _ROLE_PAGE_UID) == page_uid:
                self._reveal(item)
                self._tree.scrollToItem(item)
                return

    def _set_view_mode(self, mode: str, *, animate: bool = False) -> None:
        mode = "pages" if mode == "pages" else "notebook"
        target = self._pages_view if mode == "pages" else self._tree_view
        finish_running(self, "_view_swap")
        if animate and self.isVisible() and self._stack.currentWidget() is not target:
            self._swap_view(target, toward_right=mode == "pages")
        if mode == "pages":
            self._stack.setCurrentWidget(self._pages_view)
            self._pages_tab_btn.setChecked(True)
        else:
            self._stack.setCurrentWidget(self._tree_view)
            self._notebook_tab_btn.setChecked(True)
        self._view_pill.sync()
        settings = QSettings("Penultimate", "NoteTaking")
        settings.setValue("sidebar_view_mode", mode)

    def _swap_view(self, target: QWidget, *, toward_right: bool) -> None:
        """Slide the old list out and the new one in, the way the pill went."""
        from ..core.morph_overlay import (
            Layer,
            MorphOverlay,
            hide_painting,
            restore_painting,
            snapshot,
        )

        stack = self._stack
        before = snapshot(stack)
        stack.setCurrentWidget(target)
        if target.layout() is not None:
            target.layout().activate()
        after = snapshot(stack)
        home = QRectF(stack.geometry())
        d = -18.0 if toward_right else 18.0
        hide_painting(stack)

        def done() -> None:
            self._view_swap = None
            restore_painting(stack)

        swap = MorphOverlay(self, stack.geometry(), response=0.32, on_done=done)
        swap.add(Layer(before, home, home.translated(d, 0.0), (1.0, 0.0), (0.0, 0.55)))
        swap.add(Layer(after, home.translated(-d, 0.0), home, (0.0, 1.0), (0.1, 0.8)))
        self._view_swap = swap
        swap.start()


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
        self._peeked.clear()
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
        if self._revealing:
            self._peeked.add(uid)
            return
        self._peeked.discard(uid)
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
            collapsed_uids = self._collapsed_section_uids() - self._peeked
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
                redrawn = (
                    self._tree.currentItem() is None
                    and self._active_open == (section_uid, page_uid)
                )
                if redrawn:
                    # refresh() dropped the selection and this puts it back:
                    # no reason to open a section folded over the open page.
                    # Auto-scroll would, so it sits this one out.
                    self._tree.setAutoScroll(False)
                    self._tree.setCurrentItem(item)
                    self._tree.setAutoScroll(True)
                    return
                self._reveal(item)
                self._tree.setCurrentItem(item)
                self._close_peeked(item)
                return

    def _reveal(self, item: QTreeWidgetItem) -> None:
        """Open every section between *item* and the top so it can be seen.

        Only for now: the sections you closed are still remembered as closed.
        """
        self._revealing = True
        try:
            parent = item.parent()
            while parent is not None:
                if not parent.isExpanded():
                    parent.setExpanded(True)
                parent = parent.parent()
        finally:
            self._revealing = False

    def _close_peeked(self, shown: QTreeWidgetItem) -> None:
        """Fold back what earlier reveals opened, except the way to *shown*."""
        keep = set()
        parent = shown.parent()
        while parent is not None:
            keep.add(parent.data(0, _ROLE_SECTION_UID))
            parent = parent.parent()
        for item in self._iter_items():
            if (
                item.data(0, _ROLE_KIND) == _KIND_SECTION
                and item.data(0, _ROLE_SECTION_UID) in self._peeked - keep
            ):
                item.setExpanded(False)

    def select_section(self, section_uid: str) -> None:
        for item in self._iter_items():
            if item.data(0, _ROLE_KIND) != _KIND_SECTION:
                continue
            if item.data(0, _ROLE_SECTION_UID) == section_uid:
                self._reveal(item)
                self._tree.setCurrentItem(item)
                return

    def reveal_section(self, section_uid: str) -> None:
        for item in self._iter_items():
            if (
                item.data(0, _ROLE_KIND) == _KIND_SECTION
                and item.data(0, _ROLE_SECTION_UID) == section_uid
            ):
                self._reveal(item)
                self._tree.scrollToItem(item)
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
                self._reveal(first_page)  # or Qt's own scroll opens it for good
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
        # Only an edit in place changes a row behind our back: everything else
        # is drawn from the model by refresh() with signals blocked.
        if column != 0 or self._sync_blocked or self._notebook is None:
            return
        title = item.text(0)
        section_uid = item.data(0, _ROLE_SECTION_UID)
        if item.data(0, _ROLE_KIND) == _KIND_SECTION:
            section = self._notebook.find_section(section_uid)
            if section is not None and section.title != title:
                section.title = title
                self._notebook.touch()
                self.section_renamed.emit(section.uid, title)
            return
        page = self._notebook.find_page(section_uid, item.data(0, _ROLE_PAGE_UID))
        if page is not None and page.title != title:
            page.title = title
            self._notebook.touch()
            self.page_renamed.emit(section_uid, page.uid, title)

    def _on_drop_requested(self, plan: tuple) -> None:
        kind, uid, where, position = plan
        if kind == _KIND_PAGE:
            self.move_page_requested.emit(uid, where, position)
            role = _ROLE_PAGE_UID
        else:
            self.move_section_requested.emit(uid, where, position)
            role = _ROLE_SECTION_UID
        # The tree has been rebuilt by now: find the row where it landed.
        landed = next(
            (
                item
                for item in self._iter_items()
                if item.data(0, _ROLE_KIND) == kind and item.data(0, role) == uid
            ),
            None,
        )
        if landed is not None:
            self._reveal(landed)
            self._tree.scrollToItem(landed)
            self._tree.flash(landed)

    def request_new_page(self) -> None:
        """Add a page to whichever section the sidebar is pointing at.

        Public because the + Page button is no longer the only way in: the
        shortcut and the spoken command both need somebody to answer "which
        section?", and the answer lives in the tree's selection.
        """
        section_uid = self._selected_section_uid()
        if section_uid:
            self.new_page_requested.emit(section_uid)

    def request_page_from_template(self, template_uid: str, section_uid: str = "") -> None:
        """:meth:`request_new_page`, from the template given (or ``NO_TEMPLATE``)."""
        section_uid = section_uid or self._selected_section_uid()
        if section_uid:
            self.new_page_from_template_requested.emit(section_uid, "", template_uid)

    def _new_page_menu(self, section_uid: str | None = None) -> GlassMenu:
        """For the section given, or the one selected."""
        menu = GlassMenu(self)
        section_uid = section_uid or self._selected_section_uid()
        section = self._notebook.find_section(section_uid) if self._notebook and section_uid else None
        if section is not None:
            menu.addAction(f"New page in {_literal(section.title)}").setEnabled(False)
            usual = self._notebook.template_for_section(section.uid)
            plain = menu.addAction("Plain page")
            plain.triggered.connect(
                lambda checked=False: self.request_page_from_template(NO_TEMPLATE, section_uid)
            )
            for template in self._template_source():
                note = "  ·  usual here" if template.uid == usual else ""
                action = menu.addAction(f"{_literal(template.name)}{note}\tEdit")
                action.triggered.connect(
                    lambda checked=False, uid=template.uid: self._on_new_page_menu(
                        menu, uid, section_uid
                    )
                )
            menu.addSeparator()
        menu.addAction("All Templates…").triggered.connect(
            lambda checked=False: self.templates_requested.emit()
        )
        return menu

    def _on_new_page_menu(self, menu: GlassMenu, template_uid: str, section_uid: str) -> None:
        """A press on the word Edit, at the row's far end, edits the template."""
        edit_w = menu.fontMetrics().horizontalAdvance("Edit") + 26
        if menu.chosen_x is not None and menu.chosen_x >= menu.glass_area().right() - edit_w:
            self.template_edit_requested.emit(template_uid)
        else:
            self.request_page_from_template(template_uid, section_uid)

    def let_go_of_page(self) -> None:
        """Nothing is selected: the canvas shows something that is no page here."""
        blocker = QSignalBlocker(self._tree)
        self._tree.setCurrentItem(None)
        del blocker
        self._active_open = None

    def open_new_page_menu(self, at: QPoint, section_uid: str) -> None:
        """The arrow's menu for another section, its corner at *at* (global)."""
        menu = self._new_page_menu(section_uid)
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(at - QPoint(SHADOW_PAD, SHADOW_PAD))

    def _open_new_page_menu(self) -> None:
        menu = self._new_page_menu()
        menu.aboutToHide.connect(menu.deleteLater)
        popup_above(menu, self._page_menu_btn)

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

    def section_choices(self) -> list[tuple[Section, str]]:
        """Every section a list may offer, with its title indented by its depth."""
        return [(s, self._menu_label(s, depth)) for s, depth in self._section_menu_order()]

    @staticmethod
    def _menu_label(section: Section, depth: int) -> str:
        # Nesting shown the only way a flat menu can: by moving the name right.
        return ("    " * depth) + _literal(section.title)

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
                self.move_section_requested.emit(uid, "", "")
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
                    self.move_section_requested.emit(uid, target, "")
                )
            )

    def set_template_source(self, source: Callable[[], list[PageTemplate]]) -> None:
        """Where the template menus get their list of the notebook's templates."""
        self._template_source = source

    def _add_page_template_menu(
        self, menu: QMenu, section_uid: str, page_uid: str
    ) -> None:
        sub = add_glass_submenu(menu, "Template")
        save = sub.addAction("Save as Template")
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
            action = sub.addAction(_literal(template.name))
            action.triggered.connect(
                lambda checked=False, uid=template.uid: (
                    self.new_page_from_template_requested.emit(section_uid, page_uid, uid)
                )
            )
        sub.addSeparator()
        sub.addAction("All Templates…").triggered.connect(
            lambda checked=False: self.templates_requested.emit()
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
            action = sub.addAction(_literal(label))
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
                    publish_action = menu.addAction("Publish to Web…")
                    publish_action.triggered.connect(
                        lambda checked=False, uid=section_uid: (
                            self.publish_section_requested.emit(uid)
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
                                self.move_page_requested.emit(pid, target_uid, -1)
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
                    publish_action = menu.addAction("Publish to Web…")
                    publish_action.triggered.connect(
                        lambda checked=False, sid=section_uid, pid=page_uid: (
                            self.publish_page_requested.emit(sid, pid)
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
