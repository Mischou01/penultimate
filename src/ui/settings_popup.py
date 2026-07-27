"""Settings popup used by the top toolbar settings button.

Drawn as a piece of the toolbar island: the same frosted glass (a blurred
snapshot of the window behind it), the same painted shadow, and the same
sliding selection lozenge — each exclusive chip group parks a
:class:`SlidingPill` behind its checked chip, so QSS keeps every checked
background transparent and the pill provides the state.
"""

from __future__ import annotations

from PyQt6.QtCore import (
    QEasingCurve,
    QPoint,
    QRect,
    QRectF,
    QSignalBlocker,
    Qt,
    QVariantAnimation,
    pyqtSignal,
)
from PyQt6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QColorDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QScroller,
    QVBoxLayout,
    QWidget,
)

from ..core.accent import DEFAULT, PRESETS, seed_for
from ..core.glass_menu import RevealEffect, capture_backdrop
from ..core.glass_popup import css_color as _css
from ..core.glass_popup import mean_color, paint_glass, tinted
from ..core.island import paint_shadow
from ..core.sliding_pill import SlidingPill, hover_colors
from ..core.smooth_scroll import attach_smooth_scrolling
from ..model.page import PageLayout


def _rgba(hex_color: str, alpha: int) -> str:
    color = QColor(hex_color)
    color.setAlpha(alpha)
    return _css(color)


# Used until the host's first update_theme() supplies the live palette.
_FALLBACK_DARK = {
    "settings_bg": "#262624",
    "text": "#e8e5dc",
    "muted_text": "#9a978d",
    "checked": "#3a302b",
    "checked_border": "#d97757",
    "checked_text": "#f0b79c",
}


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


class SettingsPopup(QFrame):
    new_notebook_requested = pyqtSignal()
    open_notebook_requested = pyqtSignal()
    save_notebook_requested = pyqtSignal()
    save_as_notebook_requested = pyqtSignal()
    export_pdf_requested = pyqtSignal()
    autosave_interval_changed = pyqtSignal(int)
    export_copy_requested = pyqtSignal()
    history_interval_changed = pyqtSignal(int)  # minutes; 0 is off
    history_retention_changed = pyqtSignal(int)  # days
    history_budget_changed = pyqtSignal(int)  # megabytes
    history_external_toggled = pyqtSignal(bool)
    snapshot_now_requested = pyqtSignal()
    trash_retention_changed = pyqtSignal(int)  # days; 0 keeps forever
    antialiasing_toggled = pyqtSignal(bool)
    smooth_images_toggled = pyqtSignal(bool)
    render_mode_changed = pyqtSignal(str)  # "buffered" | "compatibility"
    page_layout_changed = pyqtSignal(PageLayout)
    zoom_out_requested = pyqtSignal()
    zoom_reset_requested = pyqtSignal()
    zoom_in_requested = pyqtSignal()
    theme_mode_changed = pyqtSignal(str)
    accent_changed = pyqtSignal(str)  # preset id or "#rrggbb"
    sidebar_side_changed = pyqtSignal(str)
    stroke_recognition_mode_changed = pyqtSignal(str)
    pen_stabilization_changed = pyqtSignal(float)
    pressure_smoothing_changed = pyqtSignal(float)
    ignore_touch_while_pen_active_toggled = pyqtSignal(bool)
    graph_plotter_requested = pyqtSignal()
    graph_view_requested = pyqtSignal()
    presentation_panel_requested = pyqtSignal()
    shortcuts_requested = pyqtSignal()
    tour_requested = pyqtSignal(str)  # chapter uid
    math_suggestions_toggled = pyqtSignal(bool)
    daily_pages_toggled = pyqtSignal(bool)
    daily_schedule_changed = pyqtSignal(int, int)  # start_hour, end_hour

    PAD = 11  # shadow slack around the glass card (see glass_menu.SHADOW_PAD)
    RADIUS = 16.0
    PILL_RADIUS = 8.0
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
        self._pills: list[SlidingPill] = []

        self._autosave_buttons: dict[int, QPushButton] = {}
        self._history_interval_buttons: dict[int, QPushButton] = {}
        self._history_retention_buttons: dict[int, QPushButton] = {}
        self._history_budget_buttons: dict[int, QPushButton] = {}
        self._trash_retention_buttons: dict[int, QPushButton] = {}
        self._theme_mode_buttons: dict[str, QPushButton] = {}
        self._accent_buttons: dict[str, _AccentSwatch] = {}
        self._accent = DEFAULT
        self._sidebar_side_buttons: dict[str, QPushButton] = {}
        self._layout_buttons: dict[PageLayout, QPushButton] = {}
        self._stroke_recognition_mode_buttons: dict[str, QPushButton] = {}
        self._pen_stabilization_buttons: dict[float, QPushButton] = {}
        self._pressure_smoothing_buttons: dict[float, QPushButton] = {}

        self._build_ui()
        self.update_theme(_FALLBACK_DARK, dark=True)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        inset = self.PAD + 4
        root.setContentsMargins(inset, inset, inset, inset)
        root.setSpacing(0)

        self._scroll_area = QScrollArea(self)
        self._scroll_area.setWidgetResizable(True)
        self._scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._scroll_area.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self._scroll_area.setObjectName("settingsPopupScrollArea")
        self._scroll_area.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self._scroll_area.viewport().setObjectName("settingsPopupViewport")
        self._scroll_area.viewport().setAutoFillBackground(False)
        QScroller.grabGesture(
            self._scroll_area.viewport(), QScroller.ScrollerGestureType.TouchGesture
        )
        QScroller.grabGesture(
            self._scroll_area.viewport(),
            QScroller.ScrollerGestureType.LeftMouseButtonGesture,
        )
        attach_smooth_scrolling(self._scroll_area, px_per_notch=55.0, smoothing=0.25)
        root.addWidget(self._scroll_area)

        content = QWidget(self)
        content.setObjectName("settingsPopupContent")
        self._scroll_area.setWidget(content)
        self._content = content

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

        self._add_notebook_actions_section(content_layout)
        self._add_daily_section(content_layout)
        self._add_autosave_section(content_layout)
        self._add_history_section(content_layout)
        self._add_theme_section(content_layout)
        self._add_accent_section(content_layout)
        self._add_sidebar_side_section(content_layout)
        self._add_render_section(content_layout)
        self._add_view_section(content_layout)
        self._add_layout_section(content_layout)
        self._add_pen_stabilization_section(content_layout)
        self._add_pressure_smoothing_section(content_layout)
        self._add_palm_rejection_section(content_layout)
        self._add_stroke_recognition_section(content_layout)
        self._add_zoom_section(content_layout)
        self._add_tools_section(content_layout)
        self._add_equations_section(content_layout)
        self._add_keyboard_section(content_layout)
        self._add_tour_section(content_layout)

    def _add_section_title(self, layout: QVBoxLayout, text: str) -> None:
        label = QLabel(text)
        label.setProperty("sectionTitle", "true") # Note: property name is case-sensitive in CSS selector if using [prop="value"]
        layout.addWidget(label)

    def _add_notebook_actions_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Notebook Actions")
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)

        new_btn = self._chip("New")
        new_btn.setToolTip("Pick or create an empty folder to start a new notebook")
        new_btn.clicked.connect(self.new_notebook_requested.emit)
        grid.addWidget(new_btn, 0, 0)

        open_btn = self._chip("Open")
        open_btn.setToolTip(
            "Open an existing notebook folder, or select an empty one to "
            "create a new notebook there"
        )
        open_btn.clicked.connect(self.open_notebook_requested.emit)
        grid.addWidget(open_btn, 0, 1)

        save_btn = self._chip("Save")
        save_btn.clicked.connect(self.save_notebook_requested.emit)
        grid.addWidget(save_btn, 1, 0)

        save_as_btn = self._chip("Save As")
        save_as_btn.clicked.connect(self.save_as_notebook_requested.emit)
        grid.addWidget(save_as_btn, 1, 1)

        export_pdf_btn = self._chip("Export PDF")
        export_pdf_btn.clicked.connect(self.export_pdf_requested.emit)
        grid.addWidget(export_pdf_btn, 2, 0)

        export_copy_btn = self._chip("Export Copy")
        export_copy_btn.setToolTip(
            "Zip the whole notebook folder — pages, assets and trash — as a "
            "backup you can put anywhere"
        )
        export_copy_btn.clicked.connect(self.export_copy_requested.emit)
        grid.addWidget(export_copy_btn, 2, 1)

        root.addLayout(grid)

    def _add_daily_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Daily Notes")
        row = QHBoxLayout()
        row.setSpacing(8)
        self._daily_btn = self._toggle_chip("Open on launch")
        self._daily_btn.setToolTip(
            "Always open today's daily page when the app starts."
        )
        self._daily_btn.toggled.connect(self.daily_pages_toggled.emit)
        row.addWidget(self._daily_btn)
        row.addStretch()
        root.addLayout(row)

    def _add_autosave_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Autosave")
        row = QHBoxLayout()
        row.setSpacing(6)
        group = QButtonGroup(self)
        group.setExclusive(True)

        for label, interval in [
            ("Off", 0),
            ("15s", 15_000),
            ("30s", 30_000),
            ("60s", 60_000),
            ("120s", 120_000),
        ]:
            button = self._chip(label)
            button.setCheckable(True)
            button.clicked.connect(
                lambda checked, ms=interval: self.autosave_interval_changed.emit(ms)
            )
            group.addButton(button)
            row.addWidget(button)
            self._autosave_buttons[interval] = button

        row.addStretch()
        root.addLayout(row)
        self._attach_pill(group)

    def _add_history_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Version History")

        self._add_chip_row(
            root,
            "Snapshot every",
            [("Off", 0), ("5 min", 5), ("15 min", 15), ("30 min", 30)],
            self._history_interval_buttons,
            self.history_interval_changed,
        )
        self._add_chip_row(
            root,
            "Keep for",
            [("1 day", 1), ("7 days", 7), ("30 days", 30)],
            self._history_retention_buttons,
            self.history_retention_changed,
        )
        self._add_chip_row(
            root,
            "Disk budget",
            [("100 MB", 100), ("500 MB", 500), ("1 GB", 1024)],
            self._history_budget_buttons,
            self.history_budget_changed,
        )

        row = QHBoxLayout()
        row.setSpacing(8)
        self._history_external_btn = self._toggle_chip("Store outside notebook")
        self._history_external_btn.setToolTip(
            "Keep version history in your data folder instead of the notebook "
            "folder, so it never syncs with the notebook."
        )
        self._history_external_btn.toggled.connect(self.history_external_toggled.emit)
        row.addWidget(self._history_external_btn)
        snapshot_btn = self._chip("Snapshot now")
        snapshot_btn.clicked.connect(self.snapshot_now_requested.emit)
        row.addWidget(snapshot_btn)
        row.addStretch()
        root.addLayout(row)

        self._history_status = QLabel("")
        self._history_status.setProperty("hint", True)
        self._history_status.setWordWrap(True)
        root.addWidget(self._history_status)

        self._add_chip_row(
            root,
            "Recently deleted kept for",
            [("7 days", 7), ("30 days", 30), ("Forever", 0)],
            self._trash_retention_buttons,
            self.trash_retention_changed,
        )

    def _add_chip_row(
        self,
        root: QVBoxLayout,
        label: str,
        options: list[tuple[str, int]],
        registry: dict[int, QPushButton],
        signal,
    ) -> None:
        """A captioned row of mutually exclusive chips wearing the sliding pill."""
        row = QHBoxLayout()
        row.setSpacing(6)
        caption = QLabel(label)
        caption.setProperty("hint", True)
        row.addWidget(caption)

        group = QButtonGroup(self)
        group.setExclusive(True)
        for text, value in options:
            button = self._chip(text)
            button.setCheckable(True)
            button.clicked.connect(lambda _checked, v=value: signal.emit(v))
            group.addButton(button)
            row.addWidget(button)
            registry[value] = button
        row.addStretch()
        root.addLayout(row)
        self._attach_pill(group)

    def _add_render_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Rendering")
        row = QHBoxLayout()
        row.setSpacing(8)

        self._antialias_btn = self._toggle_chip("Antialiasing")
        self._antialias_btn.toggled.connect(self.antialiasing_toggled.emit)
        row.addWidget(self._antialias_btn)

        self._smooth_btn = self._toggle_chip("Smooth Images")
        self._smooth_btn.toggled.connect(self.smooth_images_toggled.emit)
        row.addWidget(self._smooth_btn)
        row.addStretch()

        root.addLayout(row)

    def _add_theme_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Theme")
        row = QHBoxLayout()
        row.setSpacing(6)
        group = QButtonGroup(self)
        group.setExclusive(True)

        for label, mode in [("Light", "light"), ("Dark", "dark"), ("Auto", "auto")]:
            button = self._chip(label)
            button.setCheckable(True)
            button.clicked.connect(
                lambda checked, m=mode: self.theme_mode_changed.emit(m)
            )
            group.addButton(button)
            row.addWidget(button)
            self._theme_mode_buttons[mode] = button

        row.addStretch()
        root.addLayout(row)
        self._attach_pill(group)

    def _add_accent_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Accent Colour")
        row = QHBoxLayout()
        row.setSpacing(8)
        group = QButtonGroup(self)
        group.setExclusive(True)

        entries = list(PRESETS.items()) + [("custom", ("Custom…", ""))]
        for key, (label, seed) in entries:
            swatch = _AccentSwatch(seed, label, self)
            swatch.clicked.connect(lambda _c, k=key: self._on_accent_chip(k))
            group.addButton(swatch)
            row.addWidget(swatch)
            self._accent_buttons[key] = swatch
        row.addStretch()
        root.addLayout(row)  # the ring is this group's state — no sliding pill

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

    def _add_sidebar_side_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Sidebar Side")
        row = QHBoxLayout()
        row.setSpacing(6)
        group = QButtonGroup(self)
        group.setExclusive(True)

        for label, side in [("Left", "left"), ("Right", "right")]:
            button = self._chip(label)
            button.setCheckable(True)
            button.clicked.connect(
                lambda _checked, s=side: self.sidebar_side_changed.emit(s)
            )
            group.addButton(button)
            row.addWidget(button)
            self._sidebar_side_buttons[side] = button

        row.addStretch()
        root.addLayout(row)
        self._attach_pill(group)

    def _add_view_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Canvas Rendering")
        row = QHBoxLayout()
        row.setSpacing(6)
        group = QButtonGroup(self)
        group.setExclusive(True)

        # Both repaint the whole viewport every frame, so both are immune to the
        # display-stack artifacts (see CanvasView) — this only picks how the
        # frame is composed. Compatibility exists because the buffer is the part
        # that could go wrong on an unusual display scale.
        self._render_mode_buttons = {}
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
            button = self._chip(label)
            button.setCheckable(True)
            button.setToolTip(tip)
            button.clicked.connect(
                lambda _checked=False, m=mode: self.render_mode_changed.emit(m)
            )
            group.addButton(button)
            row.addWidget(button)
            self._render_mode_buttons[mode] = button

        row.addStretch()
        root.addLayout(row)
        self._attach_pill(group)

    def _add_layout_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Page Layout")
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)
        group = QButtonGroup(self)
        group.setExclusive(True)

        layouts = [
            ("Infinite", PageLayout.INFINITE),
            ("Semi-Infinite", PageLayout.SEMI_INFINITE),
            ("A4 Infinite", PageLayout.A4_INFINITE),
            ("A5 Infinite", PageLayout.A5_INFINITE),
            ("A4", PageLayout.A4),
            ("A5", PageLayout.A5),
            ("Letter", PageLayout.LETTER),
            ("Legal", PageLayout.LEGAL),
        ]
        for idx, (label, layout) in enumerate(layouts):
            button = self._chip(label)
            button.setCheckable(True)
            button.clicked.connect(
                lambda checked, l=layout: self.page_layout_changed.emit(l)
            )
            group.addButton(button)
            grid.addWidget(button, idx // 3, idx % 3)
            self._layout_buttons[layout] = button
        root.addLayout(grid)
        self._attach_pill(group)

    def _add_stroke_recognition_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Stroke Recognition")
        row = QHBoxLayout()
        row.setSpacing(6)
        group = QButtonGroup(self)
        group.setExclusive(True)

        for label, mode in [("Off", "off"), ("Shift", "shift"), ("Auto", "auto")]:
            button = self._chip(label)
            button.setCheckable(True)
            button.clicked.connect(
                lambda checked, m=mode: self.stroke_recognition_mode_changed.emit(m)
            )
            group.addButton(button)
            row.addWidget(button)
            self._stroke_recognition_mode_buttons[mode] = button

        row.addStretch()
        root.addLayout(row)
        self._attach_pill(group)

    def _add_pen_stabilization_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Pen Stabilization")
        row = QHBoxLayout()
        row.setSpacing(6)
        group = QButtonGroup(self)
        group.setExclusive(True)

        for label, strength in [
            ("Off", 0.0),
            ("Low", 0.2),
            ("Medium", 0.35),
            ("High", 0.5),
        ]:
            button = self._chip(label)
            button.setCheckable(True)
            button.clicked.connect(
                lambda checked, s=strength: self.pen_stabilization_changed.emit(s)
            )
            group.addButton(button)
            row.addWidget(button)
            self._pen_stabilization_buttons[strength] = button

        row.addStretch()
        root.addLayout(row)
        self._attach_pill(group)

    def _add_pressure_smoothing_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Pressure Smoothing")
        row = QHBoxLayout()
        row.setSpacing(6)
        group = QButtonGroup(self)
        group.setExclusive(True)

        for label, strength in [
            ("Off", 0.0),
            ("Low", 0.2),
            ("Medium", 0.35),
            ("High", 0.5),
        ]:
            button = self._chip(label)
            button.setCheckable(True)
            button.clicked.connect(
                lambda checked, s=strength: self.pressure_smoothing_changed.emit(s)
            )
            group.addButton(button)
            row.addWidget(button)
            self._pressure_smoothing_buttons[strength] = button

        row.addStretch()
        root.addLayout(row)
        self._attach_pill(group)

    def _add_palm_rejection_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Palm Rejection")
        row = QHBoxLayout()
        row.setSpacing(8)

        self._ignore_touch_while_pen_active_btn = self._toggle_chip(
            "Ignore touch while pen active"
        )
        self._ignore_touch_while_pen_active_btn.toggled.connect(
            self.ignore_touch_while_pen_active_toggled.emit
        )
        row.addWidget(self._ignore_touch_while_pen_active_btn)
        row.addStretch()
        root.addLayout(row)

    def _add_zoom_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Quick Zoom")
        row = QHBoxLayout()
        row.setSpacing(6)

        zoom_out = self._chip("−")
        zoom_out.clicked.connect(self.zoom_out_requested.emit)
        row.addWidget(zoom_out)

        zoom_reset = self._chip("100%")
        zoom_reset.clicked.connect(self.zoom_reset_requested.emit)
        row.addWidget(zoom_reset)

        zoom_in = self._chip("+")
        zoom_in.clicked.connect(self.zoom_in_requested.emit)
        row.addWidget(zoom_in)

        row.addStretch()
        root.addLayout(row)

    def _add_tools_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Extended Tools")
        row = QHBoxLayout()
        row.setSpacing(6)

        plotter_btn = self._chip("Graph Plotter")
        plotter_btn.setToolTip("Open math function plotter (Ctrl+P)")
        plotter_btn.clicked.connect(self.graph_plotter_requested.emit)
        row.addWidget(plotter_btn)

        graph_view_btn = self._chip("Graph View")
        graph_view_btn.setToolTip("See pages and their links as a graph (Ctrl+G)")
        graph_view_btn.clicked.connect(self.graph_view_requested.emit)
        row.addWidget(graph_view_btn)

        presentation_btn = self._chip("Presentation")
        presentation_btn.setToolTip(
            "Save views of this page as frames, then press F5 to present "
            "(Ctrl+Shift+P)"
        )
        presentation_btn.clicked.connect(self.presentation_panel_requested.emit)
        row.addWidget(presentation_btn)

        row.addStretch()
        root.addLayout(row)

    def _add_tour_section(self, root: QVBoxLayout) -> None:
        from .tour_content import ALL_CHAPTERS

        self._add_section_title(root, "Guided Tour")
        # Wrapped, not one row: five chips side by side set the popup's
        # sizeHint and dragged every other section out with them.
        grid = QGridLayout()
        grid.setSpacing(6)
        for index, chapter in enumerate(ALL_CHAPTERS):
            chip = self._chip(chapter.chip_label())
            chip.setToolTip(chapter.summary)
            chip.setEnabled(bool(chapter.steps))
            chip.clicked.connect(
                lambda _checked=False, uid=chapter.uid: self.tour_requested.emit(uid)
            )
            grid.addWidget(chip, index // 3, index % 3)
        root.addLayout(grid)

    def _add_equations_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Equations")
        row = QHBoxLayout()
        row.setSpacing(8)
        self._math_suggest_btn = self._toggle_chip("Suggestion popup")
        self._math_suggest_btn.setToolTip(
            "Show a see-through list of matching commands while typing \\… in an "
            "equation (e.g. \\inf → \\infty). Tab/Enter accepts."
        )
        self._math_suggest_btn.toggled.connect(self.math_suggestions_toggled.emit)
        row.addWidget(self._math_suggest_btn)
        row.addStretch()
        root.addLayout(row)

    def _add_keyboard_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Keyboard")
        row = QHBoxLayout()
        row.setSpacing(6)

        shortcuts_btn = self._chip("Customize Shortcuts…")
        shortcuts_btn.setToolTip("Rebind keyboard shortcuts")
        shortcuts_btn.clicked.connect(self.shortcuts_requested.emit)
        row.addWidget(shortcuts_btn)

        row.addStretch()
        root.addLayout(row)

    def _chip(self, text: str) -> QPushButton:
        button = QPushButton(text)
        button.setProperty("chip", True)
        button.setMinimumHeight(32)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        return button

    def _toggle_chip(self, text: str) -> QPushButton:
        """A standalone on/off chip — checked state is styled in QSS, since a
        sliding pill only makes sense between the chips of an exclusive group."""
        button = self._chip(text)
        button.setProperty("toggleChip", True)
        button.setCheckable(True)
        return button

    def _attach_pill(self, group: QButtonGroup) -> None:
        """Park the island's sliding selection lozenge behind *group*'s
        checked chip; QSS keeps checked chip backgrounds transparent."""

        def checked_rect() -> QRect | None:
            button = group.checkedButton()
            return button.geometry() if button is not None else None

        pill = SlidingPill(self._content, checked_rect, radius=self.PILL_RADIUS)
        group.buttonToggled.connect(lambda _button, _checked: pill.sync())
        self._pills.append(pill)

    # ── glass material ───────────────────────────────────────────────
    def _glass_area(self) -> QRect:
        return self.rect().adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)

    def _refresh_backdrop(self) -> None:
        self._backdrop = capture_backdrop(self, self._glass_area())
        self._backdrop_mean = mean_color(self._backdrop)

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
        max_width = 380 + 2 * self.PAD
        max_height = 620 + 2 * self.PAD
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
        scrollbar = self._scroll_area.verticalScrollBar()
        if scrollbar is not None:
            scrollbar.setValue(0)
        self.show()  # showEvent grabs the backdrop and runs the reveal

    def set_autosave_interval(self, interval_ms: int) -> None:
        button = self._autosave_buttons.get(interval_ms)
        if button is not None:
            blocker = QSignalBlocker(button)
            button.setChecked(True)
            del blocker

    def set_history_options(
        self,
        *,
        interval_min: int,
        retention_days: int,
        budget_mb: int,
        external: bool,
        trash_retention_days: int,
    ) -> None:
        for registry, value in (
            (self._history_interval_buttons, interval_min),
            (self._history_retention_buttons, retention_days),
            (self._history_budget_buttons, budget_mb),
            (self._trash_retention_buttons, trash_retention_days),
        ):
            button = registry.get(value)
            if button is not None:
                blocker = QSignalBlocker(button)
                button.setChecked(True)
                del blocker
        blocker = QSignalBlocker(self._history_external_btn)
        self._history_external_btn.setChecked(external)
        del blocker

    def set_history_status(self, text: str) -> None:
        """The live "what history is costing you" line under the chips."""
        self._history_status.setText(text)

    def set_theme_mode(self, mode: str) -> None:
        button = self._theme_mode_buttons.get(mode)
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
        button = self._accent_buttons.get(
            value if value in PRESETS else "custom"
        )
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
        button = self._layout_buttons.get(layout)
        if button is not None:
            blocker = QSignalBlocker(button)
            button.setChecked(True)
            del blocker

    def set_stroke_recognition_mode(self, mode: str) -> None:
        button = self._stroke_recognition_mode_buttons.get(mode)
        if button is not None:
            blocker = QSignalBlocker(button)
            button.setChecked(True)
            del blocker

    def set_pen_stabilization(self, strength: float) -> None:
        values = sorted(
            self._pen_stabilization_buttons.keys(),
            key=lambda value: abs(value - strength),
        )
        if values:
            button = self._pen_stabilization_buttons[values[0]]
            blocker = QSignalBlocker(button)
            button.setChecked(True)
            del blocker

    def set_pressure_smoothing(self, strength: float) -> None:
        values = sorted(
            self._pressure_smoothing_buttons.keys(),
            key=lambda value: abs(value - strength),
        )
        if values:
            button = self._pressure_smoothing_buttons[values[0]]
            blocker = QSignalBlocker(button)
            button.setChecked(True)
            del blocker

    def set_math_suggestions_enabled(self, enabled: bool) -> None:
        if hasattr(self, "_math_suggest_btn"):
            blocker = QSignalBlocker(self._math_suggest_btn)
            self._math_suggest_btn.setChecked(enabled)
            del blocker

    def set_daily_pages_enabled(self, enabled: bool) -> None:
        if hasattr(self, "_daily_btn"):
            blocker = QSignalBlocker(self._daily_btn)
            self._daily_btn.setChecked(enabled)
            del blocker

    def set_daily_schedule(self, start: int, end: int) -> None:
        if hasattr(self, "_daily_start_buttons") and start in self._daily_start_buttons:
            btn = self._daily_start_buttons[start]
            blocker = QSignalBlocker(btn)
            btn.setChecked(True)
            del blocker
        if hasattr(self, "_daily_end_buttons") and end in self._daily_end_buttons:
            btn = self._daily_end_buttons[end]
            blocker = QSignalBlocker(btn)
            btn.setChecked(True)
            del blocker

    def set_ignore_touch_while_pen_active(self, enabled: bool) -> None:
        if hasattr(self, "_ignore_touch_while_pen_active_btn"):
            blocker = QSignalBlocker(self._ignore_touch_while_pen_active_btn)
            self._ignore_touch_while_pen_active_btn.setChecked(enabled)
            del blocker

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

        # Checked chips in exclusive groups wear the sliding pill instead.
        pill_fill = QColor(palette["checked"])
        pill_fill.setAlpha(165 if dark else 150)
        pill_edge = QColor(255, 255, 255, 70 if dark else 130)
        for pill in self._pills:
            pill.set_colors(pill_fill, pill_edge)

        for swatch in self._accent_buttons.values():
            swatch.set_ring_color(QColor(palette["text"]))

        scroll_handle = (
            "rgba(255, 255, 255, 60)" if dark else "rgba(61, 57, 41, 60)"
        )
        self.setStyleSheet(f"""
            #settingsPopup, #settingsPopupContent {{
                background-color: transparent;
            }}
            QLabel {{
                color: {palette["text"]};
                font-family: 'Segoe UI', 'Inter', sans-serif;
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
                margin-top: 12px;
                margin-bottom: 2px;
                text-transform: uppercase;
                letter-spacing: 0.5px;
            }}
            QLabel[hint="true"] {{
                color: {palette["muted_text"]};
                font-size: 12px;
            }}
            QPushButton[chip="true"] {{
                background-color: {_css(chip_fill)};
                border: 1px solid {_css(chip_edge)};
                border-radius: 8px;
                color: {palette["text"]};
                padding: 6px 12px;
                font-size: 13px;
            }}
            QPushButton[chip="true"]:hover {{
                background-color: {_css(hover_fill)};
                border-color: {_css(hover_edge)};
            }}
            QPushButton[chip="true"]:checked {{
                background-color: transparent;
                border-color: transparent;
                color: {palette["checked_text"]};
                font-weight: 600;
            }}
            QPushButton[toggleChip="true"]:checked {{
                background-color: {_rgba(palette["checked"], 150)};
                border: 1px solid {_rgba(palette["checked_border"], 150)};
                color: {palette["checked_text"]};
            }}
            QScrollArea {{
                border: none;
                background-color: transparent;
            }}
            QScrollBar:vertical {{
                border: none;
                /* "transparent" would expose the palette pre-fill, not the
                   glass — paint a deliberate groove instead. */
                background: {"rgba(0, 0, 0, 45)" if dark else "rgba(61, 57, 41, 28)"};
                border-radius: 4px;
                width: 8px;
                margin: 0px;
            }}
            QScrollBar::handle:vertical {{
                background: {scroll_handle};
                min-height: 20px;
                border-radius: 4px;
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0px;
            }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
                background: transparent;
            }}
            #settingsCloseBtn {{
                background: transparent;
                color: {palette["muted_text"]};
                font-size: 16px;
                border: none;
                border-radius: 12px;
            }}
            #settingsCloseBtn:hover {{
                color: {palette["text"]};
                background: {_css(hover_fill)};
            }}
        """)
        if self.isVisible():
            self._refresh_backdrop()  # the window behind just restyled too
        self.update()
