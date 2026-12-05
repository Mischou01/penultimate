"""The latex of the formula being edited, on a strip of glass under it.

You build the formula visually; the strip shows what that spells in LaTeX as
you go, the caret (or the selection) at the same place in the source. Click it,
or press Ctrl+L, and the typing moves into the LaTeX instead; Esc (or a click
on the formula) moves it back. Only the side being typed in wears the accent:
the strip lights up with a filled tag and a coloured caret, the formula above
drops its caret, and the hint at the strip's end always says how to switch.
"""

from __future__ import annotations

import re
from typing import Callable

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from .accent import accent
from .glass_popup import GlassPopup

# Wider sources scroll to keep the caret in view rather than grow the strip.
MAX_WIDTH = 520.0
_PAD_X, _PAD_Y = 8.0, 6.0
_GAP = 8.0
_TOKEN = re.compile(r"(\\[A-Za-z]+|\\.|[{}\[\]^_&$])")
_COMMAND_AT_END = re.compile(r"\\[A-Za-z]*$")
_COMMAND_AT_START = re.compile(r"^[A-Za-z]+")

TAG = "LaTeX"
HINT_VIEW = "Ctrl+L to edit"
HINT_EDIT = "Esc to go back"


# --------------------------------------------------------------------------- #
# The source being typed
# --------------------------------------------------------------------------- #


class SourceText:
    """A line of LaTeX with a caret and a selection, edited a key at a time."""

    def __init__(self, text: str, caret: int, anchor: int | None = None) -> None:
        self.text = text
        self.caret = max(0, min(caret, len(text)))
        self.anchor = self.caret if anchor is None else max(0, min(anchor, len(text)))

    def selection(self) -> tuple[int, int]:
        return min(self.anchor, self.caret), max(self.anchor, self.caret)

    def parts(self) -> tuple[str, str, str]:
        lo, hi = self.selection()
        return self.text[:lo], self.text[lo:hi], self.text[hi:]

    def selected(self) -> str:
        lo, hi = self.selection()
        return self.text[lo:hi]

    def insert(self, s: str) -> None:
        lo, hi = self.selection()
        self.text = self.text[:lo] + s + self.text[hi:]
        self.caret = self.anchor = lo + len(s)

    def _cut(self, lo: int, hi: int) -> None:
        self.text = self.text[:lo] + self.text[hi:]
        self.caret = self.anchor = lo

    def backspace(self, word: bool = False) -> None:
        lo, hi = self.selection()
        if lo != hi:
            self._cut(lo, hi)
        elif self.caret > 0:
            self._cut(self._word_left(self.caret) if word else self.caret - 1, self.caret)

    def delete(self, word: bool = False) -> None:
        lo, hi = self.selection()
        if lo != hi:
            self._cut(lo, hi)
        elif self.caret < len(self.text):
            self._cut(self.caret, self._word_right(self.caret) if word else self.caret + 1)

    def move(self, right: bool, word: bool = False, select: bool = False) -> None:
        lo, hi = self.selection()
        if lo != hi and not select:
            self.caret = self.anchor = hi if right else lo
            return
        if word:
            target = self._word_right(self.caret) if right else self._word_left(self.caret)
        else:
            target = self.caret + (1 if right else -1)
        self.place(target, select)

    def place(self, index: int, select: bool = False) -> None:
        self.caret = max(0, min(index, len(self.text)))
        if not select:
            self.anchor = self.caret

    def select_all(self) -> None:
        self.anchor, self.caret = 0, len(self.text)

    # A word is a \command, a run of letters or digits, or one other character.
    def _word_right(self, i: int) -> int:
        t = self.text
        while i < len(t) and t[i] == " ":
            i += 1
        if i >= len(t):
            return i
        if t[i] == "\\":
            i += 1
            while i < len(t) and t[i].isalpha():
                i += 1
            return i
        if t[i].isalnum():
            while i < len(t) and t[i].isalnum():
                i += 1
            return i
        return i + 1

    def _word_left(self, i: int) -> int:
        t = self.text
        while i > 0 and t[i - 1] == " ":
            i -= 1
        if i <= 0:
            return 0
        if t[i - 1].isalpha():
            j = i
            while j > 0 and t[j - 1].isalpha():
                j -= 1
            return j - 1 if j > 0 and t[j - 1] == "\\" else j
        if t[i - 1].isalnum():
            while i > 0 and t[i - 1].isalnum():
                i -= 1
            return i
        return i - 1

    def settled(self) -> str:
        """The text as far as it means anything yet: a \\command still being
        typed at the caret is left out, so ``\\fr`` doesn't flash up as the
        letters f r on its way to ``\\frac``."""
        head = self.text[: self.caret]
        partial = _COMMAND_AT_END.search(head)
        # Letters after the caret: editing inside a whole command, not typing one.
        if partial is None or self.text[self.caret : self.caret + 1].isalpha():
            return self.text
        return head[: partial.start()] + self.text[self.caret :]

    def with_mark(self, mark: str) -> str:
        """The text with *mark* at the caret, moved clear of a \\command name
        it would split, so it survives the parser as a glyph of its own."""
        i = self.caret
        head = self.text[:i]
        partial = _COMMAND_AT_END.search(head)
        if partial is not None:
            tail = _COMMAND_AT_START.match(self.text[i:])
            i += tail.end() if tail else 0
        return self.text[:i] + mark + self.text[i:]


# --------------------------------------------------------------------------- #
# The strip
# --------------------------------------------------------------------------- #


def _mono() -> QFont:
    font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    font.setPixelSize(12)
    return font


def _small() -> QFont:
    font = QFont()
    font.setPixelSize(10)
    return font


class _Line(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.IBeamCursor)
        self._font = _mono()
        self._fm = QFontMetricsF(self._font)
        self._small = _small()
        self._small_fm = QFontMetricsF(self._small)
        self._parts = ("", "", "")
        self._dark = False
        self._caret = True
        self._editing = False
        self._text_x0 = 0.0  # where the source's first character is drawn
        self.on_press: Callable[[int, bool], None] | None = None
        self.on_drag: Callable[[int], None] | None = None

    def _tag_width(self) -> float:
        return self._small_fm.horizontalAdvance(TAG) + 10.0

    def _hint(self) -> str:
        return HINT_EDIT if self._editing else HINT_VIEW

    def _text_room(self) -> tuple[float, float]:
        """(left, width) of the band the source is drawn in."""
        left = _PAD_X + self._tag_width() + _GAP
        right = self.width() - _PAD_X - self._small_fm.horizontalAdvance(self._hint()) - _GAP
        return left, max(20.0, right - left)

    def set_parts(
        self, parts: tuple[str, str, str], dark: bool, caret: bool, editing: bool
    ) -> None:
        self._parts = parts
        self._dark = dark
        self._caret = caret
        self._editing = editing
        chrome = (
            2 * _PAD_X + self._tag_width() + 2 * _GAP
            + self._small_fm.horizontalAdvance(self._hint())
        )
        text = self._fm.horizontalAdvance("".join(parts)) + 2
        width = min(MAX_WIDTH, chrome + max(text, 40.0))
        self.setFixedSize(QSize(round(width), round(self._fm.height() + 2 * _PAD_Y)))
        self.update()

    def index_at(self, x: float) -> int:
        """The character boundary nearest *x* in the source."""
        text = "".join(self._parts)
        target = x - self._text_x0
        best, best_d = 0, abs(target)
        for i in range(1, len(text) + 1):
            d = abs(self._fm.horizontalAdvance(text[:i]) - target)
            if d < best_d:
                best, best_d = i, d
        return best

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if event.button() == Qt.MouseButton.LeftButton and self.on_press is not None:
            shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self.on_press(self.index_at(event.position().x()), shift)
        event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if event.buttons() & Qt.MouseButton.LeftButton and self.on_drag is not None:
            self.on_drag(self.index_at(event.position().x()))
        event.accept()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        before, selected, after = self._parts
        fm = self._fm
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        editing = self._editing
        dark = self._dark
        border = QColor(accent("border"))
        if editing:
            ink = QColor("#e8e5dc" if dark else "#3d3929")
            muted = QColor("#a9a59a" if dark else "#8a8678")
            command = QColor(accent("text"))
            # The ring says "you are typing here" as plainly as the caret does.
            ring = QColor(border)
            ring.setAlphaF(0.85)
            p.setPen(QPen(ring, 1.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.7, 0.7, -0.7, -0.7), 6, 6)
        else:
            # Quieter than the formula above: it mirrors what you type there.
            ink = QColor("#b9b5aa" if dark else "#6f6b5f")
            muted = QColor("#8a877e" if dark else "#a19d90")
            command = QColor(accent("text"))
            command.setAlphaF(0.8)
        hint_ink = QColor("#8a877e" if dark else "#a19d90")

        # The tag: filled while typing here, an outline otherwise.
        sfm = self._small_fm
        tag = QRectF(_PAD_X, (self.height() - sfm.height() - 4) / 2, self._tag_width(), sfm.height() + 4)
        path = QPainterPath()
        path.addRoundedRect(tag, 4, 4)
        p.setFont(self._small)
        if editing:
            p.fillPath(path, border)
            p.setPen(QColor("#ffffff"))
        else:
            p.setPen(QPen(hint_ink, 1.0))
            p.drawPath(path)
        p.drawText(tag, Qt.AlignmentFlag.AlignCenter, TAG)

        hint = self._hint()
        hint_x = self.width() - _PAD_X - sfm.horizontalAdvance(hint)
        p.setPen(hint_ink)
        p.drawText(QPointF(hint_x, (self.height() + sfm.ascent() - sfm.descent()) / 2), hint)

        left, inner = self._text_room()
        p.setFont(self._font)
        caret_x = fm.horizontalAdvance(before)
        sel_w = fm.horizontalAdvance(selected)
        # Scroll so the caret, and as much of the selection as fits, shows.
        shift = 0.0
        if caret_x + sel_w > inner:
            shift = max(0.0, min(caret_x - inner * 0.25, caret_x + sel_w - inner + 4))
        x0 = left - shift
        self._text_x0 = x0
        baseline = _PAD_Y + fm.ascent()
        p.setClipRect(QRectF(left - 2, 0, inner + 4, self.height()))
        if selected:
            band = QColor(border)
            band.setAlphaF(0.28)
            p.fillRect(QRectF(x0 + caret_x, _PAD_Y - 1, sel_w, fm.height() + 2), band)
        x = x0
        for piece in _TOKEN.split(before + selected + after):
            if not piece:
                continue
            if piece.startswith("\\") and piece[1:2].isalpha():
                p.setPen(command)
            elif _TOKEN.fullmatch(piece):
                p.setPen(muted)
            else:
                p.setPen(ink)
            p.drawText(QPointF(x, baseline), piece)
            x += fm.horizontalAdvance(piece)
        if not selected and self._caret:
            p.setPen(QPen(border, 1.4) if editing else QPen(muted, 1.0))
            cx = round(x0 + caret_x) + 0.5
            p.drawLine(QPointF(cx, _PAD_Y - 1), QPointF(cx, _PAD_Y + fm.height() + 1))
        p.end()


class SourceStrip:
    """The glass and the line in it, shown and moved by the text box."""

    def __init__(self) -> None:
        self.line = _Line()
        self.glass = GlassPopup(radius=9)
        self.glass.set_content(self.line)

    def show_parts(
        self, parts: tuple[str, str, str], dark: bool, caret: bool, editing: bool = False
    ) -> None:
        self.line.set_parts(parts, dark, caret, editing)
        self.glass.set_theme(dark)
        m = GlassPopup.MARGIN
        self.glass.setFixedSize(self.line.width() + 2 * m, self.line.height() + 2 * m)

    def is_visible(self) -> bool:
        return self.glass.isVisible()

    def hide(self) -> None:
        self.glass.hide()
