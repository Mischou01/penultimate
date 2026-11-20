"""A small Studio beside a selection: one question, its answer, and the way on.

Opened from the selection pill's Ask. It borrows the Studio's model, its way
of packing material into a prompt and its conversation store — every finished
answer is added to the page's Studio conversation — so opening the Studio from
here carries on from the same place rather than starting over.
"""

from __future__ import annotations

import time

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ...core.ai import client, study
from ...core.ai.context import ContextItem
from ...core.emoji_font import font_stack_css
from ...core.island import MARGIN, paint_island
from ...core.theme import SANS, Theme
from . import icons
from .markdown_view import AnswerView, plain_math
from .panel import StudioPanel, _button, _Composer, _label, _source_labels
from .style import studio_sheet

_SIMPLER = "Say that again more simply, in a few sentences, for someone meeting it for the first time."


class QuickAsk(QWidget):
    closed = Signal()
    open_studio = Signal()
    insert_requested = Signal(str)  # markdown to put on the page
    cards_requested = Signal(str)  # an answer to make flashcards from
    cite_requested = Signal(str, str, str)  # page uid, media uid, quote
    setup_needed = Signal()

    WIDTH = 372
    MAX_BODY = 380  # past this the answer scrolls inside the card
    GAP = 8  # kept clear of the viewport's edges

    def __init__(
        self, parent: QWidget, panel: StudioPanel, items: list[ContextItem], theme: Theme
    ) -> None:
        super().__init__(parent)
        self.setObjectName("quickAsk")
        # A viewport child inherits the tool cursor (a pen bitmap) otherwise.
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._panel = panel
        self._items = items
        self._theme = theme
        self._entries: list[dict] = []
        self._request = None
        self._text = ""
        self._sources: dict = {}
        self._view: AnswerView | None = None
        self._pending: dict | None = None
        self._render = QTimer(self)
        self._render.setSingleShot(True)
        self._render.setInterval(33)
        self._render.timeout.connect(self._paint_stream)
        self._build()
        self.setFixedWidth(self.WIDTH + 2 * MARGIN)
        self.set_theme(theme)
        self._show_chips(answered=False)

    # ── Building ─────────────────────────────────────────────────────

    def _build(self) -> None:
        column = QVBoxLayout(self)
        column.setContentsMargins(MARGIN + 16, MARGIN + 10, MARGIN + 14, MARGIN + 14)
        column.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(2)
        what = "your selection" if len(self._items) <= 1 else "the selection"
        head.addWidget(_label(f"About {what}", "quickTitle", wrap=False))
        head.addStretch(1)
        expand = _button("", "studioIcon", "Carry on in the Studio")
        expand.setProperty("icon_name", "expand")
        expand.clicked.connect(self._to_studio)
        close = _button("", "studioIcon", "Close (Esc)")
        close.setProperty("icon_name", "close")
        close.clicked.connect(self.dismiss)
        for button in (expand, close):
            button.setFixedSize(28, 28)
            head.addWidget(button)
        column.addLayout(head)

        self._scroll = QScrollArea(self)
        self._scroll.setObjectName("studioScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget(self._scroll)
        body.setObjectName("studioScrollBody")
        body.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._turns = QVBoxLayout(body)
        self._turns.setContentsMargins(0, 0, 4, 0)
        self._turns.setSpacing(10)
        self._scroll.setWidget(body)
        self._scroll.verticalScrollBar().rangeChanged.connect(
            lambda _low, high: self._scroll.verticalScrollBar().setValue(high)
        )
        self._scroll.hide()
        column.addWidget(self._scroll)

        self._status = _label("", "studioStatus")
        self._status.hide()
        column.addWidget(self._status)

        self._chip_row = QWidget(self)
        self._chips = QHBoxLayout(self._chip_row)
        self._chips.setContentsMargins(0, 0, 0, 0)
        self._chips.setSpacing(6)
        column.addWidget(self._chip_row)

        composer = QFrame(self)
        composer.setObjectName("studioComposer")
        row = QHBoxLayout(composer)
        row.setContentsMargins(12, 4, 4, 4)
        row.setSpacing(4)
        self._input = _Composer(composer)
        self._input.setPlaceholderText("Ask about it…")
        self._input.submitted.connect(self._on_submit)
        self._input.textChanged.connect(lambda: self._update_send())
        self._send_btn = _button("", "studioSend", "Send (Enter)")
        self._send_btn.setFixedSize(30, 30)
        self._send_btn.clicked.connect(self._on_send_clicked)
        row.addWidget(self._input, 1)
        row.addWidget(self._send_btn, 0, Qt.AlignmentFlag.AlignBottom)
        column.addWidget(composer)

    def _show_chips(self, answered: bool) -> None:
        while self._chips.count():
            widget = self._chips.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        if answered:
            chips = [
                ("Put on the page", lambda: self.insert_requested.emit(plain_math(self._last_answer()))),
                ("Simpler", lambda: self._send(_SIMPLER, "Simpler, please")),
                ("Make cards", lambda: self.cards_requested.emit(self._last_answer())),
            ]
        else:
            chips = [
                # clicked(bool) would fill a lone default argument with False.
                (study.ACTIONS_BY_ID[a].label, lambda _checked=False, a=a: self._run(a))
                for a in ("explain", "summarize", "terms")
                if a in study.ACTIONS_BY_ID
            ]
        for text, slot in chips:
            chip = _button(text, "studioMini")
            if text == "Put on the page":
                chip.setText(" " + text)
                icons.put(chip, "insert", self._theme, size=14)
            chip.clicked.connect(slot)
            self._chips.addWidget(chip)
        self._chips.addStretch(1)

    # ── Look ─────────────────────────────────────────────────────────

    def set_theme(self, theme: Theme) -> None:
        self._theme = theme
        t = theme
        self.setStyleSheet(
            studio_sheet(t)
            + f"""
            #quickAsk QWidget {{ font-family: {font_stack_css(SANS)}; }}
            #quickAsk QLabel {{ color: {t.text}; background: transparent; }}
            #quickAsk QLabel#quickTitle {{ color: {t.muted}; font-size: 12px; font-weight: 500; }}
            #quickAsk QLabel#quickQuestion {{ color: {t.text}; font-size: 13px; font-weight: 600; }}
            #quickAsk QLabel#studioStatus {{ color: {t.faint}; }}
            """
        )
        for view in self.findChildren(AnswerView):
            view.set_ink(QColor(t.text), QColor(t.accent))
        for button in self.findChildren(QPushButton):
            name = button.property("icon_name")
            if name:
                icons.put(button, str(name), t, size=15)
        icons.recolor(self, t)
        self._update_send()
        self.update()

    def _update_send(self) -> None:
        busy = self._request is not None
        idle = not busy and not self._input.toPlainText().strip()
        self._send_btn.setProperty("busy", busy)
        self._send_btn.setProperty("idle", idle)
        self._send_btn.style().unpolish(self._send_btn)
        self._send_btn.style().polish(self._send_btn)
        if busy:
            self._send_btn.setIcon(icons.icon("stop", self._theme.toolbar, 15))
        else:
            icons.put(self._send_btn, "send", self._theme, "" if idle else "on_accent", 15, 1.8)

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        rect = QRectF(self.rect()).adjusted(MARGIN + 0.5, MARGIN + 0.5, -MARGIN - 0.5, -MARGIN - 0.5)
        paint_island(p, rect, QColor(self._theme.group), self._theme.dark)
        p.end()

    # ── Placing ──────────────────────────────────────────────────────

    def place_beside(self, target: QRectF) -> None:
        """Beside *target* (viewport coordinates): right of it if it fits,
        else left, else over it — never off the viewport."""
        self.adjustSize()
        parent = self.parentWidget()
        if parent is None:
            return
        width = self.width()
        space = parent.rect()
        x = target.right() + 14 - MARGIN
        if x + width > space.right() - self.GAP:
            x = target.left() - 14 - width + MARGIN
        if x < self.GAP:
            x = space.right() - self.GAP - width
        y = target.top() - MARGIN
        self.move(round(max(self.GAP, x)), round(y))
        self._keep_inside()

    def _keep_inside(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        bottom = parent.height() - self.GAP
        y = min(self.y(), bottom - self.height())
        self.move(self.x(), max(self.GAP, y))

    def _fit(self) -> None:
        """Grow with the answer up to MAX_BODY, then scroll inside."""
        body = self._scroll.widget()
        width = self._scroll.viewport().width() or (self.WIDTH - 34)
        needed = body.layout().totalHeightForWidth(width) if body.layout() is not None else 0
        self._scroll.setFixedHeight(max(40, min(self.MAX_BODY, needed)))
        self.adjustSize()
        self._keep_inside()

    def focus_input(self) -> None:
        self._input.setFocus()

    # ── Asking ───────────────────────────────────────────────────────

    def _run(self, action_id: str) -> None:
        action = study.ACTIONS_BY_ID[action_id]
        self._send(study.instruction(action_id, study.defaults(action_id)), action.label, action_id)

    def _on_submit(self) -> None:
        text = self._input.toPlainText().strip()
        if text:
            self._input.clear()
            self._send(text, text)

    def _on_send_clicked(self) -> None:
        if self._request is not None:
            self._request.cancel()
            self._finish(stopped=True)
        else:
            self._on_submit()

    def _history(self) -> list[client.Message]:
        turns = [e for e in self._entries if not e.get("error")]
        return [client.Message(e["role"], e.get("prompt") or e.get("text") or "") for e in turns[-10:]]

    def _send(self, prompt: str, display: str, action_id: str = "") -> None:
        if self._request is not None:
            return
        if not self._panel.ready():
            self.setup_needed.emit()
            return
        messages, sources, note, labels = self._panel.prepare(self._items, prompt, self._history())
        self._pending = {
            "role": "user",
            "text": display,
            "prompt": prompt,
            "material": labels,
            "action": action_id,
            "at": time.time(),
        }
        self._sources = sources
        self._text = ""
        if self._entries:
            rule = QFrame(self)
            rule.setObjectName("studioDivider")
            rule.setFixedHeight(1)
            self._turns.addWidget(rule)
        question = _label(display, "quickQuestion")
        self._turns.addWidget(question)
        view = AnswerView(self)
        view.set_labels(_source_labels(sources))
        view.set_ink(QColor(self._theme.text), QColor(self._theme.accent))
        view.cite_clicked.connect(lambda tag, quote, s=sources: self._cite(s, tag, quote))
        self._turns.addWidget(view)
        self._view = view
        self._scroll.show()
        self._chip_row.hide()
        self._set_status(("Thinking…  " + note).strip())
        request = self._panel.new_request(messages, self)
        request.delta.connect(self._on_delta)
        request.done.connect(lambda: self._finish(stopped=False))
        request.failed.connect(self._on_failed)
        self._request = request
        self._send_btn.setToolTip("Stop")
        self._update_send()
        request.start()
        self._fit()

    def _on_delta(self, text: str) -> None:
        if self._request is None:
            return
        self._text += text
        if self._status.text().startswith("Thinking"):
            self._set_status("")
        if not self._render.isActive():
            self._render.start()

    def _paint_stream(self) -> None:
        if self._view is not None:
            self._view.set_markdown(self._text)
            self._fit()

    def _finish(self, *, stopped: bool) -> None:
        self._render.stop()
        request, self._request = self._request, None
        if request is not None:
            request.deleteLater()
        self._reset_send()
        if self._pending is None:
            return
        answer = {
            "role": "assistant",
            "text": self._text + ("\n\n_(stopped)_" if stopped else ""),
            "sources": self._sources,
            "action": self._pending.get("action", ""),
            "model": self._panel.model_name(),
            "at": time.time(),
        }
        if self._view is not None:
            self._view.set_markdown(answer["text"] or "_(no answer)_")
        turn = [self._pending, answer]
        self._pending = None
        self._entries.extend(turn)
        self._panel.adopt(turn)
        self._set_status("")
        self._show_chips(answered=True)
        self._chip_row.show()
        self._fit()

    def _on_failed(self, message: str) -> None:
        self._render.stop()
        self._request = None
        self._pending = None
        self._reset_send()
        if self._view is not None:
            self._view.set_markdown(f"_{message}_")
        self._set_status("")
        self._chip_row.show()
        self._fit()

    def _reset_send(self) -> None:
        self._send_btn.setToolTip("Send (Enter)")
        self._update_send()

    def _set_status(self, text: str) -> None:
        self._status.setText(text)
        self._status.setVisible(bool(text))

    def _last_answer(self) -> str:
        return next((e.get("text", "") for e in reversed(self._entries) if e["role"] == "assistant"), "")

    def _cite(self, sources: dict, tag: str, quote: str) -> None:
        page_uid, media_uid, _label_text = (list(sources.get(tag) or []) + ["", "", ""])[:3]
        if page_uid:
            self.cite_requested.emit(page_uid, media_uid, quote)

    # ── Leaving ──────────────────────────────────────────────────────

    def _to_studio(self) -> None:
        self.open_studio.emit()
        self.dismiss()

    def is_busy(self) -> bool:
        return self._request is not None

    def dismiss(self) -> None:
        if self._request is not None:
            self._request.cancel()
            self._finish(stopped=True)
        self.hide()
        self.deleteLater()
        self.closed.emit()

    def keyPressEvent(self, e) -> None:  # noqa: N802 (Qt override)
        if e.key() == Qt.Key.Key_Escape:
            self.dismiss()
            return
        super().keyPressEvent(e)

