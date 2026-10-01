"""Toolbar widget — tool selection, text formatting, backgrounds, settings."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from PySide6.QtCore import (
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QRectF,
    QSignalBlocker,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QColorDialog,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QToolButton,
    QToolTip,
    QStyle,
    QStyleOptionComboBox,
    QStyleOptionToolButton,
    QWidget,
)

from ..core import glass_tooltip
from ..core.accent import accent
from ..core.island import paint_island
from ..core.glass_menu import SHADOW_PAD, GlassMenu, add_glass_submenu, popup_below
from ..core.glass_slider import GlassSlider
from ..core.hidpi import blank_pixmap
from ..core.preferences import get_pref, set_pref
from ..core.qt_compat import is_deleted, named_enum
from ..core.sliding_pill import SlidingPill
from ..core.spell_checker import available_languages, resolve_language
from ..core.text_commands import THEME_INK
from ..core.tools import ToolType
from ..model.page import (
    PAGE_LAYOUT_CHOICES,
    BackgroundStyle,
    PageLayout,
    RulerStyle,
)

if TYPE_CHECKING:
    from ..core.canvas_scene import CanvasScene


def _color_icon(color: str, size: int = 20) -> QIcon:
    pix = blank_pixmap(size)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setBrush(QColor(color))
    painter.setPen(QPen(QColor(0, 0, 0, 45), 1))
    painter.drawRoundedRect(QRectF(0.5, 0.5, size - 1.0, size - 1.0), 4.0, 4.0)
    painter.end()
    return QIcon(pix)


def release_pen_hover(btn: QToolButton) -> None:
    """Hand the stylus back to the canvas after a pen tap on *btn*.

    A pen tap on a tool button doesn't deliver the mouse-leave a trackpad
    would, so the button keeps the implicit pointer grab it took on press: its
    tooltip stays floating and stylus-hover events over the canvas are routed
    here instead of to the view, so the canvas never gets the tabletEvent that
    would show the new tool cursor — until the next pen press forces a fresh
    grab. Drop the grab and hover state so the canvas reclaims the stylus at
    once. Any tool button the stylus can reach needs this, docked or floating.
    """
    QToolTip.hideText()
    glass_tooltip.hide_now()
    btn.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, False)
    # Send a synthetic Leave event to cancel Qt's internal tooltip wake-up
    # timer. Without this the timer can fire ~700 ms after hover-enter and
    # show the tooltip after the click even though hideText() was already
    # called — a Leave event is the standard way Qt cancels that timer.
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication as _QApp
    _QApp.sendEvent(btn, QEvent(QEvent.Type.Leave))
    if os.environ.get("CURSOR_DEBUG"):
        grabber = QWidget.mouseGrabber()
        print(
            f"[cursor] release_pen_hover: grabber="
            f"{type(grabber).__name__ if grabber else None} is_btn={grabber is btn}",
            flush=True,
        )
    # releaseMouse() is a no-op unless btn actually holds the grab, so this
    # is safe even when the grab landed elsewhere.
    btn.releaseMouse()
    btn.setDown(False)


def tool_icon(kind: ToolType, size: int = 24, *, dark: bool = False) -> QIcon:
    pix = blank_pixmap(size)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    if dark:
        ink_primary = QColor("#e8e5dc")
        ink_accent = QColor(accent("border"))
        text_ink = QColor("#f3efe7")
        eraser_edge = QColor("#8f8d83")
        eraser_fill = QColor("#bdbbb0")
        eraser_band = QColor("#8f8d83")
    else:
        ink_primary = QColor("#3d3929")
        ink_accent = QColor(accent("border"))
        text_ink = QColor("#23211d")
        eraser_edge = QColor("#857f74")
        eraser_fill = QColor("#f1ede2")
        eraser_band = QColor("#d8d3c6")

    if kind == ToolType.PEN:
        painter.setPen(
            QPen(ink_primary, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        )
        painter.drawLine(5, 19, 19, 5)
        painter.setPen(QPen(ink_accent, 2.0))
        painter.drawLine(6, 18, 18, 6)
    elif kind == ToolType.HIGHLIGHTER:
        painter.setPen(QPen(QColor("#92400e"), 2.0))
        painter.setBrush(QColor("#facc15"))
        painter.drawRoundedRect(5, 7, 14, 10, 2, 2)
        painter.setPen(QPen(QColor("#f59e0b"), 2.0))
        painter.drawLine(5, 17, 19, 17)
    elif kind == ToolType.ERASER:
        painter.setPen(QPen(eraser_edge, 1.6))
        painter.setBrush(eraser_fill)
        painter.drawRoundedRect(6, 8, 12, 10, 3, 3)
        painter.setBrush(eraser_band)
        painter.drawRect(12, 8, 6, 10)
    elif kind == ToolType.SELECT:
        painter.setPen(QPen(ink_accent, 1.6, Qt.PenStyle.DashLine))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(5, 5, 14, 14)
    elif kind == ToolType.TEXT:
        painter.setPen(QPen(text_ink, 2.2))
        path = QPainterPath()
        path.moveTo(6, 7)
        path.lineTo(18, 7)
        path.moveTo(12, 7)
        path.lineTo(12, 19)
        painter.drawPath(path)
    elif kind == ToolType.RULER:
        painter.setPen(QPen(ink_primary, 1.8))
        painter.drawRect(4, 8, 16, 8)
        # Tick marks
        for i in range(5):
            x = 6 + i * 3
            painter.drawLine(x, 8, x, 11)
    elif kind == ToolType.LASER:
        # Glowing dot with a comet tail; laser-red in both themes.
        laser = QColor("#e8503a")
        halo = QColor(232, 80, 58, 70)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(QPointF(16.0, 8.0), 6.0, 6.0)
        painter.setBrush(laser)
        painter.drawEllipse(QPointF(16.0, 8.0), 3.0, 3.0)
        tail = QPen(laser, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(tail)
        path = QPainterPath()
        path.moveTo(13.0, 11.0)
        path.cubicTo(9.0, 15.0, 9.0, 15.0, 5.0, 17.0)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

    painter.end()
    return QIcon(pix)


def _fullscreen_icon(active: bool, size: int = 22, *, dark: bool = False) -> QIcon:
    """Corner-bracket glyph: arms hug the corners to enter, point outward to exit."""
    pix = blank_pixmap(size)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    color = QColor("#b7b5a9") if dark else QColor("#83827d")
    painter.setPen(
        QPen(
            color,
            1.8,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
    )
    arm = 5.0

    def bracket(vx: float, vy: float, sx: float, sy: float) -> None:
        painter.drawLine(QPointF(vx, vy), QPointF(vx + sx * arm, vy))
        painter.drawLine(QPointF(vx, vy), QPointF(vx, vy + sy * arm))

    if active:
        c, g = size / 2.0, 2.5
        bracket(c - g, c - g, -1, -1)
        bracket(c + g, c - g, +1, -1)
        bracket(c - g, c + g, -1, +1)
        bracket(c + g, c + g, +1, +1)
    else:
        m = 4.0
        bracket(m, m, +1, +1)
        bracket(size - m, m, -1, +1)
        bracket(m, size - m, +1, -1)
        bracket(size - m, size - m, -1, -1)

    painter.end()
    return QIcon(pix)


class _ChevronComboBox(QComboBox):
    """Combo box with a theme-controlled chevron and a glass dropdown.

    The native ``QComboBoxPrivateContainer`` popup overlays the box itself
    (and grows upward when the current item is far down the list), which reads
    as a floating patch rather than a dropdown. We never show it: the popup is
    a :class:`GlassMenu` opened below the box, so combos share the exact look
    and behavior of every other toolbar dropdown.

    An item carrying :data:`MENU_LABEL_ROLE` spells itself out in that dropdown
    while the box keeps its short text — how a two-letter language code can
    stay two letters on a toolbar that has no room to grow.
    """

    MENU_LABEL_ROLE = Qt.ItemDataRole.UserRole + 1

    def __init__(self, parent=None):
        super().__init__(parent)
        self._chevron_color = QColor("#83827d")
        self._menu: GlassMenu | None = None

    def set_chevron_color(self, color: str) -> None:
        new_color = QColor(color)
        if not new_color.isValid() or new_color == self._chevron_color:
            return
        self._chevron_color = new_color
        self.update()

    def showPopup(self) -> None:
        # The click that dismisses an open menu also reaches the combo; without
        # this guard it would immediately pop the menu back open.
        if self._menu is not None and not is_deleted(self._menu):
            return
        menu = GlassMenu(self)
        for i in range(self.count()):
            label = self.itemData(i, self.MENU_LABEL_ROLE)
            if not isinstance(label, str):
                label = self.itemText(i)
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(i == self.currentIndex())
            action.triggered.connect(
                lambda checked, index=i: self.setCurrentIndex(index)
            )
        menu.setMinimumWidth(self.width() + 2 * SHADOW_PAD)
        menu.aboutToHide.connect(menu.deleteLater)
        self._menu = menu
        popup_below(menu, self)

    def hidePopup(self) -> None:
        if self._menu is not None and not is_deleted(self._menu):
            self._menu.close()
        super().hidePopup()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        arrow_rect = self.style().subControlRect(
            QStyle.ComplexControl.CC_ComboBox,
            option,
            QStyle.SubControl.SC_ComboBoxArrow,
            self,
        )
        if not arrow_rect.isValid() or arrow_rect.width() <= 0:
            return

        center = arrow_rect.center()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(
            self._chevron_color,
            1.8,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
        painter.setPen(pen)
        size = 4
        painter.drawLine(center.x() - size, center.y() - 2, center.x(), center.y() + 2)
        painter.drawLine(center.x(), center.y() + 2, center.x() + size, center.y() - 2)
        painter.end()


class _MenuChevronToolButton(QToolButton):
    """Tool button with a theme-controlled menu chevron."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._chevron_color = QColor("#83827d")

    def set_chevron_color(self, color: str) -> None:
        new_color = QColor(color)
        if not new_color.isValid() or new_color == self._chevron_color:
            return
        self._chevron_color = new_color
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self.menu() is None or not bool(self.property("hasDropMenu")):
            return

        is_instant = self.popupMode() == QToolButton.ToolButtonPopupMode.InstantPopup
        if (
            not is_instant
            and self.popupMode() != QToolButton.ToolButtonPopupMode.MenuButtonPopup
        ):
            return

        # Swatch buttons (color pickers): pin the chevron to the far right
        # so it doesn't overlap the coloured square.
        if self.property("swatchButton"):
            cx = self.width() - 10
            cy = self.height() // 2
        else:
            option = QStyleOptionToolButton()
            self.initStyleOption(option)
            menu_rect = self.style().subControlRect(
                QStyle.ComplexControl.CC_ToolButton,
                option,
                QStyle.SubControl.SC_ToolButtonMenu,
                self,
            )
            if not menu_rect.isValid() or menu_rect.width() <= 0:
                menu_rect = self.rect().adjusted(self.width() - 16, 0, 0, 0)
            center = menu_rect.center()
            cx, cy = center.x(), center.y()

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(
            self._chevron_color,
            1.8,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
        painter.setPen(pen)
        size = 4 if self.property("swatchButton") else 3
        painter.drawLine(cx - size, cy - 1, cx, cy + 2)
        painter.drawLine(cx, cy + 2, cx + size, cy - 1)
        painter.end()


class _SaveStatusIndicator(QWidget):
    """A small, translucent dot that flags whether changes are unsaved.

    Warm red while there are unsaved edits, soft green once everything is on
    disk — sits beside the settings button so the status is glanceable.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(18, 36)
        self._unsaved = False
        self.setToolTip("All changes saved")

    def set_unsaved(self, unsaved: bool) -> None:
        if self._unsaved == unsaved:
            return
        self._unsaved = unsaved
        self.setToolTip("Unsaved changes" if unsaved else "All changes saved")
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self._unsaved:
            color = QColor("#d97757")  # warm red, clearly visible
            color.setAlpha(205)
        else:
            color = QColor("#7faa7f")  # muted green, intentionally faint
            color.setAlpha(95)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        size = 10
        x = (self.width() - size) / 2.0
        y = (self.height() - size) / 2.0
        painter.drawRoundedRect(QRectF(x, y, size, size), 2.5, 2.5)
        painter.end()


class _SettingsButton(QToolButton):
    """The burger button, wearing a dot when an update is waiting.

    The mark rides the button rather than sitting beside it: the bar already
    gives up widgets to the responsive collapse when the window is narrow, and
    a notice that can be collapsed away is not a notice. Settings is also where
    the update actually lives, so the dot points at its own door.
    """

    DOT = 7
    INSET = 5

    def __init__(self, parent=None):
        super().__init__(parent)
        self._update_available = False

    def set_update_available(self, available: bool) -> None:
        if self._update_available == available:
            return
        self._update_available = available
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not self._update_available:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(accent("border")))
        x = self.width() - self.DOT - self.INSET
        painter.drawEllipse(QRectF(x, float(self.INSET), self.DOT, self.DOT))
        painter.end()


# Steps listed under ↶ / ↷; the stack keeps up to 200 per page.
_HISTORY_MENU_ROWS = 15

# ── Rearranging the tool row ─────────────────────────────────────────
#
# Which tools the bar offers is the app's business; the order they sit in is
# the user's. Press and hold an icon and the row becomes rearrangeable: the
# held one follows the pointer and the rest get out of its way.
#
# They are pulled aside by a spring rather than an easing curve, because the
# two feel different. A curve moves every icon for the same length of time
# whatever happened to it; a spring gives each one momentum, so the icon that
# was shoved furthest overshoots, swings back and takes longest to settle,
# and the row reads as a row of objects being pushed around rather than a set
# of widgets being animated.

_DEFAULT_TOOL_ORDER = [
    ToolType.PEN,
    ToolType.HIGHLIGHTER,
    ToolType.ERASER,
    ToolType.SELECT,
    ToolType.TEXT,
    ToolType.LASER,
]


def sanitise_tool_order(names: list[str]) -> list[ToolType]:
    """Stored names to tools: unknown ones dropped, missing ones appended.

    A tool added in a later version has to appear for someone who saved an
    order before it existed, and one taken away must not strand the rest — so
    what is stored stays a preference, never the list of what tools there are.
    """
    by_name = {tool.name: tool for tool in _DEFAULT_TOOL_ORDER}
    order: list[ToolType] = []
    for name in names:
        tool = by_name.get(name.strip())
        if tool is not None and tool not in order:
            order.append(tool)
    order.extend(tool for tool in _DEFAULT_TOOL_ORDER if tool not in order)
    return order


def saved_tool_order() -> list[ToolType]:
    """The tool row's order as the user last left it."""
    return sanitise_tool_order(str(get_pref("tool_order")).split(","))


class _ToolArranger(QObject):
    """Press and hold a tool icon to drag it somewhere else in the row.

    The row is a QHBoxLayout, so the real order only changes on release. While
    the drag is live every icon is moved by hand, and each is pulled towards
    its slot by a spring integrated here rather than by QPropertyAnimation —
    a spring can be retargeted mid-flight without restarting, which is exactly
    what happens when the held icon crosses another one.
    """

    HOLD_MS = 280  # long enough that an ordinary click never arms it
    DWELL_PX = 8.0  # a stylus never holds perfectly still
    LIFT_PX = 6.0  # how far the held icon rises out of the row

    _TICK_MS = 16
    _DT = 1.0 / 60.0
    _STIFFNESS = 260.0
    # Under critical damping (2*sqrt(stiffness) ~= 32), so it overshoots a
    # little and settles — the wobble is the point.
    _DAMPING = 22.0
    _AT_REST = 0.35  # px, and px/s: below both, the spring has arrived

    def __init__(self, bar: "ToolBar") -> None:
        super().__init__(bar)
        self._bar = bar
        self._press_tool: ToolType | None = None
        self._press_pos = QPoint()
        self._dragging: ToolType | None = None
        self._dropped: ToolType | None = None
        self._order: list[ToolType] = []
        self._slot_x: dict[ToolType, float] = {}
        self._springs: dict[ToolType, list[float]] = {}
        self._lift = [0.0, 0.0]
        self._grab_dx = 0.0
        self._drag_x = 0.0
        self._home_y = 0
        self._row_start = 0.0

        self._arm = QTimer(self)
        self._arm.setSingleShot(True)
        self._arm.timeout.connect(self._begin)
        self._ticker = QTimer(self)
        self._ticker.setInterval(self._TICK_MS)
        self._ticker.timeout.connect(self._step)

    def watch(self, button: QToolButton) -> None:
        button.installEventFilter(self)

    # ── telling a click from a drag ──────────────────────────────────
    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt override)
        etype = event.type()
        if etype == QEvent.Type.MouseButtonPress:
            self._on_press(obj, event)
        elif etype == QEvent.Type.MouseMove:
            return self._on_move(event)
        elif etype == QEvent.Type.MouseButtonRelease:
            return self._on_release()
        return False

    def _on_press(self, button: QToolButton, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._dragging is not None:
            return
        tool = button.property("tool_type")
        if tool is None:
            return
        # A press on the chevron belongs to that button's menu, which takes the
        # mouse on press — arming there would strand a drag with no pointer.
        position = event.position().toPoint()
        if button.menu() is not None and position.x() >= button.width() - 18:
            return
        self._press_tool = tool
        self._press_pos = position
        self._arm.start(self.HOLD_MS)

    def _on_move(self, event) -> bool:
        if self._dragging is None:
            if self._arm.isActive():
                moved = (event.position().toPoint() - self._press_pos).manhattanLength()
                if moved > self.DWELL_PX:
                    self._arm.stop()  # a swipe at the bar, not a rearrangement
            return False
        group = self._bar.tools_row()
        local = group.mapFromGlobal(event.globalPosition().toPoint())
        self._drag_x = float(local.x()) - self._grab_dx
        self._reorder_under_pointer()
        return True

    def _begin(self) -> None:
        tool = self._press_tool
        button = self._bar.tool_button(tool) if tool is not None else None
        if button is None or not (
            QApplication.mouseButtons() & Qt.MouseButton.LeftButton
        ):
            return  # the press has already gone elsewhere — a menu, a release
        self._dragging = tool
        self._dropped = None
        self._order = self._bar.tool_order()
        self._home_y = button.y()
        first = self._bar.tool_button(self._order[0])
        self._row_start = float(first.x()) if first is not None else 0.0
        self._springs = {t: [0.0, 0.0] for t in self._order}
        self._lift = [0.0, 0.0]
        self._grab_dx = float(self._press_pos.x())
        self._drag_x = float(button.x())
        self._rebuild_slots()
        button.raise_()
        button.setCursor(Qt.CursorShape.ClosedHandCursor)
        self._ticker.start()

    # ── the row itself ───────────────────────────────────────────────
    def _rebuild_slots(self) -> None:
        """Re-space the row for the current order, without anything jumping.

        A spring's position is an offset from its slot, so a slot that moves
        has to hand the same screen position back: the offset is re-based
        against the new slot, and the spring pulls it from there.
        """
        spacing = self._bar.tools_spacing()
        previous = dict(self._slot_x)
        x = self._row_start
        for tool in self._order:
            button = self._bar.tool_button(tool)
            if button is None:
                continue
            self._slot_x[tool] = x
            x += button.width() + spacing
        for tool, slot in self._slot_x.items():
            spring = self._springs.get(tool)
            if spring is not None:
                spring[0] += previous.get(tool, slot) - slot

    def _reorder_under_pointer(self) -> None:
        tool = self._dragging
        button = self._bar.tool_button(tool)
        if tool is None or button is None:
            return
        centre = self._drag_x + button.width() / 2.0
        centres = []
        for other in self._order:
            slot_button = self._bar.tool_button(other)
            width = slot_button.width() if slot_button is not None else 0
            centres.append(self._slot_x[other] + width / 2.0)
        target = min(range(len(centres)), key=lambda i: abs(centres[i] - centre))
        current = self._order.index(tool)
        if target == current:
            return
        self._order.insert(target, self._order.pop(current))
        self._rebuild_slots()

    def _step(self) -> None:
        lifted = self._dragging or self._dropped
        lift_target = -self.LIFT_PX if self._dragging is not None else 0.0
        pos, vel = self._lift
        vel += (-self._STIFFNESS * (pos - lift_target) - self._DAMPING * vel) * self._DT
        pos += vel * self._DT
        self._lift = [pos, vel]

        moving = self._dragging is not None or abs(pos - lift_target) > self._AT_REST
        for tool, spring in self._springs.items():
            button = self._bar.tool_button(tool)
            if button is None:
                continue
            y = self._home_y + (pos if tool is lifted else 0.0)
            if tool is self._dragging:
                button.move(round(self._drag_x), round(y))
                continue
            offset, velocity = spring
            velocity += (-self._STIFFNESS * offset - self._DAMPING * velocity) * self._DT
            offset += velocity * self._DT
            spring[0], spring[1] = offset, velocity
            if abs(offset) > self._AT_REST or abs(velocity) > self._AT_REST:
                moving = True
            button.move(round(self._slot_x[tool] + offset), round(y))

        self._bar.sync_tool_pill()
        if not moving:
            self._settle()

    def _settle(self) -> None:
        self._ticker.stop()
        self._dropped = None
        self._lift = [0.0, 0.0]
        for tool, slot in self._slot_x.items():
            button = self._bar.tool_button(tool)
            if button is not None:
                button.move(round(slot), self._home_y)
        self._springs = {}
        self._bar.sync_tool_pill()

    def _on_release(self) -> bool:
        self._arm.stop()
        self._press_tool = None
        tool = self._dragging
        if tool is None:
            return False  # an ordinary click: let it pick the tool
        button = self._bar.tool_button(tool)
        # Where everything looks like it is right now, before the layout has
        # its say — the row settles from there rather than snapping first.
        visual = {t: float(self._bar.tool_button(t).x()) for t in self._order}
        visual[tool] = self._drag_x
        reordered = self._order != self._bar.tool_order()
        self._dragging = None
        self._dropped = tool
        if button is not None:
            button.unsetCursor()

        if reordered:
            self._bar.apply_tool_order(self._order)
        for t in self._order:
            moved = self._bar.tool_button(t)
            if moved is None:
                continue
            slot = float(moved.x())
            self._slot_x[t] = slot
            self._springs.setdefault(t, [0.0, 0.0])[0] = visual[t] - slot
        if not self._ticker.isActive():
            self._ticker.start()

        if not reordered:
            # Held, then put back where it was. Nothing was rearranged, so the
            # press was a slow click and still deserves to pick the tool.
            return False
        if button is not None:
            # The release is being swallowed, so nothing else will lift it.
            button.setDown(False)
        return True  # a drag is not a click


class ToolBar(QWidget):
    tool_changed = Signal(ToolType)
    color_changed = Signal(str)
    # The pen colour should track the light/dark theme again (adaptive ink).
    color_auto_requested = Signal()
    width_changed = Signal(float)
    pen_style_changed = Signal(str)
    select_style_changed = Signal(str)
    highlighter_mode_changed = Signal(str)
    undo_requested = Signal()
    redo_requested = Signal()
    # Several steps at once, picked from the history under ↶ / ↷.
    undo_steps_requested = Signal(int)
    redo_steps_requested = Signal(int)

    text_style_changed = Signal(bool, bool, bool)
    text_color_changed = Signal(str)
    text_size_changed = Signal(int)
    # The window owns the prompt (it has the glass dialog host) and answers by
    # calling set_text_size + emitting the size back through text_size_changed.
    text_size_custom_requested = Signal()
    # The size of the text boxes the select tool is holding — not the size
    # new text is typed at, which is text_size_changed.
    selection_text_size_changed = Signal(int)
    selection_text_size_custom_requested = Signal()

    page_layout_changed = Signal(PageLayout)
    ruler_style_changed = Signal(RulerStyle)
    background_style_changed = Signal(BackgroundStyle)
    custom_background_requested = Signal()
    image_insert_requested = Signal()
    pdf_insert_requested = Signal()
    settings_requested = Signal()
    studio_requested = Signal()
    fullscreen_toggle_requested = Signal()

    # Six rungs, not every whole number: a footnote, three body sizes and two
    # headings is the whole of what gets picked, and "Custom size…" takes the
    # rest. It has to contain the default text size, or a fresh install opens
    # reading "Custom size… (16)" for a size nobody chose.
    TEXT_SIZE_PRESETS = [10, 12, 14, 16, 24, 32]
    TEXT_SIZE_MIN = 4
    TEXT_SIZE_MAX = 200

    COLOR_CHOICES = [
        ("Black", "#000000"),
        ("White", "#ffffff"),
        ("Red", "#ff0000"),
        ("Blue", "#0066ff"),
        ("Green", "#00aa44"),
        ("Orange", "#ff8800"),
        ("Purple", "#9933cc"),
        ("Yellow", "#ffdd00"),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self._current_color = "#000000"
        self._color_is_auto = True
        self._current_text_color = THEME_INK
        self._theme_text_ink = "#000000"
        self._current_width = 2.5
        self._active_tool = ToolType.PEN
        self._icons_dark = False
        self._icons_accent = ""
        # Only the pen carries a dash style; a dashed highlighter reads as a
        # mistake rather than a mark-up, so that tool is solid, full stop.
        self._line_styles: dict[ToolType, str] = {ToolType.PEN: "solid"}
        self._select_style = "lasso"
        self._highlighter_mode = "freehand"
        self._highlighter_mode_actions: dict[str, QAction] = {}
        # What the select tool is holding: (strokes, text boxes). The bar shows
        # the controls that restyle them.
        self._selection_kinds = (False, False)
        self._tool_buttons: dict[ToolType, QToolButton] = {}
        self._menu_tool_buttons: list[_MenuChevronToolButton] = []
        self._line_style_actions: dict[ToolType, dict[str, QAction]] = {}
        self._select_style_actions: dict[str, QAction] = {}
        self._text_size = 14
        self._text_size_actions: dict[int, QAction] = {}
        self._custom_text_size_action: QAction | None = None
        self._text_size_button: QToolButton | None = None
        self._spell_check_enabled = False
        self._spell_language = resolve_language(get_pref("spell_language"))
        self._fullscreen_active = False
        self.scene: CanvasScene | None = None  # set by the window once it has one
        self._current_ruler_style = RulerStyle.FLAT
        self._island_tint = QColor(250, 249, 245)
        self._island_dark = False
        self._collapsed: list[str] = []
        self._emptied_groups: list[QWidget] = []
        self._collapsing = False
        self._measuring = False
        self._collapsed_floor = 0
        self._build_ui()
        self._collapsed_floor = self._measure_collapsed_floor()

    # The bar floats: it paints its own rounded island, and these margins are
    # the room the shadow falls into. The sides stay at 10px because the bar's
    # minimum width is already wider than the default window — widening it
    # further would start a Wayland resize-fight (see toolbar width notes).
    ISLAND_INSET = (4, 4, 4, 10)  # left, top, right, bottom

    def _build_ui(self) -> None:
        self.setObjectName("topToolbar")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 16)
        layout.setSpacing(8)
        # A box layout otherwise stamps its own minimum straight onto the
        # widget, which would win over minimumSizeHint() and re-impose the
        # uncollapsed width on the window.
        layout.setSizeConstraint(QHBoxLayout.SizeConstraint.SetNoConstraint)

        self._tool_group = QButtonGroup(self)
        self._tool_group.setExclusive(True)

        # What the row is made of. The order it is built in is the user's —
        # see _ToolArranger — so this is a lookup, not a sequence.
        tool_defs: dict[ToolType, tuple[str, str]] = {
            ToolType.PEN: ("Pen", "Ctrl+Shift+1"),
            ToolType.HIGHLIGHTER: ("Highlighter", "Ctrl+Shift+2"),
            ToolType.ERASER: ("Eraser", "Ctrl+Shift+3"),
            ToolType.SELECT: ("Select", "Ctrl+Shift+4"),
            ToolType.TEXT: ("Text", "Ctrl+Shift+5"),
            ToolType.LASER: ("Laser pointer", "Ctrl+Shift+6"),
        }
        self._tool_order = saved_tool_order()
        tools_group = self._create_group(layout)
        self._tools_layout = tools_group
        self._arranger = _ToolArranger(self)

        for ttype in self._tool_order:
            tooltip, shortcut = tool_defs[ttype]
            has_menu = ttype in {
                ToolType.PEN,
                ToolType.HIGHLIGHTER,
                ToolType.SELECT,
                ToolType.TEXT,
            }
            button_cls = _MenuChevronToolButton if has_menu else QToolButton
            btn = button_cls()
            btn.setIcon(tool_icon(ttype, dark=self._icons_dark))
            btn.setIconSize(QSize(22, 22))
            btn.setToolTip(f"{tooltip} tool ({shortcut})")
            btn.setCheckable(True)
            btn.setFixedSize(46 if has_menu else 38, 38)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("tool_type", ttype)
            btn.setProperty("isToolButton", True)
            btn.setProperty("toolActive", False)
            if ttype == ToolType.PEN:
                btn.setObjectName("toolButtonPen")
            elif ttype == ToolType.SELECT:
                btn.setObjectName("toolButtonSelect")
            self._tool_group.addButton(btn)
            tools_group.addWidget(btn)
            self._tool_buttons[ttype] = btn
            self._arranger.watch(btn)
            btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            btn.customContextMenuRequested.connect(
                lambda pos, b=btn: self._show_tool_row_menu(b, pos)
            )

            if ttype == ToolType.PEN:
                self._attach_line_style_menu(btn, ttype)
            elif ttype == ToolType.HIGHLIGHTER:
                self._attach_highlighter_mode_menu(btn)
            elif ttype == ToolType.SELECT:
                self._attach_select_style_menu(btn)
            elif ttype == ToolType.TEXT:
                self._attach_text_size_menu(btn)

            if ttype == ToolType.PEN:
                btn.setChecked(True)

        self._tools_group_widget = tools_group.parentWidget()

        # The active tool is drawn by a pill that slides across the tool group.
        self._tool_pill = SlidingPill(
            tools_group.parentWidget(), self._active_tool_rect, radius=15.0
        )

        self._tool_group.buttonClicked.connect(self._on_tool_clicked)

        colors_group = self._create_group(layout)
        self._color_group_widget = colors_group.parent()

        # A single swatch button reflecting the current colour; the presets and
        # custom picker live in its popup so the toolbar stays uncluttered.
        self._color_btn = _MenuChevronToolButton()
        self._color_btn.setObjectName("colorSwatchBtn")
        self._color_btn.setFixedSize(72, 34)
        self._color_btn.setIconSize(QSize(22, 22))
        self._color_btn.setToolTip("Stroke colour")
        self._color_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._color_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._color_btn.setProperty("hasDropMenu", "true")
        self._color_btn.setProperty("swatchButton", True)
        self._menu_tool_buttons.append(self._color_btn)
        self._build_color_menu()
        colors_group.addWidget(self._color_btn)
        self._update_color_swatch()

        stroke_group = self._create_group(layout)
        # Store reference to stroke group container widget
        self._stroke_group_widget = stroke_group.parent()

        self._width_title = QLabel("Width")
        stroke_group.addWidget(self._width_title)
        self._width_slider = GlassSlider(Qt.Orientation.Horizontal)
        self._width_slider.setRange(1, 30)
        self._width_slider.setValue(int(self._current_width * 2))
        self._width_slider.setFixedWidth(110)
        self._width_slider.valueChanged.connect(self._on_width_changed)
        stroke_group.addWidget(self._width_slider)
        self._width_label = QLabel(f"{self._current_width:.1f}")
        self._width_label.setFixedWidth(34)
        stroke_group.addWidget(self._width_label)

        text_group = self._create_group(layout)
        # Store reference to the text group container widget
        self._text_group_widget = text_group.parent()

        self._bold_btn = QToolButton()
        self._bold_btn.setText("B")
        self._bold_btn.setCheckable(True)
        self._bold_btn.setToolTip("Bold")
        self._bold_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._bold_btn.clicked.connect(self._emit_text_style)
        text_group.addWidget(self._bold_btn)

        self._italic_btn = QToolButton()
        self._italic_btn.setText("I")
        self._italic_btn.setCheckable(True)
        self._italic_btn.setToolTip("Italic")
        self._italic_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._italic_btn.clicked.connect(self._emit_text_style)
        text_group.addWidget(self._italic_btn)

        self._underline_btn = QToolButton()
        self._underline_btn.setText("U")
        self._underline_btn.setCheckable(True)
        self._underline_btn.setToolTip("Underline")
        self._underline_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._underline_btn.clicked.connect(self._emit_text_style)
        text_group.addWidget(self._underline_btn)

        self._text_color_btn = _MenuChevronToolButton()
        self._text_color_btn.setObjectName("textColorBtn")
        self._text_color_btn.setFixedSize(72, 34)
        self._text_color_btn.setIconSize(QSize(22, 22))
        self._text_color_btn.setToolTip("Text color")
        self._text_color_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._text_color_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._text_color_btn.setProperty("hasDropMenu", "true")
        self._text_color_btn.setProperty("swatchButton", True)
        self._menu_tool_buttons.append(self._text_color_btn)
        self._build_text_color_menu()
        text_group.addWidget(self._text_color_btn)
        self._update_text_color_swatch()

        # Only while the select tool holds text boxes: typing picks its size
        # from the text tool's own menu.
        self._selection_size_btn = _MenuChevronToolButton()
        self._selection_size_btn.setObjectName("selectionSizeBtn")
        self._selection_size_btn.setFixedSize(72, 34)
        self._selection_size_btn.setToolTip("Text size")
        self._selection_size_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._selection_size_btn.setPopupMode(
            QToolButton.ToolButtonPopupMode.InstantPopup
        )
        self._selection_size_btn.setProperty("hasDropMenu", "true")
        self._selection_size_btn.setProperty("swatchButton", True)
        self._menu_tool_buttons.append(self._selection_size_btn)
        size_menu = GlassMenu(self._selection_size_btn)
        for size in self.TEXT_SIZE_PRESETS:
            size_menu.addAction(
                str(size), lambda s=size: self.selection_text_size_changed.emit(s)
            )
        size_menu.addSeparator()
        size_menu.addAction(
            "Custom size…", self.selection_text_size_custom_requested.emit
        )
        self._selection_size_btn.setMenu(size_menu)
        text_group.addWidget(self._selection_size_btn)

        # Spell-check controls (separator + toggle + language dropdown)
        spell_group = self._create_group(layout)
        # Store reference to the spell group container widget
        self._spell_group_widget = spell_group.parent()

        self._spell_check_btn = QToolButton()
        self._spell_check_btn.setText("ABC✓")
        self._spell_check_btn.setCheckable(True)
        self._spell_check_btn.setFixedWidth(50)
        self._spell_check_btn.setToolTip("Enable/disable spell-checking")
        self._spell_check_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._spell_check_btn.clicked.connect(self._on_spell_check_toggled)
        spell_group.addWidget(self._spell_check_btn)

        self._spell_language_combo = _ChevronComboBox()
        self._spell_language_combo.setObjectName("spellLanguageCombo")
        for index, (code, name) in enumerate(available_languages()):
            self._spell_language_combo.addItem(code.upper(), code)
            self._spell_language_combo.setItemData(
                index, name, _ChevronComboBox.MENU_LABEL_ROLE
            )
        self._spell_language_combo.setCurrentIndex(
            max(0, self._spell_language_combo.findData(self._spell_language))
        )
        self._spell_language_combo.setMinimumContentsLength(2)
        self._spell_language_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._spell_language_combo.setMinimumWidth(62)
        self._spell_language_combo.setToolTip("Spell-check language")
        self._spell_language_combo.currentIndexChanged.connect(
            self._on_spell_language_changed
        )
        spell_group.addWidget(self._spell_language_combo)

        page_group = self._create_group(layout)

        # Paper size sits beside the background picker because they are the same
        # kind of thing — the two properties of the page you are looking at.
        self._page_format_combo = _ChevronComboBox()
        self._page_format_combo.setObjectName("pageFormatCombo")
        for label, layout_value in PAGE_LAYOUT_CHOICES:
            self._page_format_combo.addItem(label, layout_value)
        self._page_format_combo.setToolTip("Paper size and scrolling for this page")
        self._page_format_combo.currentIndexChanged.connect(
            self._on_page_format_changed
        )
        page_group.addWidget(self._page_format_combo)

        self._background_combo = _ChevronComboBox()
        self._background_combo.setObjectName("backgroundCombo")
        self._background_combo.addItem("Dot Grid", BackgroundStyle.DOT_GRID)
        self._background_combo.addItem("Grid", BackgroundStyle.GRID)
        self._background_combo.addItem("Lines", BackgroundStyle.LINED)
        self._background_combo.addItem("Cornell", BackgroundStyle.CORNELL)
        self._background_combo.addItem("Music Lines", BackgroundStyle.MUSIC_LINES)
        self._background_combo.addItem("Blank", BackgroundStyle.BLANK)
        self._background_combo.addItem("Custom", BackgroundStyle.CUSTOM)
        self._background_combo.currentIndexChanged.connect(self._on_background_changed)
        page_group.addWidget(self._background_combo)

        self._insert_image_btn = QToolButton()
        self._insert_image_btn.setText("Img")
        self._insert_image_btn.setToolTip("Insert image")
        self._insert_image_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._insert_image_btn.clicked.connect(self.image_insert_requested.emit)
        page_group.addWidget(self._insert_image_btn)

        self._insert_pdf_btn = QToolButton()
        self._insert_pdf_btn.setText("PDF")
        self._insert_pdf_btn.setToolTip("Insert PDF")
        self._insert_pdf_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._insert_pdf_btn.clicked.connect(self.pdf_insert_requested.emit)
        page_group.addWidget(self._insert_pdf_btn)

        self._undo_btn = QToolButton()
        self._undo_btn.setText("↶")
        self._undo_btn.setToolTip("Undo (Ctrl+Z)")
        self._undo_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._undo_btn.clicked.connect(self.undo_requested.emit)
        page_group.addWidget(self._undo_btn)

        self._redo_btn = QToolButton()
        self._redo_btn.setText("↷")
        self._redo_btn.setToolTip("Redo (Ctrl+Shift+Z)")
        self._redo_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._redo_btn.clicked.connect(self.redo_requested.emit)
        page_group.addWidget(self._redo_btn)
        self._history_labels: dict[str, list[str]] = {"undo": [], "redo": []}
        self._attach_history_menu(self._undo_btn, "undo", self.undo_steps_requested)
        self._attach_history_menu(self._redo_btn, "redo", self.redo_steps_requested)

        self._ruler_style_btn = _MenuChevronToolButton()
        self._ruler_style_btn.setIcon(tool_icon(ToolType.RULER, dark=self._icons_dark))
        self._ruler_style_btn.setIconSize(QSize(22, 22))
        self._ruler_style_btn.setFixedSize(46, 38)
        self._ruler_style_btn.setToolTip("Ruler Style")
        self._ruler_style_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._ruler_style_btn.setPopupMode(
            QToolButton.ToolButtonPopupMode.MenuButtonPopup
        )
        self._ruler_style_btn.setCheckable(True)
        self._ruler_style_btn.setProperty("hasDropMenu", "true")
        # Not an isToolButton: it sits outside the tool group, so no pill slides
        # under it and it has to draw its own checked background.
        self._ruler_style_btn.clicked.connect(self._on_ruler_btn_clicked)
        self._menu_tool_buttons.append(self._ruler_style_btn)
        page_group.addWidget(self._ruler_style_btn)

        self._ruler_style_actions: dict[RulerStyle, QAction] = {}
        ruler_menu = GlassMenu(self._ruler_style_btn)
        ruler_group = QActionGroup(ruler_menu)
        ruler_group.setExclusive(True)

        for label, style in [
            ("Flat", RulerStyle.FLAT),
            ("Protractor", RulerStyle.PROTRACTOR),
            ("Triangle", RulerStyle.TRIANGLE),
        ]:
            action = QAction(label, ruler_menu)
            action.setCheckable(True)
            action.triggered.connect(
                lambda checked, s=style: self._on_ruler_style_menu_triggered(s)
            )
            if style == RulerStyle.FLAT:
                action.setChecked(True)
            ruler_group.addAction(action)
            ruler_menu.addAction(action)
            self._ruler_style_actions[style] = action

        self._ruler_style_btn.setMenu(ruler_menu)

        layout.addStretch()

        self._zoom_label = QLabel("100%")
        self._zoom_label.setObjectName("zoomLabel")
        self._zoom_label.setFixedWidth(56)
        self._zoom_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        layout.addWidget(self._zoom_label)

        self._save_indicator = _SaveStatusIndicator()
        layout.addWidget(self._save_indicator)

        # Appears only when the bar is too narrow to show everything; holds
        # whatever the collapse dropped (see _apply_responsive_collapse).
        self._overflow_btn = QToolButton()
        self._overflow_btn.setObjectName("overflowBtn")
        self._overflow_btn.setText("⋯")
        self._overflow_btn.setToolTip("More tools")
        self._overflow_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._overflow_btn.setFixedSize(36, 36)
        self._overflow_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._overflow_menu = GlassMenu(self._overflow_btn)
        self._overflow_menu.aboutToShow.connect(self._build_overflow_menu)
        self._overflow_btn.setMenu(self._overflow_menu)
        self._overflow_btn.hide()
        layout.addWidget(self._overflow_btn)

        # The AI Studio's door; only there while the Studio is switched on.
        self._studio_btn = QToolButton()
        self._studio_btn.setObjectName("studioBtn")
        self._studio_btn.setText("✦")
        self._studio_btn.setToolTip("AI Studio (Ctrl+J)")
        self._studio_btn.setCheckable(True)
        self._studio_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._studio_btn.setFixedSize(34, 36)
        self._studio_btn.clicked.connect(self.studio_requested.emit)
        self._studio_btn.hide()
        layout.addWidget(self._studio_btn)

        self._fullscreen_btn = QToolButton()
        self._fullscreen_btn.setObjectName("fullscreenBtn")
        self._fullscreen_btn.setIcon(_fullscreen_icon(False, dark=self._icons_dark))
        self._fullscreen_btn.setIconSize(QSize(20, 20))
        self._fullscreen_btn.setToolTip("Fullscreen (F11)")
        self._fullscreen_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._fullscreen_btn.setFixedSize(34, 36)
        self._fullscreen_btn.clicked.connect(self.fullscreen_toggle_requested.emit)
        layout.addWidget(self._fullscreen_btn)

        self._settings_btn = _SettingsButton()
        self._settings_btn.setText("☰")
        self._settings_btn.setToolTip("Settings")
        self._settings_btn.setObjectName("settingsBtn")
        self._settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._settings_btn.clicked.connect(self.settings_requested.emit)
        self._settings_btn.setFixedSize(36, 36)
        layout.addWidget(self._settings_btn)
        self.sync_active_tool(self._active_tool)

    def set_studio_state(self, available: bool, open_: bool) -> None:
        self._studio_btn.setVisible(available)
        self._studio_btn.setChecked(open_)

    def _on_ruler_btn_clicked(self, checked: bool) -> None:
        style = self._current_ruler_style if checked else RulerStyle.OFF
        self.ruler_style_changed.emit(style)

    def _on_ruler_style_menu_triggered(self, style: RulerStyle) -> None:
        if style == RulerStyle.OFF:
            # This shouldn't happen with the new menu, but for safety:
            self._ruler_style_btn.setChecked(False)
            self._on_ruler_btn_clicked(False)
            return

        self._current_ruler_style = style
        self._ruler_style_btn.setChecked(True)
        self._sync_ruler_style_menu_checked(style)
        self.ruler_style_changed.emit(style)

    def set_ruler_style(self, style: RulerStyle) -> None:
        is_on = style != RulerStyle.OFF
        if is_on:
            self._current_ruler_style = style

        self._ruler_style_btn.blockSignals(True)
        self._ruler_style_btn.setChecked(is_on)
        self._ruler_style_btn.blockSignals(False)

        self._sync_ruler_style_menu_checked(self._current_ruler_style)

    def _sync_ruler_style_menu_checked(self, current_style: RulerStyle) -> None:
        for style, action in self._ruler_style_actions.items():
            blocker = QSignalBlocker(action)
            action.setChecked(style == current_style)
            del blocker

    def _create_group(self, root_layout: QHBoxLayout) -> QHBoxLayout:
        group = QWidget(self)
        group.setObjectName("toolbarGroup")
        group_layout = QHBoxLayout(group)
        group_layout.setContentsMargins(10, 6, 10, 6)
        group_layout.setSpacing(6)
        root_layout.addWidget(group)
        return group_layout

    def _on_tool_clicked(self, btn: QToolButton) -> None:
        ttype = btn.property("tool_type")
        if ttype is not None:
            self.sync_active_tool(ttype)
            # Release the button's grab/hover *before* emitting, so the cursor
            # the view applies in response lands while the canvas — not this
            # button — owns the stylus.
            self._release_pen_hover(btn)
            self.tool_changed.emit(ttype)

    def _release_pen_hover(self, btn: QToolButton) -> None:
        release_pen_hover(btn)

    # ── the tool row's order ─────────────────────────────────────────
    def tool_order(self) -> list[ToolType]:
        """The tools in the order they are shown, left to right."""
        return list(self._tool_order)

    def tool_button(self, tool: ToolType | None) -> QToolButton | None:
        return self._tool_buttons.get(tool) if tool is not None else None

    def tools_row(self) -> QWidget:
        """The widget the tool buttons are children of."""
        return self._tools_group_widget

    def tools_spacing(self) -> int:
        return self._tools_layout.spacing()

    def sync_tool_pill(self, animate: bool = False) -> None:
        """Put the selection pill back under the active tool, wherever it is."""
        pill = getattr(self, "_tool_pill", None)
        if pill is not None:
            pill.sync(animate=animate)

    def apply_tool_order(self, order: list[ToolType]) -> None:
        """Rearrange the tool row into *order* and remember it."""
        order = sanitise_tool_order([tool.name for tool in order])
        self._tool_order = order
        layout = self._tools_layout
        # Detach and re-append each in turn: after the last one the layout
        # holds them in exactly this sequence.
        for tool in order:
            button = self._tool_buttons[tool]
            layout.removeWidget(button)
            layout.addWidget(button)
        set_pref("tool_order", ",".join(tool.name for tool in order))
        layout.activate()
        self.sync_tool_pill()

    def reset_tool_order(self) -> None:
        self.apply_tool_order(list(_DEFAULT_TOOL_ORDER))

    def _show_tool_row_menu(self, button: QToolButton, pos: QPoint) -> None:
        """Right-click in the tool row: say it can be rearranged, and undo it."""
        menu = GlassMenu(button)
        hint = QAction("Hold an icon to drag it somewhere else", menu)
        hint.setEnabled(False)
        menu.addAction(hint)
        menu.addSeparator()
        reset = QAction("Reset tool order", menu)
        reset.setEnabled(self._tool_order != _DEFAULT_TOOL_ORDER)
        reset.triggered.connect(self.reset_tool_order)
        menu.addAction(reset)
        menu.popup(button.mapToGlobal(pos))

    def island_rect(self) -> QRectF:
        left, top, right, bottom = self.ISLAND_INSET
        return QRectF(self.rect()).adjusted(
            left + 0.5, top + 0.5, -right - 0.5, -bottom - 0.5
        )

    def set_island_theme(self, tint: QColor, dark: bool) -> None:
        self._island_tint = QColor(tint)
        self._island_dark = dark
        self.update()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        paint_island(p, self.island_rect(), self._island_tint, self._island_dark)
        p.end()

    def _active_tool_rect(self):
        button = self._tool_buttons.get(self._active_tool)
        return button.geometry() if button is not None else None

    def set_pill_colors(self, fill: QColor, edge: QColor) -> None:
        self._tool_pill.set_colors(fill, edge)

    def set_slider_theme(self, track: QColor, fill: QColor, dark: bool) -> None:
        self._width_slider.set_theme(track, fill, dark)

    def set_history(self, undo_labels: list[str], redo_labels: list[str]) -> None:
        """Name the step each arrow would take; grey out an arrow with none."""
        self._history_labels = {"undo": undo_labels, "redo": redo_labels}
        for button, which, keys in (
            (self._undo_btn, "undo", "Ctrl+Z"),
            (self._redo_btn, "redo", "Ctrl+Shift+Z"),
        ):
            button.setEnabled(bool(self._history_labels[which]))
            button.setToolTip(f"{self._history_step_text(which)} ({keys})")

    def _history_step_text(self, which: str) -> str:
        """"Undo erase 3 items" — the arrow's verb and the step it would take."""
        labels = self._history_labels[which]
        if not labels:
            return which.capitalize()
        return f"{which.capitalize()} {labels[0][:1].lower()}{labels[0][1:]}"

    def _attach_history_menu(
        self, button: QToolButton, which: str, steps_requested: Signal
    ) -> None:
        """Hold or right-click an arrow to see its steps and jump several."""
        menu = GlassMenu(button)
        menu.aboutToShow.connect(
            lambda: self._fill_history_menu(menu, which, steps_requested)
        )
        button.setObjectName(f"{which}Btn")
        button.setMenu(menu)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.DelayedPopup)
        button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        button.customContextMenuRequested.connect(lambda _pos: button.showMenu())

    def _fill_history_menu(
        self, menu: GlassMenu, which: str, steps_requested: Signal
    ) -> None:
        menu.clear()
        labels = self._history_labels[which]
        for steps, label in enumerate(labels[:_HISTORY_MENU_ROWS], start=1):
            action = QAction(label, menu)
            action.triggered.connect(lambda _c=False, n=steps: steps_requested.emit(n))
            menu.addAction(action)
        if len(labels) > _HISTORY_MENU_ROWS:
            more = QAction(f"{len(labels) - _HISTORY_MENU_ROWS} more…", menu)
            more.setEnabled(False)
            menu.addAction(more)

    def sync_active_tool(self, tool: ToolType) -> None:
        self._active_tool = tool
        for tool_type, button in self._tool_buttons.items():
            is_active = tool_type == tool
            if button.isChecked() != is_active:
                blocker = QSignalBlocker(button)
                button.setChecked(is_active)
                del blocker
            self._set_tool_button_active(button, is_active)

        pill = getattr(self, "_tool_pill", None)  # may fire mid-build
        if pill is not None:
            pill.sync()
        self._update_text_control_visibility()
        self._update_auto_color_visibility()

    def _update_auto_color_visibility(self) -> None:
        """Adaptive ink is a pen idea — a black-or-white highlighter is not."""
        auto = getattr(self, "_color_auto_action", None)
        if auto is None:  # may fire mid-build
            return
        visible = self._active_tool not in {ToolType.HIGHLIGHTER, ToolType.SELECT}
        auto.setVisible(visible)
        self._color_auto_separator.setVisible(visible)

    def _set_tool_button_active(self, button: QToolButton, is_active: bool) -> None:
        if bool(button.property("toolActive")) == is_active:
            return
        button.setProperty("toolActive", is_active)
        style = button.style()
        style.unpolish(button)
        style.polish(button)
        button.update()

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt override)
        """Never make the window wider than the screen.

        A single row of fixed-size controls is naturally ~1150 px wide, and Qt
        propagates that to the QMainWindow as a hard minimum — which on a 1366
        px laptop leaves a window that cannot be shrunk, tiled, or even fully
        placed, and on Wayland starts a resize tug-of-war with the compositor.
        The bar collapses instead (see _apply_responsive_collapse), so the real
        floor is what is left once everything collapsible is gone.
        """
        hint = super().minimumSizeHint()
        if not self._collapsed_floor:
            return hint
        return QSize(min(hint.width(), self._collapsed_floor), hint.height())

    def _measure_collapsed_floor(self) -> int:
        """Narrowest the row can honestly get, in its widest mode.

        Measured rather than hard-coded: the buttons carrying text (B/I/U, the
        spell toggle, the width readout) size to the system font, so a number
        that looked right here would clip on a machine with a wider UI font.
        """
        real = (self._active_tool, self._selection_kinds)
        self._collapsing = True  # keep the collapse pass out of the measurement
        try:
            widest = 0
            # The two widest modes: typing (B/I/U plus spell-check), and the
            # select tool holding both ink and text.
            widest_modes = (
                (ToolType.TEXT, (False, False)),
                (ToolType.SELECT, (True, True)),
            )
            for mode in widest_modes:
                self._active_tool, self._selection_kinds = mode
                self._apply_mode_visibility()
                for _key, widgets in self._collapse_steps():
                    for widget in widgets:
                        widget.setVisible(False)
                self._refresh_layout_minimums()
                widest = max(widest, self.layout().minimumSize().width())
            return widest
        finally:
            self._active_tool, self._selection_kinds = real
            self._collapsing = False
            self._apply_responsive_collapse()

    def resizeEvent(self, a0) -> None:
        super().resizeEvent(a0)
        self._update_text_control_visibility()

    def changeEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().changeEvent(a0)
        # Control widths come partly from the stylesheet and the UI font, and
        # the window applies its QSS well after the bar is built — so the floor
        # measured in the constructor is provisional until this fires.
        if a0 is not None and a0.type() in (
            QEvent.Type.StyleChange,
            QEvent.Type.FontChange,
        ):
            self._remeasure_collapsed_floor()

    def _remeasure_collapsed_floor(self) -> None:
        if self._measuring or not hasattr(self, "_overflow_btn"):
            return  # a style can land mid-build, before there is a row to measure
        self._measuring = True
        try:
            floor = self._measure_collapsed_floor()
        finally:
            self._measuring = False
        if floor != self._collapsed_floor:
            self._collapsed_floor = floor
            self.updateGeometry()

    # Controls dropped as the bar narrows, least precious first. Everything
    # that is actionable rather than a readout comes back in the overflow menu.
    def _collapse_steps(self) -> list[tuple[str, list[QWidget]]]:
        return [
            ("readout", [self._width_title, self._width_label]),
            ("zoom", [self._zoom_label]),
            ("ruler", [self._ruler_style_btn]),
            ("insert", [self._insert_image_btn, self._insert_pdf_btn]),
            ("history", [self._undo_btn, self._redo_btn]),
            ("spell", [self._spell_group_widget]),
            ("format", [self._page_format_combo]),
            ("background", [self._background_combo]),
        ]

    def _apply_responsive_collapse(self) -> None:
        if self._collapsing or not hasattr(self, "_overflow_btn"):
            return
        self._collapsing = True
        try:
            layout = self.layout()
            steps = self._collapse_steps()
            # Start from everything the current mode wants shown; the mode pass
            # runs second so it still owns the per-tool groups.
            for group in self._emptied_groups:
                group.setVisible(True)
            self._emptied_groups = []
            for _key, widgets in steps:
                for widget in widgets:
                    widget.setVisible(True)
            self._apply_mode_visibility()

            dropped: list[str] = []
            for key, widgets in steps:
                if all(widget.isHidden() for widget in widgets):
                    continue  # this mode doesn't show them; nothing to reclaim
                self._refresh_layout_minimums()
                if layout.minimumSize().width() <= self.width():
                    break
                for widget in widgets:
                    widget.setVisible(False)
                dropped.append(key)

            self._collapsed = dropped
            # "readout" and "zoom" are labels — nothing to put in a menu, so the
            # button only earns its own width once something actionable is gone.
            self._overflow_btn.setVisible(
                bool(set(dropped) - {"readout", "zoom"})
            )
            self._hide_emptied_groups()
        finally:
            self._collapsing = False

    def _hide_emptied_groups(self) -> None:
        """A group is only a pill drawn around its controls — once the collapse
        has taken all of them away it would sit on the bar as an empty box."""
        for group in self.findChildren(QWidget, "toolbarGroup"):
            if group.isHidden():
                continue
            group_layout = group.layout()
            if group_layout is None:
                continue
            children = [
                group_layout.itemAt(index).widget()
                for index in range(group_layout.count())
            ]
            if children and all(
                child is None or child.isHidden() for child in children
            ):
                group.setVisible(False)
                self._emptied_groups.append(group)

    def _refresh_layout_minimums(self) -> None:
        """Re-measure the row right now, groups included.

        Hiding a child only invalidates its layout on the next posted
        LayoutRequest, and each group widget carries a minimum its own layout
        stamped on it — so without this every step after the first would read a
        stale width and the bar would collapse in one jump.
        """
        for group in self.findChildren(QWidget, "toolbarGroup"):
            group_layout = group.layout()
            if group_layout is not None:
                group_layout.invalidate()
                group_layout.activate()
        layout = self.layout()
        layout.invalidate()
        layout.activate()

    def _build_overflow_menu(self) -> None:
        menu = self._overflow_menu
        menu.clear()
        if "format" in self._collapsed:
            paper = add_glass_submenu(menu, "Paper")
            for index in range(self._page_format_combo.count()):
                entry = QAction(self._page_format_combo.itemText(index), paper)
                entry.setCheckable(True)
                entry.setChecked(index == self._page_format_combo.currentIndex())
                entry.triggered.connect(
                    lambda checked, i=index: self._page_format_combo.setCurrentIndex(i)
                )
                paper.addAction(entry)
        if "background" in self._collapsed:
            background = add_glass_submenu(menu, "Background")
            for index in range(self._background_combo.count()):
                label = self._background_combo.itemText(index)
                action = QAction(label, background)
                action.triggered.connect(
                    lambda checked, i=index: self._background_combo.setCurrentIndex(i)
                )
                background.addAction(action)
        if "spell" in self._collapsed:
            spell = QAction("Spell check", menu)
            spell.setCheckable(True)
            spell.setChecked(self._spell_check_btn.isChecked())
            spell.triggered.connect(self._spell_check_btn.click)
            menu.addAction(spell)
            language = add_glass_submenu(menu, "Spell-check language")
            for index in range(self._spell_language_combo.count()):
                label = self._spell_language_combo.itemData(
                    index, _ChevronComboBox.MENU_LABEL_ROLE
                )
                entry = QAction(label or self._spell_language_combo.itemText(index), language)
                entry.setCheckable(True)
                entry.setChecked(index == self._spell_language_combo.currentIndex())
                entry.triggered.connect(
                    lambda checked, i=index: self._spell_language_combo.setCurrentIndex(i)
                )
                language.addAction(entry)
        if "history" in self._collapsed:
            undo = QAction(self._history_step_text("undo"), menu)
            undo.setEnabled(self._undo_btn.isEnabled())
            undo.triggered.connect(self.undo_requested.emit)
            menu.addAction(undo)
            redo = QAction(self._history_step_text("redo"), menu)
            redo.setEnabled(self._redo_btn.isEnabled())
            redo.triggered.connect(self.redo_requested.emit)
            menu.addAction(redo)
        if "insert" in self._collapsed:
            image = QAction("Insert image…", menu)
            image.triggered.connect(self.image_insert_requested.emit)
            menu.addAction(image)
            pdf = QAction("Insert PDF…", menu)
            pdf.triggered.connect(self.pdf_insert_requested.emit)
            menu.addAction(pdf)
        if "ruler" in self._collapsed:
            ruler = add_glass_submenu(menu, "Ruler")
            off = QAction("Off", ruler)
            off.setCheckable(True)
            off.setChecked(not self._ruler_style_btn.isChecked())
            off.triggered.connect(lambda: self.ruler_style_changed.emit(RulerStyle.OFF))
            ruler.addAction(off)
            ruler.addSeparator()
            for style, action in self._ruler_style_actions.items():
                entry = QAction(action.text(), ruler)
                entry.setCheckable(True)
                entry.setChecked(
                    self._ruler_style_btn.isChecked() and action.isChecked()
                )
                entry.triggered.connect(
                    lambda checked, s=style: self._on_ruler_style_menu_triggered(s)
                )
                ruler.addAction(entry)

    def _update_text_control_visibility(self) -> None:
        # Mode decides what the bar *wants* to show; width decides what fits,
        # and the collapse pass applies the mode itself before measuring.
        self._apply_responsive_collapse()

    def _apply_mode_visibility(self) -> None:
        text_mode = self._active_tool == ToolType.TEXT
        held_ink, held_text = (
            self._selection_kinds
            if self._active_tool == ToolType.SELECT
            else (False, False)
        )
        # Select and laser draw nothing, so a stroke width means nothing to
        # them — unless the select tool is holding ink, which it restyles.
        width_mode = held_ink or self._active_tool not in {
            ToolType.TEXT,
            ToolType.SELECT,
            ToolType.LASER,
        }
        # Nor does a highlight laid on typed words: it is as tall as the line.
        if (
            self._active_tool == ToolType.HIGHLIGHTER
            and self._highlighter_mode == "text"
        ):
            width_mode = False
        # Only the tools that lay down ink carry a colour. The eraser takes it
        # away, laser never touches it, and text has its own swatch.
        color_mode = held_ink or self._active_tool in {
            ToolType.PEN,
            ToolType.HIGHLIGHTER,
        }

        # Hide entire stroke, text and spell group containers based on mode
        # This prevents empty placeholder boxes from appearing
        if hasattr(self, "_stroke_group_widget"):
            self._stroke_group_widget.setVisible(width_mode)
        if hasattr(self, "_text_group_widget"):
            self._text_group_widget.setVisible(text_mode or held_text)
        if hasattr(self, "_spell_group_widget"):
            self._spell_group_widget.setVisible(text_mode)

        if hasattr(self, "_color_group_widget"):
            self._color_group_widget.setVisible(color_mode)
        for widget in [self._width_slider, self._width_label]:
            widget.setVisible(width_mode)

        # Show text controls only in text mode (keep individual visibility logic for responsive behavior)
        self._bold_btn.setVisible(text_mode)
        self._italic_btn.setVisible(text_mode)
        self._underline_btn.setVisible(text_mode)
        self._text_color_btn.setVisible(text_mode or held_text)
        self._selection_size_btn.setVisible(held_text)

        # Show spell-check controls only in text mode
        self._spell_check_btn.setVisible(text_mode)
        self._spell_language_combo.setVisible(text_mode)

    def set_tool_icon_theme(self, dark: bool) -> None:
        # The pen and marquee glyphs are drawn in the live accent, so a
        # colourway change has to repaint them even when the mode holds.
        ink = accent("border")
        painted = self._icons_dark == dark and self._icons_accent == ink
        if painted and self._tool_buttons:
            return
        self._icons_dark = dark
        self._icons_accent = ink
        for tool_type, button in self._tool_buttons.items():
            button.setIcon(tool_icon(tool_type, dark=dark))
        if hasattr(self, "_ruler_style_btn"):
            self._ruler_style_btn.setIcon(tool_icon(ToolType.RULER, dark=dark))
        if hasattr(self, "_fullscreen_btn"):
            self._fullscreen_btn.setIcon(
                _fullscreen_icon(self._fullscreen_active, dark=dark)
            )

    def set_fullscreen_state(self, active: bool) -> None:
        self._fullscreen_active = active
        self._fullscreen_btn.setIcon(_fullscreen_icon(active, dark=self._icons_dark))
        self._fullscreen_btn.setToolTip(
            "Exit fullscreen (F11)" if active else "Fullscreen (F11)"
        )

    def _build_color_menu(self) -> None:
        menu = GlassMenu(self._color_btn)
        self._color_actions: dict[str, QAction] = {}
        # Adaptive ink: black on light, white on dark. Its own entry so a user
        # who once picked a fixed colour can get the theme tracking back.
        auto = QAction("Automatic", menu)
        auto.setCheckable(True)
        auto.triggered.connect(self._request_auto_color)
        menu.addAction(auto)
        self._color_auto_action = auto
        self._color_auto_separator = menu.addSeparator()
        for name, color in self.COLOR_CHOICES:
            action = QAction(_color_icon(color, 18), name, menu)
            action.setCheckable(True)
            action.triggered.connect(lambda checked, c=color: self._set_color(c))
            menu.addAction(action)
            self._color_actions[color] = action
        menu.addSeparator()
        custom = QAction("Custom…", menu)
        custom.triggered.connect(self._pick_custom_color)
        menu.addAction(custom)
        self._color_btn.setMenu(menu)
        self._sync_color_menu_checked()

    def _sync_color_menu_checked(self) -> None:
        auto_action = getattr(self, "_color_auto_action", None)
        if auto_action is not None:
            blocker = QSignalBlocker(auto_action)
            auto_action.setChecked(self._color_is_auto)
            del blocker
        current = QColor(self._current_color).name()
        for color, action in self._color_actions.items():
            blocker = QSignalBlocker(action)
            action.setChecked(
                not self._color_is_auto and QColor(color).name() == current
            )
            del blocker

    def _update_color_swatch(self) -> None:
        self._color_btn.setIcon(_color_icon(self._current_color, 22))
        self._sync_color_menu_checked()

    def _request_auto_color(self) -> None:
        self._color_is_auto = True
        self._sync_color_menu_checked()
        self.color_auto_requested.emit()

    def _set_color(self, color: str) -> None:
        self._color_is_auto = False
        self._current_color = color
        self._update_color_swatch()
        self.color_changed.emit(color)

    def set_current_color(self, color: str) -> None:
        self._current_color = color
        self._update_color_swatch()

    def set_color_is_auto(self, auto: bool) -> None:
        """Reflect the window's adaptive-ink state in the menu (no signal)."""
        self._color_is_auto = auto
        self._sync_color_menu_checked()

    def _pick_custom_color(self) -> None:
        color = QColorDialog.getColor(QColor(self._current_color), self)
        if color.isValid():
            self._set_color(color.name())

    # ── Text colour (independent from stroke colour) ────────────────

    def _build_text_color_menu(self) -> None:
        menu = GlassMenu(self._text_color_btn)
        self._text_color_actions: dict[str, QAction] = {}
        auto = QAction("Automatic", menu)
        auto.setCheckable(True)
        auto.triggered.connect(lambda: self._set_text_color(THEME_INK))
        menu.addAction(auto)
        menu.addSeparator()
        self._text_color_actions[THEME_INK] = auto
        for name, color in self.COLOR_CHOICES:
            action = QAction(_color_icon(color, 18), name, menu)
            action.setCheckable(True)
            action.triggered.connect(
                lambda checked, c=color: self._set_text_color(c)
            )
            menu.addAction(action)
            self._text_color_actions[color] = action
        menu.addSeparator()
        custom = QAction("Custom…", menu)
        custom.triggered.connect(self._pick_custom_text_color)
        menu.addAction(custom)
        self._text_color_btn.setMenu(menu)
        self._sync_text_color_menu_checked()

    def _sync_text_color_menu_checked(self) -> None:
        current = self._current_text_color
        for color, action in self._text_color_actions.items():
            blocker = QSignalBlocker(action)
            action.setChecked(
                color == current
                or THEME_INK not in (color, current)
                and QColor(color).name() == QColor(current).name()
            )
            del blocker

    def _shown_text_color(self) -> str:
        if self._current_text_color == THEME_INK:
            return self._theme_text_ink
        return self._current_text_color

    def _update_text_color_swatch(self) -> None:
        self._text_color_btn.setIcon(_color_icon(self._shown_text_color(), 22))
        self._sync_text_color_menu_checked()

    def set_theme_text_ink(self, color: str) -> None:
        """What the swatch shows while the text follows the theme."""
        self._theme_text_ink = color
        self._update_text_color_swatch()

    def _set_text_color(self, color: str) -> None:
        self._current_text_color = color
        self._update_text_color_swatch()
        self.text_color_changed.emit(color)

    def _pick_custom_text_color(self) -> None:
        color = QColorDialog.getColor(QColor(self._shown_text_color()), self)
        if color.isValid():
            self._set_text_color(color.name())

    def set_current_text_color(self, color: str) -> None:
        if color == self._current_text_color:
            return
        self._current_text_color = color
        self._update_text_color_swatch()

    def _on_width_changed(self, value: int) -> None:
        self._current_width = value / 2.0
        self._width_label.setText(f"{self._current_width:.1f}")
        self.width_changed.emit(self._current_width)

    def _attach_line_style_menu(self, button: QToolButton, tool: ToolType) -> None:
        menu = GlassMenu(button)
        group = QActionGroup(menu)
        group.setExclusive(True)
        actions: dict[str, QAction] = {}

        for label, style in [
            ("Solid", "solid"),
            ("Dashed", "dashed"),
            ("Dotted", "dotted"),
        ]:
            action = QAction(label, menu)
            action.setCheckable(True)
            action.triggered.connect(
                lambda checked, s=style, t=tool: self._set_line_style_from_menu(t, s)
            )
            group.addAction(action)
            menu.addAction(action)
            actions[style] = action

        self._line_style_actions[tool] = actions
        button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        button.setMenu(menu)
        button.setProperty("hasDropMenu", "true")
        if (
            isinstance(button, _MenuChevronToolButton)
            and button not in self._menu_tool_buttons
        ):
            self._menu_tool_buttons.append(button)
        self._sync_line_style_menu_checked(tool)

    def _attach_select_style_menu(self, button: QToolButton) -> None:
        menu = GlassMenu(button)
        group = QActionGroup(menu)
        group.setExclusive(True)

        for label, style in [
            ("Lasso", "lasso"),
            ("Rect", "rectangle"),
            ("Ellipse", "ellipse"),
            ("PDF Text", "text"),
        ]:
            action = QAction(label, menu)
            action.setCheckable(True)
            action.triggered.connect(
                lambda checked, s=style: self._set_select_style_from_menu(s)
            )
            group.addAction(action)
            menu.addAction(action)
            self._select_style_actions[style] = action

        button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        button.setMenu(menu)
        button.setProperty("hasDropMenu", "true")
        if (
            isinstance(button, _MenuChevronToolButton)
            and button not in self._menu_tool_buttons
        ):
            self._menu_tool_buttons.append(button)
        button.setToolTip("Select tool")
        self._sync_select_menu_checked()

    def _attach_highlighter_mode_menu(self, button: QToolButton) -> None:
        menu = GlassMenu(button)
        group = QActionGroup(menu)
        group.setExclusive(True)
        for label, mode in [("Freehand", "freehand"), ("Text", "text")]:
            action = QAction(label, menu)
            action.setCheckable(True)
            action.triggered.connect(
                lambda checked, m=mode: self._set_highlighter_mode_from_menu(m)
            )
            group.addAction(action)
            menu.addAction(action)
            self._highlighter_mode_actions[mode] = action

        button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        button.setMenu(menu)
        button.setProperty("hasDropMenu", "true")
        if (
            isinstance(button, _MenuChevronToolButton)
            and button not in self._menu_tool_buttons
        ):
            self._menu_tool_buttons.append(button)
        self._sync_highlighter_menu_checked()

    def _sync_highlighter_menu_checked(self) -> None:
        for mode, action in self._highlighter_mode_actions.items():
            blocker = QSignalBlocker(action)
            action.setChecked(mode == self._highlighter_mode)
            del blocker
        button = self._tool_buttons.get(ToolType.HIGHLIGHTER)
        if button is not None:
            kind = " for typed text" if self._highlighter_mode == "text" else ""
            button.setToolTip(f"Highlighter tool{kind} (Ctrl+Shift+2)")
        self._update_text_control_visibility()

    def _set_highlighter_mode_from_menu(self, mode: str) -> None:
        if mode not in self._highlighter_mode_actions:
            return
        changed = mode != self._highlighter_mode
        if changed:
            self._highlighter_mode = mode
            self._sync_highlighter_menu_checked()
        if self._active_tool != ToolType.HIGHLIGHTER:
            self.sync_active_tool(ToolType.HIGHLIGHTER)
            self.tool_changed.emit(ToolType.HIGHLIGHTER)
        if changed:
            self.highlighter_mode_changed.emit(mode)

    def set_highlighter_mode(self, mode: str) -> None:
        if mode not in self._highlighter_mode_actions or mode == self._highlighter_mode:
            return
        self._highlighter_mode = mode
        self._sync_highlighter_menu_checked()

    def set_selection_kinds(self, strokes: bool, text: bool) -> None:
        """Say what the select tool is holding, so the bar can offer to restyle it."""
        if (strokes, text) == self._selection_kinds:
            return
        self._selection_kinds = (strokes, text)
        self._update_text_control_visibility()
        self._update_auto_color_visibility()

    def set_selection_text_size(self, size: float) -> None:
        self._selection_size_btn.setText(f"{size:g}")

    def _attach_text_size_menu(self, button: QToolButton) -> None:
        menu = GlassMenu(button)
        group = QActionGroup(menu)
        group.setExclusive(True)

        for size in self.TEXT_SIZE_PRESETS:
            action = QAction(str(size), menu)
            action.setCheckable(True)
            action.triggered.connect(
                lambda checked, s=size: self._set_text_size_from_menu(s)
            )
            group.addAction(action)
            menu.addAction(action)
            self._text_size_actions[size] = action

        menu.addSeparator()
        custom = QAction("Custom size…", menu)
        custom.setCheckable(True)
        custom.triggered.connect(self._request_custom_text_size)
        group.addAction(custom)
        menu.addAction(custom)
        self._custom_text_size_action = custom
        self._text_size_button = button

        button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        button.setMenu(menu)
        button.setProperty("hasDropMenu", "true")
        if (
            isinstance(button, _MenuChevronToolButton)
            and button not in self._menu_tool_buttons
        ):
            self._menu_tool_buttons.append(button)
        button.setToolTip("Text tool")
        self._sync_text_size_menu_checked()

    def _set_line_style_from_menu(self, tool: ToolType, style: str) -> None:
        if style not in self._line_style_actions.get(tool, {}):
            return
        style_changed = style != self._line_styles[tool]
        if style_changed:
            self._line_styles[tool] = style
            self._sync_line_style_menu_checked(tool)
        # The tool switch goes out first: the window routes the new style to
        # whichever tool is active by then.
        if self._active_tool != tool:
            self.sync_active_tool(tool)
            self.tool_changed.emit(tool)
        if style_changed:
            self.pen_style_changed.emit(style)

    def _set_select_style_from_menu(self, style: str) -> None:
        if style not in self._select_style_actions:
            return
        style_changed = style != self._select_style
        if style_changed:
            self._select_style = style
            self._sync_select_menu_checked()
        if self._active_tool != ToolType.SELECT:
            self.sync_active_tool(ToolType.SELECT)
            self.tool_changed.emit(ToolType.SELECT)
        if style_changed:
            self.select_style_changed.emit(style)

    def tour_targets(self) -> dict[str, QWidget]:
        """Widgets the guided tour can spotlight, by key.

        Handing out a name->widget map keeps the tour from reaching into these
        attributes itself; a key that disappears just stops spotlighting.
        """
        return {
            "toolbar": self,
            "toolbar.tools": self._tools_group_widget,
            "toolbar.color": self._color_group_widget,
            "toolbar.width": self._stroke_group_widget,
            "toolbar.text": self._text_group_widget,
            "toolbar.spell": self._spell_group_widget,
            "toolbar.insert": self._insert_image_btn,
            "toolbar.pdf": self._insert_pdf_btn,
            "toolbar.background": self._background_combo,
            "toolbar.undo": self._undo_btn,
            "toolbar.redo": self._redo_btn,
            "toolbar.ruler": self._ruler_style_btn,
            "toolbar.history": (self._undo_btn, self._redo_btn),
            "toolbar.ruler_history": (
                self._undo_btn,
                self._redo_btn,
                self._ruler_style_btn,
            ),
            "toolbar.settings": self._settings_btn,
            "toolbar.saving": (self._settings_btn, self._save_indicator),
        }

    def set_text_size(self, size: int) -> None:
        """Reflect a size chosen elsewhere (restored preference, custom entry).

        Any size is accepted, not just a preset — one off the ladder rides the
        "Custom size…" row, which wears the number so the menu still says what
        is in force.
        """
        size = int(size)
        if size == self._text_size:
            return
        self._text_size = size
        self._sync_text_size_menu_checked()

    def _set_text_size_from_menu(self, size: int) -> None:
        if size not in self._text_size_actions:
            return
        if size != self._text_size:
            self._text_size = size
            self._sync_text_size_menu_checked()
        if self._active_tool != ToolType.TEXT:
            self.sync_active_tool(ToolType.TEXT)
            self.tool_changed.emit(ToolType.TEXT)
        self.text_size_changed.emit(size)

    def _request_custom_text_size(self) -> None:
        # The prompt runs a nested event loop, so by the time this returns the
        # window has already fed any new size back through set_text_size. The
        # re-sync is what puts the check back when the prompt was cancelled.
        self.text_size_custom_requested.emit()
        self._sync_text_size_menu_checked()

    def _sync_line_style_menu_checked(self, tool: ToolType) -> None:
        for style, action in self._line_style_actions.get(tool, {}).items():
            blocker = QSignalBlocker(action)
            action.setChecked(style == self._line_styles[tool])
            del blocker

    def _sync_select_menu_checked(self) -> None:
        for style, action in self._select_style_actions.items():
            blocker = QSignalBlocker(action)
            action.setChecked(style == self._select_style)
            del blocker

    def _sync_text_size_menu_checked(self) -> None:
        for size, action in self._text_size_actions.items():
            blocker = QSignalBlocker(action)
            action.setChecked(size == self._text_size)
            del blocker
        is_custom = self._text_size not in self._text_size_actions
        if self._custom_text_size_action is not None:
            blocker = QSignalBlocker(self._custom_text_size_action)
            self._custom_text_size_action.setChecked(is_custom)
            self._custom_text_size_action.setText(
                f"Custom size… ({self._text_size})" if is_custom else "Custom size…"
            )
            del blocker
        if self._text_size_button is not None:
            self._text_size_button.setToolTip(f"Text tool — {self._text_size} pt")

    def _emit_text_style(self) -> None:
        self.text_style_changed.emit(
            self._bold_btn.isChecked(),
            self._italic_btn.isChecked(),
            self._underline_btn.isChecked(),
        )

    def set_text_style(self, bold: bool, italic: bool, underline: bool) -> None:
        self._bold_btn.blockSignals(True)
        self._italic_btn.blockSignals(True)
        self._underline_btn.blockSignals(True)

        self._bold_btn.setChecked(bold)
        self._italic_btn.setChecked(italic)
        self._underline_btn.setChecked(underline)

        self._bold_btn.blockSignals(False)
        self._italic_btn.blockSignals(False)
        self._underline_btn.blockSignals(False)

    def _on_background_changed(self, index: int) -> None:
        style = named_enum(BackgroundStyle, self._background_combo.itemData(index))
        if style is None:
            return
        if style == BackgroundStyle.CUSTOM:
            self.custom_background_requested.emit()
            return
        self.background_style_changed.emit(style)

    def _on_page_format_changed(self, index: int) -> None:
        layout_value = named_enum(PageLayout, self._page_format_combo.itemData(index))
        if layout_value is not None:
            self.page_layout_changed.emit(layout_value)

    def set_page_layout(self, layout: PageLayout | None) -> None:
        """Reflect the open page's paper without echoing the change back."""
        self._page_format_combo.setEnabled(layout is not None)
        index = self._page_format_combo.findData(layout)
        if index < 0 or index == self._page_format_combo.currentIndex():
            return
        blocker = QSignalBlocker(self._page_format_combo)
        self._page_format_combo.setCurrentIndex(index)
        del blocker

    def set_zoom_text(self, factor: float) -> None:
        self._zoom_label.setText(f"{int(factor * 100)}%")

    def set_unsaved(self, unsaved: bool) -> None:
        self._save_indicator.set_unsaved(unsaved)

    def set_update_available(self, available: bool) -> None:
        """Mark (or unmark) the burger button — an update is waiting inside."""
        self._settings_btn.set_update_available(available)
        self._settings_btn.setToolTip(
            "Settings — an update is available" if available else "Settings"
        )

    def settings_anchor_pos(self) -> QPoint:
        return self._settings_btn.mapToGlobal(self._settings_btn.rect().bottomRight())

    def set_background_style(self, style: BackgroundStyle) -> None:
        index = self._background_combo.findData(style)
        if index < 0 or index == self._background_combo.currentIndex():
            return
        blocker = QSignalBlocker(self._background_combo)
        self._background_combo.setCurrentIndex(index)
        del blocker

    def set_background_combo_arrow_color(self, color: str) -> None:
        self._background_combo.set_chevron_color(color)
        self._page_format_combo.set_chevron_color(color)
        self._spell_language_combo.set_chevron_color(color)
        for button in self._menu_tool_buttons:
            button.set_chevron_color(color)

    def set_pen_style(self, style: str, tool: ToolType = ToolType.PEN) -> None:
        if style not in self._line_style_actions.get(tool, {}):
            return
        if style == self._line_styles[tool]:
            return
        self._line_styles[tool] = style
        self._sync_line_style_menu_checked(tool)

    def set_select_style(self, style: str) -> None:
        if style not in self._select_style_actions or style == self._select_style:
            return
        self._select_style = style
        self._sync_select_menu_checked()

    def _on_spell_check_toggled(self, checked: bool) -> None:
        """Toggle spell-checking in the connected scene."""
        self._spell_check_enabled = checked
        if self.scene is None:
            return

        self.scene.set_spell_check_enabled(checked)

    def _on_spell_language_changed(self, index: int) -> None:
        """Update spell-check language in the connected scene."""
        if index < 0:
            return

        lang = self._spell_language_combo.itemData(index)
        if lang is None or not isinstance(lang, str):
            return

        self._spell_language = lang
        set_pref("spell_language", lang)
        if self.scene is None:
            return

        self.scene.set_spell_check_language(lang)

    def set_width_range(
        self, minimum: float, maximum: float, label: str = "Width"
    ) -> None:
        """Retarget the width slider — the eraser sizes on a coarser scale."""
        self._width_title.setText(label)
        blocker = QSignalBlocker(self._width_slider)
        self._width_slider.setRange(int(minimum * 2), int(maximum * 2))
        del blocker

    def set_current_width(self, width: float) -> None:
        """Update the width slider and label without emitting width_changed."""
        self._current_width = width
        blocker = QSignalBlocker(self._width_slider)
        self._width_slider.setValue(int(width * 2))
        del blocker
        self._width_label.setText(f"{width:.1f}")
