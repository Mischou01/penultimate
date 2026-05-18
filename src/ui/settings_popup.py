"""Modern settings popup used by the top toolbar settings button."""

from __future__ import annotations

from PyQt6.QtCore import (
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QSignalBlocker,
    Qt,
    pyqtSignal,
)
from PyQt6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QScroller,
    QVBoxLayout,
    QWidget,
)

from ..model.page import BackgroundStyle, PageLayout, RulerStyle


class SettingsPopup(QFrame):
    new_notebook_requested = pyqtSignal()
    open_notebook_requested = pyqtSignal()
    save_notebook_requested = pyqtSignal()
    save_as_notebook_requested = pyqtSignal()
    autosave_interval_changed = pyqtSignal(int)
    antialiasing_toggled = pyqtSignal(bool)
    smooth_images_toggled = pyqtSignal(bool)
    full_redraw_toggled = pyqtSignal(bool)
    page_layout_changed = pyqtSignal(PageLayout)
    background_style_changed = pyqtSignal(BackgroundStyle)
    custom_background_requested = pyqtSignal()
    eraser_radius_changed = pyqtSignal(float)
    zoom_out_requested = pyqtSignal()
    zoom_reset_requested = pyqtSignal()
    zoom_in_requested = pyqtSignal()
    theme_mode_changed = pyqtSignal(str)
    pen_style_changed = pyqtSignal(str)
    select_style_changed = pyqtSignal(str)
    stroke_recognition_mode_changed = pyqtSignal(str)
    pen_stabilization_changed = pyqtSignal(float)
    pressure_smoothing_changed = pyqtSignal(float)
    ignore_touch_while_pen_active_toggled = pyqtSignal(bool)
    ruler_style_changed = pyqtSignal(RulerStyle)
    ruler_angle_changed = pyqtSignal(float)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("settingsPopup")
        self.setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)

        self._opacity_effect = QGraphicsOpacityEffect(self)
        self._opacity_effect.setOpacity(1.0)
        self.setGraphicsEffect(self._opacity_effect)

        self._fade_anim = QPropertyAnimation(self._opacity_effect, b"opacity", self)
        self._slide_anim = QPropertyAnimation(self, b"pos", self)

        self._autosave_buttons: dict[int, QPushButton] = {}
        self._theme_mode_buttons: dict[str, QPushButton] = {}
        self._layout_buttons: dict[PageLayout, QPushButton] = {}
        self._background_buttons: dict[BackgroundStyle, QPushButton] = {}
        self._eraser_buttons: dict[float, QPushButton] = {}
        self._pen_style_buttons: dict[str, QPushButton] = {}
        self._select_style_buttons: dict[str, QPushButton] = {}
        self._stroke_recognition_mode_buttons: dict[str, QPushButton] = {}
        self._pen_stabilization_buttons: dict[float, QPushButton] = {}
        self._pressure_smoothing_buttons: dict[float, QPushButton] = {}
        self._ruler_style_buttons: dict[RulerStyle, QPushButton] = {}
        self._ruler_angle_buttons: dict[float, QPushButton] = {}

        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._panel = QFrame(self)
        self._panel.setObjectName("settingsPopupPanel")
        panel_layout = QVBoxLayout(self._panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(0)
        root.addWidget(self._panel)

        self._scroll_area = QScrollArea(self._panel)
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
        panel_layout.addWidget(self._scroll_area)

        content = QWidget(self)
        content.setObjectName("settingsPopupContent")
        self._scroll_area.setWidget(content)

        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(14, 14, 14, 14)
        content_layout.setSpacing(10)

        title = QLabel("Settings")
        title.setProperty("sectionTitle", True)
        content_layout.addWidget(title)

        self._add_notebook_actions_section(content_layout)
        self._add_autosave_section(content_layout)
        self._add_theme_section(content_layout)
        self._add_render_section(content_layout)
        self._add_view_section(content_layout)
        self._add_layout_section(content_layout)
        self._add_ruler_style_section(content_layout)
        self._add_ruler_angle_section(content_layout)
        self._add_pen_stabilization_section(content_layout)
        self._add_pressure_smoothing_section(content_layout)
        self._add_palm_rejection_section(content_layout)
        self._add_stroke_recognition_section(content_layout)
        self._add_background_section(content_layout)
        self._add_eraser_section(content_layout)
        self._add_zoom_section(content_layout)

    def _add_section_title(self, layout: QVBoxLayout, text: str) -> None:
        label = QLabel(text)
        label.setProperty("sectionTitle", True)
        layout.addWidget(label)

    def _add_notebook_actions_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Notebook Actions")
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)

        new_btn = self._chip("New")
        new_btn.clicked.connect(self.new_notebook_requested.emit)
        grid.addWidget(new_btn, 0, 0)

        open_btn = self._chip("Open")
        open_btn.clicked.connect(self.open_notebook_requested.emit)
        grid.addWidget(open_btn, 0, 1)

        save_btn = self._chip("Save")
        save_btn.clicked.connect(self.save_notebook_requested.emit)
        grid.addWidget(save_btn, 1, 0)

        save_as_btn = self._chip("Save As")
        save_as_btn.clicked.connect(self.save_as_notebook_requested.emit)
        grid.addWidget(save_as_btn, 1, 1)

        root.addLayout(grid)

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

    def _add_view_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "View Update Mode")
        row = QHBoxLayout()
        row.setSpacing(6)
        group = QButtonGroup(self)
        group.setExclusive(True)

        self._balanced_btn = self._chip("Balanced")
        self._balanced_btn.setCheckable(True)
        self._balanced_btn.clicked.connect(lambda: self.full_redraw_toggled.emit(False))
        group.addButton(self._balanced_btn)
        row.addWidget(self._balanced_btn)

        self._full_redraw_btn = self._chip("Full Redraw")
        self._full_redraw_btn.setCheckable(True)
        self._full_redraw_btn.clicked.connect(
            lambda: self.full_redraw_toggled.emit(True)
        )
        group.addButton(self._full_redraw_btn)
        row.addWidget(self._full_redraw_btn)

        row.addStretch()
        root.addLayout(row)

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

    def _add_ruler_style_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Ruler Overlay")
        row = QHBoxLayout()
        row.setSpacing(6)
        group = QButtonGroup(self)
        group.setExclusive(True)

        for label, style in [
            ("Off", RulerStyle.OFF),
            ("Flat", RulerStyle.FLAT),
            ("Protractor", RulerStyle.PROTRACTOR),
            ("Triangle", RulerStyle.TRIANGLE),
        ]:
            button = self._chip(label)
            button.setCheckable(True)
            button.clicked.connect(
                lambda checked, s=style: self.ruler_style_changed.emit(s)
            )
            group.addButton(button)
            row.addWidget(button)
            self._ruler_style_buttons[style] = button

        row.addStretch()
        root.addLayout(row)

    def _add_ruler_angle_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Ruler Angle")
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)
        group = QButtonGroup(self)
        group.setExclusive(True)

        for idx, angle in enumerate(
            (
                0.0,
                15.0,
                30.0,
                45.0,
                60.0,
                75.0,
                90.0,
                105.0,
                120.0,
                135.0,
                150.0,
                165.0,
                180.0,
            )
        ):
            label = f"{int(angle)}°"
            button = self._chip(label)
            button.setCheckable(True)
            button.clicked.connect(
                lambda checked, a=angle: self.ruler_angle_changed.emit(a)
            )
            group.addButton(button)
            grid.addWidget(button, idx // 4, idx % 4)
            self._ruler_angle_buttons[angle] = button
        root.addLayout(grid)

    def _add_background_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Background")
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)
        group = QButtonGroup(self)
        group.setExclusive(True)

        backgrounds = [
            ("Dot Grid", BackgroundStyle.DOT_GRID),
            ("Squares", BackgroundStyle.GRID),
            ("Lines", BackgroundStyle.LINED),
            ("Cornell", BackgroundStyle.CORNELL),
            ("Grid", BackgroundStyle.SQUARES),
            ("Music Lines", BackgroundStyle.MUSIC_LINES),
            ("Blank", BackgroundStyle.BLANK),
            ("Custom", BackgroundStyle.CUSTOM),
        ]
        for idx, (label, style) in enumerate(backgrounds):
            button = self._chip(label)
            button.setCheckable(True)
            button.clicked.connect(
                lambda checked, s=style: self._on_background_clicked(s)
            )
            group.addButton(button)
            grid.addWidget(button, idx // 3, idx % 3)
            self._background_buttons[style] = button

        root.addLayout(grid)

    def _add_pen_style_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Pen Style")
        row = QHBoxLayout()
        row.setSpacing(6)
        group = QButtonGroup(self)
        group.setExclusive(True)

        for label, style in [
            ("Solid", "solid"),
            ("Dashed", "dashed"),
            ("Dotted", "dotted"),
        ]:
            button = self._chip(label)
            button.setCheckable(True)
            button.clicked.connect(
                lambda checked, s=style: self.pen_style_changed.emit(s)
            )
            group.addButton(button)
            row.addWidget(button)
            self._pen_style_buttons[style] = button

        row.addStretch()
        root.addLayout(row)

    def _add_select_style_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Selection Mode")
        row = QHBoxLayout()
        row.setSpacing(6)
        group = QButtonGroup(self)
        group.setExclusive(True)

        for label, style in [
            ("Lasso", "lasso"),
            ("Rect", "rectangle"),
            ("Ellipse", "ellipse"),
        ]:
            button = self._chip(label)
            button.setCheckable(True)
            button.clicked.connect(
                lambda checked, s=style: self.select_style_changed.emit(s)
            )
            group.addButton(button)
            row.addWidget(button)
            self._select_style_buttons[style] = button

        row.addStretch()
        root.addLayout(row)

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

    def _add_eraser_section(self, root: QVBoxLayout) -> None:
        self._add_section_title(root, "Eraser Size")
        row = QHBoxLayout()
        row.setSpacing(6)
        group = QButtonGroup(self)
        group.setExclusive(True)

        for label, radius in [("Small", 8.0), ("Medium", 12.0), ("Large", 20.0)]:
            button = self._chip(label)
            button.setCheckable(True)
            button.clicked.connect(
                lambda checked, r=radius: self.eraser_radius_changed.emit(r)
            )
            group.addButton(button)
            row.addWidget(button)
            self._eraser_buttons[radius] = button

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

    def _chip(self, text: str) -> QPushButton:
        button = QPushButton(text)
        button.setProperty("chip", True)
        button.setMinimumHeight(30)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        return button

    def _toggle_chip(self, text: str) -> QPushButton:
        button = self._chip(text)
        button.setCheckable(True)
        return button

    def _on_background_clicked(self, style: BackgroundStyle) -> None:
        if style == BackgroundStyle.CUSTOM:
            self.custom_background_requested.emit()
            return
        self.background_style_changed.emit(style)

    def open_at(self, anchor_pos: QPoint) -> None:
        parent = self.parentWidget()
        max_width = 380
        max_height = 620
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

        x = anchor_pos.x() - self.width()
        y = anchor_pos.y() + 8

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

        end_pos = QPoint(x, y)
        start_pos = QPoint(x, y - 8 if y >= 8 else y)

        self.move(start_pos)
        scrollbar = self._scroll_area.verticalScrollBar()
        if scrollbar is not None:
            scrollbar.setValue(0)
        self._opacity_effect.setOpacity(0.0)
        self.show()

        self._fade_anim.stop()
        self._fade_anim.setDuration(130)
        self._fade_anim.setStartValue(0.0)
        self._fade_anim.setEndValue(1.0)
        self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._slide_anim.stop()
        self._slide_anim.setDuration(150)
        self._slide_anim.setStartValue(start_pos)
        self._slide_anim.setEndValue(end_pos)
        self._slide_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._fade_anim.start()
        self._slide_anim.start()

    def set_autosave_interval(self, interval_ms: int) -> None:
        button = self._autosave_buttons.get(interval_ms)
        if button is not None:
            blocker = QSignalBlocker(button)
            button.setChecked(True)
            del blocker

    def set_theme_mode(self, mode: str) -> None:
        button = self._theme_mode_buttons.get(mode)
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

    def set_full_redraw(self, enabled: bool) -> None:
        blocker_balanced = QSignalBlocker(self._balanced_btn)
        blocker_full = QSignalBlocker(self._full_redraw_btn)
        if enabled:
            self._full_redraw_btn.setChecked(True)
        else:
            self._balanced_btn.setChecked(True)
        del blocker_balanced
        del blocker_full

    def set_page_layout(self, layout: PageLayout) -> None:
        button = self._layout_buttons.get(layout)
        if button is not None:
            blocker = QSignalBlocker(button)
            button.setChecked(True)
            del blocker

    def set_background_style(self, style: BackgroundStyle) -> None:
        button = self._background_buttons.get(style)
        if button is not None:
            blocker = QSignalBlocker(button)
            button.setChecked(True)
            del blocker

    def set_eraser_radius(self, radius: float) -> None:
        values = sorted(
            self._eraser_buttons.keys(), key=lambda value: abs(value - radius)
        )
        if values:
            button = self._eraser_buttons[values[0]]
            blocker = QSignalBlocker(button)
            button.setChecked(True)
            del blocker

    def set_pen_style(self, style: str) -> None:
        button = self._pen_style_buttons.get(style)
        if button is not None:
            blocker = QSignalBlocker(button)
            button.setChecked(True)
            del blocker

    def set_select_style(self, style: str) -> None:
        button = self._select_style_buttons.get(style)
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

    def set_ignore_touch_while_pen_active(self, enabled: bool) -> None:
        blocker = QSignalBlocker(self._ignore_touch_while_pen_active_btn)
        self._ignore_touch_while_pen_active_btn.setChecked(enabled)
        del blocker

    def set_ruler_style(self, style: RulerStyle) -> None:
        button = self._ruler_style_buttons.get(style)
        if button is not None:
            blocker = QSignalBlocker(button)
            button.setChecked(True)
            del blocker

    def set_ruler_angle(self, angle_deg: float) -> None:
        values = sorted(
            self._ruler_angle_buttons.keys(), key=lambda value: abs(value - angle_deg)
        )
        if values:
            button = self._ruler_angle_buttons[values[0]]
            blocker = QSignalBlocker(button)
            button.setChecked(True)
            del blocker
