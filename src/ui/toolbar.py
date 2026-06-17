"""Toolbar widget — tool selection, text formatting, backgrounds, settings."""

from __future__ import annotations

import os

from PyQt6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, QSignalBlocker, pyqtSignal, QTimer
from PyQt6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import (
    QListView,
    QButtonGroup,
    QColorDialog,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QToolButton,
    QToolTip,
    QMenu,
    QStyle,
    QStyleOptionComboBox,
    QStyleOptionToolButton,
    QWidget,
)

from ..core.rounded_menu import RoundedMenu
from ..core.tools import ToolType
from ..model.page import BackgroundStyle, RulerStyle


def _color_icon(color: str, size: int = 20) -> QIcon:
    pix = QPixmap(size, size)
    pix.fill(QColor(color))
    return QIcon(pix)


def _tool_icon(kind: ToolType, size: int = 24, *, dark: bool = False) -> QIcon:
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    if dark:
        ink_primary = QColor("#e8e5dc")
        ink_accent = QColor("#d97757")
        text_ink = QColor("#f3efe7")
        eraser_edge = QColor("#8f8d83")
        eraser_fill = QColor("#bdbbb0")
        eraser_band = QColor("#8f8d83")
    else:
        ink_primary = QColor("#3d3929")
        ink_accent = QColor("#c96442")
        text_ink = QColor("#23211d")
        eraser_edge = QColor("#857f74")
        eraser_fill = QColor("#f1ede2")
        eraser_band = QColor("#d8d3c6")

    if kind == ToolType.PEN:
        painter.setPen(
            QPen(ink_primary, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        )
        painter.drawLine(5, 19, 19, 5)
        painter.setPen(QPen(ink_accent, 2.0))
        painter.drawLine(6, 18, 18, 6)
    elif kind == ToolType.HIGHLIGHTER:
        painter.setPen(QPen(QColor("#92400e"), 2.0))
        painter.setBrush(QColor("#facc15"))
        painter.drawRoundedRect(5, 7, 14, 10, 2, 2)
        painter.setPen(QPen(QColor("#f59e0b"), 2.0))
        painter.drawLine(5, 17, 19, 17)
    elif kind == ToolType.ERASER:
        painter.setPen(QPen(eraser_edge, 1.6))
        painter.setBrush(eraser_fill)
        painter.drawRoundedRect(6, 8, 12, 10, 3, 3)
        painter.setBrush(eraser_band)
        painter.drawRect(12, 8, 6, 10)
    elif kind == ToolType.SELECT:
        painter.setPen(QPen(ink_accent, 1.6, Qt.PenStyle.DashLine))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(5, 5, 14, 14)
    elif kind == ToolType.TEXT:
        painter.setPen(QPen(text_ink, 2.2))
        path = QPainterPath()
        path.moveTo(6, 7)
        path.lineTo(18, 7)
        path.moveTo(12, 7)
        path.lineTo(12, 19)
        painter.drawPath(path)
    elif kind == ToolType.RULER:
        painter.setPen(QPen(ink_primary, 1.8))
        painter.drawRect(4, 8, 16, 8)
        # Tick marks
        for i in range(5):
            x = 6 + i * 3
            painter.drawLine(x, 8, x, 11)

    painter.end()
    return QIcon(pix)


def _configure_toolbar_combo_popup_view(view: QListView) -> None:
    """Remove native frame layers so popup styling is owned by QSS."""
    view.setFrameShape(QFrame.Shape.NoFrame)
    view.setLineWidth(0)
    view.setMidLineWidth(0)
    view.setContentsMargins(0, 0, 0, 0)
    view.setViewportMargins(0, 0, 0, 0)


def _configure_toolbar_combo_popup_container(combo: QComboBox) -> None:
    view = combo.view()
    if not isinstance(view, QListView):
        return

    popup_container = view.window()
    if not isinstance(popup_container, QWidget):
        return

    class_name = popup_container.metaObject().className()
    is_combo_private_container = class_name == "QComboBoxPrivateContainer"
    has_popup_flag = bool(popup_container.windowFlags() & Qt.WindowType.Popup)
    if not is_combo_private_container and not has_popup_flag:
        return

    if isinstance(popup_container, QFrame):
        popup_container.setFrameShape(QFrame.Shape.NoFrame)
        popup_container.setLineWidth(0)
        popup_container.setMidLineWidth(0)
    popup_container.setContentsMargins(0, 0, 0, 0)
    # Window flags and WA_TranslucentBackground must be set BEFORE the native
    # window is created (i.e. in _pre_configure_popup_container, pre-show).
    # Calling setWindowFlags on an already-shown popup triggers X11 window
    # recreation which resets WA_TranslucentBackground — so we intentionally do
    # NOT touch flags or attributes here.


class _ChevronComboBox(QComboBox):
    """Combo box with a reliable, theme-controlled chevron."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._chevron_color = QColor("#83827d")
        # Qt creates QComboBoxPrivateContainer at construction time; schedule
        # WA_TranslucentBackground setup for the next event-loop tick so the
        # native window has not yet been created and the attribute takes effect.
        from PyQt6.QtCore import QTimer
        QTimer.singleShot(0, self._pre_configure_popup_container)

    def _pre_configure_popup_container(self) -> None:
        for child in self.children():
            cls = getattr(child, "metaObject", lambda: None)()
            if cls is not None and cls.className() == "QComboBoxPrivateContainer":
                child.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
                child.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
                child.setWindowFlags(
                    child.windowFlags()
                    | Qt.WindowType.NoDropShadowWindowHint
                    | Qt.WindowType.FramelessWindowHint
                )
                child.setStyleSheet(
                    "background: transparent; border: none; padding: 0px; margin: 0px;"
                )
                break

    def set_chevron_color(self, color: str) -> None:
        new_color = QColor(color)
        if not new_color.isValid() or new_color == self._chevron_color:
            return
        self._chevron_color = new_color
        self.update()

    def showPopup(self) -> None:
        view = self.view()
        if isinstance(view, QListView):
            _configure_toolbar_combo_popup_view(view)
        # Pre-configure container if it already exists (second+ open).
        # This must run before super().showPopup() so flags are in place when
        # Qt shows the native window for the first time this session.
        self._pre_configure_popup_container()
        super().showPopup()
        view = self.view()
        if isinstance(view, QListView):
            _configure_toolbar_combo_popup_view(view)
        _configure_toolbar_combo_popup_container(self)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        arrow_rect = self.style().subControlRect(
            QStyle.ComplexControl.CC_ComboBox,
            option,
            QStyle.SubControl.SC_ComboBoxArrow,
            self,
        )
        if not arrow_rect.isValid() or arrow_rect.width() <= 0:
            return

        center = arrow_rect.center()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(
            self._chevron_color,
            1.8,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
        painter.setPen(pen)
        size = 4
        painter.drawLine(center.x() - size, center.y() - 2, center.x(), center.y() + 2)
        painter.drawLine(center.x(), center.y() + 2, center.x() + size, center.y() - 2)
        painter.end()


class _MenuChevronToolButton(QToolButton):
    """Tool button with a theme-controlled menu chevron."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._chevron_color = QColor("#83827d")

    def set_chevron_color(self, color: str) -> None:
        new_color = QColor(color)
        if not new_color.isValid() or new_color == self._chevron_color:
            return
        self._chevron_color = new_color
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self.menu() is None or not bool(self.property("hasDropMenu")):
            return

        is_instant = self.popupMode() == QToolButton.ToolButtonPopupMode.InstantPopup
        if (
            not is_instant
            and self.popupMode() != QToolButton.ToolButtonPopupMode.MenuButtonPopup
        ):
            return

        option = QStyleOptionToolButton()
        self.initStyleOption(option)
        menu_rect = self.style().subControlRect(
            QStyle.ComplexControl.CC_ToolButton,
            option,
            QStyle.SubControl.SC_ToolButtonMenu,
            self,
        )

        if not menu_rect.isValid() or menu_rect.width() <= 0:
            menu_rect = self.rect().adjusted(self.width() - 16, 0, 0, 0)

        center = menu_rect.center()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(
            self._chevron_color,
            1.8,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
        painter.setPen(pen)
        size = 3
        painter.drawLine(center.x() - size, center.y() - 1, center.x(), center.y() + 2)
        painter.drawLine(center.x(), center.y() + 2, center.x() + size, center.y() - 1)
        painter.end()


class _SaveStatusIndicator(QWidget):
    """A small, translucent dot that flags whether changes are unsaved.

    Warm red while there are unsaved edits, soft green once everything is on
    disk — sits beside the settings button so the status is glanceable.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(18, 36)
        self._unsaved = False
        self.setToolTip("All changes saved")

    def set_unsaved(self, unsaved: bool) -> None:
        if self._unsaved == unsaved:
            return
        self._unsaved = unsaved
        self.setToolTip("Unsaved changes" if unsaved else "All changes saved")
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self._unsaved:
            color = QColor("#d97757")  # warm red, clearly visible
            color.setAlpha(205)
        else:
            color = QColor("#7faa7f")  # muted green, intentionally faint
            color.setAlpha(95)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        size = 10
        x = (self.width() - size) / 2.0
        y = (self.height() - size) / 2.0
        painter.drawRoundedRect(QRectF(x, y, size, size), 2.5, 2.5)
        painter.end()


class ToolBar(QWidget):
    tool_changed = pyqtSignal(ToolType)
    color_changed = pyqtSignal(str)
    width_changed = pyqtSignal(float)
    pen_style_changed = pyqtSignal(str)
    select_style_changed = pyqtSignal(str)
    undo_requested = pyqtSignal()
    redo_requested = pyqtSignal()

    text_style_changed = pyqtSignal(bool, bool, bool)
    text_color_requested = pyqtSignal()
    text_size_changed = pyqtSignal(int)

    ruler_style_changed = pyqtSignal(RulerStyle)
    background_style_changed = pyqtSignal(BackgroundStyle)
    custom_background_requested = pyqtSignal()
    image_insert_requested = pyqtSignal()
    pdf_insert_requested = pyqtSignal()
    settings_requested = pyqtSignal()

    PRESET_COLORS = [
        "#000000",
        "#ffffff",
        "#ff0000",
        "#0066ff",
        "#00aa44",
        "#ff8800",
        "#9933cc",
        "#ffdd00",
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self._current_color = "#000000"
        self._current_width = 2.5
        self._active_tool = ToolType.PEN
        self._icons_dark = False
        self._pen_style = "solid"
        self._select_style = "lasso"
        self._tool_buttons: dict[ToolType, QToolButton] = {}
        self._menu_tool_buttons: list[_MenuChevronToolButton] = []
        self._pen_style_actions: dict[str, QAction] = {}
        self._select_style_actions: dict[str, QAction] = {}
        self._text_size = 14
        self._text_size_actions: dict[int, QAction] = {}
        self._spell_check_enabled = False
        self._spell_language = "en"
        self._combo_popup_theme = {
            "background": "#fdfcf8",
            "border": "#dad9d4",
            "text": "#3d3929",
            "hover": "#f1ede2",
            "selected": "#f5ddd0",
        }
        self.scene = None  # Set by the canvas when connecting
        self._current_ruler_style = RulerStyle.FLAT
        self._build_ui()

    def _build_ui(self) -> None:
        self.setObjectName("topToolbar")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(8)

        self._tool_group = QButtonGroup(self)
        self._tool_group.setExclusive(True)
        self._color_group = QButtonGroup(self)
        self._color_group.setExclusive(True)

        tool_defs = [
            (ToolType.PEN, "Pen", "Ctrl+Shift+1"),
            (ToolType.HIGHLIGHTER, "Highlighter", "Ctrl+Shift+2"),
            (ToolType.ERASER, "Eraser", "Ctrl+Shift+3"),
            (ToolType.SELECT, "Select", "Ctrl+Shift+4"),
            (ToolType.TEXT, "Text", "Ctrl+Shift+5"),
        ]
        tools_group = self._create_group(layout)

        for ttype, tooltip, shortcut in tool_defs:
            button_cls = (
                _MenuChevronToolButton
                if ttype in {ToolType.PEN, ToolType.SELECT, ToolType.TEXT}
                else QToolButton
            )
            btn = button_cls()
            btn.setIcon(_tool_icon(ttype, dark=self._icons_dark))
            btn.setIconSize(QSize(22, 22))
            btn.setToolTip(f"{tooltip} tool ({shortcut})")
            btn.setCheckable(True)
            if ttype in {ToolType.PEN, ToolType.SELECT, ToolType.TEXT}:
                btn.setFixedSize(46, 38)
            else:
                btn.setFixedSize(38, 38)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("tool_type", ttype)
            btn.setProperty("isToolButton", True)
            btn.setProperty("toolActive", False)
            if ttype == ToolType.PEN:
                btn.setObjectName("toolButtonPen")
            elif ttype == ToolType.SELECT:
                btn.setObjectName("toolButtonSelect")
            self._tool_group.addButton(btn)
            tools_group.addWidget(btn)
            self._tool_buttons[ttype] = btn

            if ttype == ToolType.PEN:
                self._attach_pen_style_menu(btn)
            elif ttype == ToolType.SELECT:
                self._attach_select_style_menu(btn)
            elif ttype == ToolType.TEXT:
                self._attach_text_size_menu(btn)

            if ttype == ToolType.PEN:
                btn.setChecked(True)

        self._tool_group.buttonClicked.connect(self._on_tool_clicked)

        colors_group = self._create_group(layout)

        for color in self.PRESET_COLORS:
            btn = QToolButton()
            btn.setFixedSize(30, 30)
            btn.setIcon(_color_icon(color))
            btn.setIconSize(QSize(20, 20))
            btn.setToolTip(color)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("chipColor", True)
            btn.setProperty("colorValue", color)
            btn.clicked.connect(lambda checked, c=color: self._set_color(c))
            self._color_group.addButton(btn)
            colors_group.addWidget(btn)
            if color == self._current_color:
                btn.setChecked(True)

        self._custom_color_btn = QPushButton("…")
        self._custom_color_btn.setFixedSize(30, 30)
        self._custom_color_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._custom_color_btn.clicked.connect(self._pick_custom_color)
        colors_group.addWidget(self._custom_color_btn)

        stroke_group = self._create_group(layout)
        # Store reference to stroke group container widget
        self._stroke_group_widget = stroke_group.parent()

        stroke_group.addWidget(QLabel("Width"))
        self._width_slider = QSlider(Qt.Orientation.Horizontal)
        self._width_slider.setRange(1, 30)
        self._width_slider.setValue(int(self._current_width * 2))
        self._width_slider.setFixedWidth(110)
        self._width_slider.valueChanged.connect(self._on_width_changed)
        stroke_group.addWidget(self._width_slider)
        self._width_label = QLabel(f"{self._current_width:.1f}")
        self._width_label.setFixedWidth(34)
        stroke_group.addWidget(self._width_label)

        text_group = self._create_group(layout)
        # Store reference to the text group container widget
        self._text_group_widget = text_group.parent()

        self._bold_btn = QToolButton()
        self._bold_btn.setText("B")
        self._bold_btn.setCheckable(True)
        self._bold_btn.setToolTip("Bold")
        self._bold_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._bold_btn.clicked.connect(self._emit_text_style)
        text_group.addWidget(self._bold_btn)

        self._italic_btn = QToolButton()
        self._italic_btn.setText("I")
        self._italic_btn.setCheckable(True)
        self._italic_btn.setToolTip("Italic")
        self._italic_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._italic_btn.clicked.connect(self._emit_text_style)
        text_group.addWidget(self._italic_btn)

        self._underline_btn = QToolButton()
        self._underline_btn.setText("U")
        self._underline_btn.setCheckable(True)
        self._underline_btn.setToolTip("Underline")
        self._underline_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._underline_btn.clicked.connect(self._emit_text_style)
        text_group.addWidget(self._underline_btn)

        self._text_color_btn = QToolButton()
        self._text_color_btn.setText("A")
        self._text_color_btn.setToolTip("Text color")
        self._text_color_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._text_color_btn.clicked.connect(self.text_color_requested.emit)
        text_group.addWidget(self._text_color_btn)

        # Spell-check controls (separator + toggle + language dropdown)
        spell_group = self._create_group(layout)
        # Store reference to the spell group container widget
        self._spell_group_widget = spell_group.parent()

        self._spell_check_btn = QToolButton()
        self._spell_check_btn.setText("ABC✓")
        self._spell_check_btn.setCheckable(True)
        self._spell_check_btn.setFixedWidth(50)
        self._spell_check_btn.setToolTip("Enable/disable spell-checking")
        self._spell_check_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._spell_check_btn.clicked.connect(self._on_spell_check_toggled)
        spell_group.addWidget(self._spell_check_btn)

        self._spell_language_combo = _ChevronComboBox()
        self._spell_language_combo.setObjectName("spellLanguageCombo")
        spell_view = QListView()
        self._spell_language_combo.setView(spell_view)
        _configure_toolbar_combo_popup_view(spell_view)
        spell_view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._apply_combo_popup_theme_to_view(spell_view)

        self._spell_language_combo.addItem("EN", "en")
        self._spell_language_combo.addItem("DE", "de")
        self._spell_language_combo.addItem("FR", "fr")
        self._spell_language_combo.setCurrentIndex(0)  # Default to English
        self._spell_language_combo.setMinimumContentsLength(2)
        self._spell_language_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._spell_language_combo.setMinimumWidth(62)
        self._spell_language_combo.setToolTip("Spell-check language")
        self._spell_language_combo.currentIndexChanged.connect(
            self._on_spell_language_changed
        )
        spell_group.addWidget(self._spell_language_combo)

        page_group = self._create_group(layout)

        self._background_combo = _ChevronComboBox()
        self._background_combo.setObjectName("backgroundCombo")
        bg_view = QListView()
        self._background_combo.setView(bg_view)
        _configure_toolbar_combo_popup_view(bg_view)
        bg_view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._apply_combo_popup_theme_to_view(bg_view)

        self._background_combo.addItem("Dot Grid", BackgroundStyle.DOT_GRID)
        self._background_combo.addItem("Squares", BackgroundStyle.GRID)
        self._background_combo.addItem("Grid", BackgroundStyle.SQUARES)
        self._background_combo.addItem("Lines", BackgroundStyle.LINED)
        self._background_combo.addItem("Cornell", BackgroundStyle.CORNELL)
        self._background_combo.addItem("Music Lines", BackgroundStyle.MUSIC_LINES)
        self._background_combo.addItem("Blank", BackgroundStyle.BLANK)
        self._background_combo.addItem("Custom", BackgroundStyle.CUSTOM)
        self._background_combo.currentIndexChanged.connect(self._on_background_changed)
        page_group.addWidget(self._background_combo)

        self._insert_image_btn = QToolButton()
        self._insert_image_btn.setText("Img")
        self._insert_image_btn.setToolTip("Insert image")
        self._insert_image_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._insert_image_btn.clicked.connect(self.image_insert_requested.emit)
        page_group.addWidget(self._insert_image_btn)

        self._insert_pdf_btn = QToolButton()
        self._insert_pdf_btn.setText("PDF")
        self._insert_pdf_btn.setToolTip("Insert PDF")
        self._insert_pdf_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._insert_pdf_btn.clicked.connect(self.pdf_insert_requested.emit)
        page_group.addWidget(self._insert_pdf_btn)

        undo_btn = QToolButton()
        undo_btn.setText("↶")
        undo_btn.setToolTip("Undo (Ctrl+Z)")
        undo_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        undo_btn.clicked.connect(self.undo_requested.emit)
        page_group.addWidget(undo_btn)

        redo_btn = QToolButton()
        redo_btn.setText("↷")
        redo_btn.setToolTip("Redo (Ctrl+Shift+Z)")
        redo_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        redo_btn.clicked.connect(self.redo_requested.emit)
        page_group.addWidget(redo_btn)

        self._ruler_style_btn = _MenuChevronToolButton()
        self._ruler_style_btn.setIcon(_tool_icon(ToolType.RULER, dark=self._icons_dark))
        self._ruler_style_btn.setIconSize(QSize(22, 22))
        self._ruler_style_btn.setFixedSize(46, 38)
        self._ruler_style_btn.setToolTip("Ruler Style")
        self._ruler_style_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._ruler_style_btn.setPopupMode(
            QToolButton.ToolButtonPopupMode.MenuButtonPopup
        )
        self._ruler_style_btn.setCheckable(True)
        self._ruler_style_btn.setProperty("hasDropMenu", "true")
        self._ruler_style_btn.setProperty("isToolButton", True)
        self._ruler_style_btn.setProperty("toolActive", False)
        self._ruler_style_btn.clicked.connect(self._on_ruler_btn_clicked)
        self._menu_tool_buttons.append(self._ruler_style_btn)
        page_group.addWidget(self._ruler_style_btn)

        self._ruler_style_actions: dict[RulerStyle, QAction] = {}
        ruler_menu = RoundedMenu(self._ruler_style_btn)
        ruler_group = QActionGroup(ruler_menu)
        ruler_group.setExclusive(True)

        for label, style in [
            ("Flat", RulerStyle.FLAT),
            ("Protractor", RulerStyle.PROTRACTOR),
            ("Triangle", RulerStyle.TRIANGLE),
        ]:
            action = QAction(label, ruler_menu)
            action.setCheckable(True)
            action.triggered.connect(
                lambda checked, s=style: self._on_ruler_style_menu_triggered(s)
            )
            if style == RulerStyle.FLAT:
                action.setChecked(True)
            ruler_group.addAction(action)
            ruler_menu.addAction(action)
            self._ruler_style_actions[style] = action

        self._ruler_style_btn.setMenu(ruler_menu)

        layout.addStretch()

        self._zoom_label = QLabel("100%")
        self._zoom_label.setObjectName("zoomLabel")
        self._zoom_label.setFixedWidth(56)
        self._zoom_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        layout.addWidget(self._zoom_label)

        self._save_indicator = _SaveStatusIndicator()
        layout.addWidget(self._save_indicator)

        self._settings_btn = QToolButton()
        self._settings_btn.setText("☰")
        self._settings_btn.setToolTip("Settings")
        self._settings_btn.setObjectName("settingsBtn")
        self._settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._settings_btn.clicked.connect(self.settings_requested.emit)
        self._settings_btn.setFixedSize(36, 36)
        layout.addWidget(self._settings_btn)
        self.sync_active_tool(self._active_tool)

    def _apply_combo_popup_theme_to_view(self, view: QListView) -> None:
        background = self._combo_popup_theme["background"]
        border = self._combo_popup_theme["border"]
        text = self._combo_popup_theme["text"]
        hover = self._combo_popup_theme["hover"]
        selected = self._combo_popup_theme["selected"]
        view.setProperty("toolbarPopupBackground", background)

        view.setStyleSheet(
            f"""
            QListView {{
                border: 1px solid {border};
                border-radius: 10px;
                background: {background};
                color: {text};
                selection-background-color: {selected};
                selection-color: {text};
                padding: 6px;
                outline: none;
            }}
            QListView::viewport {{
                background: {background};
                border: none;
            }}
            QListView::item {{
                padding: 6px 10px;
                margin: 1px 0px;
                border-radius: 7px;
                color: {text};
                background: transparent;
            }}
            QListView::item:hover {{
                background: {hover};
                color: {text};
            }}
            QListView::item:selected {{
                background: {selected};
                color: {text};
            }}
            """
        )

    def set_combo_popup_theme(
        self,
        *,
        background: str,
        border: str,
        text: str,
        hover: str,
        selected: str,
    ) -> None:
        self._combo_popup_theme = {
            "background": background,
            "border": border,
            "text": text,
            "hover": hover,
            "selected": selected,
        }

        for combo in (self._spell_language_combo, self._background_combo):
            view = combo.view()
            if isinstance(view, QListView):
                self._apply_combo_popup_theme_to_view(view)

    def _on_ruler_btn_clicked(self, checked: bool) -> None:
        style = self._current_ruler_style if checked else RulerStyle.OFF
        self._set_tool_button_active(self._ruler_style_btn, checked)
        self.ruler_style_changed.emit(style)

    def _on_ruler_style_menu_triggered(self, style: RulerStyle) -> None:
        if style == RulerStyle.OFF:
            # This shouldn't happen with the new menu, but for safety:
            self._ruler_style_btn.setChecked(False)
            self._on_ruler_btn_clicked(False)
            return

        self._current_ruler_style = style
        self._ruler_style_btn.setChecked(True)
        self._set_tool_button_active(self._ruler_style_btn, True)
        self._sync_ruler_style_menu_checked(style)
        self.ruler_style_changed.emit(style)

    def set_ruler_style(self, style: RulerStyle) -> None:
        is_on = style != RulerStyle.OFF
        if is_on:
            self._current_ruler_style = style

        self._ruler_style_btn.blockSignals(True)
        self._ruler_style_btn.setChecked(is_on)
        self._ruler_style_btn.blockSignals(False)

        self._set_tool_button_active(self._ruler_style_btn, is_on)
        self._sync_ruler_style_menu_checked(self._current_ruler_style)

    def _sync_ruler_style_menu_checked(self, current_style: RulerStyle) -> None:
        for style, action in self._ruler_style_actions.items():
            blocker = QSignalBlocker(action)
            action.setChecked(style == current_style)
            del blocker

    def _create_group(self, root_layout: QHBoxLayout) -> QHBoxLayout:
        group = QWidget(self)
        group.setObjectName("toolbarGroup")
        group_layout = QHBoxLayout(group)
        group_layout.setContentsMargins(10, 6, 10, 6)
        group_layout.setSpacing(6)
        root_layout.addWidget(group)
        return group_layout

    def _on_tool_clicked(self, btn: QToolButton) -> None:
        ttype = btn.property("tool_type")
        if ttype is not None:
            self.sync_active_tool(ttype)
            # Release the button's grab/hover *before* emitting, so the cursor
            # the view applies in response lands while the canvas — not this
            # button — owns the stylus.
            self._release_pen_hover(btn)
            self.tool_changed.emit(ttype)

    def _release_pen_hover(self, btn: QToolButton) -> None:
        # A pen tap on a toolbar button doesn't deliver the mouse-leave a
        # trackpad would, so the button keeps the implicit pointer grab it
        # took on press: its tooltip stays floating and stylus-hover events
        # over the canvas are routed here instead of to the view, so the
        # canvas never gets the tabletEvent that would show the new tool
        # cursor — until the next pen press forces a fresh grab. Drop the
        # grab and hover state so the canvas reclaims the stylus at once.
        QToolTip.hideText()
        btn.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, False)
        # Send a synthetic Leave event to cancel Qt's internal tooltip wake-up
        # timer. Without this the timer can fire ~700 ms after hover-enter and
        # show the tooltip after the click even though hideText() was already
        # called — a Leave event is the standard way Qt cancels that timer.
        from PyQt6.QtCore import QEvent
        from PyQt6.QtWidgets import QApplication as _QApp
        _QApp.sendEvent(btn, QEvent(QEvent.Type.Leave))
        if os.environ.get("CURSOR_DEBUG"):
            grabber = QWidget.mouseGrabber()
            print(
                f"[cursor] release_pen_hover: grabber="
                f"{type(grabber).__name__ if grabber else None} is_btn={grabber is btn}",
                flush=True,
            )
        # releaseMouse() is a no-op unless btn actually holds the grab, so this
        # is safe even when the grab landed elsewhere.
        btn.releaseMouse()
        btn.setDown(False)

    def sync_active_tool(self, tool: ToolType) -> None:
        self._active_tool = tool
        for tool_type, button in self._tool_buttons.items():
            is_active = tool_type == tool
            if button.isChecked() != is_active:
                blocker = QSignalBlocker(button)
                button.setChecked(is_active)
                del blocker
            self._set_tool_button_active(button, is_active)

        self._update_text_control_visibility()

    def _set_tool_button_active(self, button: QToolButton, is_active: bool) -> None:
        if bool(button.property("toolActive")) == is_active:
            return
        button.setProperty("toolActive", is_active)
        style = button.style()
        style.unpolish(button)
        style.polish(button)
        button.update()

    def resizeEvent(self, a0) -> None:
        super().resizeEvent(a0)
        self._update_text_control_visibility()

    def _update_text_control_visibility(self) -> None:
        text_mode = self._active_tool == ToolType.TEXT

        # Hide entire stroke, text and spell group containers based on mode
        # This prevents empty placeholder boxes from appearing
        if hasattr(self, "_stroke_group_widget"):
            self._stroke_group_widget.setVisible(not text_mode)
        if hasattr(self, "_text_group_widget"):
            self._text_group_widget.setVisible(text_mode)
        if hasattr(self, "_spell_group_widget"):
            self._spell_group_widget.setVisible(text_mode)

        # Hide color and width controls when in text mode
        for button in self._color_group.buttons():
            button.setVisible(not text_mode)
        self._custom_color_btn.setVisible(not text_mode)
        for widget in [self._width_slider, self._width_label]:
            parent = widget.parent()
            if parent and hasattr(parent, "layout"):
                # Find the label "Width" in the same group
                layout = parent.layout()
                if layout:
                    for i in range(layout.count()):
                        item = layout.itemAt(i)
                        if item and item.widget():
                            w = item.widget()
                            if isinstance(w, QLabel) and w.text() == "Width":
                                w.setVisible(not text_mode)
            widget.setVisible(not text_mode)

        # Show text controls only in text mode (keep individual visibility logic for responsive behavior)
        self._bold_btn.setVisible(text_mode)
        self._italic_btn.setVisible(text_mode)
        self._underline_btn.setVisible(text_mode)
        self._text_color_btn.setVisible(text_mode)

        # Show spell-check controls only in text mode
        self._spell_check_btn.setVisible(text_mode)
        self._spell_language_combo.setVisible(text_mode)

    def set_tool_icon_theme(self, dark: bool) -> None:
        if self._icons_dark == dark and self._tool_buttons:
            return
        self._icons_dark = dark
        for tool_type, button in self._tool_buttons.items():
            button.setIcon(_tool_icon(tool_type, dark=dark))
        if hasattr(self, "_ruler_style_btn"):
            self._ruler_style_btn.setIcon(_tool_icon(ToolType.RULER, dark=dark))

    def _set_color(self, color: str) -> None:
        self._current_color = color
        for button in self._color_group.buttons():
            if button.property("colorValue") == color:
                blocker = QSignalBlocker(button)
                button.setChecked(True)
                del blocker
                break
        self.color_changed.emit(color)

    def set_current_color(self, color: str) -> None:
        self._current_color = color
        matched = False
        for button in self._color_group.buttons():
            is_match = button.property("colorValue") == color
            blocker = QSignalBlocker(button)
            button.setChecked(is_match)
            del blocker
            matched = matched or is_match
        if not matched:
            for button in self._color_group.buttons():
                blocker = QSignalBlocker(button)
                button.setChecked(False)
                del blocker

    def _pick_custom_color(self) -> None:
        color = QColorDialog.getColor(QColor(self._current_color), self)
        if color.isValid():
            self._set_color(color.name())

    def _on_width_changed(self, value: int) -> None:
        self._current_width = value / 2.0
        self._width_label.setText(f"{self._current_width:.1f}")
        self.width_changed.emit(self._current_width)

    def _attach_pen_style_menu(self, button: QToolButton) -> None:
        menu = RoundedMenu(button)
        group = QActionGroup(menu)
        group.setExclusive(True)

        for label, style in [
            ("Solid", "solid"),
            ("Dashed", "dashed"),
            ("Dotted", "dotted"),
        ]:
            action = QAction(label, menu)
            action.setCheckable(True)
            action.triggered.connect(
                lambda checked, s=style: self._set_pen_style_from_menu(s)
            )
            group.addAction(action)
            menu.addAction(action)
            self._pen_style_actions[style] = action

        button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        button.setMenu(menu)
        button.setProperty("hasDropMenu", "true")
        if (
            isinstance(button, _MenuChevronToolButton)
            and button not in self._menu_tool_buttons
        ):
            self._menu_tool_buttons.append(button)
        button.setToolTip("Pen tool")
        self._sync_pen_menu_checked()

    def _attach_select_style_menu(self, button: QToolButton) -> None:
        menu = RoundedMenu(button)
        group = QActionGroup(menu)
        group.setExclusive(True)

        for label, style in [
            ("Lasso", "lasso"),
            ("Rect", "rectangle"),
            ("Ellipse", "ellipse"),
        ]:
            action = QAction(label, menu)
            action.setCheckable(True)
            action.triggered.connect(
                lambda checked, s=style: self._set_select_style_from_menu(s)
            )
            group.addAction(action)
            menu.addAction(action)
            self._select_style_actions[style] = action

        button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        button.setMenu(menu)
        button.setProperty("hasDropMenu", "true")
        if (
            isinstance(button, _MenuChevronToolButton)
            and button not in self._menu_tool_buttons
        ):
            self._menu_tool_buttons.append(button)
        button.setToolTip("Select tool")
        self._sync_select_menu_checked()

    def _attach_text_size_menu(self, button: QToolButton) -> None:
        menu = RoundedMenu(button)
        group = QActionGroup(menu)
        group.setExclusive(True)

        for size in [10, 12, 14, 16, 20, 24, 32]:
            action = QAction(str(size), menu)
            action.setCheckable(True)
            action.triggered.connect(
                lambda checked, s=size: self._set_text_size_from_menu(s)
            )
            group.addAction(action)
            menu.addAction(action)
            self._text_size_actions[size] = action

        button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        button.setMenu(menu)
        button.setProperty("hasDropMenu", "true")
        if (
            isinstance(button, _MenuChevronToolButton)
            and button not in self._menu_tool_buttons
        ):
            self._menu_tool_buttons.append(button)
        button.setToolTip("Text tool")
        self._sync_text_size_menu_checked()

    def _set_pen_style_from_menu(self, style: str) -> None:
        if style not in self._pen_style_actions:
            return
        style_changed = style != self._pen_style
        if style_changed:
            self._pen_style = style
            self._sync_pen_menu_checked()
        if self._active_tool != ToolType.PEN:
            self.sync_active_tool(ToolType.PEN)
            self.tool_changed.emit(ToolType.PEN)
        if style_changed:
            self.pen_style_changed.emit(style)

    def _set_select_style_from_menu(self, style: str) -> None:
        if style not in self._select_style_actions:
            return
        style_changed = style != self._select_style
        if style_changed:
            self._select_style = style
            self._sync_select_menu_checked()
        if self._active_tool != ToolType.SELECT:
            self.sync_active_tool(ToolType.SELECT)
            self.tool_changed.emit(ToolType.SELECT)
        if style_changed:
            self.select_style_changed.emit(style)

    def _set_text_size_from_menu(self, size: int) -> None:
        if size not in self._text_size_actions:
            return
        if size != self._text_size:
            self._text_size = size
            self._sync_text_size_menu_checked()
        if self._active_tool != ToolType.TEXT:
            self.sync_active_tool(ToolType.TEXT)
            self.tool_changed.emit(ToolType.TEXT)
        self.text_size_changed.emit(size)

    def _sync_pen_menu_checked(self) -> None:
        for style, action in self._pen_style_actions.items():
            blocker = QSignalBlocker(action)
            action.setChecked(style == self._pen_style)
            del blocker

    def _sync_select_menu_checked(self) -> None:
        for style, action in self._select_style_actions.items():
            blocker = QSignalBlocker(action)
            action.setChecked(style == self._select_style)
            del blocker

    def _sync_text_size_menu_checked(self) -> None:
        for size, action in self._text_size_actions.items():
            blocker = QSignalBlocker(action)
            action.setChecked(size == self._text_size)
            del blocker

    def _emit_text_style(self) -> None:
        self.text_style_changed.emit(
            self._bold_btn.isChecked(),
            self._italic_btn.isChecked(),
            self._underline_btn.isChecked(),
        )

    def set_text_style(self, bold: bool, italic: bool, underline: bool) -> None:
        self._bold_btn.blockSignals(True)
        self._italic_btn.blockSignals(True)
        self._underline_btn.blockSignals(True)

        self._bold_btn.setChecked(bold)
        self._italic_btn.setChecked(italic)
        self._underline_btn.setChecked(underline)

        self._bold_btn.blockSignals(False)
        self._italic_btn.blockSignals(False)
        self._underline_btn.blockSignals(False)

    def _on_background_changed(self, index: int) -> None:
        style = self._background_combo.itemData(index)
        if isinstance(style, BackgroundStyle):
            if style == BackgroundStyle.CUSTOM:
                self.custom_background_requested.emit()
                return
            self.background_style_changed.emit(style)

    def set_zoom_text(self, factor: float) -> None:
        self._zoom_label.setText(f"{int(factor * 100)}%")

    def set_unsaved(self, unsaved: bool) -> None:
        self._save_indicator.set_unsaved(unsaved)

    def settings_anchor_pos(self) -> QPoint:
        return self._settings_btn.mapToGlobal(self._settings_btn.rect().bottomRight())

    def set_background_style(self, style: BackgroundStyle) -> None:
        index = self._background_combo.findData(style)
        if index < 0 or index == self._background_combo.currentIndex():
            return
        blocker = QSignalBlocker(self._background_combo)
        self._background_combo.setCurrentIndex(index)
        del blocker

    def set_background_combo_arrow_color(self, color: str) -> None:
        self._background_combo.set_chevron_color(color)
        self._spell_language_combo.set_chevron_color(color)
        for button in self._menu_tool_buttons:
            button.set_chevron_color(color)

    def set_pen_style(self, style: str) -> None:
        if style not in self._pen_style_actions or style == self._pen_style:
            return
        self._pen_style = style
        self._sync_pen_menu_checked()

    def set_select_style(self, style: str) -> None:
        if style not in self._select_style_actions or style == self._select_style:
            return
        self._select_style = style
        self._sync_select_menu_checked()

    def _on_spell_check_toggled(self, checked: bool) -> None:
        """Toggle spell-checking in the connected scene."""
        self._spell_check_enabled = checked
        if self.scene is None:
            return

        set_enabled = getattr(self.scene, "set_spell_check_enabled", None)
        if callable(set_enabled):
            set_enabled(checked)

    def _on_spell_language_changed(self, index: int) -> None:
        """Update spell-check language in the connected scene."""
        if index < 0:
            return

        lang = self._spell_language_combo.itemData(index)
        if lang is None or not isinstance(lang, str):
            return

        self._spell_language = lang
        if self.scene is None:
            return

        set_language = getattr(self.scene, "set_spell_check_language", None)
        if callable(set_language):
            set_language(lang)

    def set_current_width(self, width: float) -> None:
        """Update the width slider and label without emitting width_changed."""
        self._current_width = width
        blocker = QSignalBlocker(self._width_slider)
        self._width_slider.setValue(int(width * 2))
        del blocker
        self._width_label.setText(f"{width:.1f}")

    @property
    def current_color(self) -> str:
        return self._current_color

    @property
    def current_width(self) -> float:
        return self._current_width
