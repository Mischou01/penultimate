"""One field that reaches every command, action and settings page.

Every action in the app already has a stable id in ``core/shortcuts.py`` and a
way to be fired without its key (``ShortcutManager.trigger``) — the same road
the voice assistant takes. So this is a list and a filter over things that
already exist, not a second copy of the menus, and an action added to the
registry turns up here on its own.

Things to *do*, and nothing else. Pages were in it once and made it a worse
launcher: a notebook has far more pages than commands, so they buried what the
field is for behind a list the sidebar and Ctrl+F already answer better.

A ``Qt.Popup`` like the connections picker, and for the same two reasons: the
canvas eats tablet events over anything parented to its viewport, and a real
popup gets outside-click dismissal for free.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from PyQt6.QtCore import QEvent, QPointF, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import QLabel, QLineEdit, QListWidgetItem, QVBoxLayout, QWidget

from ..core.glass_menu import capture_backdrop
from ..core.glass_popup import css_radius, mean_color, paint_glass, tinted
from ..core.island import paint_shadow
from ..core.sliding_pill import PillListWidget, hover_colors
from .connections_popup import RowDelegate

_ROLE_PAYLOAD = Qt.ItemDataRole.UserRole  # (kind, value)
_ROLE_LABEL = Qt.ItemDataRole.UserRole + 1
_ROLE_NOTE = Qt.ItemDataRole.UserRole + 2
_ROLE_GLYPH = Qt.ItemDataRole.UserRole + 3

_ROW_H = 34
_MAX_ROWS = 9
_GLYPH_BOX = 26.0  # the column the glyph sits in, left of every label

# What an empty field leads with, and the tie-break between two equally good
# matches: something you do beats a door to a preference about it.
_KIND_ORDER = {"command": 0, "action": 1, "settings": 2}


@dataclass(frozen=True)
class Command:
    """One row: something the palette can do."""

    kind: str  # "command" | "action" | "settings"
    value: str  # action id, or settings category
    label: str
    note: str = ""  # the dim right-hand column — a key, or where it lives
    # Words that should find this row without being in its label: the tool
    # names people use ("rubber" for the eraser).
    keywords: tuple[str, ...] = field(default=())
    # Which glyph the row wears — the family it belongs to, spelled as the
    # registry spells it ("Editing", "Notebook"). Unknown draws the plain dot.
    glyph: str = ""

    def haystack(self) -> str:
        return " ".join((self.label, self.note, *self.keywords)).lower()


def _subsequence_span(needle: str, hay: str) -> int | None:
    """How much of *hay* the letters of *needle* have to be spread over.

    None when they cannot be threaded through it in order. The span is the
    ranking: "tglfs" lands tightly on "Toggle fullscreen" and loosely on
    everything else it happens to fit, which is the difference between a
    match worth showing and one that is just noise below it.
    """
    at = -1
    first = -1
    for char in needle:
        at = hay.find(char, at + 1)
        if at < 0:
            return None
        if first < 0:
            first = at
    return at - first


def _score(needle: str, command: Command) -> tuple | None:
    """How well *command* answers *needle*, or None if it doesn't.

    Ranked so the obvious readings win, in tiers: a label that starts with
    what was typed, then one that contains it whole, then a run of word
    initials, then the letters threaded through the label, and last through
    everything else the row is findable by. Lower sorts first.
    """
    label = command.label.lower()
    kind = _KIND_ORDER.get(command.kind, 9)
    if not needle or label.startswith(needle):
        return (0, kind, label)
    if needle in label:
        return (1, label.index(needle), kind, label)

    initials = "".join(word[0] for word in label.split() if word)
    if needle in initials:
        return (2, kind, label)

    span = _subsequence_span(needle, label)
    if span is not None:
        return (3, span, kind, label)

    # Last, what the row is findable by without being called it — the family
    # it is in, the words people use for it. Whole, not threaded: every
    # settings page is filed under "preferences", and letting letters thread
    # through that put all ten of them under "pres" ahead of nothing at all.
    if len(needle) < 3:
        return None
    at = command.haystack().find(needle)
    return None if at < 0 else (4, at, kind, label)


# ── Glyphs ───────────────────────────────────────────────────────────
# Line art in the app's own hand — the same monoline the tool icons are drawn
# in (``toolbar.tool_icon``), one stroke weight, one colour, no fills. One per
# family rather than one per row: forty distinct pictures would be decoration,
# while nine let you see where you are in the list without reading it.
#
# Each draws inside a 16x16 box the caller has already translated to.


def _editing(path: QPainterPath) -> None:
    """Undo: an arrow curving back on itself."""
    path.moveTo(4.5, 6.5)
    path.arcTo(QRectF(2.5, 3.5, 11.0, 9.0), 160.0, -280.0)
    path.moveTo(2.0, 3.0)
    path.lineTo(4.5, 6.5)
    path.lineTo(8.0, 5.0)


def _file(path: QPainterPath) -> None:
    """A sheet with the corner turned down."""
    path.moveTo(9.0, 2.0)
    path.lineTo(3.5, 2.0)
    path.lineTo(3.5, 14.0)
    path.lineTo(13.0, 14.0)
    path.lineTo(13.0, 6.0)
    path.lineTo(9.0, 2.0)
    path.lineTo(9.0, 6.0)
    path.lineTo(13.0, 6.0)


def _view(path: QPainterPath) -> None:
    """A magnifier."""
    path.addEllipse(QPointF(7.0, 7.0), 4.6, 4.6)
    path.moveTo(10.4, 10.4)
    path.lineTo(14.0, 14.0)


def _navigation(path: QPainterPath) -> None:
    """An arrow leaving for somewhere."""
    path.moveTo(2.5, 8.0)
    path.lineTo(13.5, 8.0)
    path.moveTo(9.5, 4.0)
    path.lineTo(13.5, 8.0)
    path.lineTo(9.5, 12.0)


def _tools(path: QPainterPath) -> None:
    """A pen held at the angle the pen tool's own icon holds one."""
    path.moveTo(2.2, 13.8)
    path.lineTo(3.4, 10.2)
    path.lineTo(10.4, 3.2)
    path.lineTo(12.8, 5.6)
    path.lineTo(5.8, 12.6)
    path.lineTo(2.2, 13.8)
    path.moveTo(9.0, 4.6)  # the collar above the nib
    path.lineTo(11.4, 7.0)


def _presentation(path: QPainterPath) -> None:
    """A screen on a stand."""
    path.addRoundedRect(QRectF(2.0, 2.5, 12.0, 8.5), 1.6, 1.6)
    path.moveTo(8.0, 11.0)
    path.lineTo(8.0, 14.0)
    path.moveTo(5.0, 14.0)
    path.lineTo(11.0, 14.0)


def _notebook(path: QPainterPath) -> None:
    """A book, spine on the left."""
    path.moveTo(4.0, 2.5)
    path.lineTo(13.0, 2.5)
    path.lineTo(13.0, 13.5)
    path.lineTo(4.0, 13.5)
    path.lineTo(4.0, 2.5)
    path.moveTo(6.5, 2.5)
    path.lineTo(6.5, 13.5)


def _settings(path: QPainterPath) -> None:
    """Two sliders, each with its knob at a different stop."""
    for y, knob in ((5.5, 10.0), (10.5, 6.0)):
        path.moveTo(2.5, y)
        path.lineTo(13.5, y)
        path.addEllipse(QPointF(knob, y), 1.9, 1.9)


def _help(path: QPainterPath) -> None:
    """A ringed question mark, without the fussy tail."""
    path.addEllipse(QPointF(8.0, 8.0), 5.8, 5.8)
    path.moveTo(6.2, 6.3)
    path.cubicTo(6.6, 4.4, 9.6, 4.4, 9.8, 6.3)
    path.cubicTo(10.0, 8.0, 8.0, 8.0, 8.0, 9.8)
    path.addEllipse(QPointF(8.0, 11.7), 0.5, 0.5)


def _dot(path: QPainterPath) -> None:
    """The fallback: a row that belongs to no family still lines up."""
    path.addEllipse(QPointF(8.0, 8.0), 2.2, 2.2)


# Keyed on what the registry and the window already call these families, so a
# new shortcut category shows up here by being spelled the same way.
_GLYPHS = {
    "editing": _editing,
    "file": _file,
    "view & zoom": _view,
    "navigation": _navigation,
    "tools": _tools,
    "presentation": _presentation,
    "notebook": _notebook,
    "settings": _settings,
    "help": _help,
}


def paint_glyph(painter: QPainter, box: QRectF, key: str, color: QColor) -> None:
    """Draw the *key* family's glyph, centred in *box*."""
    path = QPainterPath()
    _GLYPHS.get(key.strip().lower(), _dot)(path)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.translate(box.center().x() - 8.0, box.center().y() - 8.0)
    painter.setPen(
        QPen(
            color,
            1.45,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
    )
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(path)
    painter.restore()


class PaletteRowDelegate(RowDelegate):
    """The shared row, with a family glyph in a column of its own."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.indent = _GLYPH_BOX
        self._glyph = QColor("#9a978d")

    def set_colors(self, text: QColor, muted: QColor) -> None:
        super().set_colors(text, muted)
        # Between the label and the note: present enough to scan down, quiet
        # enough that forty of them are not the loudest thing on the card.
        self._glyph = QColor(text)
        self._glyph.setAlpha(150)

    def paint(self, painter: QPainter, option, index) -> None:
        super().paint(painter, option, index)
        rect = QRectF(option.rect)
        paint_glyph(
            painter,
            QRectF(rect.left() + 9.0, rect.top(), _GLYPH_BOX, rect.height()),
            str(index.data(_ROLE_GLYPH) or ""),
            self._glyph,
        )


class CommandPalette(QWidget):
    """Filter-as-you-type over everything the app can do."""

    chosen = pyqtSignal(str, str)  # kind, value

    PAD = 11  # shadow slack around the glass card
    RADIUS = 16.0
    CARD_W = 460

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("commandPalette")
        self.setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, True)

        self._dark = True
        self._tint = QColor(38, 38, 36, 208)
        self._backdrop: QPixmap | None = None
        self._backdrop_mean: QColor | None = None
        self._commands: list[Command] = []

        outer = QVBoxLayout(self)
        inset = self.PAD + 5
        outer.setContentsMargins(inset, inset, inset, inset)
        outer.setSpacing(8)

        self._field = QLineEdit(self)
        self._field.setObjectName("paletteField")
        self._field.setPlaceholderText("Run a command…")
        self._field.setFixedHeight(36)
        self._field.textChanged.connect(lambda _t: self._refill())
        self._field.installEventFilter(self)
        outer.addWidget(self._field)

        self._list = PillListWidget(self, radius=8.0)
        self._list.setObjectName("paletteList")
        self._list.setItemDelegate(PaletteRowDelegate(self._list))
        self._list.itemClicked.connect(lambda _i: self._activate())
        outer.addWidget(self._list)

        # Stands in for the list when nothing matches, so the card does not
        # collapse to a bare field with no explanation.
        self._empty = QLabel("Nothing matches that", self)
        self._empty.setObjectName("paletteEmpty")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.setFixedHeight(_ROW_H)
        self._empty.hide()
        outer.addWidget(self._empty)

        self.setFixedWidth(self.CARD_W + 2 * self.PAD)
        self.set_theme(True, {})

    # ── public API ───────────────────────────────────────────────────
    def open_over(self, host: QWidget, commands: list[Command]) -> None:
        """Show near the top of *host*, the way a launcher drops down."""
        self._commands = list(commands)
        self._field.clear()
        self._refill()

        self.adjustSize()
        top_left = host.mapToGlobal(host.rect().topLeft())
        x = top_left.x() + (host.width() - self.width()) // 2
        y = top_left.y() + max(48, int(host.height() * 0.13)) - self.PAD
        screen = self.screen().availableGeometry() if self.screen() else QRect()
        if not screen.isNull():
            x = min(max(x, screen.left()), screen.right() - self.width())
            y = min(max(y, screen.top()), screen.bottom() - self.height())
        self.move(int(x), int(y))
        self.show()
        # The backdrop is the window behind us, so it can only be grabbed once
        # this popup has a position — and before it paints its own glass.
        self._backdrop = capture_backdrop(self, self._card_rect())
        self._backdrop_mean = mean_color(self._backdrop)
        self._field.setFocus(Qt.FocusReason.PopupFocusReason)
        self.update()

    # ── contents ─────────────────────────────────────────────────────
    def _refill(self) -> None:
        needle = self._field.text().strip().lower()
        scored = []
        for command in self._commands:
            rank = _score(needle, command)
            if rank is not None:
                scored.append((rank, command))
        scored.sort(key=lambda pair: pair[0])

        self._list.drop_pill()
        self._list.clear()
        for _rank, command in scored[:60]:
            item = QListWidgetItem()
            item.setData(_ROLE_PAYLOAD, (command.kind, command.value))
            item.setData(_ROLE_LABEL, command.label)
            item.setData(_ROLE_NOTE, command.note)
            item.setData(_ROLE_GLYPH, command.glyph)
            self._list.addItem(item)

        count = self._list.count()
        self._list.setVisible(count > 0)
        self._empty.setVisible(count == 0)
        if count:
            self._list.setFixedHeight(min(count, _MAX_ROWS) * _ROW_H + 6)
            self._list.setCurrentRow(0)
            self._list.sync_pill(animate=False)
        self.adjustSize()
        self.setFixedWidth(self.CARD_W + 2 * self.PAD)

    def _activate(self) -> None:
        item = self._list.currentItem()
        if item is None:
            return
        kind, value = item.data(_ROLE_PAYLOAD)
        self.hide()
        # Next tick, not now: a popup holds the mouse and keyboard grab, and a
        # command that opens one of the app's in-window modals while it is
        # still held gives you a window nothing can dismiss (see
        # core/glass_popup.close_active_popups). Hiding queues the release;
        # this lets it happen first.
        QTimer.singleShot(0, lambda: self.chosen.emit(kind, value))

    def _move_selection(self, delta: int) -> None:
        count = self._list.count()
        if count:
            row = self._list.currentRow()
            self._list.setCurrentRow((row + delta) % count if row >= 0 else 0)

    def eventFilter(self, obj, event) -> bool:
        if obj is self._field and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Tab):
                self._move_selection(1)
                return True
            if key in (Qt.Key.Key_Up, Qt.Key.Key_Backtab):
                self._move_selection(-1)
                return True
            if key == Qt.Key.Key_PageDown:
                self._move_selection(_MAX_ROWS - 1)
                return True
            if key == Qt.Key.Key_PageUp:
                self._move_selection(-(_MAX_ROWS - 1))
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._activate()
                return True
            if key == Qt.Key.Key_Escape:
                self.hide()
                return True
        return super().eventFilter(obj, event)

    # ── glass ────────────────────────────────────────────────────────
    def _card_rect(self) -> QRect:
        return self.rect().adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)

    def set_theme(self, dark: bool, palette: dict) -> None:
        self._dark = dark

        def p(key: str, fallback: str) -> str:
            return (palette.get(key) if palette else None) or fallback

        bg = p("settings_bg", "#262624" if dark else "#faf9f5")
        border = p("group_border", "#3e3e38" if dark else "#dad9d4")
        field = p("combo_popup_bg", "#30302e" if dark else "#fdfcf8")
        text = p("text", "#e8e5dc" if dark else "#3d3929")
        muted = p("muted_text", "#9a978d" if dark else "#8a8678")
        accent = p("checked_border", "#d97757" if dark else "#c96442")

        delegate = self._list.itemDelegate()
        if isinstance(delegate, RowDelegate):
            delegate.set_colors(QColor(text), QColor(muted))

        fill = QColor(p("checked", "#3a302b" if dark else "#f5ddd0"))
        fill.setAlpha(165 if dark else 150)
        hover_fill, hover_edge = hover_colors(dark)
        self._list.set_pill_colors(
            fill, QColor(255, 255, 255, 70 if dark else 130), hover_fill, hover_edge
        )

        self._tint = QColor(bg)
        self._tint.setAlpha(210 if dark else 202)
        r = css_radius
        self.setStyleSheet(f"""
            QWidget#commandPalette {{ background: transparent; }}
            QLineEdit#paletteField {{
                background: {field};
                border: 1px solid {border};
                border-radius: {r(10)}px;
                padding: 0px 12px;
                color: {text};
                font-size: 14px;
                selection-background-color: {accent};
                selection-color: #fffaf6;
            }}
            QLineEdit#paletteField:focus {{ border: 1px solid {accent}; }}
            QLabel#paletteEmpty {{ color: {muted}; font-size: 13px; }}
            QListWidget#paletteList {{
                background: transparent; border: none; outline: none;
            }}
            QListWidget#paletteList::item {{
                border: none; background: transparent;
            }}
        """)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = QRectF(self._card_rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        paint_shadow(painter, card, self.RADIUS, self._dark)
        paint_glass(
            painter,
            card,
            self.RADIUS,
            self._backdrop,
            tinted(self._tint, self._backdrop_mean),
            self._dark,
        )
        painter.end()


def key_note(binding: str) -> str:
    """A shortcut as the palette shows it — native spelling, or nothing."""
    if not binding:
        return ""
    return QKeySequence(binding).toString(QKeySequence.SequenceFormat.NativeText)
