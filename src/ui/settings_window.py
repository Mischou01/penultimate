"""The settings window: every preference, behind a rail of categories.

These controls used to live in the burger dropdown, all of them at once, one
section header after another down a 380 px column that had to scroll. That
menu was length-budgeted — nine headers, down from nineteen — and the budget
was the problem: every new setting had to earn its line against the ones
already there.

So the dropdown keeps what is genuinely a menu (the notebook actions, and the
doors) and the preferences move here: a wide card with a category rail, opened
from *Settings…*. One topic on screen at a time, and room for the next one to
land. The glass, the open/close animation and the outside-click dismissal are
the same contract as :class:`~src.ui.history_settings_panel.HistorySettingsPanel`
— the host positions and dismisses it with machinery that already exists.
"""

from __future__ import annotations

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSignalBlocker,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QBrush,
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QColorDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QScroller,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core import mcp_presence
from ..core.accent import DEFAULT, PRESETS, seed_for
from ..core.emoji_font import font_stack_css
from ..core.glass_menu import GlassMenu, popup_below
from ..core.glass_popup import css_color as _css
from ..core.glass_popup import css_radius, mean_color, paint_glass, tinted
from ..core.island import paint_shadow
from ..core.sliding_pill import SlidingPill, hover_colors, spring_curve
from ..core.smooth_scroll import attach_smooth_scrolling, hide_scrollbars
from ..model.page import PAGE_LAYOUT_CHOICES, PageLayout
from .handwriting_setup_card import INSTALL_COMMAND as HANDWRITING_INSTALL_COMMAND


def _handwriting_message(state: str, done: int, total: int) -> str:
    """One line saying where the handwriting pass has got to.

    Deliberately counts *pages*, not lines or percent: a page is the unit
    somebody can picture, and it is what the walker actually works through.
    """
    if state == "not_installed":
        return (
            "The recogniser is not installed yet. From the Penultimate folder, "
            "with its environment active, run:"
        )
    if state == "needs_model":
        return "Waiting for the handwriting model to finish downloading."
    if state == "failed":
        return "The handwriting model could not be loaded."
    if state == "working":
        if total:
            return f"Reading your pages — {done} of {total} done so far."
        return "Reading your pages…"
    if state == "done":
        if total:
            return f"All {total} pages read. Ctrl+F finds handwriting too."
        return "Nothing to read yet."
    return "Ink is read on this machine; your pages are never changed."


# Fallbacks used until the host's first set_theme() supplies the live palette.
_DEFAULTS = {
    True: dict(
        bg="#262624",
        text="#e8e5dc",
        muted="#9a978d",
        accent="#d97757",
        checked="#3a302b",
        checked_text="#f0b79c",
    ),
    False: dict(
        bg="#faf9f5",
        text="#3d3929",
        muted="#83827d",
        accent="#c96442",
        checked="#f0e6dd",
        checked_text="#8a3d22",
    ),
}


def _rgba(hex_color: str, alpha: int) -> str:
    color = QColor(hex_color)
    color.setAlpha(alpha)
    return _css(color)


class _AccentSwatch(QAbstractButton):
    """An accent pick shown as the colour itself rather than as a name.

    A name sets an expectation the hue then has to live up to; the dot just
    shows what you get, and the whole colourway fits on one row.
    """

    SIZE = 30
    DOT = 21

    def __init__(self, colour: str, tooltip: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._colour = colour  # "" — the custom picker, painted as a spectrum
        self._ring = QColor(255, 255, 255)
        self.setCheckable(True)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tooltip)
        self.toggled.connect(lambda _checked: self.update())

    def set_colour(self, colour: str) -> None:
        self._colour = colour
        self.update()

    def set_ring_color(self, colour: QColor) -> None:
        self._ring = QColor(colour)
        self.update()

    def enterEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self.update()
        super().leaveEvent(a0)

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        dot = QRectF(0.0, 0.0, float(self.DOT), float(self.DOT))
        dot.moveCenter(QRectF(self.rect()).center())

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._fill(dot))
        painter.drawEllipse(dot)
        # A light seed on a light card would otherwise float without an edge.
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(0, 0, 0, 45), 1.0))
        painter.drawEllipse(dot.adjusted(0.5, 0.5, -0.5, -0.5))

        if self.isChecked() or self.underMouse():
            ring = QColor(self._ring)
            ring.setAlpha(255 if self.isChecked() else 90)
            painter.setPen(QPen(ring, 1.6))
            painter.drawEllipse(QRectF(self.rect()).adjusted(1.2, 1.2, -1.2, -1.2))
        painter.end()

    def _fill(self, dot: QRectF) -> QBrush:
        if self._colour:
            return QBrush(QColor(self._colour))
        gradient = QLinearGradient(dot.topLeft(), dot.bottomRight())
        seeds = [seed for _label, seed in PRESETS.values()]
        for index, seed in enumerate(seeds):
            gradient.setColorAt(index / (len(seeds) - 1), QColor(seed))
        return QBrush(gradient)


# The rail's order, and the one place it is written down — the command
# palette lists these to open a category directly, without building the window
# to ask it what it has. One entry per topic, never per control: a new setting
# joins the page it belongs on.
CATEGORIES: list[tuple[str, str]] = [
    ("appearance", "Appearance"),
    ("page", "Page"),
    ("pen", "Pen & Stylus"),
    ("canvas", "Canvas"),
    ("behaviour", "Behaviour"),
    ("tools", "Tools"),
    ("saving", "Saving"),
    ("assistants", "Assistants"),
    ("help", "Help"),
    ("about", "About"),
]


class SettingsWindow(QWidget):
    """Frosted card holding every preference, one category at a time."""

    closed = Signal()

    history_settings_requested = Signal()
    antialiasing_toggled = Signal(bool)
    smooth_images_toggled = Signal(bool)
    render_mode_changed = Signal(str)  # "buffered" | "compatibility"
    page_layout_changed = Signal(PageLayout)
    theme_mode_changed = Signal(str)
    ui_style_changed = Signal(str)  # "glass" | "plain"
    accent_changed = Signal(str)  # preset id or "#rrggbb"
    sidebar_side_changed = Signal(str)
    stroke_recognition_mode_changed = Signal(str)
    pen_stabilization_changed = Signal(float)
    pressure_smoothing_changed = Signal(float)
    ignore_touch_while_pen_active_toggled = Signal(bool)
    graph_plotter_requested = Signal()
    graph_view_requested = Signal()
    presentation_panel_requested = Signal()
    year_in_ink_requested = Signal()
    shortcuts_requested = Signal()
    tour_requested = Signal(str)  # chapter uid
    math_suggestions_toggled = Signal(bool)
    daily_pages_toggled = Signal(bool)
    voice_assistant_toggled = Signal(bool)
    plots_3d_toggled = Signal(bool)
    handwriting_search_toggled = Signal(bool)
    handwriting_reindex_requested = Signal()
    mcp_access_toggled = Signal(bool)
    mcp_read_only_toggled = Signal(bool)
    mcp_add_to_claude_requested = Signal()
    publish_requested = Signal()
    publish_preview_requested = Signal()
    unpublish_requested = Signal()
    publish_status_requested = Signal()
    publish_text_mode_changed = Signal(str)
    publish_private_toggled = Signal(bool)
    update_check_requested = Signal()
    update_apply_requested = Signal()
    update_check_on_launch_toggled = Signal(bool)

    CARD_W = 640
    RAIL_W = 158
    PAD = 12  # shadow slack around the card
    RADIUS = 16.0
    PILL_RADIUS = 8.0
    FADE_MS = 170
    RISE = 10

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("settingsWindow")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        # The card is a child of the canvas viewport, and the viewport wears the
        # tool cursor — a pen or eraser bitmap. A widget with no cursor of its
        # own inherits its parent's, so without this the pen glyph is painted
        # over the whole card and every chip in it.
        self.setCursor(Qt.CursorShape.ArrowCursor)

        self._pills: list[SlidingPill] = []
        self._rail_buttons: dict[str, QPushButton] = {}
        self._rail_pages: dict[str, int] = {}
        self._theme_mode_buttons: dict[str, QPushButton] = {}
        self._publish_text_mode_buttons: dict[str, QPushButton] = {}
        self._publish_private_buttons: dict[bool, QPushButton] = {}
        self._lead_labels: list[QLabel] = []
        self._ui_style_buttons: dict[str, QPushButton] = {}
        self._accent_buttons: dict[str, _AccentSwatch] = {}
        self._accent = DEFAULT
        self._sidebar_side_buttons: dict[str, QPushButton] = {}
        self._layout_actions: dict[PageLayout, QAction] = {}
        self._stroke_recognition_mode_buttons: dict[str, QPushButton] = {}
        self._pen_stabilization_buttons: dict[float, QPushButton] = {}
        self._pressure_smoothing_buttons: dict[float, QPushButton] = {}
        self._render_mode_buttons: dict[str, QPushButton] = {}
        # Set before _build_ui: the Assistants page's copy buttons read these,
        # and the host may not have pushed the real ones yet.
        self._mcp_command = ""
        self._mcp_config = ""
        # Only ticks while this window is on screen — see _refresh_mcp_presence.
        self._mcp_presence_timer = QTimer(self)
        self._mcp_presence_timer.setInterval(2000)
        self._mcp_presence_timer.timeout.connect(self._refresh_mcp_presence)
        # Set before _build_ui: showing the About page asks the host for a
        # check, and the page can be selected the moment it is built.
        self._update_status: object | None = None
        self._update_busy = False
        self._update_pending_version = ""

        self._build_ui()

        self._backdrop: QPixmap | None = None
        self._backdrop_mean: QColor | None = None
        self._tint = QColor(38, 38, 36, 208)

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
        #: The stylesheet currently on the window, so set_theme can tell when
        #: it would be applying the same one twice.
        self._applied_sheet = ""
        self.set_theme(True, {})

    # ── construction ─────────────────────────────────────────────────
    def _build_ui(self) -> None:
        inset = self.PAD + 14
        root = QVBoxLayout(self)
        root.setContentsMargins(inset, inset, inset, inset)
        root.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel("Settings", self)
        title.setObjectName("swTitle")
        header.addWidget(title)
        header.addStretch()
        close_btn = QToolButton(self)
        close_btn.setObjectName("swClose")
        close_btn.setText("✕")
        close_btn.setFixedSize(26, 26)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.close_animated)
        header.addWidget(close_btn)
        root.addLayout(header)

        body = QHBoxLayout()
        body.setSpacing(14)
        root.addLayout(body, stretch=1)

        self._rail = QWidget(self)
        self._rail.setObjectName("swRail")
        self._rail.setFixedWidth(self.RAIL_W)
        rail_layout = QVBoxLayout(self._rail)
        rail_layout.setContentsMargins(0, 0, 0, 0)
        rail_layout.setSpacing(2)
        self._rail_layout = rail_layout
        self._rail_group = QButtonGroup(self)
        self._rail_group.setExclusive(True)
        body.addWidget(self._rail)

        divider = QFrame(self)
        divider.setObjectName("swDivider")
        divider.setFixedWidth(1)
        body.addWidget(divider)

        self._stack = QStackedWidget(self)
        self._stack.setObjectName("swStack")
        scroll = QScrollArea(self)
        scroll.setObjectName("swScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        hide_scrollbars(scroll)
        scroll.viewport().setAutoFillBackground(False)
        QScroller.grabGesture(
            scroll.viewport(), QScroller.ScrollerGestureType.TouchGesture
        )
        attach_smooth_scrolling(scroll, px_per_notch=55.0, smoothing=0.25)
        scroll.setWidget(self._stack)
        self._scroll = scroll
        body.addWidget(scroll, stretch=1)

        builders = {
            "appearance": self._build_appearance,
            "page": self._build_paper,
            "pen": self._build_pen,
            "canvas": self._build_canvas,
            "behaviour": self._build_behaviour,
            "tools": self._build_tools,
            "saving": self._build_saving,
            "assistants": self._build_assistants,
            "help": self._build_help,
            "about": self._build_about,
        }
        for uid, label in CATEGORIES:
            self._add_page(uid, label, builders[uid])
        self._rail_layout.addStretch()

        self._rail_pill = SlidingPill(
            self._rail, self._checked_rail_rect, radius=self.PILL_RADIUS
        )
        self._rail_group.buttonToggled.connect(
            lambda _button, _checked: self._rail_pill.sync()
        )
        self.show_category("appearance")

    def _add_page(self, uid: str, label: str, build) -> None:
        page = QWidget(self._stack)
        page.setObjectName("swPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        build(page, layout)
        layout.addStretch()
        index = self._stack.addWidget(page)

        button = QPushButton(label.replace("&", "&&"), self._rail)
        button.setProperty("rail", True)
        button.setCheckable(True)
        button.setMinimumHeight(32)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(lambda _checked=False, i=index: self._show_index(i))
        self._rail_group.addButton(button)
        self._rail_layout.addWidget(button)
        self._rail_buttons[uid] = button
        self._rail_pages[uid] = index

    def _checked_rail_rect(self) -> QRect | None:
        button = self._rail_group.checkedButton()
        return button.geometry() if button is not None else None

    def _show_index(self, index: int) -> None:
        self._stack.setCurrentIndex(index)
        scrollbar = self._scroll.verticalScrollBar()
        if scrollbar is not None:
            scrollbar.setValue(0)
        # Arriving at About with nothing to show asks the host for a check. The
        # remembered "something is waiting" is enough to justify a dot, but not
        # enough to offer the button: whether it can be applied depends on what
        # the checkout looks like right now.
        if (
            index == self._rail_pages.get("about")
            and self._update_status is None
            and not self._update_busy
        ):
            self.update_check_requested.emit()
        # Same idea on Tools: the published address is remembered here but
        # lives on GitHub, where it can be taken away without us. Arriving at
        # the page is the moment to ask whether it is still being served.
        if index == self._rail_pages.get("tools"):
            self.publish_status_requested.emit()

    def show_category(self, uid: str) -> None:
        """Select a rail entry by id. Unknown ids leave the selection alone."""
        button = self._rail_buttons.get(uid)
        if button is None:
            return
        button.setChecked(True)
        self._show_index(self._rail_pages[uid])

    # ── shared row helpers ───────────────────────────────────────────
    def _caption(self, parent: QWidget, text: str, tooltip: str = "") -> QLabel:
        label = QLabel(text, parent)
        label.setProperty("group", True)
        if tooltip:
            label.setToolTip(tooltip)
        return label

    def _hint(self, parent: QWidget, text: str) -> QLabel:
        label = QLabel(text, parent)
        label.setProperty("hint", True)
        label.setWordWrap(True)
        return label

    def _lead(self, parent: QWidget, text: str, tooltip: str = "") -> QLabel:
        """The name of one option, at the head of its own row.

        For rows that share a caption: two settings that answer the same
        question deserve one heading between them, not one each, and a row
        named where it starts reads as a line rather than a section. Every
        lead in the window is widened to the same width once the stylesheet
        settles, so the chips they introduce line up (see _align_leads).
        """
        label = QLabel(text, parent)
        label.setProperty("hint", True)
        if tooltip:
            label.setToolTip(tooltip)
        self._lead_labels.append(label)
        return label

    def _align_leads(self) -> None:
        """Give every lead label the width of the longest, so chips align.

        Called with _reserve_checked_widths, for the same reason: the
        stylesheet is what settles the font these metrics are read from.
        """
        if not self._lead_labels:
            return
        width = max(
            QFontMetrics(label.font()).horizontalAdvance(label.text())
            for label in self._lead_labels
        )
        for label in self._lead_labels:
            label.setMinimumWidth(width + 10)

    def _wrapping(self, label: QLabel) -> QLabel:
        """Let a label take the width it is given instead of asking for one.

        A word-wrapped QLabel still reports a size hint wide enough for its
        whole string, and the page adopts that as its width — with the
        horizontal scrollbar off, a sentence a few pixels too long is simply
        cut off rather than wrapped. Ignoring the hint horizontally makes the
        wrap depend on the card, which is the fixed thing here. Only for text
        whose length is not known when the page is written: a version number,
        a filesystem path, a message from git.
        """
        label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        label.setMinimumWidth(1)
        return label

    def _chip(self, parent: QWidget, text: str) -> QPushButton:
        # No chip carries a keyboard mnemonic, so an "&" in a label is always a
        # literal ampersand — left unescaped Qt eats it and underlines the next
        # letter ("History & Backups" → "History _Backups").
        button = QPushButton(text.replace("&", "&&"), parent)
        button.setProperty("chip", True)
        button.setMinimumHeight(32)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        return button

    def _reserve_checked_widths(self) -> None:
        """Size every chip for its *checked* label, not its resting one.

        A checked chip's text is semibold, and Qt sized the button when it was
        regular — so switching a long one on clipped a letter off each end of
        it. Called after the stylesheet lands, since that is what settles the
        font the metrics are read from.
        """
        for chip in self.findChildren(QPushButton):
            if not chip.property("chip"):
                continue
            font = QFont(chip.font())
            font.setWeight(QFont.Weight.DemiBold)
            width = QFontMetrics(font).horizontalAdvance(chip.text())
            chip.setMinimumWidth(width + 30)  # QSS padding, border, slack

    def _toggle_chip(self, parent: QWidget, text: str) -> QPushButton:
        """A standalone on/off chip — checked state is styled in QSS, since a
        sliding pill only makes sense between the chips of an exclusive group."""
        button = self._chip(parent, text)
        button.setProperty("toggleChip", True)
        button.setCheckable(True)
        return button

    def _add_chip_row(
        self,
        page: QWidget,
        layout: QVBoxLayout,
        label: str,
        options: list[tuple[str, object]],
        registry: dict,
        signal,
        tooltip: str = "",
        *,
        lead: bool = False,
    ) -> None:
        """A labelled row of mutually exclusive chips wearing the sliding pill.

        *lead* puts the label at the head of the row instead of above it, for
        an option that sits under a caption it shares with its neighbours.
        """
        row = QHBoxLayout()
        row.setSpacing(6)
        if lead:
            row.addWidget(self._lead(page, label, tooltip))
        else:
            layout.addWidget(self._caption(page, label, tooltip))

        group = QButtonGroup(self)
        group.setExclusive(True)
        for text, value in options:
            button = self._chip(page, text)
            button.setCheckable(True)
            if tooltip:
                button.setToolTip(tooltip)
            button.clicked.connect(lambda _checked, v=value: signal.emit(v))
            group.addButton(button)
            row.addWidget(button)
            registry[value] = button
        row.addStretch()
        layout.addLayout(row)
        self._attach_pill(page, group)

    def _attach_pill(self, page: QWidget, group: QButtonGroup) -> None:
        """Park the island's sliding selection lozenge behind *group*'s
        checked chip; QSS keeps checked chip backgrounds transparent."""

        def checked_rect() -> QRect | None:
            button = group.checkedButton()
            return button.geometry() if button is not None else None

        pill = SlidingPill(page, checked_rect, radius=self.PILL_RADIUS)
        group.buttonToggled.connect(lambda _button, _checked: pill.sync())
        self._pills.append(pill)

    # ── the pages ────────────────────────────────────────────────────
    def _build_appearance(self, page: QWidget, layout: QVBoxLayout) -> None:
        self._add_chip_row(
            page,
            layout,
            "Theme",
            [("Light", "light"), ("Dark", "dark"), ("Auto", "auto")],
            self._theme_mode_buttons,
            self.theme_mode_changed,
            "Auto follows your desktop's light/dark setting",
        )

        self._add_chip_row(
            page,
            layout,
            "Interface",
            [("Glass", "glass"), ("Plain", "plain")],
            self._ui_style_buttons,
            self.ui_style_changed,
            "Plain drops the frosted panels for solid ones — lighter to draw",
        )

        layout.addWidget(self._caption(page, "Accent"))
        row = QHBoxLayout()
        row.setSpacing(8)
        group = QButtonGroup(self)
        group.setExclusive(True)
        entries = list(PRESETS.items()) + [("custom", ("Custom…", ""))]
        for key, (label, seed) in entries:
            swatch = _AccentSwatch(seed, label, page)
            swatch.clicked.connect(lambda _c, k=key: self._on_accent_chip(k))
            group.addButton(swatch)
            row.addWidget(swatch)
            self._accent_buttons[key] = swatch
        row.addStretch()
        layout.addLayout(row)  # the ring is this group's state — no sliding pill

        self._add_chip_row(
            page,
            layout,
            "Sidebar",
            [("Left", "left"), ("Right", "right")],
            self._sidebar_side_buttons,
            self.sidebar_side_changed,
            "Which edge the notebook sidebar opens from",
        )

    def _on_accent_chip(self, key: str) -> None:
        if key != "custom":
            self.accent_changed.emit(key)
            return
        # The picker is the one place a colourway is not a preset, so seed it
        # with whatever is live rather than with the default.
        current = QColor(seed_for(self._accent))
        chosen = QColorDialog.getColor(current, self, "Pick an accent colour")
        if chosen.isValid():
            self.accent_changed.emit(chosen.name())
        else:
            self.set_accent(self._accent)  # cancelled — put the check back

    def _build_paper(self, page: QWidget, layout: QVBoxLayout) -> None:
        """The paper of the page you are on — a per-page property, so it says so.

        Eight chips wrapped over three grid rows, and the wrap split the
        scrolling family across them; one dropdown says the same thing in a
        line, and matches the toolbar's background picker next to it.
        """
        layout.addWidget(
            self._caption(
                page, "Paper", "Paper size and scrolling for the page you're on"
            )
        )
        row = QHBoxLayout()
        row.setSpacing(6)

        self._layout_btn = self._chip(page, "Infinite  ▾")
        menu = GlassMenu(self._layout_btn)
        group = QActionGroup(menu)
        group.setExclusive(True)
        for label, layout_value in PAGE_LAYOUT_CHOICES:
            action = QAction(label, menu)
            action.setCheckable(True)
            action.triggered.connect(
                lambda _checked=False, v=layout_value: self.page_layout_changed.emit(v)
            )
            group.addAction(action)
            menu.addAction(action)
            self._layout_actions[layout_value] = action
        self._layout_menu = menu
        self._layout_btn.clicked.connect(
            lambda: popup_below(self._layout_menu, self._layout_btn)
        )
        row.addWidget(self._layout_btn)
        row.addStretch()
        layout.addLayout(row)
        layout.addWidget(
            self._hint(
                page,
                "The same picker sits on the toolbar, next to the background one. "
                "A fixed page can hold more than one sheet: the + under it stacks "
                "another of the same size.",
            )
        )

    def _build_pen(self, page: QWidget, layout: QVBoxLayout) -> None:
        strengths = [("Off", 0.0), ("Low", 0.2), ("Medium", 0.35), ("High", 0.5)]
        self._add_chip_row(
            page,
            layout,
            "Stabilization",
            strengths,
            self._pen_stabilization_buttons,
            self.pen_stabilization_changed,
            "Damp shake in the line as you draw",
        )
        self._add_chip_row(
            page,
            layout,
            "Pressure",
            strengths,
            self._pressure_smoothing_buttons,
            self.pressure_smoothing_changed,
            "Even out how fast the stroke changes width",
        )
        self._add_chip_row(
            page,
            layout,
            "Shape snapping",
            [("Off", "off"), ("Shift", "shift"), ("Auto", "auto")],
            self._stroke_recognition_mode_buttons,
            self.stroke_recognition_mode_changed,
            "Turn a held stroke into a clean line, box, circle or arrow",
        )

        # Its own caption, short as the section is: left under the one above
        # it, a switch about *touch* read as a third setting for shape snapping.
        layout.addWidget(self._caption(page, "Touch"))
        row = QHBoxLayout()
        row.setSpacing(8)
        self._ignore_touch_while_pen_active_btn = self._toggle_chip(
            page, "Ignore touch while pen active"
        )
        self._ignore_touch_while_pen_active_btn.setToolTip(
            "Palm rejection: while the stylus is near the screen, touch does "
            "nothing"
        )
        self._ignore_touch_while_pen_active_btn.toggled.connect(
            self.ignore_touch_while_pen_active_toggled.emit
        )
        row.addWidget(self._ignore_touch_while_pen_active_btn)
        row.addStretch()
        layout.addLayout(row)

    def _build_canvas(self, page: QWidget, layout: QVBoxLayout) -> None:
        # Both modes repaint the whole viewport every frame, so both are immune
        # to the display-stack artifacts (see CanvasView) — this only picks how
        # the frame is composed. Compatibility exists because the buffer is the
        # part that could go wrong on an unusual display scale.
        layout.addWidget(self._caption(page, "Panning"))
        row = QHBoxLayout()
        row.setSpacing(6)
        group = QButtonGroup(self)
        group.setExclusive(True)
        for mode, label, tip in (
            (
                "buffered",
                "Buffered",
                "Fastest. Reuses a rendered copy of the canvas while you pan.",
            ),
            (
                "compatibility",
                "Compatibility",
                "Redraws the canvas from scratch each frame. Slower; "
                "try it if panning looks wrong.",
            ),
        ):
            button = self._chip(page, label)
            button.setCheckable(True)
            button.setToolTip(tip)
            button.clicked.connect(
                lambda _checked=False, m=mode: self.render_mode_changed.emit(m)
            )
            group.addButton(button)
            row.addWidget(button)
            self._render_mode_buttons[mode] = button
        row.addStretch()
        layout.addLayout(row)
        self._attach_pill(page, group)

        layout.addWidget(self._caption(page, "Drawing"))
        toggles = QHBoxLayout()
        toggles.setSpacing(8)
        self._antialias_btn = self._toggle_chip(page, "Antialiasing")
        self._antialias_btn.setToolTip("Smooth the edges of ink and shapes")
        self._antialias_btn.toggled.connect(self.antialiasing_toggled.emit)
        toggles.addWidget(self._antialias_btn)

        self._smooth_btn = self._toggle_chip(page, "Smooth images")
        self._smooth_btn.setToolTip("Interpolate images and PDFs when scaled")
        self._smooth_btn.toggled.connect(self.smooth_images_toggled.emit)
        toggles.addWidget(self._smooth_btn)
        toggles.addStretch()
        layout.addLayout(toggles)

    def _build_behaviour(self, page: QWidget, layout: QVBoxLayout) -> None:
        layout.addWidget(self._caption(page, "On launch"))
        row = QHBoxLayout()
        row.setSpacing(8)
        self._daily_btn = self._toggle_chip(page, "Daily page on launch")
        self._daily_btn.setToolTip(
            "Always open today's daily page when the app starts."
        )
        self._daily_btn.toggled.connect(self.daily_pages_toggled.emit)
        row.addWidget(self._daily_btn)
        row.addStretch()
        layout.addLayout(row)

        layout.addWidget(self._caption(page, "While typing"))
        typing = QHBoxLayout()
        typing.setSpacing(8)
        self._math_suggest_btn = self._toggle_chip(page, "Equation suggestions")
        self._math_suggest_btn.setToolTip(
            "Show a see-through list of matching commands while typing \\… in an "
            "equation (e.g. \\inf → \\infty). Tab/Enter accepts."
        )
        self._math_suggest_btn.toggled.connect(self.math_suggestions_toggled.emit)
        typing.addWidget(self._math_suggest_btn)
        typing.addStretch()
        layout.addLayout(typing)

    def _build_tools(self, page: QWidget, layout: QVBoxLayout) -> None:
        layout.addWidget(self._caption(page, "Open"))
        row = QHBoxLayout()
        row.setSpacing(6)

        plotter_btn = self._chip(page, "Graph Plotter")
        plotter_btn.setToolTip("Open math function plotter (Ctrl+P)")
        plotter_btn.clicked.connect(self.graph_plotter_requested.emit)
        row.addWidget(plotter_btn)

        graph_view_btn = self._chip(page, "Graph View")
        graph_view_btn.setToolTip("See pages and their links as a graph (Ctrl+G)")
        graph_view_btn.clicked.connect(self.graph_view_requested.emit)
        row.addWidget(graph_view_btn)

        presentation_btn = self._chip(page, "Presentation")
        presentation_btn.setToolTip(
            "Save views of this page as frames, then press F5 to present "
            "(Ctrl+Shift+P)"
        )
        presentation_btn.clicked.connect(self.presentation_panel_requested.emit)
        row.addWidget(presentation_btn)

        recap_btn = self._chip(page, "Year in Ink")
        recap_btn.setToolTip(
            "A look back at a year of your writing, any year — worked out on "
            "this device from your notebooks"
        )
        recap_btn.clicked.connect(self.year_in_ink_requested.emit)
        row.addWidget(recap_btn)

        row.addStretch()
        layout.addLayout(row)

        # The opt-ins, under the tools they let in: one *is* a plot type and the
        # other is a tool that has never had a chip.
        layout.addWidget(
            self._caption(
                page,
                "Experimental",
                "Unfinished and heavier than the rest. All are off until "
                "asked for.",
            )
        )
        opt_ins = QHBoxLayout()
        opt_ins.setSpacing(8)

        self._voice_btn = self._toggle_chip(page, "Voice assistant")
        self._voice_btn.setToolTip(
            "Dictate into the page and speak commands (Ctrl+Shift+A). Needs the "
            "voice extras and downloads a speech model the first time."
        )
        self._voice_btn.toggled.connect(self.voice_assistant_toggled.emit)
        opt_ins.addWidget(self._voice_btn)

        self._plots_3d_btn = self._toggle_chip(page, "3D surfaces")
        self._plots_3d_btn.setToolTip(
            "Add a 3D surface plot type to the graph plotter (Ctrl+P)."
        )
        self._plots_3d_btn.toggled.connect(self.plots_3d_toggled.emit)
        opt_ins.addWidget(self._plots_3d_btn)

        self._handwriting_btn = self._toggle_chip(page, "Handwriting search")
        self._handwriting_btn.setToolTip(
            "Read the handwriting on every page so Ctrl+F can find it, and "
            "Ctrl+Shift+C can copy it. Needs the OCR extras and downloads a "
            "77 MB model the first time. Your ink is never changed."
        )
        self._handwriting_btn.toggled.connect(self.handwriting_search_toggled.emit)
        opt_ins.addWidget(self._handwriting_btn)

        opt_ins.addStretch()
        layout.addLayout(opt_ins)

        # Handwriting search is the one opt-in with work to report: a model to
        # fetch, then a pass over the notebook that takes a while. Its line and
        # its buttons live in one panel, close enough together to read as a
        # sentence and its answer, and the panel is gone entirely while the
        # switch is off rather than leaving a gap where it would have been.
        self._handwriting_panel = QWidget(page)
        handwriting = QVBoxLayout(self._handwriting_panel)
        handwriting.setContentsMargins(0, 0, 0, 0)
        handwriting.setSpacing(4)
        self._handwriting_panel.hide()
        layout.addWidget(self._handwriting_panel)

        self._handwriting_status = self._wrapping(
            self._hint(self._handwriting_panel, "")
        )
        handwriting.addWidget(self._handwriting_status)

        self._handwriting_command = QLabel(
            HANDWRITING_INSTALL_COMMAND, self._handwriting_panel
        )
        self._handwriting_command.setObjectName("setupCommand")
        self._handwriting_command.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._handwriting_command.hide()
        handwriting.addWidget(self._handwriting_command)

        handwriting_actions = QHBoxLayout()
        handwriting_actions.setSpacing(6)
        self._handwriting_copy_btn = self._chip(
            self._handwriting_panel, "Copy command"
        )
        self._handwriting_copy_btn.clicked.connect(self._copy_handwriting_command)
        self._handwriting_copy_btn.hide()
        handwriting_actions.addWidget(self._handwriting_copy_btn)

        self._handwriting_reindex_btn = self._chip(
            self._handwriting_panel, "Read everything again"
        )
        self._handwriting_reindex_btn.setToolTip(
            "Throw the index away and read every page from scratch. Only worth "
            "it after an upgrade, or if search is missing things it should find."
        )
        self._handwriting_reindex_btn.clicked.connect(
            self.handwriting_reindex_requested.emit
        )
        self._handwriting_reindex_btn.hide()
        handwriting_actions.addWidget(self._handwriting_reindex_btn)
        handwriting_actions.addStretch()
        handwriting.addLayout(handwriting_actions)

        layout.addWidget(
            self._caption(
                page,
                "Publishing",
                "A published site can be read by anyone with the address.",
            )
        )
        publish = QHBoxLayout()
        publish.setSpacing(8)

        self._publish_preview_btn = self._chip(page, "Preview…")
        self._publish_preview_btn.setToolTip("Build it and open it, without publishing")
        self._publish_preview_btn.clicked.connect(self.publish_preview_requested.emit)
        publish.addWidget(self._publish_preview_btn)

        self._publish_btn = self._chip(page, "Publish…")
        self._publish_btn.setToolTip("Put pages on the web as a small site")
        self._publish_btn.clicked.connect(self.publish_requested.emit)
        publish.addWidget(self._publish_btn)

        self._unpublish_btn = self._chip(page, "Take it down")
        self._unpublish_btn.setToolTip("Stop serving it; your notebook is untouched")
        self._unpublish_btn.clicked.connect(self.unpublish_requested.emit)
        publish.addWidget(self._unpublish_btn)

        publish.addStretch()
        layout.addLayout(publish)

        self._publish_account = self._wrapping(self._hint(page, ""))
        layout.addWidget(self._publish_account)

        self._publish_url = self._wrapping(self._hint(page, ""))
        self._publish_url.setOpenExternalLinks(True)
        layout.addWidget(self._publish_url)

        # Two questions about the same site, so one heading over both and a
        # name at the head of each row: as separate captions they read as
        # separate subjects, and the second — which is about who can see the
        # files — looked like a footnote to the first.
        layout.addWidget(
            self._caption(
                page,
                "Site options",
                "What the pages on the site are made of, and where the files "
                "that make it up are kept.",
            )
        )
        self._add_chip_row(
            page,
            layout,
            "Your writing",
            [("Real text", "html"), ("Part of the picture", "svg")],
            self._publish_text_mode_buttons,
            self.publish_text_mode_changed,
            "Real text can be selected and searched on the site. Painting it "
            "into the picture reproduces the page exactly.",
            lead=True,
        )
        self._add_chip_row(
            page,
            layout,
            "Repository",
            [("Public", False), ("Private", True)],
            self._publish_private_buttons,
            self.publish_private_toggled,
            "Where the files that make up the site are kept. The site itself "
            "is readable by anyone with the address either way.",
            lead=True,
        )
        layout.addWidget(
            self._wrapping(
                self._hint(
                    page,
                    "Serving a site from a private repository usually requires "
                    "a paid GitHub plan.",
                )
            )
        )

        self._publish_message = self._wrapping(self._hint(page, ""))
        layout.addWidget(self._publish_message)

    def _build_saving(self, page: QWidget, layout: QVBoxLayout) -> None:
        """One door, not a row of intervals plus a row of numbers.

        Autosave and version history answer the same question — when does the
        work reach the disk — and both are ranges rather than modes, so they
        live together as sliders in :class:`HistorySettingsPanel`.
        """
        layout.addWidget(self._caption(page, "Autosave & version history"))
        layout.addWidget(
            self._hint(
                page,
                "How often the notebook is saved and versioned, how long "
                "versions and deleted pages are kept, and where they live.",
            )
        )
        row = QHBoxLayout()
        row.setSpacing(6)
        button = self._chip(page, "Autosave & History…")
        button.clicked.connect(self.history_settings_requested.emit)
        row.addWidget(button)
        row.addStretch()
        layout.addLayout(row)

    def _build_assistants(self, page: QWidget, layout: QVBoxLayout) -> None:
        """The door an assistant comes in by, and the switch that opens it.

        The server is a separate program a client starts for itself, so there
        is nothing here to run — what this page decides is whether the notebook
        answers when one does, and it hands over the two lines of setup a
        client needs rather than sending anyone to the README for them.
        """
        layout.addWidget(self._caption(page, "Assistant access"))
        layout.addWidget(
            self._wrapping(
                self._hint(
                    page,
                    "A locally-running MCP server that allows for integration "
                    "with LLMs. Changes are marked in the history as well as "
                    "in the canvas itself.",
                )
            )
        )

        toggles = QHBoxLayout()
        toggles.setSpacing(8)
        self._mcp_access_btn = self._toggle_chip(page, "Allow access")
        self._mcp_access_btn.setToolTip(
            "Off means the server refuses every request, even one already "
            "connected."
        )
        self._mcp_access_btn.toggled.connect(self._on_mcp_access_chip)
        toggles.addWidget(self._mcp_access_btn)

        self._mcp_read_only_btn = self._toggle_chip(page, "Read-only")
        self._mcp_read_only_btn.setToolTip(
            "Let it look things up, but not write anything back."
        )
        self._mcp_read_only_btn.toggled.connect(self.mcp_read_only_toggled.emit)
        toggles.addWidget(self._mcp_read_only_btn)
        toggles.addStretch()
        layout.addLayout(toggles)

        self._mcp_presence = self._wrapping(self._hint(page, ""))
        self._mcp_presence.setToolTip(
            "Whether a client has the server running on this machine right now"
        )
        layout.addWidget(self._mcp_presence)

        self._mcp_workspace_hint = self._wrapping(self._hint(page, ""))
        layout.addWidget(self._mcp_workspace_hint)

        layout.addWidget(self._caption(page, "Set up a client"))
        row = QHBoxLayout()
        row.setSpacing(6)
        self._mcp_claude_btn = self._chip(page, "Add to Claude Code")
        self._mcp_claude_btn.clicked.connect(self.mcp_add_to_claude_requested.emit)
        row.addWidget(self._mcp_claude_btn)

        self._mcp_command_btn = self._chip(page, "Copy command")
        self._mcp_command_btn.setToolTip(
            "The command a client spawns to talk to this notebook"
        )
        self._mcp_command_btn.clicked.connect(
            lambda: self._copy_mcp(self._mcp_command_btn, self._mcp_command)
        )
        row.addWidget(self._mcp_command_btn)

        self._mcp_config_btn = self._chip(page, "Copy config")
        self._mcp_config_btn.setToolTip(
            "The mcpServers entry, for a client that keeps its servers in a file"
        )
        self._mcp_config_btn.clicked.connect(
            lambda: self._copy_mcp(self._mcp_config_btn, self._mcp_config)
        )
        row.addWidget(self._mcp_config_btn)
        row.addStretch()
        layout.addLayout(row)

        self._mcp_message = self._wrapping(self._hint(page, ""))
        layout.addWidget(self._mcp_message)

    def _on_mcp_access_chip(self, enabled: bool) -> None:
        # Read-only says nothing while nothing is being let in at all.
        self._mcp_read_only_btn.setEnabled(enabled)
        self.mcp_access_toggled.emit(enabled)

    def _copy_mcp(self, button: QPushButton, text: str) -> None:
        if not text:
            return
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)
        # Like the voice card's: the button only has to admit it did something,
        # and set_mcp_state puts its name back the next time the page is shown.
        button.setText("Copied")

    def set_mcp_state(
        self,
        *,
        enabled: bool,
        read_only: bool,
        command: str,
        config: str,
        workspace: str,
        installed: bool,
        claude_cli: bool,
    ) -> None:
        self._mcp_command = command
        self._mcp_config = config
        for button, value in (
            (self._mcp_access_btn, enabled),
            (self._mcp_read_only_btn, read_only),
        ):
            blocker = QSignalBlocker(button)
            button.setChecked(value)
            del blocker
        self._mcp_read_only_btn.setEnabled(enabled)
        self._mcp_command_btn.setText("Copy command")
        self._mcp_config_btn.setText("Copy config")
        self._mcp_claude_btn.setEnabled(claude_cli)
        self._mcp_claude_btn.setToolTip(
            "Adds it to Claude Code for every project"
            if claude_cli
            else "The Claude Code CLI was not found on this machine"
        )
        self._mcp_workspace_hint.setText(
            f"Serves whichever notebook is open here — right now {workspace}."
            if workspace
            else "Open a notebook and it is the one that gets served."
        )
        self._refresh_mcp_presence()
        self.set_mcp_message(
            ""
            if installed
            else "The MCP extras are not installed yet — run "
            "pip install -e '.[mcp]' in the app's folder."
        )

    def _refresh_mcp_presence(self) -> None:
        """Who is connected, read off disk — see core.mcp_presence.

        Polled rather than pushed: the servers are other processes that come
        and go without telling anyone, and there is nothing here worth a
        watcher when the answer is one directory listing.
        """
        active, text = mcp_presence.describe(mcp_presence.sessions())
        self._mcp_presence.setText(f"{'●' if active else '○'}  {text}")

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._refresh_mcp_presence()
        self._mcp_presence_timer.start()
        # Reopening on the page it was left on is not a rail click, so ask
        # here too — otherwise the address is only ever re-measured by people
        # who navigate away and back.
        if self._stack.currentIndex() == self._rail_pages.get("tools"):
            self.publish_status_requested.emit()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._mcp_presence_timer.stop()

    def set_mcp_message(self, text: str) -> None:
        """Say how the last setup attempt went, or what is still missing."""
        self._mcp_message.setText(text)
        self._mcp_message.setVisible(bool(text))

    def set_publish_state(
        self,
        *,
        account: str | None,
        gh_installed: bool,
        text_mode: str,
        last_url: str,
        busy: bool,
        private: bool = False,
        checking: bool = False,
    ) -> None:
        """Push what the host measured; nothing here is remembered."""
        for value, button in self._publish_text_mode_buttons.items():
            blocker = QSignalBlocker(button)
            button.setChecked(value == text_mode)
            del blocker

        for is_private, button in self._publish_private_buttons.items():
            blocker = QSignalBlocker(button)
            button.setChecked(is_private == private)
            del blocker

        ready = gh_installed and account is not None and not busy
        self._publish_btn.setEnabled(ready)
        self._unpublish_btn.setEnabled(ready and bool(last_url))
        self._publish_preview_btn.setEnabled(not busy)
        for button in self._publish_private_buttons.values():
            button.setEnabled(not busy)

        if not gh_installed:
            self._publish_account.setText("○  Needs the GitHub CLI (cli.github.com).")
        elif account is not None:
            self._publish_account.setText(f"●  Signed in as {account}")
        elif checking:
            # The account is looked up off the GUI thread, so for the moment
            # before it lands, say so rather than accusing them of being
            # signed out.
            self._publish_account.setText("○  Checking who is signed in…")
        else:
            self._publish_account.setText("○  Not signed in — run `gh auth login`.")

        self._publish_last_url = last_url
        self._refresh_publish_url()

    def _refresh_publish_url(self) -> None:
        """Draw the published address in the accent rather than Qt's link blue."""
        label = getattr(self, "_publish_url", None)
        if label is None:
            return
        url = getattr(self, "_publish_last_url", "")
        if url:
            colour = getattr(self, "_link_colour", "")
            style = f' style="color:{colour}"' if colour else ""
            label.setText(f'<a href="{url}"{style}>{url}</a>')
        label.setVisible(bool(url))

    def set_publish_message(self, text: str) -> None:
        """Say what the running publish is doing, or how the last one went."""
        self._publish_message.setText(text)
        self._publish_message.setVisible(bool(text))

    def _build_help(self, page: QWidget, layout: QVBoxLayout) -> None:
        """The "show me how" doors — the key map and the tour — and the repo."""
        from ..updater import PROJECT_URL
        from .tour_content import ALL_CHAPTERS

        layout.addWidget(self._caption(page, "Keyboard"))
        row = QHBoxLayout()
        row.setSpacing(6)
        shortcuts_btn = self._chip(page, "Customize Shortcuts…")
        shortcuts_btn.setToolTip("Rebind keyboard shortcuts")
        shortcuts_btn.clicked.connect(self.shortcuts_requested.emit)
        row.addWidget(shortcuts_btn)
        row.addStretch()
        layout.addLayout(row)

        layout.addWidget(self._caption(page, "Guided tour"))
        grid = QGridLayout()
        grid.setSpacing(6)
        for index, chapter in enumerate(ALL_CHAPTERS):
            chip = self._chip(page, chapter.chip_label())
            chip.setToolTip(chapter.summary)
            chip.setEnabled(bool(chapter.steps))
            chip.clicked.connect(
                lambda _checked=False, uid=chapter.uid: self.tour_requested.emit(uid)
            )
            grid.addWidget(chip, index // 3, index % 3)
        grid.setColumnStretch(3, 1)
        layout.addLayout(grid)

        layout.addWidget(self._caption(page, "Project"))
        row = QHBoxLayout()
        row.setSpacing(6)
        for label, url, tip in (
            ("Source on GitHub", PROJECT_URL, "The code this copy was built from"),
            ("Report an issue", f"{PROJECT_URL}/issues", "Say what went wrong"),
        ):
            chip = self._chip(page, label)
            chip.setToolTip(tip)
            chip.clicked.connect(
                lambda _checked=False, target=url: QDesktopServices.openUrl(
                    QUrl(target)
                )
            )
            row.addWidget(chip)
        row.addStretch()
        layout.addLayout(row)
        layout.addWidget(self._hint(page, PROJECT_URL))

    def _build_about(self, page: QWidget, layout: QVBoxLayout) -> None:
        """What you are running, and the one button that changes it.

        The check is automatic (once a day, on a background thread); applying
        is not, and deliberately reads as an action with a consequence — the
        app closes and comes back. See :mod:`src.updater` for why it cannot
        just swap the files underneath itself.
        """
        from ..updater import install_location, installed_version

        layout.addWidget(self._caption(page, "This copy"))
        version = QLabel(f"Penultimate {installed_version()}", page)
        layout.addWidget(version)
        location = self._wrapping(self._hint(page, str(install_location())))
        location.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(location)

        layout.addWidget(self._caption(page, "Updates"))
        self._update_status_label = self._wrapping(self._hint(page, ""))
        layout.addWidget(self._update_status_label)

        row = QHBoxLayout()
        row.setSpacing(6)
        self._update_check_btn = self._chip(page, "Check for updates")
        self._update_check_btn.clicked.connect(self.update_check_requested.emit)
        row.addWidget(self._update_check_btn)
        self._update_apply_btn = self._chip(page, "Update and restart")
        self._update_apply_btn.setToolTip(
            "Saves your work, closes Penultimate, updates it, and opens it again."
        )
        self._update_apply_btn.clicked.connect(self.update_apply_requested.emit)
        row.addWidget(self._update_apply_btn)
        row.addStretch()
        layout.addLayout(row)

        toggle_row = QHBoxLayout()
        toggle_row.setSpacing(6)
        self._update_launch_btn = self._toggle_chip(page, "Check on launch")
        self._update_launch_btn.setToolTip(
            "Look for a new version once a day, in the background. Nothing is "
            "ever installed without asking."
        )
        self._update_launch_btn.toggled.connect(
            self.update_check_on_launch_toggled.emit
        )
        toggle_row.addWidget(self._update_launch_btn)
        toggle_row.addStretch()
        layout.addLayout(toggle_row)

        self._update_news_caption = self._caption(page, "What's new")
        layout.addWidget(self._update_news_caption)
        self._update_news = self._wrapping(self._hint(page, ""))
        layout.addWidget(self._update_news)

        layout.addWidget(
            self._hint(
                page,
                "Your notebooks are stored outside the app folder, so updating "
                "never touches them.",
            )
        )
        self._render_update_state()

    # ── contents ─────────────────────────────────────────────────────
    def set_theme_mode(self, mode: str) -> None:
        button = self._theme_mode_buttons.get(mode)
        if button is not None:
            blocker = QSignalBlocker(button)
            button.setChecked(True)
            del blocker

    def set_ui_style(self, style: str) -> None:
        button = self._ui_style_buttons.get(style)
        if button is not None:
            blocker = QSignalBlocker(button)
            button.setChecked(True)
            del blocker

    def set_accent(self, value: str) -> None:
        self._accent = value
        custom = self._accent_buttons.get("custom")
        if custom is not None:
            # The picker doubles as a preview of whatever non-preset is live.
            custom.set_colour("" if value in PRESETS else seed_for(value))
        button = self._accent_buttons.get(value if value in PRESETS else "custom")
        if button is not None:
            blocker = QSignalBlocker(button)
            button.setChecked(True)
            del blocker

    def set_sidebar_side(self, side: str) -> None:
        button = self._sidebar_side_buttons.get(side)
        if button is not None:
            blocker = QSignalBlocker(button)
            button.setChecked(True)
            del blocker

    def set_render_options(self, antialiasing: bool, smooth_images: bool) -> None:
        blocker_aa = QSignalBlocker(self._antialias_btn)
        blocker_smooth = QSignalBlocker(self._smooth_btn)
        self._antialias_btn.setChecked(antialiasing)
        self._smooth_btn.setChecked(smooth_images)
        del blocker_aa
        del blocker_smooth

    def set_render_mode(self, mode: str) -> None:
        button = self._render_mode_buttons.get(
            mode, self._render_mode_buttons["buffered"]
        )
        blocker = QSignalBlocker(button)
        button.setChecked(True)
        del blocker

    def set_page_layout(self, layout: PageLayout) -> None:
        action = self._layout_actions.get(layout)
        if action is None:
            return
        # No QSignalBlocker here, unlike every chip setter: the exclusive
        # QActionGroup unchecks the siblings by *watching* the action, so muting
        # it leaves the old tick in place and the menu grows a second one.
        # setChecked emits toggled, not triggered — nothing round-trips.
        action.setChecked(True)
        self._layout_btn.setText(f"{action.text()}  ▾")

    def set_stroke_recognition_mode(self, mode: str) -> None:
        button = self._stroke_recognition_mode_buttons.get(mode)
        if button is not None:
            blocker = QSignalBlocker(button)
            button.setChecked(True)
            del blocker

    def set_pen_stabilization(self, strength: float) -> None:
        self._check_nearest(self._pen_stabilization_buttons, strength)

    def set_pressure_smoothing(self, strength: float) -> None:
        self._check_nearest(self._pressure_smoothing_buttons, strength)

    def _check_nearest(self, registry: dict[float, QPushButton], value: float) -> None:
        values = sorted(registry.keys(), key=lambda stop: abs(stop - value))
        if not values:
            return
        button = registry[values[0]]
        blocker = QSignalBlocker(button)
        button.setChecked(True)
        del blocker

    def set_math_suggestions_enabled(self, enabled: bool) -> None:
        blocker = QSignalBlocker(self._math_suggest_btn)
        self._math_suggest_btn.setChecked(enabled)
        del blocker

    def set_daily_pages_enabled(self, enabled: bool) -> None:
        blocker = QSignalBlocker(self._daily_btn)
        self._daily_btn.setChecked(enabled)
        del blocker

    def set_experimental(
        self, voice: bool, plots_3d: bool, handwriting: bool = False
    ) -> None:
        for button, value in (
            (self._voice_btn, voice),
            (self._plots_3d_btn, plots_3d),
            (self._handwriting_btn, handwriting),
        ):
            blocker = QSignalBlocker(button)
            button.setChecked(value)
            del blocker

    def set_handwriting_state(
        self,
        *,
        enabled: bool,
        state: str,
        done: int = 0,
        total: int = 0,
    ) -> None:
        """What handwriting search is doing, in one line under its chip.

        *state* is :class:`~src.core.ink_indexer.InkIndexer`'s: "off",
        "not_installed", "needs_model", "working", "done" or "failed".
        """
        needs_install = enabled and state == "not_installed"
        self._handwriting_command.setVisible(needs_install)
        self._handwriting_copy_btn.setVisible(needs_install)
        self._handwriting_copy_btn.setText("Copy command")
        self._handwriting_reindex_btn.setVisible(
            enabled and state in {"working", "done"}
        )
        self._handwriting_status.setVisible(enabled)
        self._handwriting_panel.setVisible(enabled)
        if not enabled:
            return
        self._handwriting_status.setText(
            _handwriting_message(state, done, total)
        )

    def _copy_handwriting_command(self) -> None:
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(HANDWRITING_INSTALL_COMMAND)
        self._handwriting_copy_btn.setText("Copied")

    def set_ignore_touch_while_pen_active(self, enabled: bool) -> None:
        blocker = QSignalBlocker(self._ignore_touch_while_pen_active_btn)
        self._ignore_touch_while_pen_active_btn.setChecked(enabled)
        del blocker

    # ── updates ──────────────────────────────────────────────────────
    def set_update_status(
        self,
        status: object | None,
        busy: bool = False,
        pending_version: str = "",
    ) -> None:
        """Show the result of a check — ``status`` is an UpdateStatus or None.

        ``pending_version`` is what a *previous* session found and nobody has
        installed yet; it names the waiting version before this session's own
        check has answered.
        """
        self._update_status = status
        self._update_busy = busy
        self._update_pending_version = pending_version
        self._render_update_state()

    def set_update_check_on_launch(self, enabled: bool) -> None:
        blocker = QSignalBlocker(self._update_launch_btn)
        self._update_launch_btn.setChecked(enabled)
        del blocker

    def _render_update_state(self) -> None:
        status = self._update_status
        news: list[str] = []
        can_check = True
        can_apply = False

        if self._update_busy:
            text = "Checking…"
        elif status is None:
            text = (
                f"Version {self._update_pending_version} is waiting."
                if self._update_pending_version
                else "Not checked yet."
            )
        elif status.state == "current":
            text = "You are running the latest version."
        elif status.state == "available":
            plural = "s" if status.behind != 1 else ""
            text = (
                f"Version {status.remote_version} is available — "
                f"{status.behind} new commit{plural}."
            )
            # A fast-forward cannot run over local edits, and discovering that
            # only after the app has quit to apply it would be a silent no-op.
            if status.dirty:
                text += (
                    " The checkout has uncommitted changes, so it cannot be "
                    "fast-forwarded — commit or stash them first."
                )
            can_apply = status.can_apply
            news = list(status.commits[:6])
        elif status.state == "not-git":
            text = status.message
            can_check = False
        else:
            text = status.message

        self._update_status_label.setText(text)
        self._update_check_btn.setEnabled(can_check and not self._update_busy)
        self._update_apply_btn.setEnabled(can_apply)
        self._update_news_caption.setVisible(bool(news))
        self._update_news.setVisible(bool(news))
        self._update_news.setText("\n".join(f"•  {subject}" for subject in news))

    # ── public API (mirrors the other glass panels') ─────────────────
    def is_open(self) -> bool:
        return self.isVisible() and not self._closing

    def card_rect(self) -> QRect:
        return self.rect().adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)

    def card_geometry(self) -> QRect:
        return self.card_rect().translated(self.pos())

    def set_card_size(self, width: int, height: int) -> None:
        self.setFixedSize(width + 2 * self.PAD, height + 2 * self.PAD)

    def move_card(self, x: int, y: int) -> None:
        target = QPoint(x - self.PAD, y - self.PAD)
        if self._slide.state() == QAbstractAnimation.State.Running:
            self._slide.setEndValue(target)
            return
        self.move(target)

    def preferred_card_height(self) -> int:
        """Height that shows the tallest page. The host clamps it to the window.

        The stack's own hint is the tallest page's, so the card does not change
        size as you walk the rail — a card that resized under the pointer would
        move the rail entry you just clicked.
        """
        layout = self.layout()
        hint = layout.sizeHint().height() if layout is not None else 0
        return max(300, hint - 2 * self.PAD)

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

    def set_backdrop(self, pixmap: QPixmap | None) -> None:
        self._backdrop = pixmap
        self._backdrop_mean = mean_color(pixmap)
        self.update()

    def _on_transition_done(self) -> None:
        self._fade_effect.setEnabled(False)  # back to painting straight to screen
        self._fade_effect.setOpacity(1.0)
        if self._closing:
            self._closing = False
            self.hide()
            self.closed.emit()

    def keyPressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if a0 is not None and a0.key() == Qt.Key.Key_Escape:
            self.close_animated()
            return
        super().keyPressEvent(a0)

    # ── theming / painting ───────────────────────────────────────────
    def set_theme(self, dark: bool, palette: dict) -> None:
        self._dark = dark
        d = _DEFAULTS[dark]

        def p(key, fallback):
            value = palette.get(key) if palette else None
            return value or fallback

        text = p("text", d["text"])
        muted = p("muted_text", d["muted"])
        accent = p("checked_border", d["accent"])
        self._link_colour = accent
        self._refresh_publish_url()
        checked = p("checked", d["checked"])
        checked_text = p("checked_text", d["checked_text"])

        # Chips are thinner pours of the same hover glass the menus use.
        hover_fill, hover_edge = hover_colors(dark)
        chip_fill = QColor(hover_fill)
        chip_fill.setAlpha(round(hover_fill.alpha() * 0.55))
        chip_edge = QColor(hover_edge)
        chip_edge.setAlpha(round(hover_edge.alpha() * 0.6))

        # Checked chips in exclusive groups wear the sliding pill instead.
        pill_fill = QColor(checked)
        pill_fill.setAlpha(165 if dark else 150)
        pill_edge = QColor(255, 255, 255, 70 if dark else 130)
        for pill in (*self._pills, self._rail_pill):
            pill.set_colors(pill_fill, pill_edge)

        for swatch in self._accent_buttons.values():
            swatch.set_ring_color(QColor(text))

        self._tint = QColor(p("settings_bg", d["bg"]))
        self._tint.setAlpha(208 if dark else 200)
        r = css_radius
        sheet = f"""
            QWidget#settingsWindow, QWidget#swRail, QWidget#swStack,
            QWidget#swPage {{
                background: transparent;
            }}
            QLabel {{
                color: {text};
                font-family: {font_stack_css("'Segoe UI', 'Inter', sans-serif")};
                font-size: 13px;
                background: transparent;
            }}
            QLabel#swTitle {{ font-size: 17px; font-weight: bold; }}
            QLabel[group="true"] {{
                color: {accent};
                font-size: 12px;
                font-weight: 700;
                text-transform: uppercase;
                letter-spacing: 0.5px;
                margin-top: 6px;
            }}
            QLabel[hint="true"] {{ color: {muted}; font-size: 12px; }}
            QFrame#swDivider {{
                background: {_css(chip_edge)};
                border: none;
            }}
            QPushButton[rail="true"] {{
                background: transparent;
                border: 1px solid transparent;
                border-radius: {r(8)}px;
                color: {text};
                font-size: 13px;
                padding: 6px 10px;
                text-align: left;
            }}
            QPushButton[rail="true"]:hover {{
                background: {_css(chip_fill)};
                border-color: {_css(chip_edge)};
            }}
            QPushButton[rail="true"]:checked {{
                background: transparent;
                border-color: transparent;
                color: {checked_text};
                font-weight: 600;
            }}
            QPushButton[chip="true"] {{
                background-color: {_css(chip_fill)};
                border: 1px solid {_css(chip_edge)};
                border-radius: {r(8)}px;
                color: {text};
                padding: 6px 12px;
                font-size: 13px;
            }}
            QPushButton[chip="true"]:hover {{
                background-color: {_css(hover_fill)};
                border-color: {_css(hover_edge)};
            }}
            QPushButton[chip="true"]:disabled {{ color: {muted}; }}
            QPushButton[chip="true"]:checked {{
                background-color: transparent;
                border-color: transparent;
                color: {checked_text};
                font-weight: 600;
            }}
            QPushButton[toggleChip="true"]:checked {{
                background-color: {_rgba(checked, 150)};
                border: 1px solid {_rgba(accent, 150)};
                color: {checked_text};
            }}
            QToolButton#swClose {{
                background: transparent; border: none; color: {muted};
                font-size: 14px; border-radius: {r(13)}px;
            }}
            QToolButton#swClose:hover {{
                color: {text}; background: {_css(hover_fill)};
            }}
            QScrollArea {{ border: none; background: transparent; }}
        """
        # Re-applying an identical sheet still repolishes every widget on all
        # ten pages, and this runs on every opening of the window. The string
        # is the whole input — palette, radius, style — so comparing it is
        # enough to know nothing would move.
        if sheet == self._applied_sheet:
            return
        self._applied_sheet = sheet
        self.setStyleSheet(sheet)
        self._reserve_checked_widths()
        self._align_leads()
        self.update()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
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
