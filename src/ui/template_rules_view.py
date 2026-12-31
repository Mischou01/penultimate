"""Templates that start by themselves: the list of them, and the sentence one
is set up with. What a rule is and when it comes due is ``io/template_rules``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..core.glass_menu import GlassMenu, add_glass_submenu, popup_below
from ..core.smooth_scroll import attach_smooth_scrolling, hide_scrollbars
from ..core.theme import Theme
from ..io.template_rules import (
    ADD,
    AMOUNTS,
    DAY,
    DAYS,
    EVENT_BEFORE,
    EVENT_ENDS,
    EVENT_STARTS,
    LAST_EVENT,
    NAMES_EVENT,
    NEW_PAGE,
    PAGE_AGES,
    PAGE_COUNT,
    QUIET,
    WATCHES_SECTION,
    Rule,
    clock,
)
from .widgets import FlowLayout, Switch


@dataclass(frozen=True)
class RuleRow:
    uid: str
    template: str
    words: str
    next: str
    on: bool


class AutomaticView(QWidget):
    """Every rule in the notebook, each with its switch."""

    add_requested = Signal()
    edit_requested = Signal(str)  # rule uid
    toggled = Signal(str, bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("tpContent")
        self._theme: Theme | None = None
        self._switches: list[Switch] = []
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        top = QHBoxLayout()
        note = QLabel("A template can start by itself: around an event, on a day, or as pages add up.")
        note.setObjectName("tpMuted")
        top.addWidget(note, 1)
        self._add = QPushButton("Add…")
        self._add.setObjectName("tpPrimary")
        self._add.setCursor(Qt.CursorShape.PointingHandCursor)
        self._add.clicked.connect(lambda _c=False: self.add_requested.emit())
        top.addWidget(self._add)
        root.addLayout(top)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        hide_scrollbars(scroll)
        scroll.viewport().setAutoFillBackground(False)
        attach_smooth_scrolling(scroll, px_per_notch=55.0, smoothing=0.25)
        content = QWidget()
        content.setObjectName("tpContent")
        scroll.setWidget(content)
        self._rows = QVBoxLayout(content)
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setSpacing(8)
        self._rows.addStretch()
        root.addWidget(scroll, 1)

    def set_rules(self, rules: list[RuleRow], *, can_add: bool) -> None:
        self._add.setEnabled(can_add)
        self._switches = []
        while self._rows.count() > 1:
            old = self._rows.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        for index, rule in enumerate(rules):
            self._rows.insertWidget(index, self._row(rule))
        self._colour_switches()

    def _row(self, rule: RuleRow) -> QWidget:
        row = QWidget()
        row.setObjectName("tpRow")
        row.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        line = QHBoxLayout(row)
        line.setContentsMargins(14, 10, 14, 10)
        line.setSpacing(12)
        words = QVBoxLayout()
        words.setSpacing(2)
        name = QLabel(rule.template)
        name.setObjectName("tpName")
        words.addWidget(name)
        said = QLabel(rule.words)
        said.setWordWrap(True)
        words.addWidget(said)
        when = QLabel(rule.next)
        when.setObjectName("tpMuted")
        words.addWidget(when)
        line.addLayout(words, 1)
        edit = QPushButton("Edit…")
        edit.setCursor(Qt.CursorShape.PointingHandCursor)
        edit.clicked.connect(lambda _c=False: self.edit_requested.emit(rule.uid))
        line.addWidget(edit)
        switch = Switch()
        switch.setAccessibleName(f"{rule.template}: {rule.words}")
        switch.setChecked(rule.on)
        switch.clicked.connect(lambda on: self.toggled.emit(rule.uid, on))
        self._switches.append(switch)
        line.addWidget(switch)
        return row

    def set_theme(self, theme: Theme) -> None:
        self._theme = theme
        self._colour_switches()

    def _colour_switches(self) -> None:
        if self._theme is None:
            return
        off = QColor(self._theme.muted)
        off.setAlpha(110)
        for switch in self._switches:
            switch.set_colors(off, QColor(self._theme.accent), QColor("white"))


class _Pick(QPushButton):
    """A word of the sentence that can be changed: a button with a menu.

    *choices* are (label, value); a value that is a list is a submenu, and None
    in place of a pair is a line between them.
    """

    changed = Signal()

    def __init__(self, choices: list[tuple[str, object]], value: str) -> None:
        super().__init__()
        self.setObjectName("dlgGhost")
        self.setFixedHeight(32)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(self._open)
        self.offer(choices, value)

    def offer(self, choices: list, value: str) -> None:
        self._choices = choices
        self._labels = {v: label for label, v in self._flat(choices)}
        self.value = value if value in self._labels else next(iter(self._labels), "")
        self._show()

    @classmethod
    def _flat(cls, choices) -> list[tuple[str, str]]:
        out = []
        for label, value in filter(None, choices):
            out += cls._flat(value) if isinstance(value, list) else [(label, value)]
        return out

    def _show(self) -> None:
        label = self._labels.get(self.value, "Nothing to choose")
        shown = label if len(label) <= 34 else f"{label[:33]}…"
        self.setText(shown.replace("&", "&&") + "  ▾")
        self.setEnabled(bool(self._labels))

    def _open(self) -> None:
        menu = GlassMenu(self)
        self._fill(menu, self._choices)
        menu.aboutToHide.connect(menu.deleteLater)
        popup_below(menu, self)

    def _fill(self, menu: GlassMenu, choices) -> None:
        for choice in choices:
            if choice is None:
                menu.addSeparator()
                continue
            label, value = choice
            words = label.replace("&", "&&")
            if isinstance(value, list):
                self._fill(add_glass_submenu(menu, words), value)
                continue
            action = menu.addAction(words)
            action.setCheckable(True)
            action.setChecked(value == self.value)
            action.triggered.connect(lambda _c=False, v=value: self.choose(v))

    def choose(self, value: str) -> None:
        self.value = value
        self._show()
        self.changed.emit()


_TRIGGERS: list = [
    ("an event is coming up", EVENT_BEFORE),
    ("an event starts", EVENT_STARTS),
    ("an event ends", EVENT_ENDS),
    ("the day's last event ends", LAST_EVENT),
    None,
    ("a day comes round", DAY),
    None,
    ("a page gets older", PAGE_AGES),
    ("new pages add up", PAGE_COUNT),
    ("nothing is written", QUIET),
]
_AMOUNT_WORDS = {
    EVENT_BEFORE: "{} before",
    PAGE_AGES: "{} after it was made",
    PAGE_COUNT: "every {} pages",
    QUIET: "for {}",
}


@dataclass(frozen=True)
class RuleChoices:
    """What the sentence can be finished with: (label, value) each, and pages
    by section."""

    templates: list[tuple[str, str]]
    events: list[tuple[str, str]]
    sections: list[tuple[str, str]]
    pages: list[tuple[str, object]]


class RuleForm(QWidget):
    """The body of the dialog a rule is set up in."""

    def __init__(self, rule: Rule, choices: RuleChoices, describe: Callable[[Rule], str]) -> None:
        """*describe* says when a rule would next come due."""
        super().__init__()
        self._rule, self._describe = rule, describe
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 6)
        layout.setSpacing(6)

        def line(caption: str, *widgets: QWidget) -> None:
            label = QLabel(caption)
            label.setObjectName("dlgCaption")
            layout.addSpacing(4)
            layout.addWidget(label)
            holder = QWidget()
            flow = FlowLayout(holder, spacing=8)
            for widget in widgets:
                flow.addWidget(widget)
            layout.addWidget(holder)

        self._template = _Pick(choices.templates, rule.template)
        line("TEMPLATE", self._template)

        self._when = _Pick(_TRIGGERS, rule.when)
        self._amount = _Pick([], "")
        self._event = _Pick([("any event", ""), *choices.events], rule.event)
        self._day = _Pick([(words, day) for day, words in DAYS.items()], rule.day)
        hours = [(f"at {clock(h * 60)}", str(h * 60)) for h in range(6, 24)]
        self._at = _Pick([("as the day begins", "0"), *hours], str(rule.at))
        watched = [(f"in {title}", uid) for title, uid in choices.sections]
        self._source = _Pick([("in any section", ""), *watched], rule.source)
        self._offer_amounts(rule.amount)
        line("WHEN", self._when, self._amount, self._event, self._day, self._at, self._source)

        self._action = _Pick([("start a page in", NEW_PAGE), ("add it to the end of", ADD)], rule.action)
        self._section = _Pick(choices.sections, rule.section)
        self._page = _Pick(choices.pages, rule.page)
        line("DO THIS", self._action, self._section, self._page)

        self._how = QButtonGroup(self)
        chips = []
        for words, ask in (("Ask on the Start page", True), ("Straight away", False)):
            chip = QPushButton(words)
            chip.setObjectName("dlgChip")
            chip.setCheckable(True)
            chip.setChecked(ask == rule.ask)
            chip.setFixedHeight(28)
            chip.setMinimumWidth(chip.fontMetrics().horizontalAdvance(words) + 44)  # bold once chosen
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            self._how.addButton(chip, int(ask))
            chips.append(chip)
        line("HOW", *chips)

        self._next = QLabel()
        self._next.setObjectName("dlgDetail")
        self._next.setWordWrap(True)
        layout.addSpacing(6)
        layout.addWidget(self._next)

        self._when.changed.connect(self._offer_amounts)
        for pick in self.findChildren(_Pick):
            pick.changed.connect(self._sync)
        self._how.buttonToggled.connect(lambda *_: self._sync())
        self._sync()

    def _offer_amounts(self, amount: int = 0) -> None:
        when = self._when.value
        said = _AMOUNT_WORDS.get(when, "{}")
        choices = [(said.format(words), str(n)) for n, words in AMOUNTS.get(when, {}).items()]
        self._amount.offer(choices, str(amount))

    def _sync(self) -> None:
        when = self._when.value
        self._amount.setVisible(when in AMOUNTS)
        self._event.setVisible(when in NAMES_EVENT)
        self._day.setVisible(when == DAY)
        self._at.setVisible(when == DAY)
        self._source.setVisible(when in WATCHES_SECTION)
        self._section.setVisible(self._action.value == NEW_PAGE)
        self._page.setVisible(self._action.value == ADD)
        self._next.setText(self._describe(self.value()))

    def value(self) -> Rule:
        return replace(
            self._rule,
            template=self._template.value,
            when=self._when.value,
            event=self._event.value,
            day=self._day.value or "0",
            at=int(self._at.value or 0),
            amount=int(self._amount.value or 0),
            source=self._source.value,
            action=self._action.value,
            section=self._section.value,
            page=self._page.value,
            ask=bool(self._how.checkedId()),
        )
