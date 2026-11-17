"""The Start page's Today card: a running to-do list and today's schedule.

The schedule is a window of hours that follows the clock: it opens an hour
before now and runs as far as the card has room, with whatever falls outside
it counted at the edges. Click an empty slot to add an event there, click an
event to change it, drag or scroll to move through the day; emptying an
event's or a to-do's text removes it.

With ``touch`` the card is sized for a finger: taller rows, the to-do list
grows instead of scrolling inside the page that scrolls, and a to-do's remove
button shows while you are editing it rather than on hover.
"""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPalette, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QBoxLayout,
    QFrame,
    QPushButton,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..core.glass_popup import css_radius, radius_for
from ..core.theme import Theme
from ..io import agenda as agenda_io
from ..io.agenda import Agenda, Event, Todo

_QWIDGETSIZE_MAX = (1 << 24) - 1  # not exported by PySide6
# From this width the card lays its two halves side by side.
WIDE_FROM = 560
_LABEL_W = 46.0
# A drag shorter than this is a click, which is what a finger's tap wobbles by.
_DRAG_SLOP = 8.0
# Events move and stretch in steps of this many minutes.
_SNAP_MIN = 15
# How close to an event's top or bottom edge a press stretches it, not moves it.
_EDGE_PX = 6.0


def _hhmm(minutes: int) -> str:
    minutes = max(0, min(24 * 60, minutes))
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def ink_on(theme: Theme, fill: QColor) -> QColor:
    """Whichever of the page's two inks reads on *fill*: the accent is dark
    in some colourways and light in others."""
    return QColor(theme.window if fill.lightness() > 150 else "#ffffff")


class _Field(QLineEdit):
    """A line edit that tells a phone's keyboard what its Enter key does.

    Left to itself Qt asks Android for "Next" whenever another field follows,
    and Next moves the focus on and closes the keyboard instead of entering.
    """

    def __init__(self, text: str = "", parent: QWidget | None = None, *, enter: Qt.EnterKeyType) -> None:
        super().__init__(text, parent)
        self._enter = enter

    def inputMethodQuery(self, query):  # noqa: N802 (Qt override)
        if query == Qt.InputMethodQuery.ImEnterKeyType:
            return self._enter
        return super().inputMethodQuery(query)

    def committed_text(self) -> str:
        """The text, including the word a phone's keyboard is still composing,
        which is not part of it until committed."""
        if self.hasFocus():
            QGuiApplication.inputMethod().commit()
        return self.text().strip()


def _font(widget: QWidget, px: float, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    font = QFont(widget.font())
    font.setPixelSize(round(px))
    font.setWeight(weight)
    return font


class TodayPanel(QWidget):
    """Lives on the Start page; the page paints the card behind it."""

    changed = Signal()
    wanted_height_changed = Signal()  # the list grew or shrank: see wanted_height

    def __init__(self, parent: QWidget | None = None, *, touch: bool = False) -> None:
        super().__init__(parent)
        self.touch = touch
        self.row_h = 44 if touch else 30
        self.text_px = 15 if touch else 14
        self._theme: Theme | None = None
        self._workspace: Path | None = None
        self._agenda = Agenda()
        self._stamp: tuple[int, int] | None = None
        self._day = date.today()
        self._list_wanted = 0

        # Given the width, the to-dos and the schedule sit side by side;
        # without it (a narrow window, a phone) the schedule goes underneath.
        self._wide = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        self._title = QLabel("Today")
        self._title.setObjectName("todayTitle")
        layout.addWidget(self._title)

        self._body = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        layout.addLayout(self._body, 1)

        self._todo_col = QVBoxLayout()
        self._todo_col.setSpacing(6)
        self._todo_label = QLabel("TO-DO")
        self._todo_label.setObjectName("todayHeading")
        self._todo_count = QLabel()
        self._todo_count.setObjectName("todayAside")
        self._todo_col.addLayout(self._heading(self._todo_label, self._todo_count))

        self._rows_host = QWidget()
        self._rows_host.setObjectName("todayRows")
        self._rows = QVBoxLayout(self._rows_host)
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setSpacing(0)
        self._rows.addStretch(1)
        self._scroll = QScrollArea()
        self._scroll.setObjectName("todayScroll")
        self._scroll.setWidget(self._rows_host)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        if touch:
            self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._todo_col.addWidget(self._scroll, 1)

        # Enter keeps the field and the keyboard for the next to-do.
        self._add = _Field(enter=Qt.EnterKeyType.EnterKeyReturn)
        self._add.setObjectName("todayAdd")
        self._add.setPlaceholderText("Add a to-do")
        self._add.returnPressed.connect(self._on_add_todo)
        if touch:
            # Typed and tapped away from: kept, not left half-entered.
            self._add.editingFinished.connect(self._on_add_todo)
            # Only a tap focuses it: taking the focus as the window comes up
            # scrolled the page to it and raised the keyboard unasked.
            self._add.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self._todo_col.addWidget(self._add)
        self._body.addLayout(self._todo_col)

        self._rule = QFrame()
        self._rule.setObjectName("todayRule")
        self._rule.setFixedWidth(1)
        self._rule.hide()
        self._body.addWidget(self._rule)

        self._sched_col = QVBoxLayout()
        self._sched_col.setSpacing(6)
        self._schedule_label = QLabel("SCHEDULE")
        self._schedule_label.setObjectName("todayHeading")
        # Shown once the schedule has been moved off the present hour.
        self._now_link = QPushButton("Back to now")
        self._now_link.setObjectName("todayLink")
        self._now_link.setCursor(Qt.CursorShape.PointingHandCursor)
        self._now_link.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._now_link.hide()
        self._sched_col.addLayout(self._heading(self._schedule_label, self._now_link))
        self._timeline = _Timeline(self)
        self._now_link.clicked.connect(self._timeline.back_to_now)
        self._sched_col.addWidget(self._timeline, 1)
        self._body.addLayout(self._sched_col, 1)
        self._arrange()

        # The now line moves, and the day can turn over while the page is up.
        self._clock = QTimer(self)
        self._clock.setInterval(30_000)
        self._clock.timeout.connect(self._on_clock)

    @staticmethod
    def _heading(label: QLabel, aside: QWidget) -> QHBoxLayout:
        line = QHBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(label)
        line.addStretch(1)
        line.addWidget(aside)
        return line

    def _arrange(self) -> None:
        wide = self._wide
        self._body.setDirection(
            QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom
        )
        self._body.setSpacing(18 if wide else 14)
        self._body.setStretch(0, 1 if wide else 0)
        self._rule.setVisible(wide)
        if wide:  # the list fills its column; _fit_list sizes it otherwise
            self._scroll.setMinimumHeight(0)
            self._scroll.setMaximumHeight(_QWIDGETSIZE_MAX)

    # ── Hosting ──────────────────────────────────────────────────────

    def set_workspace(self, path: Path | str | None) -> None:
        path = Path(path) if path else None
        if path != self._workspace:
            self._workspace = path
            self._reload()

    def set_theme(self, theme: Theme) -> None:
        if self._theme == theme:
            return
        self._theme = theme
        t, r = theme, css_radius
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(t.faint))
        self.setPalette(palette)
        self.setStyleSheet(f"""
            QLabel#todayTitle {{ color: {t.text}; }}
            QLabel#todayHeading {{ color: {t.muted}; }}
            QLabel#todayAside {{ color: {t.faint}; }}
            QFrame#todayRule {{ background: {t.border}; }}
            QPushButton#todayLink {{
                background: transparent; border: none; padding: 0; color: {t.accent};
            }}
            QScrollArea#todayScroll, QWidget#todayRows {{ background: transparent; }}
            QLineEdit {{
                background: transparent; border: none; padding: 2px 0;
                color: {t.text}; selection-background-color: {t.selection};
                selection-color: {t.text};
            }}
            QLineEdit[done="true"] {{ color: {t.faint}; }}
            QTextEdit {{
                background: transparent; border: none;
                color: {t.text}; selection-background-color: {t.selection};
                selection-color: {t.text};
            }}
            QTextEdit[done="true"] {{ color: {t.faint}; }}
            QLineEdit#todayAdd {{
                background: {t.field}; border: 1px solid {t.border};
                border-radius: {r(8)}px; padding: 6px 10px; margin-top: 6px;
            }}
            QLineEdit#todayAdd:focus {{ border-color: {t.accent}; }}
            QLineEdit#timelineEditor {{
                background: {t.field}; border: 1px solid {t.accent};
                border-radius: {r(6)}px; padding: 0 8px;
            }}
            QScrollBar:vertical {{ background: transparent; width: 6px; margin: 0; }}
            QScrollBar::handle:vertical {{ background: {t.slider}; border-radius: {r(3)}px; min-height: 24px; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
        """)
        self._title.setFont(_font(self, 17, QFont.Weight.DemiBold))
        for label in (self._todo_label, self._schedule_label):
            label.setFont(_font(self, 11, QFont.Weight.DemiBold))
        for aside in (self._todo_count, self._now_link):
            aside.setFont(_font(self, 11))
        # As tall as the heading beside it, so showing it moves nothing.
        self._now_link.setFixedHeight(self._schedule_label.sizeHint().height())
        self._add.setFont(_font(self, self.text_px))
        self._rebuild_rows()
        self._timeline.update()

    def resizeEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(a0)
        wide = self._is_wide(self.width())
        if wide != self._wide:
            self._wide = wide
            self._arrange()
        self._fit_list()
        if wide:  # the list's own height settles with the layout, a tick on
            QTimer.singleShot(0, self._fit_list)

    def _is_wide(self, width: float) -> bool:
        return not self.touch and width >= WIDE_FROM

    def showEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().showEvent(a0)
        self._timeline.follow_clock()
        self._on_clock()
        self._clock.start()

    def hideEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self._clock.stop()
        super().hideEvent(a0)

    def agenda(self) -> Agenda:
        return self._agenda

    def drag_area(self) -> QWidget:
        """Where a drag moves the schedule, so a page scrolling by finger leaves it be."""
        return self._timeline

    # ── The file ─────────────────────────────────────────────────────

    def _file_stamp(self) -> tuple[int, int] | None:
        if self._workspace is None:
            return None
        try:
            st = agenda_io.path_for(self._workspace).stat()
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size)

    def _reload(self) -> None:
        self._agenda = agenda_io.load(self._workspace) if self._workspace else Agenda()
        self._stamp = self._file_stamp()
        self._rebuild_rows()
        self._timeline.update()

    def _save(self) -> None:
        if self._workspace is not None:
            try:
                agenda_io.save(self._workspace, self._agenda)
            except OSError as exc:
                print(f"Agenda not saved: {exc}")
            self._stamp = self._file_stamp()
        self.changed.emit()

    def _on_clock(self) -> None:
        editing = self.focusWidget() is not None and self.focusWidget().hasFocus()
        if not editing and self._file_stamp() != self._stamp:
            self._reload()  # sync brought a new copy
        if date.today() != self._day:
            self._day = date.today()
            self._timeline.follow_clock()
            self._rebuild_rows()
        self._timeline.update()

    # ── To-dos ───────────────────────────────────────────────────────

    def _rebuild_rows(self) -> None:
        while self._rows.count() > 1:
            item = self._rows.takeAt(0)
            if item.widget() is not None:
                # Hidden now: it is only deleted on a later turn of the loop,
                # and until then it would be drawn under the new rows.
                item.widget().hide()
                item.widget().deleteLater()
        todos = self._agenda.visible_todos()
        # What is left to do first; the ticked ones wait under it for tomorrow.
        todos.sort(key=lambda todo: bool(todo.done_at))
        for todo in todos:
            self._rows.insertWidget(self._rows.count() - 1, _TodoRow(todo, self))
        rows = len(todos)
        self._fit_list()
        left = sum(1 for todo in todos if not todo.done_at)
        self._todo_count.setText(f"{left} left" if left else "All done" if rows else "")

    def _fit_list(self) -> None:
        """As tall as its rows, up to a cap; past that it scrolls. On a phone
        the page around it scrolls, and a list scrolling inside would fight it."""
        rows = [self._rows.itemAt(i).widget() for i in range(self._rows.count() - 1)]
        wanted = sum(row.wanted_height() for row in rows)
        if self._wide:
            overflows = wanted > self._scroll.height()
        else:
            cap = wanted
            if not self.touch:
                # Whatever the card has left once the schedule keeps four hours.
                cap = max(3 * self.row_h, self.height() - self._chrome_height() - self._timeline.wanted_height())
            overflows = wanted > cap
            self._scroll.setFixedHeight(min(wanted, cap))
        # Room for the scroll bar, which otherwise lies over the text.
        self._rows.setContentsMargins(0, 0, 10 if overflows else 0, 0)
        if wanted != self._list_wanted:
            self._list_wanted = wanted
            self.wanted_height_changed.emit()

    def _chrome_height(self) -> int:
        """Stacked: everything but the list and the schedule."""
        return self.layout().minimumSize().height() - self._scroll.height() - self._timeline.minimumHeight()

    def wanted_height(self, width: float | None = None) -> int:
        """The height that suits the card at *width*. The Start page gives it
        this much, and scrolls if the window is shorter."""
        if not self._is_wide(self.width() if width is None else width):
            # The list up to six rows of it, over four hours of schedule.
            return self._chrome_height() + min(self._list_wanted, 6 * self.row_h) + self._timeline.wanted_height()
        margins = self.layout().contentsMargins()
        around = (
            margins.top() + margins.bottom() + self._title.sizeHint().height() + self.layout().spacing()
            + self._todo_label.sizeHint().height() + self._add.sizeHint().height() + 2 * self._todo_col.spacing()
        )
        # Side by side the list sets the height: five to nine rows of it.
        return around + max(5 * self.row_h, min(self._list_wanted, 9 * self.row_h))

    def _on_add_todo(self) -> None:
        text = self._add.committed_text()
        if not text:
            return
        self._agenda.add_todo(text)
        self._add.clear()
        self._save()
        self._rebuild_rows()
        self._scroll.verticalScrollBar().setValue(self._scroll.verticalScrollBar().maximum())

    def _on_todo_toggled(self, uid: str, done: bool) -> None:
        self._agenda.set_done(uid, done)
        self._save()
        self._rebuild_rows()

    def _on_todo_edited(self, uid: str, text: str) -> None:
        current = next((t for t in self._agenda.todos if t.uid == uid), None)
        if current is None or current.text == text:
            return
        if text:
            self._agenda.rename_todo(uid, text)
        else:
            self._agenda.remove_todo(uid)
        self._save()
        QTimer.singleShot(0, self._rebuild_rows)  # not from inside the row's own signal

    def _on_todo_removed(self, uid: str) -> None:
        self._agenda.remove_todo(uid)
        self._save()
        QTimer.singleShot(0, self._rebuild_rows)

    # ── Events ───────────────────────────────────────────────────────

    def _commit_event(self, uid: str, text: str, default_start: int) -> None:
        parsed = agenda_io.parse_event(text, default_start)
        if uid and parsed is None:
            self._agenda.remove_event(uid)
        elif uid:
            start, end, title = parsed
            if agenda_io.parse_event(text, -1)[0] < 0:  # no time typed: a rename
                self._agenda.update_event(uid, title=title)
            else:
                self._agenda.update_event(uid, start=start, end=end, title=title)
        elif parsed is not None:
            self._agenda.add_event(*parsed)
        else:
            return
        self._save()
        self._timeline.update()

    def _retime_event(self, uid: str, start: int, end: int) -> None:
        self._agenda.update_event(uid, start=start, end=end)
        self._save()
        self._timeline.update()


def _touch_sized(button: QAbstractButton, panel: TodayPanel, size: int) -> None:
    side = panel.row_h - 4 if panel.touch else size
    button.setFixedSize(side, side)
    if panel.touch:
        # Tapping it must not take the focus from the field being edited.
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)


def _centred(p: QPainter, widget: QWidget, size: int) -> None:
    """Paint a *size* glyph in the middle of a button that may be bigger."""
    p.translate((widget.width() - size) / 2, (widget.height() - size) / 2)


class _Check(QAbstractButton):
    def __init__(self, panel: TodayPanel, done: bool) -> None:
        super().__init__()
        self._panel = panel
        self.setCheckable(True)
        self.setChecked(done)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        _touch_sized(self, panel, 22)

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt override)
        return self.size()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        t = self._panel._theme
        if t is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        _centred(p, self, 22)
        r = QRectF(3.5, 3.5, 15, 15)
        if self.isChecked():
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(t.accent))
            p.drawEllipse(r)
            pen = QPen(ink_on(t, QColor(t.accent)), 1.8)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.drawPolyline([QPointF(7.2, 11.2), QPointF(9.8, 13.8), QPointF(14.8, 8.4)])
        else:
            edge = QColor(t.accent if self.underMouse() else t.muted)
            p.setPen(QPen(edge, 1.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(r)
        p.end()


class _Remove(QAbstractButton):
    def __init__(self, panel: TodayPanel) -> None:
        super().__init__()
        self._panel = panel
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        _touch_sized(self, panel, 20)
        self.setToolTip("Remove")

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt override)
        return self.size()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        t = self._panel._theme
        if t is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        _centred(p, self, 20)
        p.setPen(QPen(QColor(t.text if self.underMouse() else t.faint), 1.4))
        p.drawLine(QPointF(6.5, 6.5), QPointF(13.5, 13.5))
        p.drawLine(QPointF(13.5, 6.5), QPointF(6.5, 13.5))
        p.end()


class _TodoText(QTextEdit):
    """A to-do's text, wrapped over as many lines as it needs and edited in
    place. Enter or clicking away keeps the edit, Esc puts the text back."""

    editingFinished = Signal()  # noqa: N815 (named after QLineEdit's)
    height_changed = Signal()

    def __init__(self, text: str) -> None:
        super().__init__()
        self._kept = text
        self.setAcceptRichText(False)
        self.setFrameShape(QTextEdit.Shape.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTabChangesFocus(True)
        self.document().setDocumentMargin(0)
        self.viewport().setAutoFillBackground(False)
        self.setPlainText(text)
        self.textChanged.connect(self._fit)

    def committed_text(self) -> str:
        return " ".join(self.toPlainText().split())  # a pasted line break is a space

    def _fit(self) -> None:
        doc = self.document()
        doc.setTextWidth(self.viewport().width())
        height = math.ceil(doc.size().height())
        if height != self.height():
            self.setFixedHeight(height)
            self.height_changed.emit()

    def resizeEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(a0)
        self._fit()

    def keyPressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if a0.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.clearFocus()
        elif a0.key() == Qt.Key.Key_Escape:
            self.setPlainText(self._kept)
            self.clearFocus()
        else:
            super().keyPressEvent(a0)

    def focusOutEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().focusOutEvent(a0)
        cursor = self.textCursor()
        cursor.clearSelection()
        self.setTextCursor(cursor)
        self._kept = self.committed_text()
        self.editingFinished.emit()

    def wheelEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.ignore()  # the list scrolls, not the one to-do under the pointer


class _TodoRow(QWidget):
    _PAD = 4

    def __init__(self, todo: Todo, panel: TodayPanel) -> None:
        super().__init__()
        self._uid = todo.uid
        self._panel = panel
        self._touch = panel.touch
        row = QHBoxLayout(self)
        row.setContentsMargins(self._PAD, self._PAD, self._PAD, self._PAD)
        row.setSpacing(6)
        check = _Check(panel, bool(todo.done_at))
        check.toggled.connect(lambda done: panel._on_todo_toggled(self._uid, done))
        row.addWidget(check, 0, Qt.AlignmentFlag.AlignTop)
        font = _font(panel, panel.text_px)
        font.setStrikeOut(bool(todo.done_at))
        if panel.touch:
            # One line under a finger: the phone's keyboard handling is built
            # around a line edit.
            self.setFixedHeight(panel.row_h)
            row.setContentsMargins(0, 0, 0, 0)
            self._edit = _Field(todo.text, enter=Qt.EnterKeyType.EnterKeyDone)
            self._edit.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
            self._edit.setCursorPosition(0)
            self._edit.installEventFilter(self)
            row.addWidget(self._edit, 1)
        else:
            self._edit = _TodoText(todo.text)
            self._edit.height_changed.connect(self._on_text_height)
            self._edit.installEventFilter(self)
            # The first line sits level with the checkbox.
            self._top = max(0, (22 - QFontMetrics(font).height()) // 2)
            holder = QVBoxLayout()
            holder.setContentsMargins(0, self._top, 0, 0)
            holder.addWidget(self._edit)
            holder.addStretch(1)
            row.addLayout(holder, 1)
        self._edit.setFont(font)
        self._edit.setProperty("done", bool(todo.done_at))
        self._edit.editingFinished.connect(
            lambda: panel._on_todo_edited(self._uid, self._edit.committed_text())
        )
        self._remove = _Remove(panel)
        self._remove.clicked.connect(lambda: panel._on_todo_removed(self._uid))
        # Its place is kept while hidden, or showing it would re-wrap the text.
        policy = self._remove.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self._remove.setSizePolicy(policy)
        self._remove.setVisible(False)
        row.addWidget(self._remove, 0, Qt.AlignmentFlag.AlignTop)

    def wanted_height(self) -> int:
        if self._touch:
            return self._panel.row_h
        return max(self._panel.row_h, self._edit.height() + self._top + 2 * self._PAD)

    def _on_text_height(self) -> None:
        self.setFixedHeight(self.wanted_height())
        QTimer.singleShot(0, self._panel._fit_list)

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        t = self._panel._theme
        if self._touch or t is None or not (self.underMouse() or self._edit.hasFocus()):
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(t.hover_fill)
        p.drawRoundedRect(QRectF(self.rect()), radius_for(8), radius_for(8))
        p.end()

    # A mouse shows the remove button on hover; a finger has none, so it
    # shows on the to-do being edited.
    def enterEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if not self._touch:
            self._remove.setVisible(True)
            self.update()
        super().enterEvent(a0)

    def leaveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if not self._touch:
            self._remove.setVisible(False)
            self.update()
        super().leaveEvent(a0)

    def eventFilter(self, obj, e) -> bool:  # noqa: N802 (Qt override)
        if e.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            if self._touch:
                self._remove.setVisible(e.type() == QEvent.Type.FocusIn)
            self.update()
        return super().eventFilter(obj, e)


class _Timeline(QWidget):
    """Today's hours from a little before now, with the events laid on them."""

    def __init__(self, panel: TodayPanel) -> None:
        super().__init__(panel)
        self._panel = panel
        self._hour_h = 48.0 if panel.touch else 40.0
        self.setMouseTracking(True)
        if panel.touch:
            self.setFixedHeight(round(self._hour_h * 5 + 24))
        else:
            self.setMinimumHeight(round(self._hour_h * 3))
        self._first_hour = 0
        # (where the press was, the first hour then, whether it became a drag)
        self._press: tuple[QPointF, int, bool] | None = None
        self._hover_slot = -1
        # An event being moved or stretched with the mouse:
        # (the event, "move" | "top" | "bottom", where the press was, moved yet)
        self._grab: tuple[Event, str, float, bool] | None = None
        self._grab_span: tuple[int, int] | None = None  # where it is held now
        self._event_rects: list[tuple[QRectF, Event]] = []
        # The "earlier"/"later" notes at the edges, and the hour each jumps to.
        self._jump_rects: list[tuple[QRectF, int]] = []
        self._editor = _Field(parent=self, enter=Qt.EnterKeyType.EnterKeyDone)
        self._editor.setObjectName("timelineEditor")
        self._editor.hide()
        self._editor.editingFinished.connect(self._finish_edit)
        self._editor.installEventFilter(self)
        self._editing: tuple[str, int] | None = None  # (event uid or "", default start)

    def wanted_height(self) -> int:
        """Room for four hours and the note under them."""
        return round(self._hour_h * 4 + 24)

    # ── The window of hours ──────────────────────────────────────────

    def _hours_shown(self) -> int:
        # Less a strip at the foot, kept clear of events for the "later" note.
        return max(2, int((self.height() - 24) // self._hour_h))

    def _scroll_to(self, first_hour: int) -> None:
        self._first_hour = max(0, min(24 - self._hours_shown(), first_hour))
        self._hover_slot = -1
        self._panel._now_link.setVisible(self._first_hour != self._clock_hour())
        self.update()

    def _clock_hour(self) -> int:
        return max(0, min(24 - self._hours_shown(), datetime.now().hour - 1))

    def follow_clock(self) -> None:
        self._first_hour = self._clock_hour()
        self._panel._now_link.hide()

    def back_to_now(self) -> None:
        self._scroll_to(self._clock_hour())

    def resizeEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(a0)
        self.follow_clock()

    def wheelEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self._scroll_to(self._first_hour + (-1 if a0.angleDelta().y() > 0 else 1))
        a0.accept()

    def _y_for(self, minutes: float) -> float:
        return (minutes / 60.0 - self._first_hour) * self._hour_h + 8.0

    def _minutes_at(self, y: float) -> int:
        minutes = ((y - 8.0) / self._hour_h + self._first_hour) * 60.0
        return max(0, min(23 * 60 + 30, int(minutes // 30) * 30))

    # ── Painting ─────────────────────────────────────────────────────

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        t = self._panel._theme
        if t is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        hours = self._hours_shown()
        last_hour = self._first_hour + hours
        lane_left = _LABEL_W
        lane_w = self.width() - lane_left - 2.0

        events = self._panel.agenda().events_on()
        if self._grab is not None and self._grab_span is not None:
            held = self._grab[0].uid
            start, end = self._grab_span
            events = sorted(
                (replace(e, start=start, end=end) if e.uid == held else e for e in events),
                key=lambda e: e.start,
            )
        self._event_rects = []
        now = datetime.now()
        now_min = now.hour * 60 + now.minute
        first, last = self._first_hour * 60, last_hour * 60
        shown = [e for e in events if e.end > first and e.start < last]
        earlier = [e for e in events if e.end <= first]
        later = [e for e in events if e.start >= last]

        # The notes at the edges: what lies outside the window (a click goes
        # there), or how to begin on an empty day.
        notes: list[tuple[QRectF, str]] = []
        self._jump_rects = []
        if earlier:
            notes.append(self._note(f"↑ {len(earlier)} earlier", top=True))
            self._jump_rects.append((notes[-1][0], earlier[-1].start // 60))
        if later:
            nxt = later[0]
            notes.append(self._note(f"↓ {len(later)} later · {_hhmm(nxt.start)} {nxt.title}", top=False))
            self._jump_rects.append((notes[-1][0], nxt.start // 60 - hours + 2))
        elif not events and self._editing is None and self._hover_slot < 0:
            notes.append(self._note("Click a time to add an event", top=False))

        p.setFont(_font(self, 11))
        for h in range(self._first_hour, last_hour + 1):
            y = self._y_for(h * 60)
            if y > self.height() - 2:
                break
            p.setPen(QColor(t.faint))
            p.drawText(QRectF(0, y - 8, _LABEL_W - 8, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{h % 24:02d}:00")
            edge = QColor(t.border)
            p.setPen(QPen(edge, 1.0))
            # A line stops short of a note rather than striking it through.
            right = min([r.left() - 6 for r, _ in notes if r.top() <= y <= r.bottom()], default=self.width())
            p.drawLine(QPointF(lane_left, y), QPointF(right, y))

        if self._hover_slot >= 0 and self._editing is None and self._grab is None:
            y = self._y_for(self._hover_slot)
            ghost = QRectF(lane_left + 4, y + 1, lane_w - 4, self._hour_h / 2 - 2)
            fill = t.hover_fill
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(fill)
            p.drawRoundedRect(ghost, radius_for(6), radius_for(6))
            p.setPen(QColor(t.muted))
            p.drawText(ghost.adjusted(8, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, f"+  {_hhmm(self._hover_slot)}")

        for event, lane, lanes in _lanes(shown):
            top = self._y_for(max(event.start, first))
            bottom = self._y_for(min(event.end, last))
            w = (lane_w - 4) / lanes
            rect = QRectF(lane_left + 4 + lane * w, top + 1, w - 3, max(18.0, bottom - top - 2))
            past = event.end <= now_min
            fill = QColor(t.accent)
            fill.setAlpha(26 if past else 46)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(fill)
            p.drawRoundedRect(rect, radius_for(6), radius_for(6))
            bar = QColor(t.accent)
            bar.setAlpha(110 if past else 255)
            p.setBrush(bar)
            p.drawRoundedRect(QRectF(rect.left(), rect.top(), 3, rect.height()), 1.5, 1.5)
            p.setPen(QColor(t.muted if past else t.text))
            p.setFont(_font(self, 13, QFont.Weight.Medium))
            text_rect = rect.adjusted(10, 2, -6, -2)
            title = p.fontMetrics().elidedText(event.title, Qt.TextElideMode.ElideRight, int(text_rect.width()))
            if rect.height() >= 36:
                p.drawText(QRectF(text_rect.left(), text_rect.top(), text_rect.width(), 18), Qt.AlignmentFlag.AlignVCenter, title)
                p.setFont(_font(self, 11))
                p.setPen(QColor(t.faint))
                p.drawText(QRectF(text_rect.left(), text_rect.top() + 17, text_rect.width(), 15), Qt.AlignmentFlag.AlignVCenter, f"{_hhmm(event.start)}–{_hhmm(event.end)}")
            else:
                span = f"{_hhmm(event.start)}–{_hhmm(event.end)}"
                small = QFontMetrics(_font(self, 11))
                span_w = small.horizontalAdvance(span) + 8
                if text_rect.width() - span_w > 60:
                    title = p.fontMetrics().elidedText(event.title, Qt.TextElideMode.ElideRight, int(text_rect.width() - span_w))
                    p.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter, title)
                    p.setFont(_font(self, 11))
                    p.setPen(QColor(t.faint))
                    p.drawText(text_rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, span)
                else:
                    p.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter, title)
            self._event_rects.append((rect, event))

        if first <= now_min <= last:
            y = self._y_for(now_min)
            accent = QColor(t.accent)
            p.setPen(QPen(accent, 1.6))
            p.drawLine(QPointF(lane_left, y), QPointF(self.width(), y))
            pill = QRectF(2, y - 9, _LABEL_W - 6, 18)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(accent)
            p.drawRoundedRect(pill, 9, 9)
            p.setPen(ink_on(t, accent))
            p.setFont(_font(self, 11, QFont.Weight.DemiBold))
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, now.strftime("%H:%M"))

        p.setFont(_font(self, 11))
        p.setPen(QColor(t.muted))
        for rect, text in notes:
            p.drawText(rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, text)
        p.end()

    def _note(self, text: str, *, top: bool) -> tuple[QRectF, str]:
        """Where a small label at the lane's top or bottom right goes."""
        metrics = QFontMetrics(_font(self, 11))
        text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, int(self.width() - _LABEL_W - 16))
        w = metrics.horizontalAdvance(text) + 2.0
        return QRectF(self.width() - w, 0.0 if top else self.height() - 16.0, w, 16.0), text

    def _jump_at(self, pos: QPointF) -> int | None:
        return next((hour for rect, hour in self._jump_rects if rect.contains(pos)), None)

    # ── Input ────────────────────────────────────────────────────────

    def _event_at(self, pos: QPointF) -> Event | None:
        for rect, event in self._event_rects:
            if rect.contains(pos):
                return event
        return None

    def _grip_at(self, pos: QPointF) -> tuple[Event, str] | None:
        """The event under *pos* and what a drag from there does to it."""
        for rect, event in self._event_rects:
            if rect.contains(pos):
                edge = min(_EDGE_PX, rect.height() / 4)
                # An end that is off the window has no edge here to pull.
                if pos.y() - rect.top() <= edge and event.start >= self._first_hour * 60:
                    return event, "top"
                if rect.bottom() - pos.y() <= edge and self._y_for(event.end) <= rect.bottom() + 3:
                    return event, "bottom"
                return event, "move"
        return None

    def _drag_event(self, y: float) -> None:
        event, mode, press_y, _moved = self._grab
        delta = round((y - press_y) / self._hour_h * 60 / _SNAP_MIN) * _SNAP_MIN
        start, end = event.start, event.end
        if mode == "move":
            delta = max(-start, min(24 * 60 - end, delta))
            start, end = start + delta, end + delta
        elif mode == "top":
            start = max(0, min(end - _SNAP_MIN, start + delta))
        else:
            end = max(start + _SNAP_MIN, min(24 * 60, end + delta))
        if (start, end) != (self._grab_span or (event.start, event.end)):
            self._grab = (event, mode, press_y, True)
            self._grab_span = (start, end)
            self.update()

    def mouseMoveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        pos = a0.position()
        if self._grab is not None and a0.buttons() & Qt.MouseButton.LeftButton:
            self._drag_event(pos.y())
            a0.accept()
            return
        if self._press is not None and a0.buttons() & Qt.MouseButton.LeftButton:
            origin, hour0, dragged = self._press
            dy = pos.y() - origin.y()
            if dragged or abs(dy) > _DRAG_SLOP:
                self._press = (origin, hour0, True)
                self._scroll_to(hour0 - round(dy / self._hour_h))
                a0.accept()
                return
        if self._panel.touch:
            a0.accept()  # no hover under a finger
            return
        grip = None if self._jump_at(pos) is not None else self._grip_at(pos)
        over_event = grip is not None or self._jump_at(pos) is not None
        slot = -1 if over_event or pos.x() < _LABEL_W else self._minutes_at(pos.y())
        if grip is not None and grip[1] != "move":
            self.setCursor(Qt.CursorShape.SizeVerCursor)
        else:
            self.setCursor(Qt.CursorShape.PointingHandCursor if over_event or slot >= 0 else Qt.CursorShape.ArrowCursor)
        if slot != self._hover_slot:
            self._hover_slot = slot
            self.update()
        a0.accept()

    def leaveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self._hover_slot = -1
        self.update()
        super().leaveEvent(a0)

    def mousePressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.accept()
        if a0.button() != Qt.MouseButton.LeftButton:
            return
        pos = a0.position()
        # Under a finger a drag moves through the day, wherever it starts.
        grip = None if self._panel.touch or self._jump_at(pos) is not None else self._grip_at(pos)
        if grip is not None:
            self._grab, self._grab_span = (grip[0], grip[1], pos.y(), False), None
        else:
            self._press = (pos, self._first_hour, False)

    def mouseReleaseEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.accept()
        grab, span = self._grab, self._grab_span
        self._grab = self._grab_span = None
        if grab is not None and a0.button() == Qt.MouseButton.LeftButton:
            event = grab[0]
            if grab[3] and span is not None:
                if span != (event.start, event.end):
                    self._panel._retime_event(event.uid, *span)
                self.update()
            else:  # a click: rename it
                self._edit_event(event)
            return
        press, self._press = self._press, None
        if press is None or press[2] or a0.button() != Qt.MouseButton.LeftButton:
            return
        pos = press[0]
        jump = self._jump_at(pos)
        event = self._event_at(pos)
        if jump is not None:
            self._scroll_to(jump)
        elif event is not None:
            self._edit_event(event)
        elif pos.x() >= _LABEL_W:
            start = self._minutes_at(pos.y())
            self._open_editor("", start, "", self._y_for(start))

    def _edit_event(self, event: Event) -> None:
        """Rename *event* where it sits. Its times are dragged, or typed in
        front of the title ("9-10:30 Gym")."""
        rect = next((r for r, e in self._event_rects if e.uid == event.uid), None)
        y = rect.top() - 1 if rect is not None else self._y_for(event.start)
        self._open_editor(event.uid, event.start, event.title, y, rect)

    def _open_editor(self, uid: str, start: int, text: str, y: float, over: QRectF | None = None) -> None:
        self._editing = (uid, start)
        self._hover_slot = -1
        editor = self._editor
        editor.setFont(_font(self, 15 if self._panel.touch else 13))
        editor_h = 36.0 if self._panel.touch else 26.0
        editor.setPlaceholderText("Event title" if uid else f"{_hhmm(start)}  New event")
        editor.setText(text)
        left, width = _LABEL_W + 4, self.width() - _LABEL_W - 6
        if over is not None:  # exactly over the event, however wide its lane
            left, width = over.left(), over.width()
        y = max(0.0, min(self.height() - editor_h, y))
        editor.setGeometry(round(left), round(y + 1), round(width), round(editor_h))
        editor.show()
        editor.raise_()
        editor.setFocus()
        editor.selectAll()
        self.update()

    def _finish_edit(self) -> None:
        if self._editing is None:
            return
        text = self._editor.committed_text()
        if self._editing is None:
            return  # committing the keyboard's word finished the edit already
        uid, start = self._editing
        self._editing = None
        self._editor.hide()
        if uid or text:
            self._panel._commit_event(uid, text, start)
        self.update()

    def cancel_edit(self) -> None:
        self._editing = None
        self._editor.hide()  # hiding takes the focus, which would commit: _editing is gone first
        self.update()

    def eventFilter(self, obj, e) -> bool:  # noqa: N802 (Qt override)
        if obj is self._editor and e.type() == QEvent.Type.KeyPress and e.key() == Qt.Key.Key_Escape:
            self.cancel_edit()
            return True
        return super().eventFilter(obj, e)


def _lanes(events: list[Event]) -> list[tuple[Event, int, int]]:
    """Overlapping events side by side: (event, lane, lanes in its cluster)."""
    out: list[tuple[Event, int, int]] = []
    cluster: list[tuple[Event, int]] = []
    lane_ends: list[int] = []
    cluster_end = -1
    for event in sorted(events, key=lambda e: (e.start, e.end)):
        if cluster and event.start >= cluster_end:
            out.extend((ev, lane, len(lane_ends)) for ev, lane in cluster)
            cluster, lane_ends = [], []
        lane = next((i for i, end in enumerate(lane_ends) if end <= event.start), len(lane_ends))
        if lane == len(lane_ends):
            lane_ends.append(event.end)
        else:
            lane_ends[lane] = event.end
        cluster.append((event, lane))
        cluster_end = event.end if len(cluster) == 1 else max(cluster_end, event.end)
    out.extend((ev, lane, len(lane_ends)) for ev, lane in cluster)
    return out
