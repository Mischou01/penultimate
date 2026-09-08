"""The "keep what you drew?" prompt, raised once a talk ends.

A glass card rather than a ``QMessageBox``: the rest of the app is built out of
one material, and a native dialog dropped at the end of a presentation reads as
something that escaped from another program. It behaves like a dialog where it
counts — it takes focus, Esc is the safe way out — but it is drawn like the
panels around it.

The default is Keep. Discarding is the destructive branch, so it is the one you
have to reach for, and it is undoable even once taken.
"""

from __future__ import annotations

from PySide6.QtCore import (
    QEasingCurve,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.glass_popup import css_radius, mean_color, paint_glass, tinted
from ..core.island import paint_shadow
from ..core.sliding_pill import spring_curve
from ..model.frame import Frame

_FADE_MS = 170
_RISE = 10

_DEFAULTS = {
    True: dict(bg="#262624", border="#3e3e38", text="#e8e5dc", muted="#9a978d",
               accent="#d97757"),
    False: dict(bg="#fdfcf8", border="#dad9d4", text="#3d3929", muted="#8a8678",
                accent="#c96442"),
}


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


class PresentationSavePanel(QWidget):
    """Ask what to do with the marks a presentation left behind.

    :meth:`open_for` takes ``{frame index: [item, …]}`` as tracked by the
    controller. With one annotated frame it is a straight keep-or-discard; with
    several it grows a checklist, because "I want the diagram from slide 4 but
    not the scribble from slide 2" is the normal case, not an exotic one.
    """

    closed = Signal()
    keep_requested = Signal()
    discard_requested = Signal(object)  # list of the items to remove

    CARD_W = 320
    PAD = 12
    RADIUS = 16.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("presentationSavePanel")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedWidth(self.CARD_W + 2 * self.PAD)

        self._by_frame: dict[int, list] = {}
        self._frames: list[Frame] = []
        self._checks: dict[int, QCheckBox] = {}
        self._closing = False

        self._backdrop: QPixmap | None = None
        self._backdrop_mean: QColor | None = None
        self._tint = QColor(38, 38, 36, 205)
        self._dark = True

        self._build_ui()

        self._fade_effect = QGraphicsOpacityEffect(self)
        self._fade_effect.setOpacity(1.0)
        self._fade_effect.setEnabled(False)
        self.setGraphicsEffect(self._fade_effect)
        self._fade = QPropertyAnimation(self._fade_effect, b"opacity", self)
        self._fade.setDuration(_FADE_MS)
        self._slide = QPropertyAnimation(self, b"pos", self)
        self._slide.setDuration(_FADE_MS)
        self._transition = QParallelAnimationGroup(self)
        self._transition.addAnimation(self._fade)
        self._transition.addAnimation(self._slide)
        self._transition.finished.connect(self._on_transition_done)

        self.set_theme(True, {})
        self.hide()

    def _build_ui(self) -> None:
        inset = self.PAD + 12
        outer = QVBoxLayout(self)
        outer.setContentsMargins(inset, inset, inset, inset)
        outer.setSpacing(10)

        self._title = QLabel("Keep your annotations?", self)
        self._title.setObjectName("saveTitle")
        outer.addWidget(self._title)

        self._subtitle = QLabel("", self)
        self._subtitle.setObjectName("saveSubtitle")
        self._subtitle.setWordWrap(True)
        outer.addWidget(self._subtitle)

        self._list = QWidget(self)
        self._list_layout = QVBoxLayout(self._list)
        self._list_layout.setContentsMargins(0, 2, 0, 2)
        self._list_layout.setSpacing(4)
        outer.addWidget(self._list)

        row = QHBoxLayout()
        row.setSpacing(8)
        self._discard_btn = QPushButton("Discard", self)
        self._discard_btn.setObjectName("saveDiscard")
        self._discard_btn.setFixedHeight(34)
        self._discard_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._discard_btn.clicked.connect(self._on_discard)
        row.addWidget(self._discard_btn, 1)

        self._keep_btn = QPushButton("Keep all", self)
        self._keep_btn.setObjectName("saveKeep")
        self._keep_btn.setFixedHeight(34)
        self._keep_btn.setDefault(True)
        self._keep_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._keep_btn.clicked.connect(self._on_keep)
        row.addWidget(self._keep_btn, 1)
        outer.addLayout(row)

    # ── overlay contract ─────────────────────────────────────────────
    def card_rect(self) -> QRect:
        return self.rect().adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)

    def card_geometry(self) -> QRect:
        return self.card_rect().translated(self.pos())

    def move_card(self, x: int, y: int) -> None:
        self.move(QPoint(x - self.PAD, y - self.PAD))

    def is_open(self) -> bool:
        return self.isVisible() and not self._closing

    def contains_global(self, pos: QPoint) -> bool:
        return self.card_rect().contains(self.mapFromGlobal(pos))

    def set_backdrop(self, pixmap: QPixmap | None) -> None:
        self._backdrop = pixmap
        self._backdrop_mean = mean_color(pixmap)
        self.update()

    # ── open / close ─────────────────────────────────────────────────
    def open_for(self, by_frame: dict[int, list], frames: list[Frame]) -> None:
        self._by_frame = dict(by_frame)
        self._frames = list(frames)
        self._rebuild()
        self._closing = False
        self._transition.stop()
        self._fade_effect.setEnabled(True)
        self._fade_effect.setOpacity(0.0)
        self.show()
        self.raise_()
        self._keep_btn.setFocus()

    def play_open(self) -> None:
        end = self.pos()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide.setStartValue(end - QPoint(0, _RISE))
        self._slide.setEndValue(end)
        self._slide.setEasingCurve(spring_curve())
        self._transition.start()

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
        self._slide.setEndValue(start - QPoint(0, _RISE))
        self._slide.setEasingCurve(QEasingCurve.Type.InCubic)
        self._transition.start()

    def _on_transition_done(self) -> None:
        self._fade_effect.setEnabled(False)
        self._fade_effect.setOpacity(1.0)
        if self._closing:
            self._closing = False
            self.hide()
            self.closed.emit()

    def _rebuild(self) -> None:
        while self._list_layout.count():
            item = self._list_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._checks.clear()

        total = sum(len(items) for items in self._by_frame.values())
        frame_count = len(self._by_frame)
        self._subtitle.setText(
            f"You added {_plural(total, 'mark')} across "
            f"{_plural(frame_count, 'frame')} during this presentation."
            if frame_count > 1
            else f"You added {_plural(total, 'mark')} during this presentation."
        )

        # One frame needs no checklist: the buttons already say it all.
        multi = frame_count > 1
        self._list.setVisible(multi)
        if multi:
            for index in sorted(self._by_frame):
                title = ""
                if 0 <= index < len(self._frames):
                    title = (self._frames[index].title or "").strip()
                label = f"Frame {index + 1}"
                if title:
                    label += f" · {title}"
                label += f"   ({_plural(len(self._by_frame[index]), 'mark')})"
                box = QCheckBox(label, self._list)
                box.setChecked(True)
                box.setCursor(Qt.CursorShape.PointingHandCursor)
                box.toggled.connect(self._sync_buttons)
                self._list_layout.addWidget(box)
                self._checks[index] = box

        self._sync_buttons()
        self.adjustSize()
        self.setFixedWidth(self.CARD_W + 2 * self.PAD)

    def _kept_indices(self) -> set[int]:
        if not self._checks:
            return set(self._by_frame)
        return {i for i, box in self._checks.items() if box.isChecked()}

    def _sync_buttons(self) -> None:
        # Only the keep button varies: it honours the ticks, so it has to say
        # what the ticks currently mean. Discard always means everything —
        # giving each button a tick-dependent meaning made "Discard all" with
        # a full list ambiguous enough to read as a no-op.
        if not self._checks:
            return
        kept = len(self._kept_indices())
        total = len(self._by_frame)
        if kept == total:
            self._keep_btn.setText("Keep all")
        elif kept == 0:
            self._keep_btn.setText("Keep none")
        else:
            self._keep_btn.setText(f"Keep {kept} of {total}")

    def _on_keep(self) -> None:
        kept = self._kept_indices()
        drop = [
            item
            for index, items in self._by_frame.items()
            if index not in kept
            for item in items
        ]
        if drop:
            self.discard_requested.emit(drop)
        else:
            self.keep_requested.emit()
        self.close_animated()

    def _on_discard(self) -> None:
        self.discard_requested.emit(
            [item for items in self._by_frame.values() for item in items]
        )
        self.close_animated()

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if event.key() == Qt.Key.Key_Escape:
            # Esc is the safe way out of a prompt: keep everything.
            self.keep_requested.emit()
            self.close_animated()
            return
        super().keyPressEvent(event)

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
        self._tint = QColor(c["bg"])
        self._tint.setAlpha(208 if dark else 202)
        r = css_radius
        self.setStyleSheet(f"""
            QWidget#presentationSavePanel {{ background: transparent; }}
            QLabel#saveTitle {{
                color: {c['text']}; font-size: 14px; font-weight: 600;
            }}
            QLabel#saveSubtitle {{ color: {c['muted']}; font-size: 12px; }}
            QCheckBox {{ color: {c['text']}; font-size: 12px; spacing: 8px; }}
            QCheckBox::indicator {{
                width: 14px; height: 14px; border-radius: {r(4)}px;
                border: 1px solid {c['border']}; background: transparent;
            }}
            QCheckBox::indicator:checked {{
                background: {c['accent']}; border: 1px solid {c['accent']};
            }}
            QPushButton#saveKeep {{
                background: {c['accent']}; border: none; border-radius: {r(10)}px;
                color: #fffaf6; font-size: 13px; font-weight: 600;
            }}
            QPushButton#saveDiscard {{
                background: transparent;
                border: 1px solid {c['border']}; border-radius: {r(10)}px;
                color: {c['muted']}; font-size: 13px;
            }}
            QPushButton#saveDiscard:hover {{ color: {c['text']}; }}
        """)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = QRectF(self.card_rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        paint_shadow(p, card, self.RADIUS, self._dark)
        paint_glass(
            p, card, self.RADIUS, self._backdrop,
            tinted(self._tint, self._backdrop_mean), self._dark,
        )
        p.end()
