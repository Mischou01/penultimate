"""Flashcards in the Studio: generated cards waiting to be kept, the quiz, the
deck list, and review.

Generated cards are never saved straight away. They land in the transcript as a
list you can untick and edit, and only "Add to deck" writes them — a model's
card that is wrong is worse than no card, because reviewing it teaches the
mistake.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGraphicsEffect,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ...core.ai import study
from ...core import motion
from ...core.glass_menu import GlassMenu, popup_below
from ...core.sliding_pill import spring_curve
from ...io import study_decks as sd
from . import icons
from .markdown_view import AnswerView

_NEW_DECK = "__new__"


def _label(text: str, name: str = "", parent: QWidget | None = None, wrap: bool = True) -> QLabel:
    label = QLabel(text, parent)
    if name:
        label.setObjectName(name)
    label.setWordWrap(wrap)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def _button(text: str, name: str = "studioBtn", parent: QWidget | None = None) -> QPushButton:
    button = QPushButton(text, parent)
    button.setObjectName(name)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    return button


class _Choice(QFrame):
    """A quiz answer. Not a QPushButton: a button never wraps its label, so a
    long answer set the width of the whole transcript."""

    clicked = Signal()

    def __init__(self, text: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("studioChoice")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(_label(text, "studioChoiceText", self))

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802 (Qt override)
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()


def _face(card: sd.Card, back: bool) -> str:
    if card.kind == "cloze":
        text = study.cloze_back(card.front) if back else study.cloze_front(card.front)
        return text + (f"\n\n---\n\n{card.back}" if back and card.back else "")
    return card.back if back else card.front


class _FlipEffect(QGraphicsEffect):
    """Draws the card turned *turn* half-turns about its upright axis: edge-on
    at 0.5, face-on again at 1, a little past it on the spring."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.turn = 0.0

    def draw(self, painter) -> None:  # Qt override
        squeeze = abs(math.cos(self.turn * math.pi))
        if squeeze < 0.02:
            return
        # PySide6 drops sourcePixmap's offset out-parameter; the logical
        # bounding rect is where that pixmap belongs.
        logical = Qt.CoordinateSystem.LogicalCoordinates
        pixmap = self.sourcePixmap(logical)
        target = self.sourceBoundingRect(logical)
        centre = target.center()
        lift = 1.0 + 0.035 * math.sin(min(1.0, self.turn) * math.pi)
        painter.save()
        painter.setRenderHint(painter.RenderHint.SmoothPixmapTransform)
        painter.translate(centre)
        painter.scale(squeeze, lift)
        painter.translate(-centre)
        painter.drawPixmap(target, pixmap, QRectF(pixmap.rect()))
        painter.restore()


def flip(widget: QWidget, effect: _FlipEffect, swap: Callable[[], None]) -> None:
    """Turn *widget* over, calling *swap* when it is edge-on."""
    if motion.factor() == 0:
        swap()
        return
    effect.setEnabled(True)

    def step(value) -> None:
        effect.turn = float(value)
        effect.update()

    first = QVariantAnimation(widget)
    first.setStartValue(0.0)
    first.setEndValue(0.5)
    first.setEasingCurve(QEasingCurve.Type.InQuad)
    motion.timed(first, 150)
    second = QVariantAnimation(widget)
    second.setStartValue(0.5)
    second.setEndValue(1.0)
    second.setEasingCurve(spring_curve())
    motion.timed(second, 420)
    first.valueChanged.connect(step)
    second.valueChanged.connect(step)

    def halfway() -> None:
        swap()
        second.start(QVariantAnimation.DeletionPolicy.DeleteWhenStopped)

    def landed() -> None:
        effect.turn = 0.0
        effect.setEnabled(False)

    first.finished.connect(halfway)
    second.finished.connect(landed)
    first.start(QVariantAnimation.DeletionPolicy.DeleteWhenStopped)


class _Ink:
    """The two colours every AnswerView in here is drawn in."""

    ink = QColor("#3d3929")
    link = QColor("#c96442")


def _answer(parent: QWidget, text: str = "") -> AnswerView:
    view = AnswerView(parent)
    view.set_ink(_Ink.ink, _Ink.link)
    if text:
        view.set_markdown(text)
    return view


def set_ink(ink: QColor, link: QColor) -> None:
    _Ink.ink, _Ink.link = QColor(ink), QColor(link)


# ── Staging: cards fresh from the model ─────────────────────────────


class _EditLine(QPlainTextEdit):
    """A small text field that grows with what it holds."""

    committed = Signal()  # focus left it

    def __init__(self, text: str, placeholder: str, parent: QWidget) -> None:
        super().__init__(text, parent)
        self.setObjectName("studioField")
        self.setPlaceholderText(placeholder)
        self.setTabChangesFocus(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().contentsChanged.connect(self._fit)
        self._fit()

    def _fit(self) -> None:
        lines = max(1, round(self.document().size().height()))
        self.setFixedHeight(min(140, lines * self.fontMetrics().lineSpacing() + 14))

    def resizeEvent(self, e) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(e)
        self._fit()

    def focusOutEvent(self, e) -> None:  # noqa: N802 (Qt override)
        super().focusOutEvent(e)
        self.committed.emit()


class CardsStaging(QFrame):
    """The cards a model just wrote, as a checklist to keep."""

    saved = Signal(str, int)  # deck uid, cards added

    def __init__(
        self,
        cards: list[dict],
        *,
        kind: str,
        workspace: str,
        default_title: str,
        source_for: Callable[[str], tuple[str, str]],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("studioCard")
        self._kind = kind
        self._workspace = workspace
        self._source_for = source_for
        self._rows: list[tuple[QCheckBox, _EditLine, _EditLine, str]] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(8)
        head = QHBoxLayout()
        head.addWidget(_label(f"{len(cards)} flashcards", "studioDeckTitle", wrap=False))
        head.addStretch(1)
        head.addWidget(_label("Untick or edit any before keeping them", "studioCaption", wrap=False))
        layout.addLayout(head)
        for card in cards:
            row = QFrame(self)
            row.setObjectName("studioStageRow")
            grid = QVBoxLayout(row)
            grid.setContentsMargins(8, 6, 8, 6)
            grid.setSpacing(4)
            top = QHBoxLayout()
            check = QCheckBox(row)
            check.setChecked(True)
            check.setObjectName("studioCheck")
            front = _EditLine(card["front"], "Front", row)
            top.addWidget(check, 0, Qt.AlignmentFlag.AlignTop)
            top.addWidget(front, 1)
            grid.addLayout(top)
            back = _EditLine(card["back"], "Back" if kind == "basic" else "Extra (optional)", row)
            under = QHBoxLayout()
            under.addSpacing(check.sizeHint().width() + top.spacing())
            under.addWidget(back, 1)
            grid.addLayout(under)
            check.toggled.connect(lambda on, f=front, b=back: (f.setEnabled(on), b.setEnabled(on)))
            check.toggled.connect(self._update_button)
            layout.addWidget(row)
            self._rows.append((check, front, back, card.get("source", "")))
        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        self._deck = QComboBox(self)
        self._deck.setObjectName("studioCombo")
        self._deck.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._deck.setMinimumContentsLength(8)
        for deck in sd.list_decks(workspace) if workspace else ():
            self._deck.addItem(deck.title, deck.uid)
        self._deck.addItem(f"New deck: {default_title}", _NEW_DECK)
        self._default_title = default_title
        self._save = _button("", "studioPrimary", self)
        self._save.clicked.connect(self._keep)
        bottom.addWidget(self._deck, 1)
        bottom.addWidget(self._save)
        layout.addLayout(bottom)
        self._update_button()

    def _update_button(self) -> None:
        count = sum(1 for check, *_ in self._rows if check.isChecked())
        self._save.setText(f"Keep {count}")
        self._save.setEnabled(count > 0 and bool(self._workspace))

    def _keep(self) -> None:
        uid = self._deck.currentData()
        deck = None if uid == _NEW_DECK else sd.load_deck(self._workspace, uid)
        if deck is None:
            deck = sd.Deck(self._default_title)
        added = 0
        for check, front, back, source in self._rows:
            text = front.toPlainText().strip()
            if not check.isChecked() or not text:
                continue
            page_uid, label = self._source_for(source)
            deck.cards.append(
                sd.Card(
                    text,
                    back.toPlainText().strip(),
                    kind=self._kind,
                    source_page=page_uid,
                    source_label=label,
                )
            )
            added += 1
        deck.modified = time.time()
        sd.save_deck(self._workspace, deck)
        for check, front, back, _ in self._rows:
            check.setEnabled(False)
            front.setReadOnly(True)
            back.setReadOnly(True)
        self._deck.setEnabled(False)
        self._save.setEnabled(False)
        self._save.setText(f"Kept {added} in “{deck.title}”")
        self.saved.emit(deck.uid, added)


# ── Quiz ─────────────────────────────────────────────────────────────


class QuizView(QFrame):
    """One multiple-choice question at a time, marked as it is answered."""

    missed = Signal(list)  # the questions answered wrong, as card dicts
    cited = Signal(str, str)  # tag, quote: show me where the notes say it

    def __init__(
        self, questions: list[dict], parent: QWidget | None = None, labels: dict[str, str] | None = None
    ) -> None:
        super().__init__(parent)
        self.setObjectName("studioCard")
        self._questions = questions
        self._labels = labels or {}
        self._index = 0
        self._score = 0
        self._wrong: list[dict] = []
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(12, 10, 12, 12)
        self._layout.setSpacing(8)
        self._show()

    def _clear(self) -> None:
        while self._layout.count():
            item = self._layout.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()

    def _show(self) -> None:
        self._clear()
        if self._index >= len(self._questions):
            self._finish()
            return
        q = self._questions[self._index]
        self._layout.addWidget(
            _label(f"Question {self._index + 1} of {len(self._questions)}", "studioCaption")
        )
        self._layout.addWidget(_answer(self, f"**{q['question']}**"))
        self._choices: list[_Choice] = []
        for i, choice in enumerate(q["choices"]):
            button = _Choice(f"{'ABCDEFG'[i]}   {choice}", self)
            button.clicked.connect(lambda _=False, i=i: self._answer(i))
            self._layout.addWidget(button)
            self._choices.append(button)

    def _answer(self, picked: int) -> None:
        q = self._questions[self._index]
        right = picked == q["answer"]
        self._score += right
        if not right:
            self._wrong.append(q)
        for i, button in enumerate(self._choices):
            button.setEnabled(False)
            state = "right" if i == q["answer"] else ("wrong" if i == picked else "")
            button.setProperty("mark", state)
            button.style().unpolish(button)
            button.style().polish(button)
        verdict = "Correct." if right else f"Not quite — it is {'ABCDEFG'[q['answer']]}."
        explain = f"{verdict} {q['explanation']}".strip()
        if q.get("source"):
            quote = q.get("quote", "").replace('"', "'")
            explain += f' [{q["source"]}: "{quote}"]' if quote else f" [{q['source']}]"
        view = _answer(self)
        view.set_labels(self._labels)
        view.set_markdown(explain)
        view.cite_clicked.connect(self.cited)
        self._layout.addWidget(view)
        last = self._index + 1 >= len(self._questions)
        nxt = _button("See results" if last else "Next question", "studioPrimary", self)
        nxt.clicked.connect(self._next)
        self._layout.addWidget(nxt, 0, Qt.AlignmentFlag.AlignRight)

    def _next(self) -> None:
        self._index += 1
        self._show()

    def _finish(self) -> None:
        total = len(self._questions)
        self._layout.addWidget(_label(f"You got {self._score} of {total}.", "studioScore"))
        if self._wrong:
            button = _button(f"Make flashcards from the {len(self._wrong)} I missed", "studioBtn", self)
            button.clicked.connect(lambda: (button.setEnabled(False), self.missed.emit(self._cards())))
            self._layout.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
        again = _button("Try again", "studioGhost", self)
        again.clicked.connect(self._restart)
        self._layout.addWidget(again, 0, Qt.AlignmentFlag.AlignLeft)

    def _restart(self) -> None:
        self._index = self._score = 0
        self._wrong = []
        self._show()

    def _cards(self) -> list[dict]:
        return [
            {
                "front": q["question"],
                "back": q["choices"][q["answer"]]
                + (f"\n\n{q['explanation']}" if q["explanation"] else ""),
                "source": q.get("source", ""),
            }
            for q in self._wrong
        ]


# ── The Cards tab ────────────────────────────────────────────────────


class _Pressable(QFrame):
    clicked = Signal()
    hovered = Signal(bool)

    def __init__(self, name: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName(name)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def enterEvent(self, e) -> None:  # noqa: N802 (Qt override)
        self.hovered.emit(True)
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:  # noqa: N802 (Qt override)
        self.hovered.emit(False)
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802 (Qt override)
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)


class _Ring(QWidget):
    """How much of everything is due, as an arc."""

    def __init__(self, fraction: float, track: QColor, fill: QColor, parent: QWidget) -> None:
        super().__init__(parent)
        self.setFixedSize(38, 38)
        self._fraction, self._track, self._fill = fraction, track, fill

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(3, 3, -3, -3)
        p.setPen(QPen(self._track, 4))
        p.drawEllipse(box)
        pen = QPen(self._fill, 4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawArc(box, 90 * 16, -round(360 * 16 * max(0.04, min(1.0, self._fraction))))
        p.end()


class _Grade(_Pressable):
    """A grade after the answer: the word, when the card comes back, its key."""

    def __init__(self, name: str, key: str, parent: QWidget) -> None:
        super().__init__("studioGrade", parent)
        self.setProperty("grade", name.lower())
        self.setFixedWidth(132)
        column = QVBoxLayout(self)
        column.setContentsMargins(6, 11, 6, 9)
        column.setSpacing(1)
        self.name = _label(name, "studioGradeName", self, wrap=False)
        self.name.setProperty("grade", name.lower())
        self.when = _label("", "studioGradeWhen", self, wrap=False)
        key_label = _label(key, "studioKey", self, wrap=False)
        for widget in (self.name, self.when):
            widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
            column.addWidget(widget)
        column.addSpacing(6)
        column.addWidget(key_label, 0, Qt.AlignmentFlag.AlignHCenter)


class CardsPage(QWidget):
    """Decks, and reviewing them."""

    open_source = Signal(str)  # page uid
    counts_changed = Signal(int)  # cards due across every deck
    reviewing = Signal(bool)  # a review began, or ended
    export_requested = Signal(str, str)  # deck uid, "anki" | "page"

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._workspace = ""
        self._theme = None
        self._deck: sd.Deck | None = None
        self._queue: list[sd.Card] = []
        self._done = 0
        self._tally = {sd.AGAIN: 0, sd.HARD: 0, sd.GOOD: 0, sd.EASY: 0}
        self._stack = QStackedWidget(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._stack)
        self._list_page = self._build_list()
        self._review_page = self._build_review()
        self._browse_page = self._build_browse()
        for page in (self._list_page, self._review_page, self._browse_page):
            self._stack.addWidget(page)
        self._keys = []
        for key, slot in (
            ("Space", self._space),
            ("1", lambda: self._grade(sd.AGAIN)),
            ("2", lambda: self._grade(sd.HARD)),
            ("3", lambda: self._grade(sd.GOOD)),
            ("4", lambda: self._grade(sd.EASY)),
            ("Esc", self._end_review),
        ):
            shortcut = QShortcut(QKeySequence(key), self._review_page)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(slot)
            self._keys.append(shortcut)

    # ── Deck list ────────────────────────────────────────────────────

    def _scroller(self) -> tuple[QScrollArea, QVBoxLayout]:
        area = QScrollArea(self)
        area.setObjectName("studioScroll")
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget(area)
        body.setObjectName("studioScrollBody")
        body.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        column = QVBoxLayout(body)
        column.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        column.setContentsMargins(0, 0, 4, 0)
        column.setSpacing(8)
        area.setWidget(body)
        return area, column

    def _build_list(self) -> QWidget:
        area, self._decks_column = self._scroller()
        return area

    def set_workspace(self, workspace: str) -> None:
        self._workspace = workspace or ""
        self.refresh()

    def set_theme(self, theme) -> None:
        self._theme = theme
        icons.recolor(self, theme)
        if self._stack.currentWidget() is self._list_page:
            self.refresh()

    def refresh(self) -> None:
        column = self._decks_column
        while column.count():
            item = column.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        column.setContentsMargins(2, 4, 6, 0)
        column.setSpacing(2)
        decks = sd.list_decks(self._workspace) if self._workspace else []
        now = time.time()
        dues = [sd.due_count(deck, now) for deck in decks]
        total_due = sum(dues)
        column.addWidget(self._summary_card(decks, total_due, now))
        column.addSpacing(18)
        if decks:
            caption = _label("DECKS", "studioCap", self, wrap=False)
            caption.setContentsMargins(12, 0, 0, 6)
            column.addWidget(caption)
        for deck, due in zip(decks, dues):
            column.addWidget(self._deck_row(deck, due, now))
        column.addStretch(1)
        foot = _label("New cards come from Make cards under any answer.", "studioCaption", self)
        foot.setAlignment(Qt.AlignmentFlag.AlignCenter)
        foot.setContentsMargins(0, 12, 0, 6)
        column.addWidget(foot)
        self.counts_changed.emit(total_due)
        if self._stack.currentWidget() is not self._review_page:
            self._stack.setCurrentWidget(self._list_page)

    def _summary_card(self, decks: list[sd.Deck], due: int, now: float) -> QWidget:
        card = QFrame(self)
        card.setObjectName("studioHeroCard")
        column = QVBoxLayout(card)
        column.setContentsMargins(18, 18, 18, 18)
        column.setSpacing(14)
        line = QHBoxLayout()
        line.setSpacing(14)
        total = sum(len(d.cards) for d in decks)
        if self._theme is not None and decks:
            line.addWidget(_Ring(due / total if total else 0.0, QColor(self._theme.chip), QColor(self._theme.accent), card))
        text = QVBoxLayout()
        text.setSpacing(0)
        if not decks:
            title, sub = "No decks yet", "Ask for flashcards from a page, a PDF, a selection or a snip, and keep the ones you like. They come back here just before you would forget them."
        elif due:
            minutes = max(1, round(due * 0.5))
            title = f"{due} card{'' if due == 1 else 's'} due"
            sub = f"About {minutes} minute{'' if minutes == 1 else 's'}"
        else:
            upcoming = [c.due for d in decks for c in d.cards if c.due > now]
            title = "All caught up"
            sub = f"Next review in {sd.human_interval(min(upcoming) - now)}" if upcoming else "Nothing to review"
        text.addWidget(_label(title, "studioHeroTitle", card, wrap=False))
        text.addWidget(_label(sub, "studioCaption", card))
        line.addLayout(text, 1)
        column.addLayout(line)
        if due:
            review = _button("Review now", "studioPrimary", card)
            review.setMinimumHeight(38)
            review.clicked.connect(self.review_first_due)
            column.addWidget(review)
        return card

    def _deck_row(self, deck: sd.Deck, due: int, now: float) -> QWidget:
        row = _Pressable("studioDeck", self)
        row.clicked.connect(lambda: self._browse(deck.uid))
        row.setToolTip("Open the deck to read or edit its cards")
        line = QHBoxLayout(row)
        line.setContentsMargins(12, 9, 8, 9)
        line.setSpacing(8)
        text = QVBoxLayout()
        text.setSpacing(0)
        text.addWidget(_label(deck.title, "studioDeckTitle", row, wrap=False))
        count = len(deck.cards)
        pages = len({c.source_page for c in deck.cards if c.source_page})
        facts = f"{count} card{'' if count == 1 else 's'}" + (f" · from {pages} page{'' if pages == 1 else 's'}" if pages else "")
        text.addWidget(_label(facts, "studioCaption", row, wrap=False))
        line.addLayout(text, 1)
        if due:
            badge = _label(f"{due} due", "studioDue", row, wrap=False)
            review = _button(f"Review {due}", "studioMiniBtn", row)
            review.clicked.connect(lambda: self.start_review(deck.uid))
            review.hide()
            line.addWidget(badge, 0, Qt.AlignmentFlag.AlignVCenter)
            line.addWidget(review, 0, Qt.AlignmentFlag.AlignVCenter)
            row.hovered.connect(lambda on: (review.setVisible(on), badge.setVisible(not on)))
        else:
            upcoming = [c.due for c in deck.cards if c.due > now]
            when = f"Next in {sd.human_interval(min(upcoming) - now)}" if upcoming else "Up to date"
            line.addWidget(_label(when, "studioCaption", row, wrap=False), 0, Qt.AlignmentFlag.AlignVCenter)
        more = _button("", "studioIcon", row)
        more.setFixedSize(28, 28)
        more.setToolTip("Open, export, or put on a page")
        if self._theme is not None:
            icons.put(more, "more", self._theme, size=16)
        more.clicked.connect(lambda: self._deck_menu(more, deck.uid))
        line.addWidget(more, 0, Qt.AlignmentFlag.AlignVCenter)
        return row

    def _deck_menu(self, anchor: QWidget, deck_uid: str) -> None:
        menu = GlassMenu(self)
        browse = menu.addAction("Open the cards")
        browse.triggered.connect(lambda: self._browse(deck_uid))
        anki = menu.addAction("Export for Anki…")
        anki.triggered.connect(lambda: self.export_requested.emit(deck_uid, "anki"))
        page = menu.addAction("Write onto a new page")
        page.triggered.connect(lambda: self.export_requested.emit(deck_uid, "page"))
        popup_below(menu, anchor)

    def due_total(self) -> int:
        if not self._workspace:
            return 0
        now = time.time()
        return sum(sd.due_count(d, now) for d in sd.list_decks(self._workspace))

    def review_first_due(self) -> bool:
        now = time.time()
        for deck in sd.list_decks(self._workspace) if self._workspace else ():
            if sd.due_count(deck, now):
                self.start_review(deck.uid)
                return True
        return False

    # ── Review ───────────────────────────────────────────────────────

    def _build_review(self) -> QWidget:
        """One card at a time, in the middle of the Studio, turned over to
        answer; the grades wait under it."""
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 8)
        layout.setSpacing(14)
        top = QHBoxLayout()
        top.setContentsMargins(14, 6, 6, 0)
        names = QVBoxLayout()
        names.setSpacing(0)
        self._review_title = _label("", "studioDeckTitle", page, wrap=False)
        self._counter = _label("", "studioCaption", page, wrap=False)
        names.addWidget(self._review_title)
        names.addWidget(self._counter)
        holder = QWidget(page)
        holder.setLayout(names)
        holder.setFixedWidth(220)
        top.addWidget(holder)
        top.addStretch(1)
        self._progress = QProgressBar(page)
        self._progress.setObjectName("studioProgress")
        self._progress.setTextVisible(False)
        self._progress.setFixedSize(360, 4)
        top.addWidget(self._progress, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addStretch(1)
        done_box = QHBoxLayout()
        done_box.addStretch(1)
        back = _button("Done   Esc", "studioBtn", page)
        back.clicked.connect(self._end_review)
        done_box.addWidget(back)
        done_holder = QWidget(page)
        done_holder.setLayout(done_box)
        done_holder.setFixedWidth(220)
        top.addWidget(done_holder)
        layout.addLayout(top)

        area, column = self._scroller()
        column.addStretch(1)
        holder = QHBoxLayout()
        self._face_card = QFrame(page)
        self._face_card.setObjectName("studioFlash")
        self._face_card.setMaximumWidth(660)
        self._face_card.setMinimumHeight(260)
        self._face_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._flip_effect = _FlipEffect(self._face_card)
        self._flip_effect.setEnabled(False)
        self._face_card.setGraphicsEffect(self._flip_effect)
        face = QVBoxLayout(self._face_card)
        face.setContentsMargins(44, 36, 44, 30)
        face.setSpacing(14)
        self._face_caption = _label("QUESTION", "studioFaceCaption", self._face_card, wrap=False)
        self._front = _answer(self._face_card)
        self._divider = QFrame(self._face_card)
        self._divider.setObjectName("studioDivider")
        self._divider.setFixedHeight(1)
        self._back_caption = _label("ANSWER", "studioFaceCaption", self._face_card, wrap=False)
        self._back = _answer(self._face_card)
        self._source = _button("", "studioLink", self._face_card)
        self._source.clicked.connect(self._open_source)
        face.addStretch(1)
        face.addWidget(self._face_caption)
        face.addWidget(self._front)
        face.addWidget(self._divider)
        face.addSpacing(4)
        face.addWidget(self._back_caption)
        face.addWidget(self._back)
        face.addWidget(self._source, 0, Qt.AlignmentFlag.AlignLeft)
        face.addStretch(1)
        holder.addStretch(0)
        holder.addWidget(self._face_card, 1)
        holder.addStretch(0)
        column.addLayout(holder)
        column.addSpacing(22)

        # Under the card, not at the foot of the window: on a tall screen
        # the eye should not have to travel to answer.
        controls = QHBoxLayout()
        controls.addStretch(1)
        self._show_btn = _button("Show answer    Space", "studioPrimary", page)
        self._show_btn.setMinimumSize(240, 46)
        self._show_btn.clicked.connect(self._reveal)
        controls.addWidget(self._show_btn)
        self._grades = QWidget(page)
        grades = QHBoxLayout(self._grades)
        grades.setContentsMargins(0, 0, 0, 0)
        grades.setSpacing(10)
        self._grade_buttons: dict[int, _Grade] = {}
        for key, (grade, name) in enumerate(((sd.AGAIN, "Again"), (sd.HARD, "Hard"), (sd.GOOD, "Good"), (sd.EASY, "Easy")), 1):
            button = _Grade(name, str(key), self._grades)
            button.clicked.connect(lambda g=grade: self._grade(g))
            grades.addWidget(button)
            self._grade_buttons[grade] = button
        controls.addWidget(self._grades)
        controls.addStretch(1)
        column.addLayout(controls)
        self._summary = _label("", "studioScore", page)
        self._summary.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(self._summary)
        column.addStretch(1)
        layout.addWidget(area, 1)
        return page

    def start_review(self, deck_uid: str) -> None:
        deck = sd.load_deck(self._workspace, deck_uid)
        if deck is None:
            return
        self._deck = deck
        self._queue = sd.due_cards(deck)
        self._done = 0
        self._tally = dict.fromkeys(self._tally, 0)
        self._stack.setCurrentWidget(self._review_page)
        self._review_page.setFocus()
        self._show_card()
        self.reviewing.emit(True)

    def _current(self) -> sd.Card | None:
        return self._queue[0] if self._queue else None

    def _show_card(self) -> None:
        card = self._current()
        total = self._done + len(self._queue)
        self._progress.setRange(0, max(1, total))
        self._progress.setValue(self._done)
        if card is None:
            self._finish_review()
            return
        self._summary.hide()
        self._face_card.show()
        self._review_title.setText(self._deck.title if self._deck is not None else "")
        self._counter.setText(f"Card {self._done + 1} of {total}" + ("  ·  new" if card.is_new else ""))
        self._face_caption.setText("QUESTION")
        self._front.set_markdown(_face(card, back=False))
        self._divider.hide()
        self._back_caption.hide()
        self._back.hide()
        self._source.setVisible(bool(card.source_page))
        self._source.setText(f"From {card.source_label or 'the notes'}  ↗")
        self._show_btn.show()
        self._grades.hide()

    def _reveal(self) -> None:
        card = self._current()
        if card is None or not self._show_btn.isVisible():
            return
        self._show_btn.hide()

        def turn_over() -> None:
            self._back.set_markdown(_face(card, back=True) or "_(no answer written)_")
            self._divider.show()
            self._back_caption.show()
            self._back.show()

        flip(self._face_card, self._flip_effect, turn_over)
        preview = sd.preview(card)
        for grade, button in self._grade_buttons.items():
            button.when.setText(sd.human_interval(preview[grade]))
        self._grades.show()

    def _space(self) -> None:
        if self._show_btn.isVisible():
            self._reveal()
        elif self._grades.isVisible():
            self._grade(sd.GOOD)

    def _grade(self, grade: int) -> None:
        card = self._current()
        if card is None or self._deck is None or not self._grades.isVisible():
            return
        updated = sd.review(card, grade)
        self._deck.cards = [updated if c.uid == card.uid else c for c in self._deck.cards]
        self._deck.modified = updated.modified
        self._deck = sd.save_deck(self._workspace, self._deck)
        self._tally[grade] += 1
        self._queue.pop(0)
        # A card answered Again comes back in this session, after the others.
        if grade == sd.AGAIN:
            self._queue.append(updated)
        else:
            self._done += 1
        self._show_card()

    def _finish_review(self) -> None:
        self._face_card.hide()
        self._show_btn.hide()
        self._grades.hide()
        self._counter.setText("")
        seen = sum(self._tally.values())
        self._summary.setText(
            f"Done — {self._done} cards.\n"
            f"{self._tally[sd.GOOD] + self._tally[sd.EASY]} remembered, "
            f"{self._tally[sd.HARD]} hard, {self._tally[sd.AGAIN]} forgotten."
            if seen
            else "Nothing due in this deck right now."
        )
        self._summary.show()

    def _end_review(self) -> None:
        was_reviewing = self._stack.currentWidget() is self._review_page
        self._deck = None
        self._queue = []
        self._stack.setCurrentWidget(self._list_page)
        self.refresh()
        if was_reviewing:
            self.reviewing.emit(False)

    def end_review(self) -> None:
        self._end_review()

    def _open_source(self) -> None:
        card = self._current()
        if card is not None and card.source_page:
            self.open_source.emit(card.source_page)

    # ── Browsing and editing ─────────────────────────────────────────

    def _build_browse(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        top = QHBoxLayout()
        self._browse_title = _label("", "studioDeckTitle", page)
        back = _button("‹ Decks", "studioGhost", page)
        back.clicked.connect(self._end_review)
        top.addWidget(back)
        top.addWidget(self._browse_title, 1)
        self._delete_deck = _button("Delete deck", "studioDanger", page)
        self._delete_deck.clicked.connect(self._confirm_delete_deck)
        top.addWidget(self._delete_deck)
        layout.addLayout(top)
        area, self._browse_column = self._scroller()
        layout.addWidget(area, 1)
        return page

    def _browse(self, deck_uid: str) -> None:
        deck = sd.load_deck(self._workspace, deck_uid)
        if deck is None:
            return
        self._deck = deck
        self._browse_title.setText(deck.title)
        self._delete_deck.setText("Delete deck")
        self._delete_deck.setProperty("armed", False)
        column = self._browse_column
        while column.count():
            item = column.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        for card in deck.cards:
            column.addWidget(self._card_row(card))
        column.addStretch(1)
        self._stack.setCurrentWidget(self._browse_page)

    def _card_row(self, card: sd.Card) -> QWidget:
        row = QFrame(self)
        row.setObjectName("studioStageRow")
        layout = QVBoxLayout(row)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(4)
        front = _EditLine(card.front, "Front", row)
        back = _EditLine(card.back, "Back", row)
        layout.addWidget(front)
        layout.addWidget(back)
        meta = QHBoxLayout()
        when = "new" if card.is_new else f"due in {sd.human_interval(max(60, card.due - time.time()))}"
        meta.addWidget(_label(f"{when}  ·  seen {card.reps}×", "studioCaption", row), 1)
        remove = _button("Remove", "studioGhost", row)
        meta.addWidget(remove)
        layout.addLayout(meta)

        def save() -> None:
            if self._deck is None:
                return
            f, b = front.toPlainText().strip(), back.toPlainText().strip()
            if f and (f, b) != (card.front, card.back):
                card.front, card.back, card.modified = f, b, time.time()
                self._deck.modified = card.modified
                self._deck = sd.save_deck(self._workspace, self._deck)

        def drop() -> None:
            if self._deck is not None:
                self._deck.remove(card.uid)
                self._deck = sd.save_deck(self._workspace, self._deck)
            row.deleteLater()

        front.committed.connect(save)
        back.committed.connect(save)
        remove.clicked.connect(drop)
        return row

    def _confirm_delete_deck(self) -> None:
        # Two presses, the second within reach of the first: a deck is weeks
        # of reviews, and there is no trash for it.
        if self._deck is None:
            return
        if not self._delete_deck.property("armed"):
            self._delete_deck.setProperty("armed", True)
            self._delete_deck.setText("Press again to delete")
            return
        sd.delete_deck(self._workspace, self._deck.uid)
        self._end_review()


def deck_as_markdown(deck: sd.Deck) -> str:
    lines = [f"# {deck.title}", ""]
    for i, card in enumerate(deck.cards, 1):
        front = study.cloze_back(card.front) if card.kind == "cloze" else card.front
        lines.append(f"**{i}. {front}**")
        if card.back:
            lines.append(card.back)
        lines.append("")
    return "\n".join(lines)


def anki_path(deck: sd.Deck) -> Path:
    safe = "".join(c if c.isalnum() or c in " -_" else "_" for c in deck.title).strip() or "deck"
    return Path.home() / f"{safe}.txt"
