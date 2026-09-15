"""The Ctrl+Shift+P presentation panel: a filmstrip of the page's frames.

While it is open the canvas is in frame-editing mode, so this deliberately does
*not* dismiss on an outside click the way find and shortcuts do — clicking the
canvas is how you draw a frame. It closes on its own button, Esc, or Ctrl+Shift+P.

An overlay rather than a toolbar button: the toolbar's minimum width is already
close to the ceiling above which Wayland starts a window-resize fight, and this
needs no room there.
"""

from __future__ import annotations

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QParallelAnimationGroup,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QDoubleValidator,
    QFont,
    QFontMetricsF,
    QPainter,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core.glass_popup import css_radius, mean_color, paint_glass, tinted
from ..core.island import paint_shadow
from ..core.sliding_pill import PillListWidget, hover_colors, spring_curve
from ..model.frame import Frame, REVEAL_INSTANT, REVEAL_REPLAY, plan_durations

_ROLE_UID = Qt.ItemDataRole.UserRole
_ROLE_INDEX = Qt.ItemDataRole.UserRole + 1
_ROLE_TITLE = Qt.ItemDataRole.UserRole + 2
_ROLE_REPLAY = Qt.ItemDataRole.UserRole + 3

_ROW_H = 44
_ROW_RADIUS = 10.0
_ROW_PAD_X = 12.0
_BADGE_R = 11.0
_MAX_VISIBLE_ROWS = 8

def _minutes(text: str) -> float:
    """Parse a duration field. Blank or nonsense means 'not set', not zero."""
    try:
        return max(0.0, float(text.strip().replace(",", ".")))
    except (TypeError, ValueError):
        return 0.0


_DEFAULTS = {
    True: dict(bg="#262624", border="#3e3e38", field="#1f1f1d", text="#e8e5dc",
               muted="#9a978d", accent="#d97757", checked="#3a302b"),
    False: dict(bg="#fdfcf8", border="#dad9d4", field="#ffffff", text="#3d3929",
                muted="#8a8678", accent="#c96442", checked="#f5ddd0"),
}


class _FrameDelegate(QStyledItemDelegate):
    """One row per frame: a numbered badge, the title, and a replay marker."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._c = _DEFAULTS[True]

    def set_colors(self, colors: dict) -> None:
        self._c = colors

    def sizeHint(self, option, index) -> QSize:  # noqa: N802 (Qt override)
        return QSize(0, _ROW_H)

    def paint(self, painter: QPainter, option, index) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        rect = QRectF(option.rect)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)

        center_y = rect.center().y()
        badge_x = rect.left() + _ROW_PAD_X + _BADGE_R
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self._c["accent"]))
        painter.drawEllipse(QPointF(badge_x, center_y), _BADGE_R, _BADGE_R)

        font = QFont(option.font)
        font.setPointSizeF(max(1.0, font.pointSizeF() * 0.85))
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor("#fffaf6"))
        painter.drawText(
            QRectF(badge_x - _BADGE_R, center_y - _BADGE_R, _BADGE_R * 2, _BADGE_R * 2),
            int(Qt.AlignmentFlag.AlignCenter),
            str(int(index.data(_ROLE_INDEX) or 0) + 1),
        )

        left = badge_x + _BADGE_R + 10.0
        right = rect.right() - _ROW_PAD_X

        if index.data(_ROLE_REPLAY):
            marker = "↻"
            painter.setFont(font)
            painter.setPen(QColor(self._c["accent"]))
            width = QFontMetricsF(font).horizontalAdvance(marker)
            painter.drawText(
                QRectF(right - width, rect.top(), width, rect.height()),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                marker,
            )
            right -= width + 8.0

        title = (index.data(_ROLE_TITLE) or "").strip()
        body = QFont(option.font)
        body.setWeight(QFont.Weight.Normal)
        painter.setFont(body)
        if title:
            painter.setPen(QColor(self._c["text"] if selected else self._c["muted"]))
        else:
            title = "Untitled frame"
            painter.setPen(QColor(self._c["muted"]))
        metrics = QFontMetricsF(body)
        painter.drawText(
            QRectF(left, rect.top(), max(0.0, right - left), rect.height()),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            metrics.elidedText(title, Qt.TextElideMode.ElideRight, right - left),
        )
        painter.restore()


class _FrameList(PillListWidget):
    """The filmstrip. Rows drag to reorder; the drop reports the new order."""

    reordered = Signal(int, int)  # from_index, to_index

    def __init__(self, parent=None) -> None:
        super().__init__(parent, radius=_ROW_RADIUS)
        self.setObjectName("frameList")
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)

    def dropEvent(self, event) -> None:  # noqa: N802 (Qt override)
        source = self.currentRow()
        super().dropEvent(event)
        target = self.currentRow()
        if source != -1 and target != -1 and source != target:
            self.reordered.emit(source, target)


class PresentationPanel(QWidget):
    """Frosted filmstrip: reorder frames, name them, set reveal, start the run.

    The widget is :attr:`PAD` larger than the glass card it draws — that slack
    is where the shadow falls. Position with :meth:`move_card` and snapshot
    :meth:`card_geometry` for the backdrop, never the raw widget geometry.
    """

    closed = Signal()
    present_requested = Signal()
    rehearse_requested = Signal()
    auto_frame_requested = Signal()  # build the deck the page already holds
    frame_activated = Signal(str)  # uid — fly there without presenting
    frame_selected = Signal(object)  # Frame | None
    delete_requested = Signal(str)  # uid
    duplicate_requested = Signal(str)  # uid — same size, new frame
    reorder_requested = Signal(int, int)
    title_edited = Signal(str, str)  # uid, title
    reveal_toggled = Signal(str, str)  # uid, reveal
    total_minutes_edited = Signal(float)
    duration_edited = Signal(str, float)  # uid, minutes (0 = auto)

    CARD_W = 300
    PAD = 12
    RADIUS = 16.0
    FADE_MS = 170
    RISE = 10

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("presentationPanel")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFixedWidth(self.CARD_W + 2 * self.PAD)

        self._frames: list[Frame] = []
        self._selected_uid: str | None = None
        self._total_minutes = 0.0
        self._syncing = False

        self._build_ui()

        self._backdrop: QPixmap | None = None
        self._backdrop_mean: QColor | None = None
        self._tint = QColor(38, 38, 36, 205)

        # Only enabled while opening or closing: a live opacity effect would
        # re-render the whole panel into a pixmap on every pill frame.
        self._fade_effect = QGraphicsOpacityEffect(self)
        self._fade_effect.setOpacity(1.0)
        self._fade_effect.setEnabled(False)
        self.setGraphicsEffect(self._fade_effect)

        self._fade = QPropertyAnimation(self._fade_effect, b"opacity", self)
        self._fade.setDuration(self.FADE_MS)
        self._slide = QPropertyAnimation(self, b"pos", self)
        self._slide.setDuration(self.FADE_MS)
        self._transition = QParallelAnimationGroup(self)
        self._transition.addAnimation(self._fade)
        self._transition.addAnimation(self._slide)
        self._transition.finished.connect(self._on_transition_done)
        self._closing = False

        self._dark = True
        self.set_theme(True, {})

    def _build_ui(self) -> None:
        inset = self.PAD + 12
        outer = QVBoxLayout(self)
        outer.setContentsMargins(inset, inset, inset, inset)
        outer.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel("Presentation", self)
        title.setObjectName("presTitle")
        head.addWidget(title, 1)

        self._count = QLabel("", self)
        self._count.setObjectName("presCount")
        head.addWidget(self._count, 0)

        close = QToolButton(self)
        close.setObjectName("presClose")
        close.setText("✕")
        close.setFixedSize(26, 26)
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(self.close_animated)
        head.addWidget(close, 0)
        outer.addLayout(head)

        # Offered only when the page is already a stack of pages — an inserted
        # PDF, or a note stacked out of sheets. Text comes from the caller,
        # which knows how many and what to call them.
        self._auto_btn = QToolButton(self)
        self._auto_btn.setObjectName("presAuto")
        self._auto_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._auto_btn.setMinimumHeight(32)
        self._auto_btn.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self._auto_btn.clicked.connect(self.auto_frame_requested)
        self._auto_btn.hide()
        outer.addWidget(self._auto_btn)

        self._hint = QLabel("Drag the canvas to add a frame.", self)
        self._hint.setObjectName("presHint")
        self._hint.setWordWrap(True)
        outer.addWidget(self._hint)

        # Total budget for the deck. Blank means untimed — no pacing bar at all.
        total_row = QHBoxLayout()
        total_row.setSpacing(8)
        total_label = QLabel("Duration", self)
        total_label.setObjectName("presFieldLabel")
        total_row.addWidget(total_label, 1)
        self._total_field = QLineEdit(self)
        self._total_field.setObjectName("presField")
        self._total_field.setPlaceholderText("Untimed")
        self._total_field.setFixedSize(64, 28)
        self._total_field.setAlignment(Qt.AlignmentFlag.AlignRight)
        self._total_field.setValidator(QDoubleValidator(0.0, 600.0, 1, self))
        self._total_field.textEdited.connect(self._on_total_edited)
        total_row.addWidget(self._total_field, 0)
        minutes = QLabel("min", self)
        minutes.setObjectName("presFieldSuffix")
        total_row.addWidget(minutes, 0)
        outer.addLayout(total_row)

        self._list = _FrameList(self)
        self._delegate = _FrameDelegate(self._list)
        self._list.setItemDelegate(self._delegate)
        self._list.currentRowChanged.connect(self._on_row_changed)
        self._list.itemDoubleClicked.connect(self._on_row_activated)
        self._list.reordered.connect(self.reorder_requested)
        outer.addWidget(self._list)

        # Editor for the selected frame; hidden entirely when nothing is picked.
        self._editor = QWidget(self)
        editor_layout = QVBoxLayout(self._editor)
        editor_layout.setContentsMargins(0, 0, 0, 0)
        editor_layout.setSpacing(8)

        self._title_field = QLineEdit(self._editor)
        self._title_field.setObjectName("presField")
        self._title_field.setPlaceholderText("Frame title…")
        self._title_field.setFixedHeight(32)
        self._title_field.textEdited.connect(self._on_title_edited)
        editor_layout.addWidget(self._title_field)

        # Per-frame budget. Left blank, the frame just takes an even share of
        # whatever the explicitly-timed frames leave over.
        time_row = QHBoxLayout()
        time_row.setSpacing(8)
        time_label = QLabel("Time", self._editor)
        time_label.setObjectName("presFieldLabel")
        time_row.addWidget(time_label, 1)
        self._duration_field = QLineEdit(self._editor)
        self._duration_field.setObjectName("presField")
        self._duration_field.setFixedSize(64, 28)
        self._duration_field.setAlignment(Qt.AlignmentFlag.AlignRight)
        self._duration_field.setValidator(QDoubleValidator(0.0, 600.0, 1, self))
        self._duration_field.textEdited.connect(self._on_duration_edited)
        time_row.addWidget(self._duration_field, 0)
        self._duration_suffix = QLabel("min", self._editor)
        self._duration_suffix.setObjectName("presFieldSuffix")
        time_row.addWidget(self._duration_suffix, 0)
        editor_layout.addLayout(time_row)

        self._replay_btn = QToolButton(self._editor)
        self._replay_btn.setObjectName("presReplay")
        self._replay_btn.setText("↻  Replay writing")
        self._replay_btn.setCheckable(True)
        self._replay_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._replay_btn.toggled.connect(self._on_replay_toggled)
        editor_layout.addWidget(self._replay_btn)

        # Two actions of equal weight, so they share the row evenly rather than
        # being squeezed in beside the replay chip.
        row = QHBoxLayout()
        row.setSpacing(8)
        self._duplicate_btn = QToolButton(self._editor)
        self._duplicate_btn.setObjectName("presDuplicate")
        self._duplicate_btn.setText("⧉  Duplicate")
        self._duplicate_btn.setToolTip(
            "A new frame the same size, beside this one"
        )
        self._duplicate_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._duplicate_btn.clicked.connect(self._on_duplicate_clicked)
        row.addWidget(self._duplicate_btn, 1)

        self._delete_btn = QToolButton(self._editor)
        self._delete_btn.setObjectName("presDelete")
        self._delete_btn.setText("Delete")
        self._delete_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._delete_btn.clicked.connect(self._on_delete_clicked)
        row.addWidget(self._delete_btn, 1)
        # Tool buttons sit at their text width by default, which leaves the
        # row floating in the middle of the card.
        for button in (self._replay_btn, self._duplicate_btn, self._delete_btn):
            button.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
            )
        editor_layout.addLayout(row)
        outer.addWidget(self._editor)

        start_row = QHBoxLayout()
        start_row.setSpacing(8)
        self._rehearse_btn = QPushButton("Rehearse", self)
        self._rehearse_btn.setObjectName("presRehearse")
        self._rehearse_btn.setFixedHeight(34)
        self._rehearse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._rehearse_btn.setToolTip("Time each frame of a run-through  ·  P pauses")
        self._rehearse_btn.clicked.connect(self.rehearse_requested)
        start_row.addWidget(self._rehearse_btn, 2)
        self._present_btn = QPushButton("Present  ·  F5", self)
        self._present_btn.setObjectName("presStart")
        self._present_btn.setFixedHeight(34)
        self._present_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._present_btn.clicked.connect(self.present_requested)
        start_row.addWidget(self._present_btn, 3)
        outer.addLayout(start_row)

    # ── public API ───────────────────────────────────────────────────
    def is_open(self) -> bool:
        return self.isVisible() and not self._closing

    def card_rect(self) -> QRect:
        return self.rect().adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)

    def card_geometry(self) -> QRect:
        return self.card_rect().translated(self.pos())

    def move_card(self, x: int, y: int) -> None:
        target = QPoint(x - self.PAD, y - self.PAD)
        if self._slide.state() == QAbstractAnimation.State.Running:
            # Re-aim the flight instead of snapping: a resize mid-open would
            # otherwise cancel the drift and teleport the panel.
            self._slide.setEndValue(target)
            return
        self.move(target)

    def contains_global(self, pos: QPoint) -> bool:
        return self.card_rect().contains(self.mapFromGlobal(pos))

    def open_animated(self) -> None:
        self._transition.stop()
        self._closing = False
        self._fade_effect.setEnabled(True)
        self._fade_effect.setOpacity(0.0)
        self.show()
        self.raise_()

    def play_open(self) -> None:
        end = self.pos()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide.setStartValue(end - QPoint(0, self.RISE))
        self._slide.setEndValue(end)
        self._slide.setEasingCurve(spring_curve())
        self._transition.start()
        # Esc is handled below, and keys only reach the widget holding focus.
        self.setFocus()

    def close_animated(self) -> None:
        if not self.isVisible() or self._closing:
            return
        self._closing = True
        self._transition.stop()
        self._fade_effect.setEnabled(True)
        start = self.pos()
        self._fade.setStartValue(self._fade_effect.opacity())
        self._fade.setEndValue(0.0)
        self._fade.setEasingCurve(QEasingCurve.Type.InCubic)
        self._slide.setStartValue(start)
        self._slide.setEndValue(start - QPoint(0, self.RISE))
        self._slide.setEasingCurve(QEasingCurve.Type.InCubic)
        self._transition.start()

    def set_frames(
        self,
        frames: list[Frame],
        selected_uid: str | None,
        total_minutes: float = 0.0,
        deck_offer: str = "",
    ) -> None:
        """Rebuild the filmstrip. Cheap enough to call on every edit."""
        self._frames = list(frames)
        self._selected_uid = selected_uid
        self._total_minutes = total_minutes
        self._syncing = True
        if not self._total_field.hasFocus():
            self._total_field.setText(
                f"{total_minutes:g}" if total_minutes > 0 else ""
            )
        self._list.drop_pill()
        self._list.clear()
        for i, frame in enumerate(frames):
            item = QListWidgetItem()
            item.setData(_ROLE_UID, frame.uid)
            item.setData(_ROLE_INDEX, i)
            item.setData(_ROLE_TITLE, frame.title)
            item.setData(_ROLE_REPLAY, frame.reveal == REVEAL_REPLAY)
            self._list.addItem(item)

        count = len(frames)
        self._count.setText(f"{count} frame{'' if count == 1 else 's'}")
        self._auto_btn.setText(deck_offer)
        self._auto_btn.setVisible(count == 0 and bool(deck_offer))
        self._hint.setVisible(count == 0)
        self._present_btn.setEnabled(count > 0)
        self._rehearse_btn.setEnabled(count > 0)
        self._list.setVisible(count > 0)

        row = next(
            (i for i, f in enumerate(frames) if f.uid == selected_uid), -1
        )
        self._list.setCurrentRow(row)
        self._list.sync_pill(animate=False)
        self._syncing = False
        self._sync_editor()
        self._resize_to_contents()

    def select_frame(self, frame: Frame | None) -> None:
        """Mirror a selection made on the canvas."""
        uid = frame.uid if frame is not None else None
        if uid == self._selected_uid:
            return
        self._selected_uid = uid
        self._syncing = True
        self._list.setCurrentRow(
            next((i for i, f in enumerate(self._frames) if f.uid == uid), -1)
        )
        self._syncing = False
        self._sync_editor()

    def set_backdrop(self, pixmap: QPixmap | None) -> None:
        self._backdrop = pixmap
        self._backdrop_mean = mean_color(pixmap)
        self.update()

    def set_theme(self, dark: bool, palette: dict) -> None:
        self._dark = dark
        d = _DEFAULTS[dark]

        def p(key, fallback):
            value = palette.get(key) if palette else None
            return value or fallback

        c = dict(
            bg=p("settings_bg", d["bg"]),
            border=p("group_border", d["border"]),
            field=p("combo_popup_bg", d["field"]),
            text=p("text", d["text"]),
            muted=d["muted"],
            accent=p("checked_border", d["accent"]),
            checked=p("checked", d["checked"]),
        )
        self._delegate.set_colors(c)

        fill = QColor(c["checked"])
        fill.setAlpha(165 if dark else 150)
        hover_fill, hover_edge = hover_colors(dark)
        self._list.set_pill_colors(
            fill, QColor(255, 255, 255, 70 if dark else 130), hover_fill, hover_edge
        )

        self._tint = QColor(c["bg"])
        self._tint.setAlpha(208 if dark else 202)
        r = css_radius
        self.setStyleSheet(f"""
            QWidget#presentationPanel {{ background: transparent; }}
            QLabel#presTitle {{
                color: {c['text']}; font-size: 14px; font-weight: 600;
            }}
            QLabel#presCount {{ color: {c['muted']}; font-size: 12px; }}
            QLabel#presHint {{ color: {c['muted']}; font-size: 12px; }}
            QToolButton#presAuto {{
                background: transparent;
                border: 1px solid {c['accent']};
                border-radius: {r(9)}px;
                padding: 6px 10px;
                color: {c['accent']};
                font-size: 12px;
            }}
            QToolButton#presAuto:hover {{ background: {c['checked']}; }}
            QLabel#presFieldLabel {{ color: {c['text']}; font-size: 12px; }}
            QLabel#presFieldSuffix {{ color: {c['muted']}; font-size: 12px; }}
            QToolButton#presClose {{
                background: transparent; border: none; color: {c['muted']};
                font-size: 14px; border-radius: {r(13)}px;
            }}
            QToolButton#presClose:hover {{
                color: {c['text']}; background: {c['border']};
            }}
            QLineEdit#presField {{
                background: {c['field']};
                border: 1px solid {c['border']};
                border-radius: {r(9)}px;
                padding: 0px 10px;
                color: {c['text']};
                font-size: 13px;
                selection-background-color: {c['accent']};
                selection-color: #fffaf6;
            }}
            QLineEdit#presField:focus {{ border: 1px solid {c['accent']}; }}
            QToolButton#presReplay, QToolButton#presDelete,
            QToolButton#presDuplicate {{
                background: transparent;
                border: 1px solid {c['border']};
                border-radius: {r(9)}px;
                padding: 6px 10px;
                color: {c['muted']};
                font-size: 12px;
            }}
            QToolButton#presReplay:hover, QToolButton#presDelete:hover,
            QToolButton#presDuplicate:hover {{
                color: {c['text']};
            }}
            QToolButton#presReplay:checked {{
                color: {c['accent']}; border: 1px solid {c['accent']};
            }}
            QPushButton#presStart {{
                background: {c['accent']};
                border: none; border-radius: {r(10)}px;
                color: #fffaf6; font-size: 13px; font-weight: 600;
            }}
            QPushButton#presStart:disabled {{
                background: {c['border']}; color: {c['muted']};
            }}
            QPushButton#presRehearse {{
                background: transparent;
                border: 1px solid {c['accent']}; border-radius: {r(10)}px;
                color: {c['accent']}; font-size: 13px;
            }}
            QPushButton#presRehearse:hover {{ background: {c['checked']}; }}
            QPushButton#presRehearse:disabled {{
                border: 1px solid {c['border']}; color: {c['muted']};
            }}
            QListWidget#frameList {{
                background: transparent; border: none; outline: none;
            }}
            QListWidget#frameList::item {{ border: none; background: transparent; }}
        """)

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = QRectF(self.card_rect()).adjusted(0.5, 0.5, -0.5, -0.5)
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

    def keyPressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if a0 is not None and a0.key() == Qt.Key.Key_Escape:
            self.close_animated()
            return
        super().keyPressEvent(a0)

    # ── internals ────────────────────────────────────────────────────
    def _selected(self) -> Frame | None:
        return next(
            (f for f in self._frames if f.uid == self._selected_uid), None
        )

    def _sync_editor(self) -> None:
        frame = self._selected()
        self._editor.setVisible(frame is not None)
        if frame is None:
            self._resize_to_contents()
            return
        self._syncing = True
        if self._title_field.text() != frame.title:
            self._title_field.setText(frame.title)
        self._replay_btn.setChecked(frame.reveal == REVEAL_REPLAY)
        self._sync_duration_field(frame)
        self._syncing = False
        self._resize_to_contents()

    def _sync_duration_field(self, frame: Frame) -> None:
        """Show an explicit time, or the share the frame would get for free."""
        if self._duration_field.hasFocus():
            return
        if frame.duration > 0:
            self._duration_field.setText(f"{frame.duration:g}")
            self._duration_field.setPlaceholderText("")
            return
        self._duration_field.setText("")
        if self._total_minutes > 0:
            plan = plan_durations(self._frames, self._total_minutes)
            index = next(
                (i for i, f in enumerate(self._frames) if f.uid == frame.uid), -1
            )
            share = plan[index] if 0 <= index < len(plan) else 0.0
            self._duration_field.setPlaceholderText(f"{share:.1f}")
        else:
            self._duration_field.setPlaceholderText("—")

    def _resize_to_contents(self) -> None:
        rows = self._list.count()
        # isHidden(), not isVisible(): the latter is False until the whole panel
        # is on screen, which would leave the list at its default height.
        if rows and not self._list.isHidden():
            self._list.setFixedHeight(min(rows, _MAX_VISIBLE_ROWS) * _ROW_H + 6)
        self.adjustSize()
        self.setFixedWidth(self.CARD_W + 2 * self.PAD)

    def _on_row_changed(self, row: int) -> None:
        if self._syncing:
            return
        frame = self._frames[row] if 0 <= row < len(self._frames) else None
        self._selected_uid = frame.uid if frame is not None else None
        self._sync_editor()
        self.frame_selected.emit(frame)

    def _on_row_activated(self, item: QListWidgetItem) -> None:
        uid = item.data(_ROLE_UID)
        if uid:
            self.frame_activated.emit(uid)

    def _on_title_edited(self, text: str) -> None:
        if self._syncing or self._selected_uid is None:
            return
        self.title_edited.emit(self._selected_uid, text)

    def _on_total_edited(self, text: str) -> None:
        if self._syncing:
            return
        self.total_minutes_edited.emit(_minutes(text))

    def _on_duration_edited(self, text: str) -> None:
        if self._syncing or self._selected_uid is None:
            return
        self.duration_edited.emit(self._selected_uid, _minutes(text))

    def _on_replay_toggled(self, checked: bool) -> None:
        if self._syncing or self._selected_uid is None:
            return
        self.reveal_toggled.emit(
            self._selected_uid, REVEAL_REPLAY if checked else REVEAL_INSTANT
        )

    def _on_duplicate_clicked(self) -> None:
        if self._selected_uid is not None:
            self.duplicate_requested.emit(self._selected_uid)

    def _on_delete_clicked(self) -> None:
        if self._selected_uid is not None:
            self.delete_requested.emit(self._selected_uid)

    def _on_transition_done(self) -> None:
        self._fade_effect.setEnabled(False)  # back to painting straight to screen
        self._fade_effect.setOpacity(1.0)
        if self._closing:
            self._closing = False
            self.hide()
            self.closed.emit()
