"""Modal prompts drawn from the app's own glass instead of the platform's.

``QMessageBox`` drops a system dialog into the middle of a program that is
otherwise one continuous material, and on Wayland we get no say over where it
lands. This is the same card the presentation prompt uses, raised as a child of
the main window: a dimming scrim over everything, one glass panel on top, and a
nested event loop so callers still read like ``if confirm(...): ...``.

Four entry points cover every prompt in the app:

* :func:`glass_info` / :func:`glass_warn` — say something, one button back.
* :func:`glass_confirm` — a yes/no with the destructive branch marked as such.
* :func:`glass_choose` — pick one of several; a row of buttons for a handful,
  a scrolling list once there are more than fit comfortably.
* :func:`glass_gauntlet` — a yes/no that cannot be answered by reflex: boxes to
  tick and a name to type before the confirm button will take a click.
"""

from __future__ import annotations

import html
import re
from typing import Any, Callable, Sequence

from PySide6.QtCore import (
    QAbstractAnimation,
    QCoreApplication,
    QEasingCurve,
    QEvent,
    QEventLoop,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QRectF,
    QSize,
    QTimer,
    QUrl,
    QVariantAnimation,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from . import motion
from .glass_popup import (
    blur_pixmap,
    close_active_popups,
    css_color,
    css_radius,
    is_plain,
    mean_color,
    paint_glass,
    radius_for,
    tinted,
)
from .emoji_font import font_stack_css
from .island import paint_shadow
from .sliding_pill import spring_curve
from .smooth_scroll import attach_smooth_scrolling, hide_scrollbars
from .tick_box import TickBox
from .theme import SANS, Theme, of

__all__ = [
    "glass_info",
    "glass_warn",
    "glass_confirm",
    "glass_text",
    "glass_choose",
    "glass_number",
    "glass_form",
]

CARD_W = 400
# One field and its two buttons, nothing else — a card the width of a prose
# paragraph would be a window pretending a number is a question.
COMPACT_CARD_W = 236
RADIUS = 16.0
_FADE_MS = 150
_RISE = 10
# Above this many choices a row of buttons stops being readable.
_MAX_BUTTON_CHOICES = 3
# The card's own button metrics, quoted from the style sheet below.
_BUTTON_PAD_X = 16
_BUTTON_FONT_PX = 13
# Room left between a widened card and the window edge.
_CARD_INSET = 48

# Input the rest of the app must not see while a prompt is up.
_BLOCKED = {
    QEvent.Type.KeyPress,
    QEvent.Type.KeyRelease,
    QEvent.Type.ShortcutOverride,
    QEvent.Type.Shortcut,
    QEvent.Type.MouseButtonPress,
    QEvent.Type.MouseButtonRelease,
    QEvent.Type.MouseButtonDblClick,
    QEvent.Type.Wheel,
    QEvent.Type.TabletPress,
    QEvent.Type.TabletRelease,
    QEvent.Type.TabletMove,
}

# Sentinels: the accept button means "whatever the picker currently holds".
_LIST_PICK = object()
_SPIN_PICK = object()
_TEXT_PICK = object()

_ICON_PX = 15


def _folder_icon(color: QColor) -> QIcon:
    """A hairline folder glyph in *color* — the platform's is the wrong material."""
    pixmap = QPixmap(_ICON_PX * 3, _ICON_PX * 3)
    pixmap.setDevicePixelRatio(3.0)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(color, 1.2)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    outline = QPainterPath()
    outline.moveTo(1.2, 12.6)
    outline.lineTo(1.2, 3.0)
    outline.lineTo(5.6, 3.0)
    outline.lineTo(7.0, 4.8)
    outline.lineTo(13.8, 4.8)
    outline.lineTo(13.8, 12.6)
    outline.closeSubpath()
    painter.drawPath(outline)
    painter.end()
    return QIcon(pixmap)


def open_containing_folder(path: str) -> bool:
    """Show *path* in the desktop's file manager — the folder it is in, or itself."""
    import os

    target = os.path.abspath(path)
    folder = target if os.path.isdir(target) else os.path.dirname(target)
    return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(folder or ".")))


# A web address in a prompt's words, up to the punctuation that closes the
# sentence round it.
_URL = re.compile(r"https?://[^\s<>\"]+[^\s<>\".,;:!?)…]")


def _with_links(words: str, colour: str) -> str:
    """*words* as rich text, each web address in them a link."""
    parts, end = [], 0
    for found in _URL.finditer(words):
        url = html.escape(found.group())
        parts.append(html.escape(words[end : found.start()]))
        parts.append(f'<a href="{url}" style="color: {colour};">{url}</a>')
        end = found.end()
    parts.append(html.escape(words[end:]))
    return "".join(parts).replace("\n", "<br>")


class _PathButton(QPushButton):
    """The written file's path, elided to fit and clickable to open its folder.

    Elision has to happen against the real width: the card is a fixed 400 px but
    the label's share of it is only known once the layout has run, and a path
    long enough to need this is exactly the one that would otherwise widen the
    card past it.
    """

    def __init__(self, parent: QWidget, path: str) -> None:
        super().__init__(parent)
        self.path = path
        self.setObjectName("dlgPath")
        self.setToolTip(path)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setIconSize(QSize(_ICON_PX, _ICON_PX))
        self.setMinimumHeight(32)

    def resizeEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(a0)
        # Left, so the file's own name survives — it is what the eye looks for.
        room = self.width() - self.iconSize().width() - 34
        self.setText(
            QFontMetrics(self.font()).elidedText(
                self.path, Qt.TextElideMode.ElideLeft, max(40, room)
            )
        )


class _HoldButton(QPushButton):
    """A confirm that has to be held down while it fills, rather than clicked.

    Letting go early drains it again, so a press that was not meant has to be
    kept up for the whole duration to do anything. Space holds it too.
    """

    held = Signal()

    def __init__(self, label: str, parent: QWidget, duration_ms: int) -> None:
        super().__init__(label, parent)
        self._duration = duration_ms
        self._progress = 0.0
        self._filling = False
        # Not motion.timed: this is a safety delay, not decoration, so turning
        # Motion off must not shorten it.
        self._fill = QVariantAnimation(self)
        self._fill.valueChanged.connect(self._set_progress)
        self._fill.finished.connect(self._on_finished)

    @property
    def progress(self) -> float:
        return self._progress

    def _set_progress(self, value: object) -> None:
        self._progress = float(value)  # type: ignore[arg-type]
        self.update()

    def _run_to(self, end: float, ms: float) -> None:
        self._fill.stop()
        self._filling = end > self._progress
        self._fill.setStartValue(self._progress)
        self._fill.setEndValue(end)
        self._fill.setDuration(max(1, int(ms)))
        self._fill.start()

    def press(self) -> None:
        if self.isEnabled():
            self.setDown(True)
            self._run_to(1.0, self._duration * (1.0 - self._progress))

    def let_go(self) -> None:
        self.setDown(False)
        if self._progress < 1.0:
            self._run_to(0.0, 250 * self._progress)

    def _on_finished(self) -> None:
        if self._filling and self._progress >= 1.0:
            self.held.emit()

    def changeEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().changeEvent(a0)
        if a0 is not None and a0.type() == QEvent.Type.EnabledChange and not self.isEnabled():
            self._fill.stop()
            self._set_progress(0.0)

    def mousePressEvent(self, e) -> None:  # noqa: N802 (Qt override)
        if e is not None and e.button() == Qt.MouseButton.LeftButton:
            self.press()
            e.accept()

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802 (Qt override)
        if e is not None and e.button() == Qt.MouseButton.LeftButton:
            self.let_go()
            e.accept()

    def keyPressEvent(self, e) -> None:  # noqa: N802 (Qt override)
        if e is not None and e.key() == Qt.Key.Key_Space:
            if not e.isAutoRepeat():
                self.press()
            return
        super().keyPressEvent(e)

    def keyReleaseEvent(self, e) -> None:  # noqa: N802 (Qt override)
        if e is not None and e.key() == Qt.Key.Key_Space:
            if not e.isAutoRepeat():
                self.let_go()
            return
        super().keyReleaseEvent(e)

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().paintEvent(a0)
        if self._progress <= 0.0:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        shape = QPainterPath()
        radius = radius_for(10.0)
        shape.addRoundedRect(QRectF(self.rect()), radius, radius)
        p.setClipPath(shape)
        filled = QRectF(0, 0, self.width() * self._progress, self.height())
        p.fillRect(filled, QColor(255, 255, 255, 80))
        # A bright edge where the fill has got to, so the movement reads even
        # on a small button.
        p.fillRect(QRectF(filled.right() - 2, 0, 2, self.height()), QColor(255, 255, 255, 170))
        p.end()


class GlassDialog(QWidget):
    """A frosted, modal card centred over the window that owns *host*.

    Built and run through the module-level helpers; construct it directly only
    when a prompt needs something they do not offer.
    """

    def __init__(
        self,
        host: QWidget,
        *,
        title: str,
        message: str = "",
        detail: str = "",
        choices: Sequence[tuple[str, Any]] = (),
        buttons: Sequence[tuple[str, Any, str]] = (),
        spin: tuple[int, int, int] | None = None,
        text: str | None = None,
        placeholder: str = "",
        default_index: int = 0,
        cancel_value: Any = None,
        tone: str = "normal",
        path: str = "",
        compact: bool = False,
        confirm: str = "Go",
        checks: Sequence[str] = (),
        verify: str = "",
        verify_label: str = "",
        options: Sequence[tuple[str, bool]] = (),
        secret: bool = False,
        body: QWidget | None = None,
        listing: Sequence[tuple[str, str]] = (),
        wait_s: int = 0,
        hold_ms: int = 0,
        sticky: bool = False,
    ) -> None:
        super().__init__(host)
        self.setObjectName("glassDialog")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._host = host
        self._compact = compact
        self._confirm = confirm
        self._cancel_value = cancel_value
        self._result = cancel_value
        self._loop: QEventLoop | None = None
        self._list: QListWidget | None = None
        self._spin: QSpinBox | None = None
        self._text: QLineEdit | None = None
        self._path_button: _PathButton | None = None
        # Labels with a web address in them, and their words: the link takes
        # its colour from the theme, so the text is made in _apply_theme.
        self._linked: list[tuple[QLabel, str]] = []
        self._default_button: QPushButton | None = None
        self._checks: list[QCheckBox] = []
        #: Each of *options*' ticks as it stands. A plain list on purpose: the
        #: caller keeps it, since the dialog deletes itself before exec returns.
        self.option_states: list[bool] = [checked for _label, checked in options]
        self._verify = verify
        self._verify_field: QLineEdit | None = None
        self._gate_button: QPushButton | None = None
        self._gate_label = ""
        # Seconds before the confirm button may be pressed at all, counted
        # from when the card is shown: time to read what it is about to do.
        self._wait_left = wait_s
        self._wait_timer: QTimer | None = None
        self._hold_ms = hold_ms
        # Answered by its buttons alone: a click beside it is no answer.
        self._sticky = sticky
        self._action_buttons: list[QPushButton] = []
        self._action_row: QHBoxLayout | None = None
        self._action_column: QVBoxLayout | None = None
        self._default_value: Any = cancel_value
        self._backdrop: QPixmap | None = None
        self._backdrop_mean: QColor | None = None

        theme = of(host)
        self._dark = theme.dark
        self._tone = tone
        self._scrim = QColor(0, 0, 0, 110 if theme.dark else 60)

        self._build(
            title, message, detail, choices, buttons, spin, default_index, path,
            checks, verify_label, text, placeholder, options, listing=listing,
        )
        if secret and self._text is not None:
            self._text.setEchoMode(QLineEdit.EchoMode.Password)
        # A caller's own fields, between the words and the buttons.
        self._body = body
        if body is not None:
            inner = self._card.layout()
            inner.insertWidget(inner.count() - 1, body)
        self._apply_theme(theme)
        self._fit_actions()

        self._fade_effect = QGraphicsOpacityEffect(self)
        self._fade_effect.setOpacity(1.0)
        self._fade_effect.setEnabled(False)
        self.setGraphicsEffect(self._fade_effect)
        self._fade = QPropertyAnimation(self._fade_effect, b"opacity", self)
        motion.timed(self._fade, _FADE_MS)
        # The card rises, not the whole overlay: shifting the overlay would
        # drag the scrim off the bottom edge of the window with it.
        self._slide = QPropertyAnimation(self._card, b"pos", self)
        motion.timed(self._slide, _FADE_MS)
        self._open_anim = QParallelAnimationGroup(self)
        self._open_anim.addAnimation(self._fade)
        self._open_anim.addAnimation(self._slide)
        self._open_anim.finished.connect(self._on_open_done)

    # ── construction ─────────────────────────────────────────────────
    def _build(  # noqa: C901
        self,
        title: str,
        message: str,
        detail: str,
        choices: Sequence[tuple[str, Any]],
        buttons: Sequence[tuple[str, Any, str]],
        spin: tuple[int, int, int] | None,
        default_index: int,
        path: str = "",
        checks: Sequence[str] = (),
        verify_label: str = "",
        text: str | None = None,
        placeholder: str = "",
        options: Sequence[tuple[str, bool]] = (),
        *,
        listing: Sequence[tuple[str, str]] = (),
    ) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        card = QWidget(self)
        card.setObjectName("glassCard")
        card.setFixedWidth(COMPACT_CARD_W if self._compact else CARD_W)
        self._card = card

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addStretch(1)
        row.addWidget(card)
        row.addStretch(1)
        root.addStretch(4)
        root.addLayout(row)
        root.addStretch(5)  # a touch above centre: the eye reads it as centred

        inner = QVBoxLayout(card)
        if self._compact:
            inner.setContentsMargins(16, 13, 16, 13)
            inner.setSpacing(8)
        else:
            inner.setContentsMargins(22, 20, 22, 18)
            inner.setSpacing(9)

        heading = QLabel(title, card)
        heading.setObjectName("dlgTitle")
        heading.setWordWrap(True)
        inner.addWidget(heading)
        self._heading = heading

        for words, name in ((message, "dlgMessage"), (detail, "dlgDetail")):
            if not words:
                continue
            label = QLabel(words, card)
            label.setObjectName(name)
            label.setWordWrap(True)
            if _URL.search(words):
                # An address somebody is told to go to: one click, not a
                # retyping. The rest can be dragged over and copied.
                label.setOpenExternalLinks(True)
                label.setTextInteractionFlags(
                    Qt.TextInteractionFlag.TextSelectableByMouse
                    | Qt.TextInteractionFlag.LinksAccessibleByMouse
                )
                self._linked.append((label, words))
            inner.addWidget(label)

        if path:
            opener = _PathButton(card, path)
            opener.clicked.connect(self._open_path_folder)
            inner.addWidget(opener)
            self._path_button = opener

        if listing:
            inner.addWidget(self._listing(card, listing))

        # The hurdles. Each one is a separate small act, which is the point:
        # a delete that cannot be reached by pressing Return out of habit.
        for caption in checks:
            row, box = self._tick(card, caption)
            box.toggled.connect(self._update_gate)
            inner.addWidget(row)
            self._checks.append(box)

        # Settings to take along with the answer; unlike the hurdles above,
        # they never hold the buttons shut.
        for index, (caption, checked) in enumerate(options):
            row, box = self._tick(card, caption)
            box.setChecked(checked)
            box.toggled.connect(
                lambda on, i=index: self.option_states.__setitem__(i, on)
            )
            inner.addWidget(row)

        if self._verify:
            prompt = QLabel(verify_label or f"Type “{self._verify}” to confirm", card)
            prompt.setObjectName("dlgDetail")
            prompt.setWordWrap(True)
            inner.addWidget(prompt)
            field = QLineEdit(card)
            field.setObjectName("dlgField")
            # No placeholder: the name greyed into an empty box reads as
            # already typed, which is the one thing this field must not do.
            field.textChanged.connect(self._update_gate)
            inner.addWidget(field)
            self._verify_field = field

        if text is not None:
            field = QLineEdit(card)
            field.setObjectName("dlgField")
            field.setText(text)
            field.setPlaceholderText(placeholder)
            # Selected, not just filled: the common answer is a different name
            # entirely, and typing it should not mean clearing this one first.
            field.selectAll()
            inner.addWidget(field)
            self._text = field

        listed = len(choices) > _MAX_BUTTON_CHOICES
        if listed:
            picker = QListWidget(card)
            picker.setObjectName("dlgList")
            picker.setFrameShape(QFrame.Shape.NoFrame)
            hide_scrollbars(picker)
            picker.viewport().setAutoFillBackground(False)
            picker.setMaximumHeight(280)
            attach_smooth_scrolling(picker, px_per_notch=55.0, smoothing=0.25)
            for label, value in choices:
                entry = QListWidgetItem(label)
                entry.setData(Qt.ItemDataRole.UserRole, value)
                picker.addItem(entry)
            picker.setCurrentRow(min(max(0, default_index), len(choices) - 1))
            picker.itemDoubleClicked.connect(lambda _item: self._accept_default())
            inner.addWidget(picker)
            self._list = picker

        if spin is not None:
            value, minimum, maximum = spin
            box = QSpinBox(card)
            box.setObjectName("dlgSpin")
            box.setRange(minimum, maximum)
            box.setValue(value)
            box.setAlignment(Qt.AlignmentFlag.AlignCenter)
            box.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            self._spin = box
            # Compact puts the field on the button row instead of above it —
            # that one change is most of what makes the card small.
            if self._compact:
                box.setFixedWidth(64)
            else:
                inner.addWidget(box)

        actions: list[tuple[str, Any, str]] = list(buttons)
        if self._text is not None:
            actions = [("Cancel", self._cancel_value, "ghost"),
                       (self._confirm, _TEXT_PICK, "primary")]
        elif spin is not None:
            actions = [("Cancel", self._cancel_value, "ghost"),
                       (self._confirm, _SPIN_PICK, "primary")]
        elif listed:
            actions = [("Cancel", self._cancel_value, "ghost"),
                       ("Select", _LIST_PICK, "primary")]
        elif choices:
            # Given order, left to right — the default one wears the accent.
            actions = [
                (label, value, "primary" if index == default_index else "ghost")
                for index, (label, value) in enumerate(choices)
            ]

        # A column around the row: too-wide labels move down into it rather
        # than being sliced by a button that cannot shrink (see _fit_actions).
        column = QVBoxLayout()
        column.setSpacing(8)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        column.addLayout(bar)
        self._action_row = bar
        self._action_column = column
        if self._compact and self._spin is not None:
            bar.addWidget(self._spin)
        bar.addStretch(1)
        for index, (label, value, style) in enumerate(actions):
            if style == "danger" and self._hold_ms:
                button = _HoldButton(label, card, self._hold_ms)
                button.held.connect(lambda v=value: self._pick(v))
            else:
                button = QPushButton(label, card)
                button.clicked.connect(lambda _checked=False, v=value: self._pick(v))
            button.setObjectName(
                {"primary": "dlgPrimary", "danger": "dlgDanger"}.get(style, "dlgGhost")
            )
            button.setFixedHeight(34)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            bar.addWidget(button)
            self._action_buttons.append(button)
            if style in {"primary", "danger"}:
                self._default_button = button
                self._default_value = value
        if self._default_button is None and actions:
            self._default_value = actions[-1][1]
        inner.addLayout(column)

        if self._checks or self._verify or self._wait_left:
            self._gate_button = self._default_button
            if self._gate_button is not None:
                self._gate_label = self._gate_button.text()
            self._update_gate()

    @staticmethod
    def _tick(card: QWidget, caption: str) -> tuple[QWidget, QCheckBox]:
        """A tick box whose words wrap: a QCheckBox's own label never does,
        and a long one ran off the card. Clicking the words ticks it too."""
        row = QWidget(card)
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(9)
        box = TickBox(row)
        box.setObjectName("dlgCheck")
        box.setCursor(Qt.CursorShape.PointingHandCursor)
        box.setAccessibleName(caption)
        words = QLabel(caption, row)
        words.setObjectName("dlgCheckText")
        words.setWordWrap(True)
        words.setCursor(Qt.CursorShape.PointingHandCursor)
        words.mousePressEvent = lambda _e: box.toggle()  # type: ignore[method-assign]
        line.addWidget(box, 0, Qt.AlignmentFlag.AlignTop)
        line.addWidget(words, 1)
        return row, box

    def _listing(self, card: QWidget, listing: Sequence[tuple[str, str]]) -> QWidget:
        """Each thing an action will touch, and where it is, in a box that
        scrolls rather than pushing the buttons off the window."""
        box = QWidget()
        box.setObjectName("dlgListing")
        lines = QVBoxLayout(box)
        lines.setContentsMargins(10, 8, 10, 8)
        lines.setSpacing(6)
        for what, where in listing:
            item = QLabel(what, box)
            item.setObjectName("dlgItem")
            item.setWordWrap(True)
            lines.addWidget(item)
            if where:
                place = QLabel(where, box)
                place.setObjectName("dlgWhere")
                place.setWordWrap(True)
                place.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                lines.addWidget(place)
        lines.addStretch(1)
        scroll = QScrollArea(card)
        scroll.setObjectName("dlgListingScroll")
        scroll.setWidget(box)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.viewport().setAutoFillBackground(False)
        box.setAutoFillBackground(False)
        scroll.setMaximumHeight(min(220, box.sizeHint().height() + 2))
        return scroll

    def set_title(self, title: str) -> None:
        self._heading.setText(title)

    def _update_gate(self) -> None:
        """Hold the confirm button shut until every hurdle has been cleared."""
        if self._gate_button is None:
            return
        ready = all(box.isChecked() for box in self._checks)
        if self._verify_field is not None:
            ready = ready and self._verify_field.text().strip() == self._verify
        if self._wait_left > 0:
            ready = False
            self._gate_button.setText(f"{self._gate_label} · {self._wait_left}")
        else:
            self._gate_button.setText(self._gate_label)
        self._gate_button.setEnabled(ready)

    def _tick_wait(self) -> None:
        self._wait_left -= 1
        if self._wait_left <= 0 and self._wait_timer is not None:
            self._wait_timer.stop()
        self._update_gate()

    # ── fitting ──────────────────────────────────────────────────────
    @staticmethod
    def _button_width(button: QPushButton) -> int:
        """What the label needs, in px, padding included.

        The wider of the hint and the label's own measurement: the card is
        sized before the buttons are ever polished, so the style sheet's
        padding is not reliably in ``sizeHint`` yet.
        """
        font = QFont(button.font())
        font.setPixelSize(_BUTTON_FONT_PX)
        text = QFontMetrics(font).horizontalAdvance(button.text())
        return max(button.sizeHint().width(), text + 2 * _BUTTON_PAD_X + 2)

    def _fit_actions(self) -> None:
        """Give the buttons the room their labels need.

        A ``QPushButton`` clips its text rather than eliding or wrapping it, so
        a row that overruns the card silently loses letters off both ends of
        every label. Widen the card to fit; past what the window can hold, put
        the buttons in a column, where the label is never the constraint.
        """
        row, column = self._action_row, self._action_column
        if row is None or column is None or not self._action_buttons:
            return

        widths = [self._button_width(b) for b in self._action_buttons]
        needed = sum(widths) + row.spacing() * (len(widths) - 1)
        if self._compact and self._spin is not None:
            needed += self._spin.sizeHint().width() + row.spacing()

        margins = self._card.layout().contentsMargins()
        side = margins.left() + margins.right()
        room = max(self._card.width(), self._host.width() - 2 * _CARD_INSET)
        width = max(self._card.width(), min(needed + side, room))
        if width != self._card.width():
            self._card.setFixedWidth(int(width))
        if needed + side <= width:
            return

        for button in self._action_buttons:
            row.removeWidget(button)
            column.addWidget(button)

    # ── running ──────────────────────────────────────────────────────
    def exec(self) -> Any:
        """Show the prompt and block until it is answered."""
        # Nothing can be clicked while a popup holds the grab (see there).
        close_active_popups()

        self.setGeometry(self._host.rect())
        layout = self.layout()
        if layout is not None:
            layout.activate()
        self._capture_backdrop()

        self.show()
        self.raise_()
        if self._wait_left > 0:
            self._wait_timer = QTimer(self)
            self._wait_timer.setInterval(1000)
            self._wait_timer.timeout.connect(self._tick_wait)
            self._wait_timer.start()
        target = (
            self._verify_field
            or self._text
            or self._spin
            or self._list
            or self._body
            or self._default_button
            or self
        )
        target.setFocus(Qt.FocusReason.OtherFocusReason)

        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
            # A nested loop must never outlive the app that is quitting under it.
            app.aboutToQuit.connect(self._on_app_quit)
        self._play_open()

        loop = QEventLoop()
        self._loop = loop
        loop.exec()
        self._loop = None

        if app is not None:
            app.removeEventFilter(self)
            app.aboutToQuit.disconnect(self._on_app_quit)
        self.hide()
        result = self._result
        if self._body is not None:
            # The caller reads its fields back after this returns: they must
            # not go down with the card.
            self._body.setParent(None)
        # Deleted here rather than left on the queue. A prompt outlives its own
        # exec() only as a pending DeferredDelete, and whichever loop turns next
        # is the one that runs it — including the nested loop of the *next*
        # prompt, by which time the window this one was parented to may be gone
        # and the event is being delivered to freed memory.
        self.deleteLater()
        QCoreApplication.sendPostedEvents(self, QEvent.Type.DeferredDelete)
        return result

    def _follow_host(self) -> None:
        if self._loop is None or self.geometry() == self._host.rect():
            return
        if self._open_anim.state() == QAbstractAnimation.State.Running:
            # It would slide the card back to where the old size centred it.
            self._open_anim.stop()
            self._on_open_done()
        self.setGeometry(self._host.rect())
        layout = self.layout()
        if layout is not None:
            layout.invalidate()
            layout.activate()
        # The card moved over other things: re-grab what it bends, without
        # itself in the picture (a hidden widget isn't rendered).
        focus = QApplication.focusWidget()
        self.hide()
        self._capture_backdrop()
        self.show()
        self.raise_()
        if focus is not None:
            focus.setFocus(Qt.FocusReason.OtherFocusReason)

    def _capture_backdrop(self) -> None:
        """Freeze what sits behind the card so the glass has something to bend.

        Grabbed before ``show()``: a hidden child is not rendered, so the card
        never ends up blurring itself.
        """
        geo = self._card.geometry()
        if geo.width() <= 0 or geo.height() <= 0:
            return
        if is_plain():
            self._backdrop = None
            self._backdrop_mean = None
            return
        self._backdrop = blur_pixmap(self._host.grab(geo), radius=22.0)
        self._backdrop_mean = mean_color(self._backdrop)

    def _play_open(self) -> None:
        end = self._card.pos()
        self._fade_effect.setEnabled(True)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide.setStartValue(end + QPoint(0, _RISE))
        self._slide.setEndValue(end)
        self._slide.setEasingCurve(spring_curve())
        self._open_anim.start()

    def _on_open_done(self) -> None:
        # Back to painting straight to the screen once the entrance is over.
        self._fade_effect.setEnabled(False)
        self._fade_effect.setOpacity(1.0)

    def _on_app_quit(self) -> None:
        self._pick(self._cancel_value)

    def _open_path_folder(self) -> None:
        """Hand the folder to the desktop, and take the card away with it.

        Only on success: if nothing opened, the card staying up is the only
        thing left holding the path the user came here for.
        """
        if self._path_button is None:
            return
        if open_containing_folder(self._path_button.path):
            self._pick(self._default_value)

    def _pick(self, value: Any) -> None:
        if value is _LIST_PICK or value is _SPIN_PICK or value is _TEXT_PICK:
            self._accept_default()
            return
        self._result = value
        if self._loop is not None:
            self._loop.quit()

    def _accept_default(self) -> None:
        # Return is the one way past a disabled button, so the gate is checked
        # here too — otherwise the hurdles are decoration.
        if self._gate_button is not None and not self._gate_button.isEnabled():
            return
        # A confirm that must be held cannot be answered by a key press either.
        if self._hold_ms:
            return
        if self._text is not None:
            entered = self._text.text().strip()
            self._pick(entered if entered else self._cancel_value)
            return
        if self._spin is not None:
            self._pick(self._spin.value())
            return
        if self._list is not None:
            item = self._list.currentItem()
            self._pick(
                item.data(Qt.ItemDataRole.UserRole)
                if item is not None
                else self._cancel_value
            )
            return
        self._pick(self._default_value)

    # ── events ───────────────────────────────────────────────────────
    def eventFilter(self, a0, a1) -> bool:  # noqa: N802 (Qt override)
        if a1 is None or not isinstance(a0, QWidget):
            return False
        if a0 is self._host and a1.type() == QEvent.Type.Resize:
            # The first launch's welcome opens before the window manager has
            # finished sizing the window; left at its first size, the dim
            # covered part of the window and missed the rest.
            QTimer.singleShot(0, self, self._follow_host)
            return False
        if a0 is self or self.isAncestorOf(a0):
            if a1.type() == QEvent.Type.KeyPress:
                key = a1.key()
                if key == Qt.Key.Key_Escape:
                    self._pick(self._cancel_value)
                    return True
                # In a box of several lines Return is a new line; Ctrl+Return answers.
                multiline = isinstance(a0, QPlainTextEdit) or isinstance(a0.parent(), QPlainTextEdit)
                if key in {Qt.Key.Key_Return, Qt.Key.Key_Enter} and not (
                    multiline and not a1.modifiers() & Qt.KeyboardModifier.ControlModifier
                ):
                    self._accept_default()
                    return True
            return False
        if self._opened(a0.window()):
            return False
        # Everything else in the app is inert until this is answered. The
        # canvas is included on purpose: a stray tablet press behind a modal
        # would otherwise land on the page as a stroke.
        return a1.type() in _BLOCKED

    def _opened(self, window: QWidget | None) -> bool:
        """Whether *window* is a menu opened from in here, or a submenu of one.

        A popup is a window of its own, so isAncestorOf() says no to it. Held
        back like the rest of the app, it could be neither used nor closed.
        """
        while window is not None and window.windowType() == Qt.WindowType.Popup:
            parent = window.parentWidget()
            if parent is None:
                return False
            if parent is self or self.isAncestorOf(parent):
                return True
            window = parent.window()
        return False

    def mousePressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if a0 is not None and not self._card.geometry().contains(a0.pos()):
            if not self._sticky:
                self._pick(self._cancel_value)
            return
        if a0 is not None:
            a0.accept()

    # ── theme & paint ────────────────────────────────────────────────
    def _apply_theme(self, t: Theme) -> None:
        text, muted, border, accent = t.text, t.muted, t.border, t.accent
        danger = t.danger
        hover_fill, hover_edge = t.hover_fill, t.hover_edge
        self._tint = t.card_tint(212, 206)
        title_color = accent if self._tone == "warning" else text

        for label, words in self._linked:
            label.setText(_with_links(words, accent))

        r = css_radius
        self.setStyleSheet(f"""
            QWidget#glassDialog, QWidget#glassCard {{ background: transparent; }}
            QLabel {{
                background: transparent;
                font-family: {font_stack_css(SANS)};
            }}
            QLabel#dlgTitle {{
                color: {title_color}; font-size: 15px; font-weight: 600;
            }}
            QLabel#dlgMessage {{ color: {text}; font-size: 13px; }}
            QLabel#dlgDetail {{ color: {muted}; font-size: 12px; }}
            QListWidget#dlgList {{
                background: transparent; border: none; outline: none;
                color: {text}; font-size: 13px;
            }}
            QListWidget#dlgList::item {{
                padding: 6px 10px; border-radius: {r(8)}px;
                margin: 1px 8px 1px 0px;  /* clear of the scrollbar groove */
            }}
            QListWidget#dlgList::item:hover {{
                background: {css_color(hover_fill)};
            }}
            QListWidget#dlgList::item:selected {{
                background: {accent}; color: #fffaf6;
            }}
            QSpinBox#dlgSpin {{
                background: {css_color(hover_fill)};
                border: 1px solid {css_color(hover_edge)};
                border-radius: {r(8)}px; color: {text};
                padding: 6px 8px; font-size: 14px;
                selection-background-color: {accent}; selection-color: #fffaf6;
            }}
            QSpinBox#dlgSpin:focus {{ border-color: {accent}; }}
            QLabel#dlgCheckText {{
                color: {text}; font-size: 12px; font-family: {font_stack_css(SANS)};
            }}
            QCheckBox#dlgCheck {{
                color: {text}; font-size: 12px; spacing: 9px;
                font-family: {font_stack_css(SANS)};
            }}
            QCheckBox#dlgCheck::indicator {{
                width: 14px; height: 14px; border-radius: {r(4)}px;
                border: 1px solid {border}; background: transparent;
            }}
            QCheckBox#dlgCheck::indicator:checked {{
                background: {danger}; border-color: {danger};
            }}
            QLineEdit#dlgField {{
                background: {css_color(hover_fill)};
                border: 1px solid {css_color(hover_edge)};
                border-radius: {r(8)}px; color: {text};
                padding: 6px 9px; font-size: 13px;
                selection-background-color: {accent}; selection-color: #fffaf6;
            }}
            QLineEdit#dlgField:focus {{ border-color: {accent}; }}
            QPlainTextEdit#dlgField {{
                background: {css_color(hover_fill)};
                border: 1px solid {css_color(hover_edge)};
                border-radius: {r(8)}px; color: {text};
                padding: 3px 5px; font-size: 13px;
                selection-background-color: {accent}; selection-color: #fffaf6;
            }}
            QPlainTextEdit#dlgField:focus {{ border-color: {accent}; }}
            QLabel#dlgCaption {{ color: {muted}; font-size: 11px; font-weight: 600; }}
            QPushButton {{
                font-size: 13px; padding: 0px 16px; border-radius: {r(10)}px;
            }}
            QPushButton#dlgPrimary {{
                background: {accent}; border: none; color: #fffaf6; font-weight: 600;
            }}
            QPushButton#dlgDanger {{
                background: {danger}; border: none; color: #fff6f2; font-weight: 600;
            }}
            /* Shut until the hurdles are cleared. Stated rather than left to
               Qt, which only greys the label and leaves the button looking
               live enough to aim at. */
            QPushButton#dlgPrimary:disabled, QPushButton#dlgDanger:disabled {{
                background: transparent;
                border: 1px solid {border}; color: {muted}; font-weight: 600;
            }}
            QPushButton#dlgGhost {{
                background: transparent; border: 1px solid {border}; color: {muted};
            }}
            QPushButton#dlgGhost:hover {{
                color: {text}; background: {css_color(hover_fill)};
                border-color: {css_color(hover_edge)};
            }}
            QPushButton#dlgChip {{
                background: transparent; border: 1px solid {border}; color: {muted};
                font-size: 12px; padding: 0px 10px; border-radius: {r(13)}px;
            }}
            QPushButton#dlgChip:hover {{ color: {text}; border-color: {css_color(hover_edge)}; }}
            QPushButton#dlgChip:checked {{
                background: {accent}; border-color: {accent}; color: #fffaf6; font-weight: 600;
            }}
            QPushButton#dlgPath {{
                background: {css_color(hover_fill)};
                border: 1px solid {css_color(hover_edge)};
                color: {muted}; font-size: 12px;
                text-align: left; padding: 0px 11px;
            }}
            QPushButton#dlgPath:hover {{ color: {accent}; border-color: {accent}; }}
            QScrollArea#dlgListingScroll {{
                background: {css_color(hover_fill)};
                border: 1px solid {css_color(hover_edge)};
                border-radius: {r(8)}px;
            }}
            QWidget#dlgListing {{ background: transparent; }}
            QScrollArea#dlgListingScroll QScrollBar:vertical {{
                background: transparent; width: 6px; margin: 4px 2px 4px 0;
            }}
            QScrollArea#dlgListingScroll QScrollBar::handle:vertical {{
                background: {muted}; border-radius: {r(2)}px; min-height: 24px;
            }}
            QScrollArea#dlgListingScroll QScrollBar::add-line:vertical,
            QScrollArea#dlgListingScroll QScrollBar::sub-line:vertical,
            QScrollArea#dlgListingScroll QScrollBar::add-page:vertical,
            QScrollArea#dlgListingScroll QScrollBar::sub-page:vertical {{
                height: 0; background: transparent;
            }}
            QLabel#dlgItem {{ color: {text}; font-size: 12px; font-weight: 600; }}
            QLabel#dlgWhere {{ color: {muted}; font-size: 11px; }}
        """)

        if self._path_button is not None:
            self._path_button.setIcon(_folder_icon(QColor(muted)))

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), self._scrim)
        card = QRectF(self._card.geometry()).adjusted(0.5, 0.5, -0.5, -0.5)
        paint_shadow(p, card, RADIUS, self._dark)
        paint_glass(
            p, card, RADIUS, self._backdrop,
            tinted(self._tint, self._backdrop_mean), self._dark,
        )
        p.end()


def _fallback(
    *,
    title: str,
    message: str = "",
    detail: str = "",
    buttons: Sequence[tuple[str, Any, str]] = (),
    cancel_value: Any = None,
    tone: str = "normal",
    path: str = "",
    **_unused,
) -> Any:
    """No window to sit inside yet — borrow the platform's dialog.

    Only reachable before the main window reaches the screen (a workspace that
    fails to load at startup, say). A message nobody can see would be a worse
    outcome than one that looks like the desktop's.
    """
    from PySide6.QtWidgets import QMessageBox

    box = QMessageBox()
    box.setWindowTitle(title)
    box.setText(f"{message}\n{path}".strip() if path else (message or title))
    if detail:
        box.setInformativeText(detail)
    box.setIcon(
        QMessageBox.Icon.Warning if tone == "warning" else QMessageBox.Icon.Information
    )
    mapped = [
        (
            box.addButton(
                label,
                QMessageBox.ButtonRole.RejectRole
                if style == "ghost"
                else QMessageBox.ButtonRole.AcceptRole,
            ),
            value,
        )
        for label, value, style in buttons
    ]
    if not mapped:
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
    box.exec()
    clicked = box.clickedButton()
    return next((value for button, value in mapped if button is clicked), cancel_value)


def _run(parent: QWidget | None, **kwargs) -> Any:
    host = parent.window() if parent is not None else None
    if host is None or not host.isVisible():
        return _fallback(**kwargs)
    return GlassDialog(host, **kwargs).exec()


def glass_info(
    parent: QWidget | None,
    title: str,
    message: str = "",
    *,
    detail: str = "",
    button: str = "OK",
    tone: str = "normal",
    path: str = "",
) -> None:
    """Say something and wait for the one button back.

    *path* names a file this just wrote: it gets a row of its own that opens the
    containing folder when clicked, rather than a path pasted into the message
    for the reader to go and find by hand.
    """
    _run(
        parent,
        title=title,
        message=message,
        detail=detail,
        buttons=[(button, None, "primary")],
        cancel_value=None,
        tone=tone,
        path=path,
    )


def glass_warn(
    parent: QWidget | None, title: str, message: str = "", *, detail: str = ""
) -> None:
    """:func:`glass_info` for the branch where something went wrong."""
    glass_info(parent, title, message, detail=detail, tone="warning")


def glass_confirm(
    parent: QWidget | None,
    title: str,
    message: str = "",
    *,
    detail: str = "",
    confirm: str = "Delete",
    cancel: str = "Cancel",
    destructive: bool = True,
) -> bool:
    """Ask a yes/no. Cancel is what Escape and a click outside both mean."""
    return bool(
        _run(
            parent,
            title=title,
            message=message,
            detail=detail,
            buttons=[
                (cancel, False, "ghost"),
                (confirm, True, "danger" if destructive else "primary"),
            ],
            cancel_value=False,
        )
    )


def glass_wait(
    parent: QWidget | None,
    title: str,
    message: str = "",
    *,
    detail: str = "",
    start,
    cancel: str = "Cancel",
) -> bool:
    """Stay up, with only a way out, while something goes on elsewhere.

    *start* is called once the prompt is up and handed a function that takes
    it down again, to call on the GUI thread when the wait is over. False if
    the user left first.
    """
    host = parent.window() if parent is not None else None
    if host is None or not host.isVisible():
        loop = QEventLoop()
        QTimer.singleShot(0, lambda: start(loop.quit))
        loop.exec()
        return True
    dialog = GlassDialog(
        host,
        title=title,
        message=message,
        detail=detail,
        buttons=[(cancel, False, "ghost")],
        cancel_value=False,
    )
    QTimer.singleShot(0, lambda: start(lambda: dialog._pick(True)))
    return bool(dialog.exec())


def glass_gauntlet(
    parent: QWidget | None,
    title: str,
    message: str = "",
    *,
    detail: str = "",
    checks: Sequence[str] = (),
    verify: str = "",
    verify_label: str = "",
    confirm: str = "Delete",
    cancel: str = "Cancel",
) -> bool:
    """:func:`glass_confirm` for the ones there is no undoing.

    Every box in *checks* has to be ticked and *verify* typed out before the
    confirm button will take a click — the reader has to have read the thing
    to be able to copy the name out of it.
    """
    return bool(
        _run(
            parent,
            title=title,
            message=message,
            detail=detail,
            buttons=[
                (cancel, False, "ghost"),
                (confirm, True, "danger"),
            ],
            cancel_value=False,
            tone="warning",
            checks=checks,
            verify=verify,
            verify_label=verify_label,
        )
    )


def glass_danger(
    parent: QWidget | None,
    title: str,
    message: str = "",
    *,
    detail: str = "",
    listing: Sequence[tuple[str, str]] = (),
    checks: Sequence[str] = (),
    verify: str = "",
    verify_label: str = "",
    options: Sequence[tuple[str, bool]] = (),
    wait_s: int = 10,
    hold_ms: int = 0,
    confirm: str = "Delete",
    cancel: str = "Cancel",
) -> tuple[bool, list[bool]]:
    """:func:`glass_gauntlet` for removing the app: what goes is listed, the
    confirm stays shut for *wait_s* seconds, and with *hold_ms* it has to be
    held down that long. Returns the answer and each option's state.

    With no window to sit in it answers no: the platform's box has none of
    these hurdles, and nothing this serious should go ahead without them.
    """
    host = parent.window() if parent is not None else None
    if host is None or not host.isVisible():
        return False, [checked for _label, checked in options]
    dialog = GlassDialog(
        host,
        title=title,
        message=message,
        detail=detail,
        buttons=[(cancel, False, "ghost"), (confirm, True, "danger")],
        cancel_value=False,
        tone="warning",
        checks=checks,
        verify=verify,
        verify_label=verify_label,
        options=options,
        listing=listing,
        wait_s=wait_s,
        hold_ms=hold_ms,
    )
    states = dialog.option_states
    return bool(dialog.exec()), states


def glass_countdown(
    parent: QWidget | None,
    title: Callable[[int], str],
    message: str = "",
    *,
    seconds: int = 10,
    cancel: str = "Cancel",
) -> bool:
    """A last chance: True once *seconds* have run out, False if cancelled.

    *title* is asked again each second with the seconds left. Return, Esc and
    a click beside the card all cancel; only waiting goes ahead.
    """
    host = parent.window() if parent is not None else None
    if host is None or not host.isVisible():
        return False
    dialog = GlassDialog(
        host,
        title=title(seconds),
        message=message,
        buttons=[(cancel, False, "ghost")],
        cancel_value=False,
        tone="warning",
    )
    left = [seconds]
    timer = QTimer(dialog)
    timer.setInterval(1000)

    def tick() -> None:
        left[0] -= 1
        if left[0] <= 0:
            timer.stop()
            dialog._pick(True)
        else:
            dialog.set_title(title(left[0]))

    timer.timeout.connect(tick)
    timer.start()
    return bool(dialog.exec())


def glass_options(
    parent: QWidget | None,
    title: str,
    message: str = "",
    *,
    options: Sequence[tuple[str, bool]],
    buttons: Sequence[tuple[str, Any, str]],
    cancel_value: Any = None,
    detail: str = "",
    path: str = "",
    sticky: bool = False,
) -> tuple[Any, list[bool]]:
    """Ask with *buttons*, and a tick box for each ``(label, checked)`` option.

    Returns the button's value and every option's final state. With no window
    to sit in, the options keep the states they were offered with.
    """
    host = parent.window() if parent is not None else None
    if host is None or not host.isVisible():
        kwargs = dict(title=title, message=message, detail=detail, path=path)
        answer = _fallback(buttons=buttons, cancel_value=cancel_value, **kwargs)
        return answer, [checked for _label, checked in options]
    dialog = GlassDialog(
        host,
        title=title,
        message=message,
        detail=detail,
        path=path,
        buttons=buttons,
        cancel_value=cancel_value,
        options=options,
        sticky=sticky,
    )
    states = dialog.option_states
    return dialog.exec(), states


def glass_form(
    parent: QWidget | None,
    title: str,
    body: QWidget,
    *,
    buttons: Sequence[tuple[str, Any, str]],
    cancel_value: Any = None,
) -> Any:
    """Ask with fields of the caller's own (*body*, read back by the caller
    once this returns) and *buttons*. Return or the primary button answers."""
    host = parent.window() if parent is not None else None
    if host is None or not host.isVisible():
        body.deleteLater()
        return cancel_value
    return GlassDialog(
        host, title=title, body=body, buttons=buttons, cancel_value=cancel_value
    ).exec()


def glass_choose(
    parent: QWidget | None,
    title: str,
    message: str,
    choices: Sequence[tuple[str, Any]],
    *,
    detail: str = "",
    default: int = 0,
    cancel_value: Any = None,
) -> Any:
    """Pick one of *choices* (``(label, value)``); ``cancel_value`` if backed out.

    A handful of options become a row of buttons — one press, no aiming. More
    than that becomes a scrolling list with a Select button.
    """
    if not choices:
        return cancel_value
    return _run(
        parent,
        title=title,
        message=message,
        detail=detail,
        choices=list(choices),
        default_index=default,
        cancel_value=cancel_value,
    )


def glass_text(
    parent: QWidget | None,
    title: str,
    message: str = "",
    *,
    value: str = "",
    detail: str = "",
    placeholder: str = "",
    confirm: str = "Rename",
    secret: bool = False,
) -> str | None:
    """Ask for a line of text; ``None`` if backed out or left blank.

    *secret* hides what is typed, for a token or a password.
    """
    result = _run(
        parent,
        title=title,
        message=message,
        detail=detail,
        text=value,
        placeholder=placeholder,
        cancel_value=None,
        confirm=confirm,
        secret=secret,
    )
    return result if isinstance(result, str) else None


def glass_number(
    parent: QWidget | None,
    title: str,
    message: str = "",
    *,
    value: int,
    minimum: int,
    maximum: int,
    detail: str = "",
    compact: bool = False,
    confirm: str = "Go",
) -> int | None:
    """Ask for a number in ``[minimum, maximum]``; ``None`` if backed out.

    *compact* shrinks the card to the field and its buttons — for a number that
    needs no explaining, where a full-width card would overstate the question.
    """
    result = _run(
        parent,
        title=title,
        message=message,
        detail=detail,
        spin=(value, minimum, maximum),
        cancel_value=None,
        compact=compact,
        confirm=confirm,
    )
    return result if isinstance(result, int) else None
