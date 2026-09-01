"""The dropdown behind the toolbar's settings button — a menu, not a panel.

Drawn as a piece of the toolbar island: the same frosted glass (a blurred
snapshot of the window behind it) and the same painted shadow.

It used to hold every preference in the app, nine section headers deep in a
column that scrolled. Those have moved to
:class:`~src.ui.settings_window.SettingsWindow`, which has room for them; what
stays here is what a dropdown is actually good at — the notebook actions, one
press away — plus the doors to the places the rest of it went.
"""

from __future__ import annotations

from PyQt6.QtCore import (
    QEasingCurve,
    QPoint,
    QRect,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
    pyqtSignal,
)
from PyQt6.QtGui import QColor, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.emoji_font import font_stack_css
from ..core.glass_menu import RevealEffect, capture_backdrop
from ..core.glass_popup import css_color as _css
from ..core.glass_popup import css_radius, mean_color, paint_glass, tinted
from ..core import recent_notebooks
from ..core.island import paint_shadow
from ..core.sliding_pill import hover_colors

# Used until the host's first update_theme() supplies the live palette.
_FALLBACK_DARK = {
    "settings_bg": "#262624",
    "text": "#e8e5dc",
    "muted_text": "#9a978d",
    "checked": "#3a302b",
    "checked_border": "#d97757",
    "checked_text": "#f0b79c",
}


class SettingsPopup(QFrame):
    new_notebook_requested = pyqtSignal()
    open_notebook_requested = pyqtSignal()
    notebook_chosen = pyqtSignal(str)  # a path off the recent list
    save_notebook_requested = pyqtSignal()
    save_as_notebook_requested = pyqtSignal()
    export_pdf_requested = pyqtSignal()
    print_requested = pyqtSignal()
    export_copy_requested = pyqtSignal()
    settings_requested = pyqtSignal()
    shortcuts_requested = pyqtSignal()
    guided_tour_requested = pyqtSignal()

    PAD = 11  # shadow slack around the glass card (see glass_menu.SHADOW_PAD)
    RADIUS = 16.0
    REVEAL_MS = 170

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("settingsPopup")
        self.setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        # Both attributes must be set before the native window exists, and the
        # compositor's popup shadow would trace the square window rect.
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, True)

        self._dark = True
        self._tint = QColor(38, 38, 36, 208)
        self._backdrop: QPixmap | None = None
        self._backdrop_mean: QColor | None = None
        # A theme switch restyles this card before it restyles the window behind
        # it, and the canvas repaints later still, so a backdrop grabbed inline
        # is a snapshot of the outgoing theme — which is what put a light-mode
        # blur under the dark card. One turn of the event loop covers both.
        # Owned by the popup, so a teardown mid-flight cancels it.
        self._backdrop_timer = QTimer(self)
        self._backdrop_timer.setSingleShot(True)
        self._backdrop_timer.timeout.connect(self._settle_backdrop)

        self._build_ui()
        self.update_theme(_FALLBACK_DARK, dark=True)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        inset = self.PAD + 4
        root.setContentsMargins(inset, inset, inset, inset)
        root.setSpacing(0)

        content = QWidget(self)
        content.setObjectName("settingsPopupContent")
        content.setMinimumWidth(244)  # a narrower card reads as a strip
        self._content = content
        root.addWidget(content)

        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(10, 10, 10, 10)
        content_layout.setSpacing(10)

        header_row = QHBoxLayout()
        title = QLabel("Settings")
        title.setObjectName("settingsTitle")
        header_row.addWidget(title)
        header_row.addStretch()

        close_btn = QPushButton("✕")
        close_btn.setObjectName("settingsCloseBtn")
        close_btn.setFixedSize(24, 24)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.hide)
        header_row.addWidget(close_btn)
        content_layout.addLayout(header_row)

        # Its contents change as notebooks are opened, so the box is built
        # once here and filled by refresh_notebooks() every time the card opens.
        self._recent_box = QWidget(content)
        recent_layout = QVBoxLayout(self._recent_box)
        recent_layout.setContentsMargins(0, 0, 0, 0)
        recent_layout.setSpacing(6)
        content_layout.addWidget(self._recent_box)

        self._add_notebook_actions_section(content_layout)
        self._add_doors(content_layout)

    def _add_section_title(self, layout: QVBoxLayout, text: str) -> None:
        label = QLabel(text)
        label.setProperty("sectionTitle", "true")
        layout.addWidget(label)

    #: Enough to switch between the two or three notebooks a person actually
    #: keeps going. The card is a menu, not a file browser, and it has no
    #: scrollbar to grow one — the rest stay on the list for the file dialog.
    RECENT_SHOWN = 5

    def refresh_notebooks(self, current: str | None) -> None:
        """Rebuild the recent list. Called each time the card is about to open.

        Nothing at all is drawn on a first run, when the only notebook is the
        one already on screen: a section listing where you are and nowhere
        else is a row of furniture.
        """
        box = self._recent_box
        layout = box.layout()
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

        entries = recent_notebooks.entries(current)
        box.setVisible(len(entries) >= 2)
        if len(entries) < 2:
            return
        self._add_section_title(layout, "Notebooks")
        for entry in entries[: self.RECENT_SHOWN]:
            row = self._chip(entry["name"])
            row.setProperty("door", True)
            if entry["current"]:
                # Where you are, shown so the list is a place rather than a
                # menu of elsewheres — but not offered as somewhere to go.
                row.setProperty("currentNotebook", True)
                row.setEnabled(False)
                row.setToolTip(f"Open now — {entry['path']}")
            elif entry["missing"]:
                row.setProperty("missingNotebook", True)
                row.setToolTip(
                    f"{entry['path']}\nNot there at the moment — a drive that "
                    "is not plugged in, or a folder that has moved."
                )
            else:
                row.setToolTip(entry["path"])
            row.clicked.connect(
                lambda _=False, path=entry["path"]: self._choose_notebook(path)
            )
            layout.addWidget(row)
        self.adjustSize()

    def _choose_notebook(self, path: str) -> None:
        self.hide()  # the grab, exactly as in _fire
        self.notebook_chosen.emit(path)

    def _add_notebook_actions_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Notebook")
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)

        new_btn = self._chip("New")
        new_btn.setToolTip("Pick or create an empty folder to start a new notebook")
        new_btn.clicked.connect(lambda: self._fire(self.new_notebook_requested))
        grid.addWidget(new_btn, 0, 0)

        open_btn = self._chip("Open")
        open_btn.setToolTip(
            "Open an existing notebook folder, or select an empty one to "
            "create a new notebook there"
        )
        open_btn.clicked.connect(lambda: self._fire(self.open_notebook_requested))
        grid.addWidget(open_btn, 0, 1)

        save_btn = self._chip("Save")
        save_btn.clicked.connect(lambda: self._fire(self.save_notebook_requested))
        grid.addWidget(save_btn, 1, 0)

        save_as_btn = self._chip("Save As")
        save_as_btn.clicked.connect(lambda: self._fire(self.save_as_notebook_requested))
        grid.addWidget(save_as_btn, 1, 1)

        export_pdf_btn = self._chip("Export…")
        export_pdf_btn.setToolTip("Save the notebook as a PDF, PNG, SVG or web page")
        export_pdf_btn.clicked.connect(lambda: self._fire(self.export_pdf_requested))
        grid.addWidget(export_pdf_btn, 2, 0)

        export_copy_btn = self._chip("Export Copy")
        export_copy_btn.setToolTip(
            "Zip the whole notebook folder — pages, assets and trash — as a "
            "backup you can put anywhere"
        )
        export_copy_btn.clicked.connect(lambda: self._fire(self.export_copy_requested))
        grid.addWidget(export_copy_btn, 2, 1)

        print_btn = self._chip("Print…")
        print_btn.setToolTip("Choose a page, a section or the notebook, then preview it")
        print_btn.clicked.connect(lambda: self._fire(self.print_requested))
        grid.addWidget(print_btn, 3, 0, 1, 2)

        root.addLayout(grid)

    def _add_doors(self, root: QVBoxLayout) -> None:
        """The three destinations. Full-width rows, because each one leaves."""
        divider = QFrame(self)
        divider.setObjectName("settingsDivider")
        divider.setFixedHeight(1)
        root.addWidget(divider)

        for label, tooltip, signal in (
            (
                "Settings…",
                "Appearance, page, pen, canvas, behaviour and tools",
                self.settings_requested,
            ),
            (
                "Customize Shortcuts…",
                "Rebind any keyboard shortcut",
                self.shortcuts_requested,
            ),
            (
                "Guided tour…",
                "Short walkthroughs of what the app can do",
                self.guided_tour_requested,
            ),
        ):
            button = self._chip(label)
            button.setToolTip(tooltip)
            button.setProperty("door", True)
            button.clicked.connect(lambda _=False, s=signal: self._fire(s))
            root.addWidget(button)

    def _fire(self, signal) -> None:
        """Close, then act.

        This card is a ``Qt.Popup``, which holds the mouse and keyboard grab
        the whole time it is up. An action that opens a surface drawn *inside*
        the window — the print chooser — would come up unable to receive a
        single click, with a nested event loop already running behind it, and
        the app would look frozen. Hiding hands the grab back first.
        """
        self.hide()
        signal.emit()

    def _chip(self, text: str) -> QPushButton:
        # No chip carries a keyboard mnemonic, so an "&" in a label is always a
        # literal ampersand — left unescaped Qt eats it and underlines the next
        # letter ("History & Backups" → "History _Backups").
        button = QPushButton(text.replace("&", "&&"))
        button.setProperty("chip", True)
        button.setMinimumHeight(32)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        return button

    # ── glass material ───────────────────────────────────────────────
    def _glass_area(self) -> QRect:
        return self.rect().adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)

    def _refresh_backdrop(self) -> None:
        self._backdrop = capture_backdrop(self, self._glass_area())
        self._backdrop_mean = mean_color(self._backdrop)

    def _settle_backdrop(self) -> None:
        if not self.isVisible():
            return
        self._refresh_backdrop()
        self.update()

    def showEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self._refresh_backdrop()  # geometry is already final by now
        # windowOpacity/pos animations don't work for popup windows on
        # Wayland; the paint-level reveal (fade + settle) works everywhere.
        effect = RevealEffect(self)
        self.setGraphicsEffect(effect)
        reveal = QVariantAnimation(self)
        reveal.setDuration(self.REVEAL_MS)
        reveal.setEasingCurve(QEasingCurve.Type.OutCubic)
        reveal.setStartValue(0.0)
        reveal.setEndValue(1.0)
        reveal.valueChanged.connect(effect.set_progress)
        reveal.finished.connect(lambda: self.setGraphicsEffect(None))
        reveal.start(QVariantAnimation.DeletionPolicy.DeleteWhenStopped)
        super().showEvent(a0)

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        painter = QPainter(self)
        rect = QRectF(self._glass_area()).adjusted(0.5, 0.5, -0.5, -0.5)
        paint_shadow(painter, rect, self.RADIUS, self._dark)
        paint_glass(
            painter,
            rect,
            self.RADIUS,
            self._backdrop,
            tinted(self._tint, self._backdrop_mean),
            self._dark,
        )
        painter.end()

    def open_at(self, anchor_pos: QPoint) -> None:
        parent = self.parentWidget()
        max_width = 300 + 2 * self.PAD
        max_height = 420 + 2 * self.PAD
        if parent is not None:
            available_width = parent.frameGeometry().width() - 20
            available_height = parent.frameGeometry().height() - 20
            max_width = max(1, min(max_width, available_width))
            max_height = max(1, min(max_height, available_height))
        self.setMaximumWidth(max_width)
        self.setMaximumHeight(max_height)
        self.adjustSize()

        width = min(self.sizeHint().width(), max_width)
        height = min(self.sizeHint().height(), max_height)
        self.resize(width, height)

        # The widget is PAD bigger than the card all round: anchor the card's
        # edge, not the shadow slack's.
        x = anchor_pos.x() - self.width() + self.PAD
        y = anchor_pos.y() + 8 - self.PAD

        if parent is not None:
            bounds = parent.frameGeometry()
            margin = 8
            min_x = bounds.left() + margin
            max_x = bounds.right() - self.width() - margin
            min_y = bounds.top() + margin
            max_y = bounds.bottom() - self.height() - margin
            if max_x < min_x:
                max_x = min_x
            if max_y < min_y:
                max_y = min_y
            x = max(min_x, min(x, max_x))
            if y > max_y:
                above_y = anchor_pos.y() - self.height() - 8
                y = max(min_y, min(above_y, max_y))
            else:
                y = max(min_y, min(y, max_y))

        self.move(QPoint(x, y))
        self.show()  # showEvent grabs the backdrop and runs the reveal

    def update_theme(self, palette: dict[str, str], dark: bool) -> None:
        """Apply current theme colors to the glass and the chips."""
        self._dark = dark
        self._tint = QColor(palette["settings_bg"])
        self._tint.setAlpha(208 if dark else 200)

        # Chips are thinner pours of the same hover glass the menus use.
        hover_fill, hover_edge = hover_colors(dark)
        chip_fill = QColor(hover_fill)
        chip_fill.setAlpha(round(hover_fill.alpha() * 0.55))
        chip_edge = QColor(hover_edge)
        chip_edge.setAlpha(round(hover_edge.alpha() * 0.6))

        r = css_radius
        self.setStyleSheet(f"""
            #settingsPopup, #settingsPopupContent {{
                background-color: transparent;
            }}
            QLabel {{
                color: {palette["text"]};
                font-family: {font_stack_css("'Segoe UI', 'Inter', sans-serif")};
                background: transparent;
            }}
            QLabel#settingsTitle {{
                font-size: 18px;
                font-weight: bold;
                color: {palette["text"]};
            }}
            QLabel[sectionTitle="true"] {{
                font-weight: 700;
                font-size: 13px;
                color: {palette["checked_border"]};
                margin-top: 4px;
                margin-bottom: 2px;
                text-transform: uppercase;
                letter-spacing: 0.5px;
            }}
            QFrame#settingsDivider {{
                background: {_css(chip_edge)};
                border: none;
            }}
            QPushButton[chip="true"] {{
                background-color: {_css(chip_fill)};
                border: 1px solid {_css(chip_edge)};
                border-radius: {r(8)}px;
                color: {palette["text"]};
                padding: 6px 12px;
                font-size: 13px;
            }}
            QPushButton[door="true"] {{
                text-align: left;
                padding: 6px 14px;
            }}
            QPushButton[chip="true"]:hover {{
                background-color: {_css(hover_fill)};
                border-color: {_css(hover_edge)};
            }}
            /* The notebook you are in: named, not offered. Qt dims a disabled
               button's text on its own, which here would read as "broken"
               rather than "you are here" — so the colour is stated. */
            QPushButton[currentNotebook="true"]:disabled {{
                color: {palette["text"]};
                background-color: {_css(hover_fill)};
                border-color: {_css(hover_edge)};
            }}
            QPushButton[missingNotebook="true"] {{
                color: {palette["muted_text"]};
                font-style: italic;
            }}
            #settingsCloseBtn {{
                background: transparent;
                color: {palette["muted_text"]};
                font-size: 16px;
                border: none;
                border-radius: {r(12)}px;
            }}
            #settingsCloseBtn:hover {{
                color: {palette["text"]};
                background: {_css(hover_fill)};
            }}
        """)
        if self.isVisible():
            self._backdrop_timer.start(0)  # the window behind restyles after us
        self.update()
