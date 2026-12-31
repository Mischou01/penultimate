"""Frosted glass for the popup layer: dropdown and context menus.

A popup is its own top-level window, so — unlike the toolbar island — it has no
parent widget whose paint we can slip underneath. Instead we snapshot the app
window's pixels under the popup's geometry just before it shows (the popup is a
separate window, so it never appears in its own snapshot), blur that, and feed
it to the shared :func:`paint_glass` material.

The menu is styled to read as a hand-held piece of the toolbar island: the same
tint family, the same shadow, and the same lozenges — the checked entry wears
the island's selection pill, and hover is a softer pill that springs between
rows exactly like the toolbar's :class:`SlidingPill`. All of that is painted in
``paintEvent`` because QSS can only do flat fills; the QSS below therefore
makes every item state fully transparent and only handles text and metrics.
The ``#glassMenu`` id selector keeps app-wide ``QMenu`` rules from winning the
cascade.
"""
from __future__ import annotations

import weakref

from . import motion
from .qt_compat import is_deleted
from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QRect,
    QRectF,
    Qt,
    QVariantAnimation,
)
from PySide6.QtGui import QColor, QCursor, QPainter, QPixmap, QTransform
from PySide6.QtWidgets import QApplication, QGraphicsEffect, QMenu, QWidget

from .accent import accent
from .glass_popup import (
    blur_pixmap,
    close_active_popups,
    glass_alpha,
    is_plain,
    mean_color,
    paint_glass,
    tinted,
    usable_area,
)
from .island import paint_shadow
from .sliding_pill import HoverPill, hover_colors, paint_pill

RADIUS = 14.0
# The shadow reaches ~7px out and is nudged 1.5px down, so the band has to be
# wider than that: if the outermost ring lands on the window edge it gets
# clipped into a hard grey line along the bottom instead of fading out.
SHADOW_PAD = 11
PILL_RADIUS = 8.0
_BLUR = 22.0
_REVEAL_MS = 150

_dark = False
_accent_key = ""
_live: weakref.WeakSet = weakref.WeakSet()


def set_glass_theme(dark: bool) -> None:
    """App-wide light/dark flag: popups outlive the widget that spawns them.

    The accent is part of the key: a colourway change repaints live pills for
    free (``_pills`` runs per paint) but not the stylesheet-driven text.
    """
    global _dark, _accent_key
    key = accent("border")
    if dark == _dark and key == _accent_key:
        return
    _dark = dark
    _accent_key = key
    for widget in list(_live):
        # The Python wrapper outlives the C++ widget when a parent deletes it,
        # and a WeakSet can't see that.
        if is_deleted(widget):
            _live.discard(widget)
            continue
        widget.restyle_glass()


def _colors() -> dict[str, str]:
    if _dark:
        return {
            "text": "#f0ede4",
            "disabled": "#8a877e",
            "checked_text": accent("text"),
            "separator": "rgba(255, 255, 255, 0.10)",
        }
    return {
        "text": "#3d3929",
        "disabled": "#a8a49a",
        "checked_text": accent("text"),
        "separator": "rgba(0, 0, 0, 0.10)",
    }


def _tint() -> QColor:
    # The island's own surface colours (`Theme.toolbar`), thinned so the
    # blurred page shows through — that shared hue is what makes the menu read
    # as a detached piece of the toolbar.
    if _dark:
        return QColor(38, 38, 36, glass_alpha(192))
    return QColor(245, 244, 238, glass_alpha(172))


def _pills() -> dict[str, QColor]:
    hover, hover_edge = hover_colors(_dark)
    if _dark:
        return {
            # Checked wears the island's selection pill (palette values).
            "checked": QColor(accent("bg")),
            "checked_edge": QColor(accent("border")),
            "hover": hover,
            "hover_edge": hover_edge,
        }
    return {
        "checked": QColor(accent("bg")),
        "checked_edge": QColor(accent("border")),
        "hover": hover,
        "hover_edge": hover_edge,
    }


def _owner_window(popup: QWidget) -> QWidget | None:
    """The nearest ancestor window that is *not* itself a popup.

    A submenu's parent is its parent menu — grabbing it would snapshot another
    floating panel instead of the page behind it.
    """
    widget: QWidget | None = popup.parentWidget()
    while widget is not None:
        window = widget.window()
        if window is None:
            break
        # windowType(), not a flag test: Popup shares its Window bit with every
        # top-level window, so `flags & Popup` is true of the main window too.
        if window.windowType() != Qt.WindowType.Popup:
            return window
        widget = window.parentWidget()
    return QApplication.activeWindow()


def capture_backdrop(popup: QWidget, area: QRect | None = None) -> QPixmap | None:
    """Blurred snapshot of the app window behind *area* of *popup*.

    *area* is in *popup* coordinates and defaults to the whole widget. Hand in
    the exact rect the glass will be painted into: the result is then drawn 1:1
    and never resampled.
    """
    # A flat surface never shows what is behind it, so grabbing the window and
    # gaussian-blurring it would be a per-open cost paid for nothing.
    if is_plain():
        return None
    window = _owner_window(popup)
    if area is None:
        area = popup.rect()
    if window is None or not window.isVisible() or area.isEmpty():
        return None
    origin = window.mapFromGlobal(popup.mapToGlobal(area.topLeft()))
    visible = QRect(origin, area.size()).intersected(window.rect())
    if visible.isEmpty():
        return None

    dpr = popup.devicePixelRatioF()
    out = QPixmap(round(area.width() * dpr), round(area.height() * dpr))
    out.setDevicePixelRatio(dpr)
    out.fill(window.palette().window().color())  # for any part off-window
    painter = QPainter(out)
    painter.drawPixmap(visible.topLeft() - origin, window.grab(visible))
    painter.end()
    return blur_pixmap(out, radius=_BLUR)


class RevealEffect(QGraphicsEffect):
    """Fade the freshly opened menu in while it settles down a few px.

    A popup window can't animate ``windowOpacity`` on Wayland, but a graphics
    effect works everywhere: it re-renders the widget into a pixmap each frame,
    which is cheap at menu sizes. The owner removes the effect once the reveal
    finishes, so steady-state painting is untouched.
    """

    def __init__(self, owner: QWidget) -> None:
        super().__init__(owner)
        self._progress = 0.0
        self._owner = owner

    def set_progress(self, t: float) -> None:
        self._progress = t
        self.update()

    def draw(self, painter: QPainter) -> None:  # noqa: N802 (Qt override)
        if self._progress >= 1.0:
            self.drawSource(painter)
            return
        # PySide6 returns only the pixmap and fills the offset out-parameter in place.
        offset = QPoint()
        pixmap = self.sourcePixmap(Qt.CoordinateSystem.DeviceCoordinates, offset)
        lift = (1.0 - self._progress) * 5.0 * self._owner.devicePixelRatioF()
        painter.save()
        painter.setWorldTransform(QTransform())
        painter.setOpacity(self._progress)
        painter.drawPixmap(offset - QPoint(0, round(lift)), pixmap)
        painter.restore()


class GlassMenu(QMenu):
    """A dropdown/context menu made of the same glass as the toolbar island."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("glassMenu")
        # Both must be set before the native window exists (i.e. pre-show), or
        # the corners keep painting the opaque window background.
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        # The compositor's own popup shadow traces the *window* rect, so it
        # shows up as a straight grey edge outside our rounded glass.
        self.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, True)
        self._backdrop: QPixmap | None = None
        self._backdrop_mean: QColor | None = None
        self._hover_action = None
        # The pill hands update() the union of its old and new rects each step,
        # so a flight repaints only the band it crosses — never the whole glass.
        self._hover = HoverPill(self, self.update, self._still_hovered)
        _live.add(self)
        self.restyle_glass()

    #: Where along the row a press is choosing it, or None when a key is. Not
    #: read off the cursor, which a pen or a finger leaves where it was.
    chosen_x: float | None = None

    def mouseReleaseEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self.chosen_x = a0.position().x()
        super().mouseReleaseEvent(a0)
        self.chosen_x = None

    def keyPressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        # The start of Alt+Tab, or of the desktop's overview. The app is not
        # told it is being left until another window is picked, and until then
        # the menu would lie over the windows there are to pick from.
        if a0.key() in (Qt.Key.Key_Alt, Qt.Key.Key_Meta, Qt.Key.Key_Super_L, Qt.Key.Key_Super_R):
            close_active_popups()
            return
        super().keyPressEvent(a0)

    def glass_area(self) -> QRect:
        """The widget-local rect the glass fills (the shadow band is outside)."""
        return self.rect().adjusted(
            SHADOW_PAD, SHADOW_PAD, -SHADOW_PAD, -SHADOW_PAD
        )

    def restyle_glass(self) -> None:
        c = _colors()
        pad = SHADOW_PAD + 7
        # Item states stay transparent: hover and checked are painted by us as
        # pills, underneath the text (see paintEvent).
        self.setStyleSheet(
            f"""
            #glassMenu {{
                background: transparent;
                border: none;
                padding: {pad}px;
                color: {c["text"]};
            }}
            #glassMenu::item {{
                padding: 7px 14px;
                background: transparent;
                color: {c["text"]};
            }}
            #glassMenu::item:selected {{
                background: transparent;
                color: {c["text"]};
            }}
            #glassMenu::item:checked {{
                color: {c["checked_text"]};
            }}
            #glassMenu::item:disabled {{
                color: {c["disabled"]};
            }}
            #glassMenu::indicator {{
                width: 0px;
                height: 0px;
            }}
            #glassMenu::icon {{
                /* Qt parks item icons flush with the action rect's left edge,
                   which lands them outside the checked/hover pill (inset 3.5px).
                   The icon shifts by half this margin: 20px -> ~10px in. */
                margin-left: 20px;
            }}
            #glassMenu::separator {{
                height: 1px;
                background: {c["separator"]};
                margin: 5px 14px;
            }}
            """
        )
        self.update()

    def refresh_backdrop(self) -> None:
        self._backdrop = capture_backdrop(self, self.glass_area())
        self._backdrop_mean = mean_color(self._backdrop)

    def _stay_on_screen(self) -> None:
        """Up by what the glass reaches past the bottom, before it is seen."""
        area = usable_area(self.screen())
        glass = self.glass_area()
        over = self.y() + glass.bottom() - (area.bottom() - 4)
        room = self.y() + glass.top() - area.top()
        if over > 0 and room > 0:
            self.move(self.x(), self.y() - min(over, room))

    def showEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self._stay_on_screen()
        self.refresh_backdrop()  # geometry is already final by now
        self._hover_action = None
        self._hover.clear()
        effect = RevealEffect(self)
        self.setGraphicsEffect(effect)
        reveal = QVariantAnimation(self)
        motion.timed(reveal, _REVEAL_MS)
        reveal.setEasingCurve(QEasingCurve.Type.OutCubic)
        reveal.setStartValue(0.0)
        reveal.setEndValue(1.0)
        reveal.valueChanged.connect(effect.set_progress)
        # Dropping the effect restores direct painting for the menu's lifetime.
        reveal.finished.connect(lambda: self.setGraphicsEffect(None))
        reveal.start(QVariantAnimation.DeletionPolicy.DeleteWhenStopped)
        super().showEvent(a0)

    def _pill_rect(self, action) -> QRectF:
        return QRectF(self.actionGeometry(action)).adjusted(3.5, 1.5, -3.5, -1.5)

    def _still_hovered(self) -> bool:
        """Is the lozenge still earned? A submenu counts: its parent row stays
        lit while the pointer is off in the child."""
        action = self._hover_action
        if action is not None:
            sub = action.menu()
            if sub is not None and sub.isVisible():
                return True
        return self.rect().contains(self.mapFromGlobal(QCursor.pos()))

    def _sync_hover_pill(self) -> None:
        """Retarget the hover lozenge; QMenu repaints on every active change."""
        action = self.activeAction()
        if action is not None and (not action.isEnabled() or action.isSeparator()):
            action = None
        if action is self._hover_action:
            return
        self._hover_action = action
        self._hover.move_to(self._pill_rect(action) if action is not None else None)

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self._sync_hover_pill()
        pills = _pills()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.glass_area()).adjusted(0.5, 0.5, -0.5, -0.5)
        paint_shadow(painter, rect, RADIUS, _dark)
        paint_glass(
            painter,
            rect,
            RADIUS,
            self._backdrop,
            tinted(_tint(), self._backdrop_mean),
            _dark,
        )
        for action in self.actions():
            if action.isChecked() and action.isVisible():
                paint_pill(
                    painter,
                    self._pill_rect(action),
                    PILL_RADIUS,
                    pills["checked"],
                    pills["checked_edge"],
                )
        if self._hover.rect is not None:
            paint_pill(
                painter,
                self._hover.rect,
                PILL_RADIUS,
                pills["hover"],
                pills["hover_edge"],
            )
        painter.end()
        super().paintEvent(a0)  # items, on top of the glass


def popup_below(menu: GlassMenu, anchor: QWidget, gap: int = 7) -> None:
    """Open *menu* as a true dropdown: glass edge left-aligned under *anchor*,
    or over it where only that has the room."""
    area = usable_area(anchor.screen())
    top = anchor.mapToGlobal(QPoint(0, 0)).y()
    need = menu.sizeHint().height() - 2 * SHADOW_PAD + gap
    if top + anchor.height() + need > area.bottom() and top - need >= area.top():
        popup_above(menu, anchor, gap)
        return
    corner = anchor.mapToGlobal(QPoint(0, anchor.height() + gap))
    menu.popup(corner - QPoint(SHADOW_PAD, SHADOW_PAD))


def popup_above(menu: GlassMenu, anchor: QWidget, gap: int = 7) -> None:
    """:func:`popup_below`, for an *anchor* at the bottom of the window."""
    corner = anchor.mapToGlobal(QPoint(0, -gap))
    menu.popup(corner - QPoint(SHADOW_PAD, menu.sizeHint().height() - SHADOW_PAD))


def add_glass_submenu(parent: QMenu, title: str) -> GlassMenu:
    """Like ``parent.addMenu(title)``, but the submenu is glass too.

    ``QMenu.addMenu(title)`` would hand back a plain, opaque ``QMenu``.
    """
    sub = GlassMenu(parent)
    sub.setTitle(title)
    parent.addMenu(sub)
    return sub
