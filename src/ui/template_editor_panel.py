"""Beside a template while it is edited: the things a page doesn't have.

The template itself is on the canvas, as a page, and is written on like one.
This card holds its name, the parts that change with each new page, hints, the
sections that start from it and the times it starts by itself. Its buttons
leave the keyboard where it is, since they write where the caret stands.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..core.smooth_scroll import attach_smooth_scrolling, hide_scrollbars
from ..core.theme import Theme, build
from ..io.templates import PARTS
from .overlay_panel import OverlayPanel
from .template_style import card_css
from .widgets import FlowLayout


class TemplateEditorPanel(OverlayPanel):
    done_requested = Signal()
    gallery_requested = Signal()
    name_changed = Signal(str)
    part_requested = Signal(str)  # a key of io.templates.PARTS
    titles_requested = Signal(QWidget)  # the button to open the menu under
    paper_requested = Signal(QWidget)
    sections_requested = Signal(QWidget)
    hint_requested = Signal()
    hint_toggled = Signal()  # the text being edited: a hint, or no longer one
    rule_requested = Signal(str)  # its uid, or "" for a new one

    CARD_W = 286
    FOCUS_ON_OPEN = False

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._build_ui()
        self.set_theme(build(dark=True))

    def _build_ui(self) -> None:
        inset = self.PAD + 14
        root = QVBoxLayout(self)
        root.setContentsMargins(inset, inset - 2, inset, inset)
        root.setSpacing(10)

        top = QHBoxLayout()
        back = self._button("‹ All Templates", self.gallery_requested.emit, "tpLink")
        top.addWidget(back)
        top.addStretch()
        top.addWidget(self._button("Done", self.done_requested.emit, "tpPrimary"))
        root.addLayout(top)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        hide_scrollbars(self._scroll)
        self._scroll.viewport().setAutoFillBackground(False)
        attach_smooth_scrolling(self._scroll, px_per_notch=55.0, smoothing=0.25)
        content = QWidget()
        content.setObjectName("tpContent")
        self._scroll.setWidget(content)
        root.addWidget(self._scroll, 1)
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(6)

        def caption(words: str, note: str = "") -> None:
            body.addSpacing(10)
            label = QLabel(words)
            label.setObjectName("tpCaption")
            body.addWidget(label)
            if note:
                small = QLabel(note)
                small.setObjectName("tpMuted")
                small.setWordWrap(True)
                body.addWidget(small)

        label = QLabel("Name")
        label.setObjectName("tpCaption")
        body.addWidget(label)
        self._name = QLineEdit()
        self._name.setMaxLength(80)
        self._name.textEdited.connect(lambda text: self.name_changed.emit(text.strip()))
        self._name.returnPressed.connect(self._name.clearFocus)
        body.addWidget(self._name)

        caption("Changes with each page", "Goes in the title, or in the text you are writing.")
        parts = QWidget()
        flow = FlowLayout(parts, spacing=6)
        for part, (words, _formats) in PARTS.items():
            flow.addWidget(self._button(words, lambda p=part: self.part_requested.emit(p), "tpPart"))
        body.addWidget(parts)
        self._titles = self._button(
            "Ready-Made Titles", lambda: self.titles_requested.emit(self._titles)
        )
        body.addWidget(self._titles)

        caption("Hints", "Grey words that go away when you write there.")
        self._hint = self._button("Add Hint", self.hint_requested.emit)
        body.addWidget(self._hint)
        self._hint_toggle = self._button("", self.hint_toggled.emit)
        self._hint_toggle.hide()
        body.addWidget(self._hint_toggle)

        caption("Paper")
        self._paper = self._button("Choose Paper", lambda: self.paper_requested.emit(self._paper))
        body.addWidget(self._paper)

        caption("New pages start with this in")
        self._used_in = QLabel("")
        self._used_in.setObjectName("tpMuted")
        self._used_in.setWordWrap(True)
        body.addWidget(self._used_in)
        self._sections = self._button(
            "Choose Sections", lambda: self.sections_requested.emit(self._sections)
        )
        body.addWidget(self._sections)

        caption("Starts by itself")
        self._rules = QVBoxLayout()
        self._rules.setSpacing(6)
        body.addLayout(self._rules)
        body.addWidget(self._button("Add…", lambda: self.rule_requested.emit("")))
        body.addStretch()

    def _button(self, text: str, on_click, name: str = "") -> QPushButton:
        button = QPushButton(text)
        button.setObjectName(name)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.clicked.connect(lambda _checked=False: on_click())
        return button

    # ── Contents ─────────────────────────────────────────────────────
    def set_template(self, name: str) -> None:
        self._name.setText(name)
        self.set_text_state(editing=False, hint=False)

    def set_sections(self, titles: list[str]) -> None:
        self._used_in.setText(", ".join(titles) or "No section yet")

    def set_rules(self, rules: list[tuple[str, str]]) -> None:
        """(uid, in words) of each time it starts by itself."""
        while self._rules.count():
            old = self._rules.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        for uid, words in rules:
            row = self._button(words, lambda u=uid: self.rule_requested.emit(u), "tpRowButton")
            row.setText(row.fontMetrics().elidedText(words, Qt.TextElideMode.ElideRight, self.CARD_W - 52))
            row.setToolTip(words)
            self._rules.addWidget(row)

    def set_text_state(self, *, editing: bool, hint: bool) -> None:
        """Whether a text box is being written in, and whether it is a hint."""
        self._hint_toggle.setVisible(editing)
        self._hint_toggle.setText("Make This Normal Text" if hint else "Make This Text a Hint")

    def set_theme(self, theme: Theme) -> None:
        super().set_theme(theme)
        self.setStyleSheet(card_css(theme))
