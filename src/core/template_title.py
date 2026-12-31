"""The title of a page template while it is being edited.

Typed like any other title, except that the parts that change from page to
page (the date, the section, a number) are chips showing what they would read
today. A chip is one character of the document, an image, so the caret steps
over it and Backspace takes it out whole. In the file it is the fill-in it
stands for, ``{{date:short}}``; see ``io/templates.py``.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QUrl
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextImageFormat,
)

from ..io.templates import FILL_IN, FillIns, marker
from .accent import accent
from .canvas_of import canvas_of
from .page_header_item import PageHeaderItem

_SCHEME = "fill:"
_CHIP_PAD = 7.0
_SCALE = 3.0  # sharp at any zoom a title is edited at


class TemplateTitleItem(PageHeaderItem):
    def __init__(self, title: str, fill: FillIns, usual: str) -> None:
        """*usual* is what a page is called when the template has no title."""
        self._fill = fill
        self._usual = usual
        super().__init__("")
        self._show(title)

    # ── The title, as the file has it ────────────────────────────────
    def raw_title(self) -> str:
        out = []
        block = self.document().begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                fmt = fragment.charFormat()
                if fmt.isImageFormat():
                    # Two chips alike and side by side are one fragment.
                    out.append(_marker_of(fmt.toImageFormat()) * fragment.length())
                else:
                    out.append(fragment.text())
                it += 1
            block = block.next()
            out.append(" ")
        return " ".join("".join(out).split())

    def _show(self, raw: str) -> None:
        self._before_edit_text = raw
        doc = self.document()
        doc.clear()
        cursor = QTextCursor(doc)
        at = 0
        for match in FILL_IN.finditer(raw):
            cursor.insertText(raw[at : match.start()], QTextCharFormat())
            self._insert_chip(cursor, match.group(1), match.group(2) or "")
            at = match.end()
        cursor.insertText(raw[at:], QTextCharFormat())
        doc.clearUndoRedoStacks()

    # ── Chips ────────────────────────────────────────────────────────
    def _insert_chip(self, cursor: QTextCursor, part: str, form: str) -> None:
        name = f"{_SCHEME}{part}:{form}"
        image = self._chip_image(self._fill.value(part, form))
        self.document().addResource(QTextDocument.ResourceType.ImageResource, QUrl(name), image)
        fmt = QTextImageFormat()
        fmt.setName(name)
        fmt.setWidth(image.width() / _SCALE)
        fmt.setHeight(image.height() / _SCALE)
        fmt.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignMiddle)
        cursor.insertImage(fmt)
        cursor.setCharFormat(QTextCharFormat())

    def _chip_image(self, text: str) -> QImage:
        font = QFont(self.font())
        metrics = QFontMetricsF(font)
        size = QRectF(0, 0, metrics.horizontalAdvance(text or " ") + 2 * _CHIP_PAD, metrics.height())
        image = QImage(
            round(size.width() * _SCALE), round(size.height() * _SCALE),
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        image.fill(Qt.GlobalColor.transparent)
        p = QPainter(image)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(_SCALE, _SCALE)
        fill = QColor(accent("border"))
        fill.setAlpha(48)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fill)
        p.drawRoundedRect(size.adjusted(1, 0, -1, 0), 7, 7)
        p.setFont(font)
        p.setPen(self.defaultTextColor())
        p.drawText(QPointF(_CHIP_PAD, metrics.ascent()), text)
        p.end()
        return image

    def chip_at(self, pos: QPointF) -> int:
        """The document position of the chip at *pos*, or -1."""
        found = self.document().documentLayout().hitTest(pos, Qt.HitTestAccuracy.FuzzyHit)
        for start in (found, found - 1):
            if start >= 0 and self._chip(start) is not None:
                left, right = self._x_of(start), self._x_of(start + 1)
                if left <= pos.x() <= right:
                    return start
        return -1

    def _x_of(self, position: int) -> float:
        block = self.document().findBlock(position)
        line = block.layout().lineForTextPosition(position - block.position())
        x = line.cursorToX(position - block.position())
        x = x[0] if isinstance(x, tuple) else x
        return self.document().documentLayout().blockBoundingRect(block).left() + x

    def _chip(self, position: int) -> tuple[str, str] | None:
        """(part, format) of the chip at a document position."""
        cursor = QTextCursor(self.document())
        if position + 1 >= self.document().characterCount():
            return None
        cursor.setPosition(position + 1)
        fmt = cursor.charFormat()
        return _parts_of(fmt.toImageFormat()) if fmt.isImageFormat() else None

    def chip_format(self, position: int) -> tuple[str, str] | None:
        return self._chip(position)

    def add_part(self, part: str, form: str = "") -> None:
        """Put a fill-in in at the caret, spaced from the words beside it."""
        if not self._editing:
            self.begin_editing()
            cursor = self.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            self.setTextCursor(cursor)
        cursor = self.textCursor()
        cursor.beginEditBlock()
        cursor.removeSelectedText()
        doc, at = self.document(), cursor.position()
        before = doc.characterAt(at - 1) if at > 0 else " "
        if not before.isspace() and before not in "([/#-":
            cursor.insertText(" ", QTextCharFormat())
        self._insert_chip(cursor, part, form)
        after = doc.characterAt(cursor.position())
        if after.isalnum():
            cursor.insertText(" ", QTextCharFormat())
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self.commit()

    def change_chip(self, position: int, form: str | None) -> None:
        """Another format for the chip at *position*, or None to take it out."""
        chip = self._chip(position)
        if chip is None:
            return
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        cursor.setPosition(position)
        cursor.setPosition(position + 1, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        if form is not None:
            self._insert_chip(cursor, chip[0], form)
        cursor.endEditBlock()
        self.commit()

    def show_title(self, raw: str) -> None:
        self._show(raw)
        self.commit()

    def commit(self) -> None:
        """Hand the title to the page, with the caret left where it is."""
        canvas = canvas_of(self)
        if canvas is not None:
            canvas.set_template_title(self.raw_title())

    # ── PageHeaderItem, for a title made of parts ────────────────────
    def apply_theme_text_color(self, color: str) -> None:
        super().apply_theme_text_color(color)
        if not self._editing:
            self._show(self.raw_title())

    def set_title_from_model(self, title: str) -> None:
        self._show(title)

    def begin_editing(self) -> None:
        if self._editing:
            return
        super().begin_editing()
        self._before_edit_text = self.raw_title()

    def _commit_editing(self) -> None:
        self._finish_editing()
        self._show(self.raw_title())
        self.commit()

    def _revert_editing(self) -> None:
        self._show(self._before_edit_text)
        self._finish_editing()
        self.commit()

    def hoverEnterEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self.setToolTip("")  # it has no dates to tell
        self.setCursor(Qt.CursorShape.IBeamCursor)

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        canvas = canvas_of(self)
        position = self.chip_at(event.pos())
        if position >= 0 and canvas is not None:
            event.accept()
            canvas.title_chip_pressed.emit(position, QPoint(event.screenPos()))
            return
        self.begin_editing()  # one press: writing the title is what this page is for
        super().mousePressEvent(event)

    def paint(self, painter: QPainter | None, option, widget=None) -> None:
        super().paint(painter, option, widget)
        if painter is None or self.document().characterCount() > 1:
            return
        faint = QColor(self.defaultTextColor())
        faint.setAlpha(90)
        painter.save()
        painter.setFont(self.font())
        painter.setPen(faint)
        align = Qt.AlignmentFlag.AlignHCenter if self._centered else Qt.AlignmentFlag.AlignLeft
        painter.drawText(self.boundingRect(), align | Qt.AlignmentFlag.AlignVCenter, self._usual)
        painter.restore()


def _parts_of(fmt: QTextImageFormat) -> tuple[str, str] | None:
    name = fmt.name()
    if not name.startswith(_SCHEME):
        return None
    part, _, form = name[len(_SCHEME) :].partition(":")
    return part, form


def _marker_of(fmt: QTextImageFormat) -> str:
    chip = _parts_of(fmt)
    return marker(*chip) if chip is not None else ""
