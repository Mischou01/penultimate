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

from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPalette, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..core.glass_popup import css_radius, radius_for
from ..core.theme import Theme
from ..io import agenda as agenda_io
from ..io.agenda import Agenda, Event, Todo

_LABEL_W = 46.0
# A drag shorter than this is a click, which is what a finger's tap wobbles by.
_DRAG_SLOP = 8.0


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

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(6)

        self._title = QLabel("Today")
        self._title.setObjectName("todayTitle")
        layout.addWidget(self._title)

        self._todo_label = QLabel("TO-DO")
        self._todo_label.setObjectName("todayHeading")
        layout.addSpacing(4)
        layout.addWidget(self._todo_label)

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
        layout.addWidget(self._scroll)

        # Enter keeps the field and the keyboard for the next to-do.
        self._add = _Field(enter=Qt.EnterKeyType.EnterKeyReturn)
        self._add.setObjectName("todayAdd")
        self._add.setPlaceholderText("+  Add a to-do")
        self._add.returnPressed.connect(self._on_add_todo)
        if touch:
            # Typed and tapped away from: kept, not left half-entered.
            self._add.editingFinished.connect(self._on_add_todo)
            # Only a tap focuses it: taking the focus as the window comes up
            # scrolled the page to it and raised the keyboard unasked.
            self._add.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        layout.addWidget(self._add)

        self._schedule_label = QLabel("SCHEDULE")
        self._schedule_label.setObjectName("todayHeading")
        layout.addSpacing(10)
        layout.addWidget(self._schedule_label)
        self._timeline = _Timeline(self)
        layout.addWidget(self._timeline, 1)

        # The now line moves, and the day can turn over while the page is up.
        self._clock = QTimer(self)
        self._clock.setInterval(30_000)
        self._clock.timeout.connect(self._on_clock)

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
            QScrollArea#todayScroll, QWidget#todayRows {{ background: transparent; }}
            QLineEdit {{
                background: transparent; border: none; padding: 2px 0;
                color: {t.text}; selection-background-color: {t.selection};
            }}
            QLineEdit[done="true"] {{ color: {t.faint}; }}
            QLineEdit#todayAdd {{
                border-top: 1px solid {t.border}; padding: 6px 0 2px 0;
            }}
            QScrollBar:vertical {{ background: transparent; width: 6px; margin: 0; }}
            QScrollBar::handle:vertical {{ background: {t.slider}; border-radius: {r(3)}px; min-height: 24px; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
        """)
        self._title.setFont(_font(self, 17, QFont.Weight.DemiBold))
        for label in (self._todo_label, self._schedule_label):
            label.setFont(_font(self, 11, QFont.Weight.DemiBold))
        self._add.setFont(_font(self, self.text_px))
        self._rebuild_rows()
        self._timeline.update()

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
        for todo in self._agenda.visible_todos():
            self._rows.insertWidget(self._rows.count() - 1, _TodoRow(todo, self))
        rows = self._rows.count() - 1
        # As tall as its rows, up to five; past that it scrolls. On a phone the
        # page around it scrolls, and a list scrolling inside that would fight it.
        shown = rows if self.touch else min(max(rows, 1), 5)
        self._scroll.setFixedHeight(shown * self.row_h)
        self._todo_label.setText(f"TO-DO · {rows}" if rows else "TO-DO")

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
            self._agenda.update_event(uid, start=start, end=end, title=title)
        elif parsed is not None:
            self._agenda.add_event(*parsed)
        else:
            return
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


class _TodoRow(QWidget):
    def __init__(self, todo: Todo, panel: TodayPanel) -> None:
        super().__init__()
        self._uid = todo.uid
        self._touch = panel.touch
        self.setFixedHeight(panel.row_h)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        check = _Check(panel, bool(todo.done_at))
        check.toggled.connect(lambda done: panel._on_todo_toggled(self._uid, done))
        row.addWidget(check)
        self._edit = _Field(todo.text, enter=Qt.EnterKeyType.EnterKeyDone)
        if panel.touch:
            self._edit.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        font = _font(panel, panel.text_px)
        font.setStrikeOut(bool(todo.done_at))
        self._edit.setFont(font)
        self._edit.setProperty("done", bool(todo.done_at))
        self._edit.setCursorPosition(0)
        self._edit.editingFinished.connect(
            lambda: panel._on_todo_edited(self._uid, self._edit.committed_text())
        )
        row.addWidget(self._edit, 1)
        self._remove = _Remove(panel)
        self._remove.clicked.connect(lambda: panel._on_todo_removed(self._uid))
        self._remove.setVisible(False)
        row.addWidget(self._remove)
        if self._touch:
            self._edit.installEventFilter(self)

    # A mouse shows the remove button on hover; a finger has none, so it
    # shows on the to-do being edited.
    def enterEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if not self._touch:
            self._remove.setVisible(True)
        super().enterEvent(a0)

    def leaveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if not self._touch:
            self._remove.setVisible(False)
        super().leaveEvent(a0)

    def eventFilter(self, obj, e) -> bool:  # noqa: N802 (Qt override)
        if e.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            self._remove.setVisible(e.type() == QEvent.Type.FocusIn)
        return super().eventFilter(obj, e)


class _Timeline(QWidget):
    """Today's hours from a little before now, with the events laid on them."""

    def __init__(self, panel: TodayPanel) -> None:
        super().__init__(panel)
        self._panel = panel
        self._hour_h = 48.0 if panel.touch else 40.0
        self.setMouseTracking(True)
        if panel.touch:
            self.setFixedHeight(round(self._hour_h * 5 + 16))
        else:
            self.setMinimumHeight(round(self._hour_h * 3))
        self._first_hour = 0
        # (where the press was, the first hour then, whether it became a drag)
        self._press: tuple[QPointF, int, bool] | None = None
        self._hover_slot = -1
        self._event_rects: list[tuple[QRectF, Event]] = []
        self._editor = _Field(parent=self, enter=Qt.EnterKeyType.EnterKeyDone)
        self._editor.setObjectName("timelineEditor")
        self._editor.hide()
        self._editor.editingFinished.connect(self._finish_edit)
        self._editor.installEventFilter(self)
        self._editing: tuple[str, int] | None = None  # (event uid or "", default start)

    # ── The window of hours ──────────────────────────────────────────

    def _hours_shown(self) -> int:
        return max(2, int(self.height() // self._hour_h))

    def _scroll_to(self, first_hour: int) -> None:
        self._first_hour = max(0, min(24 - self._hours_shown(), first_hour))
        self._hover_slot = -1
        self.update()

    def follow_clock(self) -> None:
        now = datetime.now()
        self._first_hour = max(0, min(24 - self._hours_shown(), now.hour - 1))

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

        p.setFont(_font(self, 11))
        for h in range(self._first_hour, last_hour + 1):
            y = self._y_for(h * 60)
            if y > self.height() - 2:
                break
            p.setPen(QColor(t.faint))
            p.drawText(QRectF(0, y - 8, _LABEL_W - 8, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{h % 24:02d}:00")
            edge = QColor(t.border)
            p.setPen(QPen(edge, 1.0))
            p.drawLine(QPointF(lane_left, y), QPointF(self.width(), y))

        events = self._panel.agenda().events_on()
        self._event_rects = []
        now = datetime.now()
        now_min = now.hour * 60 + now.minute
        first, last = self._first_hour * 60, last_hour * 60
        shown = [e for e in events if e.end > first and e.start < last]
        earlier = sum(1 for e in events if e.end <= first)
        later = [e for e in events if e.start >= last]

        if self._hover_slot >= 0 and self._editing is None:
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
        p.setPen(QColor(t.faint))
        if earlier:
            p.drawText(QRectF(lane_left, 0, lane_w, 9), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"↑ {earlier} earlier")
        if later:
            nxt = later[0]
            p.drawText(
                QRectF(lane_left, self.height() - 14, lane_w, 14),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"↓ {len(later)} later · {_hhmm(nxt.start)} {nxt.title}",
            )
        p.end()

    # ── Input ────────────────────────────────────────────────────────

    def _event_at(self, pos: QPointF) -> Event | None:
        for rect, event in self._event_rects:
            if rect.contains(pos):
                return event
        return None

    def mouseMoveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        pos = a0.position()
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
        over_event = self._event_at(pos) is not None
        slot = -1 if over_event or pos.x() < _LABEL_W else self._minutes_at(pos.y())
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
        if a0.button() == Qt.MouseButton.LeftButton:
            self._press = (a0.position(), self._first_hour, False)

    def mouseReleaseEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.accept()
        press, self._press = self._press, None
        if press is None or press[2] or a0.button() != Qt.MouseButton.LeftButton:
            return
        pos = press[0]
        event = self._event_at(pos)
        if event is not None:
            text = f"{_hhmm(event.start)}–{_hhmm(event.end)} {event.title}"
            self._open_editor(event.uid, event.start, text, self._y_for(event.start))
        elif pos.x() >= _LABEL_W:
            start = self._minutes_at(pos.y())
            self._open_editor("", start, "", self._y_for(start))

    def _open_editor(self, uid: str, start: int, text: str, y: float) -> None:
        self._editing = (uid, start)
        self._hover_slot = -1
        editor = self._editor
        editor.setFont(_font(self, 15 if self._panel.touch else 13))
        editor_h = 36.0 if self._panel.touch else 26.0
        editor.setPlaceholderText(f"{_hhmm(start)}  What's happening?")
        editor.setText(text)
        y = max(0.0, min(self.height() - editor_h, y))
        editor.setGeometry(round(_LABEL_W + 4), round(y + 1), round(self.width() - _LABEL_W - 6), round(editor_h))
        editor.show()
        editor.raise_()
        editor.setFocus()
        editor.selectAll() if not text else editor.setCursorPosition(len(text))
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
