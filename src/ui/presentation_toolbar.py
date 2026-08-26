"""The in-presentation toolbar: annotate without leaving the talk.

Hidden until the pointer is driven into the bottom edge of the screen, then a
glass island springs up with the four tools a presenter actually reaches for —
pen, eraser, text, laser. Hovering the pen or the text button grows the island
upward to reveal that tool's options — a size slider, and for the pen the ink
colours — so they are one gesture away but never on screen while you are
talking.

The edge is watched with an event filter on the viewport rather than a hot-zone
widget: a widget there would sit on top of the canvas and swallow ink along the
bottom of every slide. A filter observes the same moves and blocks nothing.

Unlike the find and shortcuts panels, this paints with ``paint_island`` and
takes no backdrop snapshot. Those panels sit beside a static canvas; this one
sits *over* a canvas that flies between frames, so a snapshot would be stale
the moment the next frame landed. The docked toolbar has the same problem and
the same answer: tint and rim only.
"""

from __future__ import annotations

from PyQt6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QEvent,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSignalBlocker,
    QSize,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtGui import QColor, QCursor, QPainter, QPen
from PyQt6.QtWidgets import (
    QButtonGroup,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core.glass_popup import css_radius
from ..core.glass_slider import GlassSlider
from ..core.island import paint_island
from ..core.sliding_pill import SlidingPill, spring_curve
from ..core.tools import ToolType
from .toolbar import ToolBar, tool_icon, release_pen_hover

# Tools offered mid-talk. The highlighter and select tool are authoring tools —
# nobody reaches for them while presenting, and every extra button is a wider
# target to cross on the way to the one you meant.
PRESENTATION_TOOLS: tuple[ToolType, ...] = (
    ToolType.PEN,
    ToolType.ERASER,
    ToolType.TEXT,
    ToolType.LASER,
)

_OPTION_TOOLS = {ToolType.PEN, ToolType.TEXT}

# The whole docked palette, borrowed rather than restated so the two can never
# drift: a colour picked mid-talk is the one the docked swatch wears afterwards.
# Nothing is dropped for being redundant with the theme — a white PDF card on a
# dark canvas needs black ink, and the theme is no guide to what is under the
# pen right now.
PRESENTATION_COLORS: tuple[tuple[str, str], ...] = tuple(ToolBar.COLOR_CHOICES)

# Laid out four across rather than one long row. The rows all sit in the layout
# whatever their height, so the widest of them sets the island's width for good
# — and eight in a line would stretch the resting island, the one actually on
# screen during the talk, half again as wide as its four buttons need.
_SWATCH_COLS = 4

_TOOLTIPS = {
    ToolType.PEN: "Pen",
    ToolType.ERASER: "Eraser",
    ToolType.TEXT: "Text",
    ToolType.LASER: "Laser pointer",
}

_BTN = 38
_SLIDER_ROW_H = 34
_SWATCH_BTN = 26
_SWATCH_DOT = 18
_SWATCH_GAP = 6
_SWATCH_ROWS = -(-len(PRESENTATION_COLORS) // _SWATCH_COLS)
_SWATCH_ROW_H = _SWATCH_ROWS * _SWATCH_BTN + (_SWATCH_ROWS - 1) * _SWATCH_GAP + 4
_REVEAL_MS = 200
_GROW_MS = 190
# Hysteresis: the pointer must reach the bottom band to summon the island, but
# has to climb well clear of it before it goes away again. One threshold would
# make the island flicker for anyone resting their hand near the edge.
#
# The band is not the last few px. Thrown at a screen edge, a cursor moves tens
# of px between the moves we actually get, so a hairline band is a coin toss —
# it is hit only if a sample happens to land inside it, which is why ramming the
# pointer into the bottom often did nothing at all. A mouse pays for the wider
# target the way the pen does: only a *hovering* one counts, a held button means
# it is drawing.
_MOUSE_ZONE = 26
_COLD_ZONE = 96
_GRACE_MS = 420

# A stylus cannot be driven into the edge: there is no pointer to push against
# it, only a pen that lands wherever it lands, and the last few px of the glass
# are under the bezel anyway. So the pen gets a band — roughly the island's own
# height, i.e. "hover where it would be" — and pays for the wider target with a
# dwell: a pen on its way down to write passes through, a pen parked there is
# asking for something. Ink is never a summons: only a *hovering* pen counts.
_PEN_ZONE = 64
_PEN_DWELL_MS = 300

# The options cost a glance to notice and a beat to settle, so they are not
# worth paying for a pointer that was only ever passing over the pen on its way
# to the laser. Long enough that crossing a button never opens them, short
# enough that meaning to open them doesn't feel like waiting.
_OPTIONS_DWELL_MS = 450

_DEFAULTS = {
    True: dict(bg="#262624", border="#3e3e38", text="#e8e5dc", muted="#9a978d",
               accent="#d97757", checked="#3a302b"),
    False: dict(bg="#fdfcf8", border="#dad9d4", text="#3d3929", muted="#8a8678",
                accent="#c96442", checked="#f5ddd0"),
}


class _ToolButton(QToolButton):
    """A tool button that reports hover, so the island can offer its slider."""

    hovered = pyqtSignal(object)  # ToolType
    unhovered = pyqtSignal()

    def __init__(self, tool_type: ToolType, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tool_type = tool_type

    def enterEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self.hovered.emit(self.tool_type)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self.unhovered.emit()
        super().leaveEvent(event)


class _SwatchButton(QToolButton):
    """One ink colour, drawn rather than iconised.

    The rim is what keeps white ink visible on the light island and black ink
    on the dark one, so it has to flip with the theme — an icon would mean
    re-rendering a pixmap per swatch on every theme change.
    """

    def __init__(self, color: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.color = color
        self._rim = QColor(0, 0, 0, 60)
        self.setCheckable(True)
        self.setFixedSize(_SWATCH_BTN, _SWATCH_BTN)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_rim(self, rim: QColor) -> None:
        self._rim = QColor(rim)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        dot = QRectF(0.0, 0.0, _SWATCH_DOT, _SWATCH_DOT)
        dot.moveCenter(QRectF(self.rect()).center())
        p.setBrush(QColor(self.color))
        p.setPen(QPen(self._rim, 1.0))
        p.drawEllipse(dot)
        p.end()


class PresentationToolbar(QWidget):
    """Floating tool island for a running presentation.

    The widget is :attr:`PAD` larger than the island it draws — that slack is
    where the shadow falls. Position with :meth:`move_card`; the window reads
    :meth:`card_rect` to know where the island actually is.
    """

    tool_changed = pyqtSignal(object)  # ToolType
    width_changed = pyqtSignal(float)
    color_changed = pyqtSignal(str)
    text_size_changed = pyqtSignal(int)
    # The island changes height when a slider is revealed, and it is anchored
    # to the bottom edge — so the window has to re-place it, not just repaint.
    geometry_changed = pyqtSignal()

    PAD = 12
    RADIUS = 18.0

    def __init__(self, view, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("presentationToolbar")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)

        self._view = view
        self._active_tool = ToolType.LASER
        self._options_tool: ToolType | None = None
        self._pending_options: ToolType | None = None
        self._pen_width = 2.5
        self._pen_color = "#ffffff"
        self._text_size = 16
        self._dark = True
        self._tint = QColor(38, 38, 36, 210)
        self._revealed = False
        self._watching = False
        self._last_was_pen = False

        self._build_ui()

        self._grace = QTimer(self)
        self._grace.setSingleShot(True)
        self._grace.setInterval(_GRACE_MS)
        self._grace.timeout.connect(self._on_grace)

        self._dwell = QTimer(self)
        self._dwell.setSingleShot(True)
        self._dwell.setInterval(_PEN_DWELL_MS)
        self._dwell.timeout.connect(self._reveal)

        self._options_dwell = QTimer(self)
        self._options_dwell.setSingleShot(True)
        self._options_dwell.setInterval(_OPTIONS_DWELL_MS)
        self._options_dwell.timeout.connect(self._on_options_dwell)

        self._fade_effect = QGraphicsOpacityEffect(self)
        self._fade_effect.setOpacity(1.0)
        self._fade_effect.setEnabled(False)
        self.setGraphicsEffect(self._fade_effect)
        self._fade = QPropertyAnimation(self._fade_effect, b"opacity", self)
        self._fade.setDuration(_REVEAL_MS)
        self._slide = QPropertyAnimation(self, b"pos", self)
        self._slide.setDuration(_REVEAL_MS)
        self._reveal_anim = QParallelAnimationGroup(self)
        self._reveal_anim.addAnimation(self._fade)
        self._reveal_anim.addAnimation(self._slide)
        self._reveal_anim.finished.connect(self._on_reveal_done)

        self._grow = QPropertyAnimation(self._slider_row, b"maximumHeight", self)
        self._grow.setDuration(_GROW_MS)
        self._grow.valueChanged.connect(lambda _: self._on_grow())
        self._grow.finished.connect(self._on_grow_done)

        self._grow_colors = QPropertyAnimation(
            self._swatch_row, b"maximumHeight", self
        )
        self._grow_colors.setDuration(_GROW_MS)
        self._grow_colors.valueChanged.connect(lambda _: self._on_grow())
        self._grow_colors.finished.connect(self._on_grow_done)

        self.set_theme(True, {})
        self.hide()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(self.PAD + 8, self.PAD + 6, self.PAD + 8, self.PAD + 6)
        outer.setSpacing(4)

        # ── ink colours, revealed by hovering the pen ─────────────────
        # Above the slider rather than below it, so the slider keeps the same
        # seat over the buttons whichever tool is being hovered.
        self._swatch_row = QWidget(self)
        self._swatch_row.setMaximumHeight(0)
        swatches = QGridLayout(self._swatch_row)
        swatches.setContentsMargins(6, 0, 6, 0)
        swatches.setSpacing(_SWATCH_GAP)
        # Not exclusive: an exclusive group refuses to let go of its checked
        # button, and a custom pen colour has to leave every swatch unchecked.
        self._swatch_group = QButtonGroup(self)
        self._swatch_group.setExclusive(False)
        self._swatches: dict[str, _SwatchButton] = {}
        for index, (name, color) in enumerate(PRESENTATION_COLORS):
            swatch = _SwatchButton(color, self._swatch_row)
            swatch.setToolTip(name)
            self._swatch_group.addButton(swatch)
            swatches.addWidget(swatch, index // _SWATCH_COLS, index % _SWATCH_COLS)
            self._swatches[color] = swatch
        outer.addWidget(self._swatch_row)

        # ── size slider, revealed by hovering the pen or the text button ──
        self._slider_row = QWidget(self)
        self._slider_row.setMaximumHeight(0)
        row = QHBoxLayout(self._slider_row)
        row.setContentsMargins(6, 0, 6, 0)
        row.setSpacing(8)

        self._slider = GlassSlider(Qt.Orientation.Horizontal, self._slider_row)
        self._slider.setFixedWidth(140)
        self._slider.valueChanged.connect(self._on_slider_moved)
        row.addWidget(self._slider)

        self._slider_label = QLabel("", self._slider_row)
        self._slider_label.setObjectName("presToolValue")
        self._slider_label.setFixedWidth(32)
        row.addWidget(self._slider_label)
        outer.addWidget(self._slider_row)

        # ── tools ─────────────────────────────────────────────────────
        self._tools_row = QWidget(self)
        tools = QHBoxLayout(self._tools_row)
        tools.setContentsMargins(4, 2, 4, 2)
        tools.setSpacing(6)

        self._group = QButtonGroup(self)
        self._buttons: dict[ToolType, QToolButton] = {}
        for ttype in PRESENTATION_TOOLS:
            btn = _ToolButton(ttype, self._tools_row)
            btn.setIcon(tool_icon(ttype, dark=self._dark))
            btn.setIconSize(QSize(22, 22))
            btn.setToolTip(_TOOLTIPS[ttype])
            btn.setCheckable(True)
            btn.setFixedSize(_BTN, _BTN)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("isToolButton", True)
            btn.hovered.connect(self._on_button_hovered)
            btn.unhovered.connect(self._on_button_unhovered)
            self._group.addButton(btn)
            tools.addWidget(btn)
            self._buttons[ttype] = btn
        outer.addWidget(self._tools_row)

        self._pill = SlidingPill(self._tools_row, self._active_tool_rect, radius=15.0)
        self._group.buttonClicked.connect(self._on_tool_clicked)

        self._swatch_pill = SlidingPill(
            self._swatch_row, self._active_swatch_rect, radius=_SWATCH_BTN / 2
        )
        self._swatch_group.buttonClicked.connect(self._on_swatch_clicked)
        self._sync_swatches()

    # ── overlay contract ─────────────────────────────────────────────
    def card_rect(self) -> QRect:
        return self.rect().adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)

    def card_geometry(self) -> QRect:
        return self.card_rect().translated(self.pos())

    def move_card(self, x: int, y: int) -> None:
        target = QPoint(x - self.PAD, y - self.PAD)
        if self._slide.state() == QAbstractAnimation.State.Running:
            self._slide.setEndValue(target)
            return
        self.move(target)

    def is_revealed(self) -> bool:
        return self._revealed

    # ── run lifecycle ────────────────────────────────────────────────
    def begin(self) -> None:
        """Start watching the bottom edge. The island stays hidden until hit."""
        if not self._watching:
            viewport = self._view.viewport()
            if viewport is not None:
                viewport.installEventFilter(self)
                self._watching = True
        self._collapse_options(animate=False)

    def end(self) -> None:
        if self._watching:
            viewport = self._view.viewport()
            if viewport is not None:
                viewport.removeEventFilter(self)
            self._watching = False
        self._grace.stop()
        self._dwell.stop()
        self._options_dwell.stop()
        self._reveal_anim.stop()
        self._revealed = False
        self._fade_effect.setEnabled(False)
        self.hide()

    # ── edge watching ────────────────────────────────────────────────
    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt override)
        if not self._watching:
            return super().eventFilter(obj, event)
        etype = event.type()
        if etype == QEvent.Type.MouseMove:
            self._last_was_pen = False
            hovering = event.buttons() == Qt.MouseButton.NoButton
            self._pointer_at(
                event.position().y(), _MOUSE_ZONE if hovering else 0, dwell=False
            )
        elif etype == QEvent.Type.TabletMove:
            # Pressure is the one reliable contact signal on this pen (the
            # barrel button fakes the press), and a pen on the glass is writing.
            self._last_was_pen = True
            hovering = event.pressure() <= 0.0
            self._pointer_at(
                event.position().y(), _PEN_ZONE if hovering else 0, dwell=True
            )
        elif etype == QEvent.Type.Leave and self._revealed:
            self._start_grace()
        # Never consume: the canvas still owns every one of these.
        return super().eventFilter(obj, event)

    def _pointer_at(self, y: float, hot: float, dwell: bool) -> None:
        """Route a pointer's height in the viewport to reveal or conceal.

        *hot* is how close to the bottom edge this pointer has to come to
        summon the island; 0 means it cannot (it is drawing).
        """
        viewport = self._view.viewport()
        if viewport is None:
            return
        distance = viewport.height() - y
        if hot and distance <= hot:
            if dwell and not self._revealed:
                if not self._dwell.isActive():
                    self._dwell.start()
                return
            self._dwell.stop()
            self._reveal()  # drops the grace timer, then no-ops if already up
        else:
            self._dwell.stop()
            if self._revealed:
                if distance > _COLD_ZONE:
                    self._start_grace()
                else:
                    # Inside the cold zone the island stays, whatever started a
                    # grace — leaving it upward for the canvas is a Leave, and
                    # without this the hysteresis it exists for never applies.
                    self._grace.stop()

    def enterEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self._grace.stop()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self._start_grace()
        super().leaveEvent(event)

    def _start_grace(self) -> None:
        if self._revealed:
            self._grace.start()

    def _on_grace(self) -> None:
        # Catches the case where the pointer crossed straight from the canvas
        # onto the island without a Leave landing first. It is a *mouse* fact,
        # though, and the stylus doesn't move the X pointer: a pen tap on a
        # button leaves the island under a cursor that isn't there, and it would
        # then never go away again. The pen needs no such check — its grace only
        # ever starts with it well clear of the island.
        #
        # Asked of the cursor rather than underMouse(): that flag is only as
        # fresh as the last enter/leave Qt chose to synthesise, and this island
        # both moves and resizes under a resting pointer, so it can be left
        # reading "under the mouse" for a mouse that has long since gone —
        # which stranded the island on screen for the rest of the talk.
        if self._last_was_pen or not self._cursor_over_card():
            self._conceal()

    def _cursor_over_card(self) -> bool:
        return self.card_rect().contains(self.mapFromGlobal(QCursor.pos()))

    def _reveal(self) -> None:
        self._grace.stop()
        if self._revealed:
            return
        self._revealed = True
        self._reveal_anim.stop()
        self.show()
        self.raise_()
        self._fade_effect.setEnabled(True)
        self.adjustSize()
        self.geometry_changed.emit()  # place it before it flies
        end = self.pos()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide.setStartValue(end + QPoint(0, self.height()))
        self._slide.setEndValue(end)
        self._slide.setEasingCurve(spring_curve())
        self._reveal_anim.start()

    def _conceal(self) -> None:
        if not self._revealed:
            return
        self._revealed = False
        self._collapse_options(animate=False)
        self._reveal_anim.stop()
        self._fade_effect.setEnabled(True)
        start = self.pos()
        self._fade.setStartValue(self._fade_effect.opacity())
        self._fade.setEndValue(0.0)
        self._fade.setEasingCurve(QEasingCurve.Type.InCubic)
        self._slide.setStartValue(start)
        self._slide.setEndValue(start + QPoint(0, self.height()))
        self._slide.setEasingCurve(QEasingCurve.Type.InCubic)
        self._reveal_anim.start()

    def _on_reveal_done(self) -> None:
        self._fade_effect.setEnabled(False)  # back to painting straight to screen
        self._fade_effect.setOpacity(1.0)
        if not self._revealed:
            self.hide()

    # ── tool options ─────────────────────────────────────────────────
    def _on_button_hovered(self, ttype: ToolType) -> None:
        if ttype not in _OPTION_TOOLS:
            self._collapse_options()
            return
        if self._options_tool is ttype:
            self._options_dwell.stop()
            return
        # The dwell guards the options *appearing*. Once they are up the
        # presenter has already looked down at them, and making them wait again
        # to see the other tool's would just read as lag.
        if self._options_tool is not None:
            self._expand_options(ttype)
            return
        self._pending_options = ttype
        self._options_dwell.start()

    def _on_button_unhovered(self) -> None:
        # Only ever cancels a pending reveal: options already on screen have to
        # survive the pointer leaving the button, because reaching up to a
        # colour or the slider *is* leaving the button.
        self._options_dwell.stop()
        self._pending_options = None

    def _on_options_dwell(self) -> None:
        if self._pending_options is not None:
            self._expand_options(self._pending_options)
            self._pending_options = None

    def _expand_options(self, ttype: ToolType) -> None:
        if self._options_tool is ttype:
            return
        self._options_tool = ttype
        blocker = QSignalBlocker(self._slider)
        if ttype == ToolType.PEN:
            # The docked toolbar's encoding: QSlider is integer-only, so
            # 1..30 maps to widths 0.5..15.0 in half-point steps.
            self._slider.setRange(1, 30)
            self._slider.setValue(int(self._pen_width * 2))
        else:
            self._slider.setRange(8, 72)
            self._slider.setValue(int(self._text_size))
        del blocker
        self._sync_slider_label()
        self._animate_row(self._grow, self._slider_row, _SLIDER_ROW_H)
        # Only ink has a colour; the text tool takes the docked toolbar's.
        self._animate_row(
            self._grow_colors,
            self._swatch_row,
            _SWATCH_ROW_H if ttype == ToolType.PEN else 0,
        )

    def _collapse_options(self, animate: bool = True) -> None:
        self._options_dwell.stop()
        self._pending_options = None
        self._options_tool = None
        if animate:
            self._animate_row(self._grow, self._slider_row, 0)
            self._animate_row(self._grow_colors, self._swatch_row, 0)
            return
        self._grow.stop()
        self._grow_colors.stop()
        self._slider_row.setMaximumHeight(0)
        self._swatch_row.setMaximumHeight(0)
        self.adjustSize()
        self.geometry_changed.emit()

    def _animate_row(
        self, anim: QPropertyAnimation, row: QWidget, height: int
    ) -> None:
        # Where the row is *going*, not where it is: crossing from the pen to
        # the text button inside the 190 ms leaves the colour row still on its
        # way up, and comparing against its current height would read that as
        # "already shut" and let it finish opening under the text options.
        running = anim.state() == QAbstractAnimation.State.Running
        current = anim.endValue() if running else row.maximumHeight()
        if current == height:
            return
        anim.stop()
        anim.setStartValue(row.maximumHeight())
        anim.setEndValue(height)
        anim.setEasingCurve(spring_curve() if height else QEasingCurve.Type.InCubic)
        anim.start()

    def _on_grow(self) -> None:
        # The island grows upward off a bottom anchor, so every frame has to
        # re-place it — otherwise it would grow down through the screen edge.
        self.adjustSize()
        self.geometry_changed.emit()

    def _on_grow_done(self) -> None:
        self._on_grow()

    def _on_slider_moved(self, value: int) -> None:
        if self._options_tool == ToolType.PEN:
            self._pen_width = value / 2.0
            self._sync_slider_label()
            self.width_changed.emit(self._pen_width)
        elif self._options_tool == ToolType.TEXT:
            self._text_size = int(value)
            self._sync_slider_label()
            self.text_size_changed.emit(self._text_size)

    def _sync_slider_label(self) -> None:
        if self._options_tool == ToolType.PEN:
            self._slider_label.setText(f"{self._pen_width:.1f}")
        elif self._options_tool == ToolType.TEXT:
            self._slider_label.setText(f"{self._text_size}")

    # ── state in ─────────────────────────────────────────────────────
    def set_active_tool(self, ttype: ToolType) -> None:
        self._active_tool = ttype
        for tool_type, button in self._buttons.items():
            is_active = tool_type == ttype
            if button.isChecked() != is_active:
                blocker = QSignalBlocker(button)
                button.setChecked(is_active)
                del blocker
        pill = getattr(self, "_pill", None)  # may fire mid-build
        if pill is not None:
            pill.sync()

    def set_pen_width(self, width: float) -> None:
        """Mirror the window's pen width without echoing it back."""
        self._pen_width = width
        if self._options_tool == ToolType.PEN:
            blocker = QSignalBlocker(self._slider)
            self._slider.setValue(int(width * 2))
            del blocker
            self._sync_slider_label()

    def set_pen_color(self, color: str) -> None:
        """Mirror the window's pen colour without echoing it back."""
        self._pen_color = QColor(color).name()
        self._sync_swatches()

    def _sync_swatches(self) -> None:
        for value, swatch in self._swatches.items():
            wanted = value == self._pen_color
            if swatch.isChecked() != wanted:
                blocker = QSignalBlocker(swatch)
                swatch.setChecked(wanted)
                del blocker
        pill = getattr(self, "_swatch_pill", None)  # may fire mid-build
        if pill is not None:
            pill.sync()

    def _active_swatch_rect(self):
        # A custom colour matches nothing, and the pill hides rather than lie
        # about which swatch the ink came from.
        swatch = self._swatches.get(self._pen_color)
        return swatch.geometry() if swatch is not None else None

    def _on_swatch_clicked(self, swatch) -> None:
        self._pen_color = swatch.color
        self._sync_swatches()
        release_pen_hover(swatch)
        self.color_changed.emit(swatch.color)
        # Reaching for an ink colour is reaching for the pen: picking red from
        # under the laser and then having to aim at the pen button too would be
        # two gestures for one intention.
        if self._active_tool is not ToolType.PEN:
            self.set_active_tool(ToolType.PEN)
            self.tool_changed.emit(ToolType.PEN)

    def set_text_size(self, size: int) -> None:
        self._text_size = int(size)
        if self._options_tool == ToolType.TEXT:
            blocker = QSignalBlocker(self._slider)
            self._slider.setValue(int(size))
            del blocker
            self._sync_slider_label()

    def _active_tool_rect(self):
        button = self._buttons.get(self._active_tool)
        return button.geometry() if button is not None else None

    def _on_tool_clicked(self, btn) -> None:
        ttype = btn.tool_type
        self.set_active_tool(ttype)
        # Release the grab before emitting, so the cursor the view applies in
        # response lands while the canvas — not this button — owns the stylus.
        release_pen_hover(btn)
        self.tool_changed.emit(ttype)

    # ── theme & paint ────────────────────────────────────────────────
    def set_theme(self, dark: bool, palette: dict) -> None:
        self._dark = dark
        d = _DEFAULTS[dark]

        def p(key, fallback):
            value = palette.get(key) if palette else None
            return value or fallback

        c = dict(
            bg=p("settings_bg", d["bg"]),
            border=p("group_border", d["border"]),
            text=p("text", d["text"]),
            muted=d["muted"],
            accent=p("checked_border", d["accent"]),
        )
        for ttype, button in self._buttons.items():
            button.setIcon(tool_icon(ttype, dark=dark))

        fill = QColor(c["accent"])
        fill.setAlpha(70 if dark else 55)
        edge = QColor(255, 255, 255, 70 if dark else 130)
        self._pill.set_colors(fill, edge)
        self._swatch_pill.set_colors(fill, edge)
        rim = QColor(255, 255, 255, 90) if dark else QColor(0, 0, 0, 60)
        for swatch in self._swatches.values():
            swatch.set_rim(rim)
        self._slider.set_theme(
            QColor(c["border"]), QColor(c["accent"]), dark
        )

        self._tint = QColor(c["bg"])
        self._tint.setAlpha(214 if dark else 206)
        # Checked/hover backgrounds stay transparent: the pill *is* the
        # selection, and a second lozenge under it reads as a double highlight.
        r = css_radius
        self.setStyleSheet(f"""
            QWidget#presentationToolbar {{ background: transparent; }}
            QLabel#presToolValue {{ color: {c['muted']}; font-size: 12px; }}
            QToolButton {{
                background: transparent; border: none; border-radius: {r(15)}px;
            }}
            QToolButton:checked {{ background: transparent; }}
        """)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        card = QRectF(self.card_rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        paint_island(p, card, self._tint, self._dark, self.RADIUS)
        p.end()
