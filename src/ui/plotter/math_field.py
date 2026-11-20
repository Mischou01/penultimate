"""A one-line equation field: the text boxes' equation editor, on its own.

Typing builds the formula as it goes — ``^`` raises, ``/`` makes a fraction,
``\\`` starts a command — so an expression reads as maths while it is being
written. Function names typed as letters (``sin``, ``ln``, ``sqrt``) and
``pi``/``theta`` turn into their symbols as soon as they are spelt out.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ...core.math_edit import MathEditController
from ...core.math_layout import LBox, layout_formula, paint_box
from ...core.math_model import FUNCTIONS, Atom, MathNode, Row, from_latex, new_root, symbol_atom

_WORDS = sorted(
    [n[1:] for n in FUNCTIONS if n[1:] in {
        "sin", "cos", "tan", "cot", "sec", "csc", "arcsin", "arccos", "arctan",
        "sinh", "cosh", "tanh", "coth", "ln", "log", "exp"}]
    + ["pi", "theta", "sqrt"],
    key=len,
    reverse=True,
)
_PAD_X = 4.0


def _plain_letter(node: MathNode) -> bool:
    return (
        isinstance(node, Atom)
        and node.latex is None
        and node.pending is None
        and len(node.text) == 1
        and node.text.isascii()
        and node.text.isalpha()
    )


class MathField(QWidget):
    changed = Signal()
    submitted = Signal()
    focused = Signal()
    leave_up = Signal()
    leave_down = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.IBeamCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, False)
        self._font = QFont(self.font())
        self._font.setPointSizeF(13.5)
        self._ink = QColor("#3d3929")
        self._hint = QColor("#8a8678")
        self._placeholder = ""
        self._box: LBox | None = None
        self._scroll = 0.0
        self._dragging = False
        self._editor = MathEditController("plot", Row(), on_change=self._on_edit)

    # ── content ──────────────────────────────────────────────────────
    def row(self) -> Row:
        return self._editor.root

    def set_latex(self, latex: str) -> None:
        self.set_row(from_latex(latex))

    def set_row(self, row: Row) -> None:
        self._editor.detach()
        self._editor = MathEditController("plot", row, on_change=self._on_edit)
        if self.hasFocus():
            self._editor.attach_blink(self.update)
        self._relayout()

    def set_placeholder(self, text: str) -> None:
        self._placeholder = text
        self.update()

    def set_colors(self, ink: QColor, hint: QColor) -> None:
        self._ink, self._hint = QColor(ink), QColor(hint)
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt override)
        box = self._box or self._layout()
        return QSize(120, max(32, round(box.height + 10)))

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt override)
        return QSize(40, self.sizeHint().height())

    # ── layout ───────────────────────────────────────────────────────
    def _layout(self) -> LBox:
        return layout_formula(self._editor.root, self._font, editing=self.hasFocus())

    def _relayout(self) -> None:
        old = self._box.height if self._box is not None else None
        self._box = self._layout()
        if old is None or abs(self._box.height - old) > 0.5:
            self.updateGeometry()
        self.update()

    def _origin(self) -> tuple[float, float]:
        box = self._box or self._layout()
        baseline = (self.height() - box.height) / 2 + box.ascent
        return _PAD_X - self._scroll, baseline

    def _keep_caret_visible(self) -> None:
        box = self._box
        if box is None:
            return
        from ...core.math_layout import slot_map

        geo = slot_map(box).get(id(self._editor.cursor_row))
        if geo is None or not geo.cursor_xs:
            return
        x = geo.cursor_xs[min(self._editor.cursor_index, len(geo.cursor_xs) - 1)]
        room = self.width() - 2 * _PAD_X
        if box.width <= room:
            self._scroll = 0.0
        elif x - self._scroll > room - 6:
            self._scroll = x - room + 6
        elif x - self._scroll < 6:
            self._scroll = max(0.0, x - 6)

    def _on_edit(self) -> None:
        self._relayout()
        self._keep_caret_visible()
        self.changed.emit()

    # ── painting ─────────────────────────────────────────────────────
    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        box = self._box or self._layout()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setClipRect(self.rect())
        ox, baseline = self._origin()
        if not self._editor.root.children and not self.hasFocus() and self._placeholder:
            hint = QFont(self.font())
            hint.setPointSizeF(10.5)
            p.setFont(hint)
            p.setPen(self._hint)
            p.drawText(QRectF(self.rect()).adjusted(_PAD_X, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, self._placeholder)
            return
        p.setPen(QPen(self._ink))
        paint_box(box, p, ox, baseline)
        if self.hasFocus():
            self._editor.draw_decorations(p, ox, baseline, box)

    # ── focus & mouse ────────────────────────────────────────────────
    def focusInEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().focusInEvent(event)
        self._editor.attach_blink(self.update)
        self._relayout()
        self.focused.emit()

    def focusOutEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().focusOutEvent(event)
        if self._editor.command_active:
            self._editor.commit_command()
        self._editor.detach()
        self._editor.clear_selection()
        self._scroll = 0.0
        self._relayout()
        self.changed.emit()

    def _local(self, pos: QPointF) -> tuple[float, float]:
        ox, baseline = self._origin()
        return pos.x() - ox, pos.y() - baseline

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        box = self._box = self._layout()
        x, y = self._local(event.position())
        if not self._editor.move_to_point(box, x, y):
            # Past the end of the formula: the caret goes to the end of it.
            self._editor.clear_selection()
            self._editor.cursor_row = self._editor.root
            self._editor.cursor_index = len(self._editor.root.children) if x > 0 else 0
            self._editor.caret_visible = True
        self._dragging = True
        self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if self._dragging and self._box is not None:
            x, y = self._local(event.position())
            self._editor.extend_to_point(self._box, x, y)
            self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self._dragging = False

    # ── keys ─────────────────────────────────────────────────────────
    def event(self, event) -> bool:
        # Tab moves between the formula's boxes, as in a text box, rather than
        # handing focus on.
        if event.type() == event.Type.KeyPress and event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            self.keyPressEvent(event)
            return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802, C901 (Qt override)
        ed = self._editor
        key, mods = event.key(), event.modifiers()
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        alt = bool(mods & Qt.KeyboardModifier.AltModifier)
        command = (ctrl and not alt) or bool(mods & Qt.KeyboardModifier.MetaModifier)
        K = Qt.Key
        if ed.command_active:
            if key == K.Key_Escape:
                ed.cancel_command()
                return
            if key in (K.Key_Return, K.Key_Enter, K.Key_Tab, K.Key_Left, K.Key_Right, K.Key_Up, K.Key_Down):
                ed.commit_command()
                return
            if command and key in (K.Key_A, K.Key_C, K.Key_V, K.Key_X):
                ed.commit_command()
        if command and key == K.Key_A:
            ed.select_all()
        elif command and key in (K.Key_C, K.Key_X):
            nodes = ed.selected_nodes() or list(ed.root.children)
            QGuiApplication.clipboard().setText(Row(list(nodes)).to_latex())
            if key == K.Key_X:
                if not ed.has_selection():
                    ed.select_all()
                ed.delete_selection()
        elif command and key == K.Key_V:
            text = QGuiApplication.clipboard().text().strip().strip("$")
            if text:
                ed.insert_nodes(list(from_latex(text).children))
        elif command and key == K.Key_Z:
            event.ignore()
        elif shift and key in (K.Key_Left, K.Key_Right):
            ed.extend_horizontal(right=key == K.Key_Right)
        elif key == K.Key_Delete:
            ed.delete()
        elif key == K.Key_Backspace:
            ed.backspace()
        elif key == K.Key_Escape:
            self.clearFocus()
        elif key in (K.Key_Return, K.Key_Enter):
            self.submitted.emit()
        elif key == K.Key_Backtab or (key == K.Key_Tab and shift):
            ed.tab(forward=False)
        elif key == K.Key_Tab:
            ed.tab(forward=True)
        elif key == K.Key_Left:
            ed.move_horizontal(right=False)
        elif key == K.Key_Right:
            ed.move_horizontal(right=True)
        elif key == K.Key_Up:
            if not ed.move_vertical(down=False):
                self.leave_up.emit()
        elif key == K.Key_Down:
            if not ed.move_vertical(down=True):
                self.leave_down.emit()
        else:
            text = event.text()
            if text and text.isprintable() and not command:
                ed.type_char(text)
                if text.isalpha() and not ed.command_active:
                    self._spell_words()
            else:
                event.ignore()
                return
        self._relayout()
        self._keep_caret_visible()

    def _spell_words(self) -> None:
        """Turn a just-finished ``sin``/``pi``/``sqrt`` into its symbol."""
        ed = self._editor
        row, end = ed.cursor_row, ed.cursor_index
        start = end
        while start > 0 and _plain_letter(row.children[start - 1]):
            start -= 1
        letters = "".join(c.text for c in row.children[start:end])  # type: ignore[attr-defined]
        word = next((w for w in _WORDS if letters.endswith(w)), None)
        cut = end - len(word) if word else end
        # A letter after a function that makes a longer one: sin + h → sinh.
        if word is None and start > 0 and len(letters) == 1:
            prev = row.children[start - 1]
            if isinstance(prev, Atom) and prev.latex in FUNCTIONS and prev.text + letters in _WORDS:
                word, cut = prev.text + letters, start - 1
        if word is None:
            return
        del row.children[cut:end]
        ed.cursor_index = cut
        if word == "sqrt":
            ed.insert_node(new_root())
        elif word in ("pi", "theta"):
            ed.insert_node(symbol_atom("\\" + word))
        else:
            ed.insert_node(Atom(word, "\\" + word))
