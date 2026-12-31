"""The Guide's practice area: a real canvas with the app's own tools on it.

Its page belongs to no notebook and is thrown away, and its keys stop here:
Ctrl+Z while practising undoes the practice, not the page behind the Guide.
Until it is touched, an animation of the gesture plays over it.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from PySide6.QtCore import (
    QBuffer,
    QByteArray,
    QEvent,
    QIODevice,
    QMarginsF,
    QPoint,
    QPointF,
    QRectF,
    QSize,
    QSizeF,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QImage,
    QKeySequence,
    QPageSize,
    QPainter,
    QPdfWriter,
    QTextCursor,
    QTextDocument,
)
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QToolButton, QWidget

from ..core import feature_use, motion
from ..core.canvas_scene import CanvasScene
from ..core.canvas_view import CanvasView
from ..core.figures import FIGURES, figure_stroke
from ..core.glass_menu import GlassMenu
from ..core.glass_popup import css_color, css_radius
from ..core.math_model import from_latex
from ..core.navigation_controller import Candidate, LinkPages
from ..core.paste_ghost import FigureGhost
from ..core.restyle import fillable, highlight_boxes, set_filled, text_boxes, toggle_highlight
from ..core.stroke_item import StrokeItem
from ..core.text_commands import table_format
from ..core.theme import Theme, build
from ..core.undo import STROKE, AddItems, Entry
from ..model.media_item import MediaItem
from ..model.page import BackgroundStyle, Page, PageLayout, RulerStyle
from ..model.stroke import Point, Stroke
from ..model.text_box import TextBox
from . import gesture_demo

W, H = 584, 440  # the area, and the piece of canvas it shows around (0, 0)
_PICTURE = Path(__file__).parent.parent / "assets" / "example_mountains.png"
_MARK = "#ffdd00"
_COLOURS = ("#c0392b", "#2f7d4f", "#2b6cb0")
_FIGURES = ("rectangle", "ellipse", "triangle", "star", "cube", "axes_2d")
_PAGES = ("Lecture 1", "Reading list", "Shopping")


@dataclass(frozen=True)
class Exercise:
    label: str
    tool: str  # what the window's practice tools are called; see make_tool
    seed: Callable[[Page], None] | None = None
    bar: str = ""  # the controls it needs from the toolbar
    span: int = W  # how much of the canvas is shown, across


# ── What is on the page to begin with ────────────────────────────────


def _line(points, **more) -> Stroke:
    return Stroke(points=[Point(x, y, 1.0) for x, y in points], color="#000000",
                  base_width=more.pop("width", 2.6), created_at=0.0, **more)


def _dense(points) -> list[tuple[float, float]]:
    """Points as close as a pen leaves them, so corners stay corners."""
    out = [points[0]]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        n = max(1, round(math.hypot(x1 - x0, y1 - y0) / 5))
        out += [(x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n) for i in range(1, n + 1)]
    return out


def _text(page: Page, html: str, x: float, y: float, width: float, **more) -> None:
    page.text_boxes.append(TextBox(
        x=x, y=y, width=width, height=40.0, html=html, auto_width=False,
        created_at=0.0, modified_at=0.0, **more))


def _sized(words: str, size: int = 14) -> str:
    return f'<p style="margin:0px;"><span style=" font-size:{size}pt;">{words}</span></p>'


def _waves(page: Page) -> None:
    for row in (-90, 0, 90):
        page.strokes.append(_line(
            [(x, row + 16 * math.sin(x / 26 + row)) for x in range(-200, 204, 5)], width=3.2))


def _circle(page: Page) -> None:
    page.strokes.append(figure_stroke(
        "ellipse", QRectF(-75, -75, 150, 150), color="#000000", base_width=3.0, created_at=0.0))


def _ruler(page: Page) -> None:
    page.ruler_style = RulerStyle.FLAT
    page.ruler_center_x, page.ruler_center_y = 0.0, 40.0


def _numbers(page: Page) -> None:
    document = QTextDocument()
    font = QFont(document.defaultFont())
    font.setPointSize(14)
    document.setDefaultFont(font)
    table = QTextCursor(document).insertTable(2, 6, table_format())
    for column, value in enumerate(("0", "10")):
        table.cellAt(0, column).firstCursorPosition().insertText(value)
    _text(page, document.toHtml(), -240, -50, 480)


def _field(page: Page) -> None:
    """As wide as a table wants to be, which one starting mid-page is not."""
    _text(page, "", -220, -40, 440, hint="Click here")


def _formula(page: Page) -> None:
    eid = uuid.uuid4().hex[:8]
    _text(page, _sized(f'<img src="eqn:{eid}" />', 22), -130, -40, 260,
          equations={eid: from_latex(r"c=\sqrt{a^2+b^2}").to_dict()})


def _misspelt(page: Page) -> None:
    _text(page, _sized("I will recieve the letter tomorow.", 16), -190, -40, 380)


def _pdf(page: Page) -> None:
    page.media_items.append(MediaItem(
        kind="pdf", x=-210, y=-150, width=420.0, height=300.0, source_name="practice.pdf",
        asset_bytes=_sample_pdf(), created_at=0.0, modified_at=0.0))


def _picture(page: Page) -> None:
    page.media_items.append(MediaItem(
        kind="image", x=-180, y=-120, width=360.0, height=240.0, source_name="mountains.png",
        asset_bytes=_PICTURE.read_bytes(), created_at=0.0, modified_at=0.0))


@cache
def _sample_pdf() -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    writer = QPdfWriter(buffer)
    writer.setPageSize(QPageSize(QSizeF(140, 100), QPageSize.Unit.Millimeter))
    writer.setPageMargins(QMarginsF(0, 0, 0, 0))
    writer.setResolution(144)
    p = QPainter(writer)
    font = QFont("Noto Serif")
    for size, y, words in (
        (15, 90, "The water cycle"),
        (11, 160, "The sun warms the sea, and water rises as vapour."),
        (11, 215, "High up it cools and turns into clouds."),
        (11, 270, "It falls again as rain or snow, and rivers"),
        (11, 325, "carry it back to the sea."),
    ):
        font.setPointSize(size)
        font.setBold(size == 15)
        p.setFont(font)
        p.drawText(QPointF(60, y), words)
    p.end()
    buffer.close()
    return data.data()


EXERCISES: dict[str, Exercise] = {
    "shape_snap": Exercise("Draw a box, a circle or a line, and hold still before you lift", "pen"),
    "figures": Exercise("Pick a figure, then click here or drag", "select", bar="figures"),
    "partial_eraser": Exercise("Rub out parts of the lines", "partial", _waves),
    "fill": Exercise("Click the circle, then press Fill", "select", _circle, "fill"),
    "ruler": Exercise(
        "Draw along the line. Its dots move and turn it", "pen", _ruler, span=1100),
    "undo_list": Exercise("Hold the undo button, or right-click it, and pick a step", "pen", bar="undo"),
    "equations": Exercise("Click here, type \\frac and press Space", "text"),
    "matrices": Exercise("Click here, type \\matrix and press Space", "text"),
    "calculations": Exercise("Click here, type 12 * 4 = and press Tab", "text"),
    "tables": Exercise("Click the line and press Tab twice", "text", _field),
    "table_numbers": Exercise("Type 20 in the third cell, then press Tab", "text", _numbers),
    "equation_colour": Exercise(
        "Click the equation, drag over a part of it, then pick a colour", "text", _formula, "colour"),
    "spellcheck": Exercise("Right-click an underlined word", "text", _misspelt),
    "links_tags": Exercise("Click here, type @ and pick a page", "text"),
    "paste_image": Exercise("Copy a picture or take a screenshot, then press Ctrl+V here", "select"),
    "pdf_text": Exercise("Drag over some words, then press Ctrl+C to copy them", "pdf_text", _pdf),
    "pdf_highlight": Exercise("Draw over a line of text", "highlighter", _pdf),
    "write_on_pdf": Exercise(
        "Write on the picture, then choose Select and move it", "pen", _picture, "tools"),
}


# ── The canvas ───────────────────────────────────────────────────────


class PracticeView(CanvasView):
    touched = Signal()
    lifted = Signal()
    pointer_near = Signal(bool)  # over the canvas, or gone again

    def __init__(self, scene: CanvasScene, binding: Callable[[str], str]) -> None:
        super().__init__(scene)
        self._binding = binding
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.set_navigation_guard(lambda: True)  # there is nowhere to scroll to

    def event(self, event) -> bool:
        if event is not None and event.type() == QEvent.Type.ShortcutOverride:
            event.accept()  # the window's shortcuts act on the page behind
            return True
        return super().event(event)

    def viewportEvent(self, event) -> bool:  # noqa: N802 (Qt override)
        kind = event.type() if event is not None else None
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.TabletPress, QEvent.Type.TouchBegin):
            self.touched.emit()
        elif kind in (QEvent.Type.Enter, QEvent.Type.TabletMove):
            self.pointer_near.emit(True)
        elif kind == QEvent.Type.Leave:
            self.pointer_near.emit(False)
        handled = super().viewportEvent(event)
        if kind in (QEvent.Type.MouseButtonRelease, QEvent.Type.TabletRelease):
            self.lifted.emit()
        return handled

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if event is None:
            return
        pressed = QKeySequence(event.keyCombination())
        scene = self.scene()
        for action, run in (
            ("undo", scene.undo), ("redo", scene.redo), ("redo_alt", scene.redo),
            ("highlight_text", self._highlight),
        ):
            key = self._binding(action)
            if key and QKeySequence(key) == pressed:
                run()
                self.refresh_selection_overlay()
                event.accept()
                return
        if event.key() == Qt.Key.Key_Escape and not self._has_something_open():
            event.ignore()  # the Guide's, to close itself
            return
        super().keyPressEvent(event)

    def _has_something_open(self) -> bool:
        scene = self.scene()
        return self.is_placing_paste() or bool(scene.selectedItems()) or scene.is_text_editing_active()

    def _highlight(self) -> None:
        scene = self.scene()
        item = scene.active_text_item()
        if item is not None and item.mark_math(highlight=_MARK):
            return
        if item is not None and item.is_editing():
            item.close_typing_run()
            cursor = item.textCursor()
            toggle_highlight(cursor, _MARK)
            item.setTextCursor(cursor)
        elif text_boxes(scene.selectedItems()):
            highlight_boxes(scene, scene.selectedItems(), _MARK)


class _Demo(QWidget):
    """The gesture, played over the canvas until somebody comes to try it."""

    FADE_MS = 160
    PAUSE_MS = 700

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._demo: gesture_demo.Demo | None = None
        self._paper = QColor("#ffffff")
        self._colours = gesture_demo.colours_for(build(dark=False))
        self._t, self._shown = 0.0, 0.0
        self._loop = QVariantAnimation(self, startValue=0.0, endValue=1.0, loopCount=-1)
        self._loop.valueChanged.connect(self._on_t)
        self._fade = QVariantAnimation(self)
        self._fade.valueChanged.connect(self._on_fade)
        self._fade.finished.connect(self._on_faded)
        self.hide()

    def set_theme(self, theme: Theme, paper: QColor) -> None:
        self._colours, self._paper = gesture_demo.colours_for(theme), QColor(paper)
        self.update()

    def play(self, demo: gesture_demo.Demo | None) -> None:
        self._fade.stop()
        self._demo = demo
        self.setVisible(demo is not None)
        self._shown = 1.0
        if demo is None:
            return
        self._t = gesture_demo.HOLD
        if motion.factor() > 0:
            self._loop.setDuration(demo.duration_ms + self.PAUSE_MS)
            self._loop.start()
        self.raise_()
        self.update()

    def is_playing(self) -> bool:
        return self._demo is not None

    def leave(self) -> None:
        if self._demo is None:
            return
        self._demo = None
        self._loop.stop()
        if motion.factor() == 0:
            self.hide()
            return
        self._fade.setDuration(self.FADE_MS)
        self._fade.setStartValue(1.0)
        self._fade.setEndValue(0.0)
        self._fade.start()

    def _on_t(self, value) -> None:
        if self._demo is not None:
            full = self._demo.duration_ms + self.PAUSE_MS
            self._t = min(1.0, float(value) * full / self._demo.duration_ms)
            self.update()

    def _on_fade(self, value) -> None:
        self._shown = float(value)
        self.update()

    def _on_faded(self) -> None:
        if self._demo is None:
            self.hide()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setOpacity(self._shown)
        p.fillRect(self.rect(), self._paper)
        if self._demo is None:
            return
        if self._loop.state() == QVariantAnimation.State.Running:
            p.setOpacity(gesture_demo.envelope(self._t))
        gesture_demo.paint(
            p, self._demo, self._t, QRectF(self.rect()).adjusted(40, 60, -40, -60), self._colours)


class PracticeArea(QFrame):
    """One exercise at a time, with its label, Start over and its controls."""

    def __init__(
        self,
        make_tool: Callable[[str, CanvasScene], object],
        setup: Callable[[CanvasScene, CanvasView], None],
        binding: Callable[[str], str],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("practiceArea")
        self._make_tool, self._setup = make_tool, setup
        self._uid = ""
        self._touched = False
        self._theme = build(dark=False)
        self.scene = CanvasScene()
        self.scene.saves_words = False
        self.scene.set_link_pages(LinkPages(
            choices=lambda query, _page: [
                Candidate("page", name, name, "") for name in _PAGES if query.lower() in name.lower()
            ],
            title_of=lambda uid: uid if uid in _PAGES else "",
            uid_of=lambda title: title if title in _PAGES else "",
        ))
        self.view = PracticeView(self.scene, binding)
        self.view.setParent(self)
        self._demo = _Demo(self)
        self._label = QLabel(self)
        self._label.setObjectName("practiceLabel")
        self._label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._again = QPushButton("Start over", self)
        self._again.setObjectName("practiceButton")
        self._again.setCursor(Qt.CursorShape.PointingHandCursor)
        self._again.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._again.clicked.connect(self.start_over)
        self._bar = QFrame(self)
        self._bar.setObjectName("practiceBar")
        self._bar_row = QHBoxLayout(self._bar)
        self._bar_row.setContentsMargins(6, 5, 6, 5)
        self._bar_row.setSpacing(4)

        self.view.touched.connect(self._on_touched)
        self.view.lifted.connect(self._on_lifted)
        self.view.pointer_near.connect(self._on_pointer_near)
        self.view.image_pasted.connect(self._on_image_pasted)
        self.view.files_dropped.connect(self._on_files_dropped)
        self.scene.selectionChanged.connect(self._sync_fill)
        self.scene.navigation_requested.connect(lambda *_: self._say("On your own pages, this opens the page"))

    # ── Coming and going ─────────────────────────────────────────────

    @property
    def exercise(self) -> Exercise | None:
        return EXERCISES.get(self._uid)

    def show_exercise(self, uid: str) -> None:
        self._uid = uid
        self.start_over()

    def start_over(self) -> None:
        exercise = self.exercise
        if exercise is None:
            return
        self._touched = False
        self.view.cancel_paste_placement()
        self.scene.finalize_active_text_item(clear_selection=True)
        page = Page(
            title="", layout=PageLayout.INFINITE, background=BackgroundStyle.DOT_GRID,
            created_at=0.0, modified_at=0.0)
        if exercise.seed is not None:
            exercise.seed(page)
        self.scene._suppress_page_header = True
        self.scene._undo_stacks.clear()
        self._setup(self.scene, self.view)
        self.scene.set_spell_check_config(enabled=self._uid == "spellcheck", language="en")
        self.scene.load_page(page)
        if self._uid == "undo_list":
            self._draw_steps(page)
        for item in self.scene.items():
            if isinstance(item, StrokeItem):
                item.ensure_simplified()  # shown before the idle pass that evens ink out
        self.use_tool(exercise.tool)
        self._fill_bar(exercise.bar)
        self._say(exercise.label)
        self._again.hide()
        self._look_at_middle()
        self._demo.set_theme(self._theme, self.scene.paper_regions(QRectF(0, 0, 10, 10))[2])
        self._demo.play(gesture_demo.demo_for(self._uid))
        self._raise_controls()

    def stop(self) -> None:
        """The Guide closed, or shows something that is not practised here."""
        self._uid = ""
        self._demo.play(None)
        self.view.cancel_paste_placement()
        self.scene.finalize_active_text_item(clear_selection=True)
        self.scene.clear_active_page()

    def use_tool(self, kind: str) -> None:
        self.view.set_tool(self._make_tool(kind, self.scene))

    def _say(self, words: str) -> None:
        self._label.setText(words)
        self._place()

    def _on_touched(self) -> None:
        self._demo.leave()
        if not self._touched:
            self._touched = True
            self._again.show()
            self._place()

    def _on_lifted(self) -> None:
        """The app counts these two as used when they are switched on."""
        page = self.scene.current_page
        if self._uid == "ruler" and page is not None and page.strokes:
            feature_use.mark("ruler")
        elif self._uid == "pdf_text" and self.view.current_tool().selected_pdf_text():
            feature_use.mark("pdf_text")

    def _on_pointer_near(self, near: bool) -> None:
        if near:
            self._demo.leave()
        elif not self._touched and self.exercise is not None:
            self._demo.play(gesture_demo.demo_for(self._uid))
            self._raise_controls()

    # ── The controls borrowed from the toolbar ───────────────────────

    def _fill_bar(self, kind: str) -> None:
        while self._bar_row.count():
            widget = self._bar_row.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        self._fill_btn = None
        dark = self._theme.dark
        if kind == "figures":
            from .toolbar import _figure_icon

            for name in _FIGURES:
                button = self._button(FIGURES[name][0], lambda _c=False, k=name: self._hang_figure(k))
                button.setIcon(_figure_icon(name, 22, dark=dark))
        elif kind == "fill":
            from .toolbar import _fill_icon

            self._fill_btn = self._button("Fill", self._on_fill, text="Fill")
            self._fill_btn.setIcon(_fill_icon(dark=dark))
            self._fill_btn.setCheckable(True)
            self._sync_fill()
        elif kind == "undo":
            self._undo_button()
        elif kind == "colour":
            for colour in _COLOURS:
                button = self._button("Text colour", lambda _c=False, c=colour: self.scene.apply_text_color(c))
                button.setStyleSheet(
                    f"QToolButton {{ background: {colour}; border-radius: {css_radius(13)}px; padding: 0;"
                    " min-width: 26px; max-width: 26px; min-height: 26px; max-height: 26px; }")
        elif kind == "tools":
            pen = self._button("Pen", lambda: self.use_tool("pen"), text="Pen")
            select = self._button("Select", lambda: self.use_tool("select"), text="Select")
            for button in (pen, select):
                button.setCheckable(True)
                button.setAutoExclusive(True)
            pen.setChecked(True)
        self._bar.setVisible(bool(kind))
        self._place()

    def _button(self, tip: str, run: Callable, text: str = "") -> QToolButton:
        button = QToolButton(self._bar)
        button.setObjectName("practiceTool")
        button.setToolTip(tip)
        button.setAccessibleName(tip)
        button.setIconSize(QSize(20, 20))
        if text:
            button.setText(text)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        # Focus stays on the canvas, where the text being coloured is edited.
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(run)
        button.clicked.connect(lambda: self._on_touched())
        self._bar_row.addWidget(button)
        return button

    def _hang_figure(self, kind: str) -> None:
        style = {"color": "#000000", "base_width": 2.6, "line_style": "solid"}

        def drop(rect: QRectF) -> None:
            self.scene.add_figure(figure_stroke(kind, rect, **style))
            feature_use.mark("figures")

        self.view.cancel_paste_placement()
        self.view.start_placement(FigureGhost.of(kind, self.scene.theme_is_dark, style), drop)
        self.view.setFocus()

    def _sync_fill(self) -> None:
        button = getattr(self, "_fill_btn", None)
        if button is None:
            return
        shapes = fillable(i for i in self.scene.selectedItems() if isinstance(i, StrokeItem))
        button.setEnabled(bool(shapes))
        button.setChecked(bool(shapes) and all(s.stroke.filled for s in shapes))

    def _on_fill(self, filled: bool) -> None:
        if set_filled(self.scene, self.scene.selectedItems(), filled) and filled:
            feature_use.mark("fill")
        self.view.refresh_selection_overlay()
        self._sync_fill()

    def _undo_button(self) -> None:
        button = self._button("Undo", lambda: self.scene.undo(), text="↶")
        button.setStyleSheet("QToolButton { font-size: 22px; }")
        menu = GlassMenu(button)

        def fill() -> None:
            self._on_touched()
            menu.clear()
            for steps, label in enumerate(self.scene.history_labels()[0], start=1):
                action = QAction(label, menu)
                action.triggered.connect(lambda _c=False, n=steps: self._undo_steps(n))
                menu.addAction(action)

        menu.aboutToShow.connect(fill)
        button.setMenu(menu)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.DelayedPopup)
        button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        button.customContextMenuRequested.connect(lambda _pos: button.showMenu())

    def _undo_steps(self, steps: int) -> None:
        feature_use.mark("undo_list")
        self.scene.undo(steps)

    def _draw_steps(self, page: Page) -> None:
        """A small house, drawn one stroke at a time."""
        for words, points in (
            ("Draw walls", [(-80, 90), (-80, 0), (80, 0), (80, 90), (-80, 90)]),
            ("Draw roof", [(-100, 0), (0, -80), (100, 0)]),
            ("Draw door", [(-16, 90), (-16, 40), (16, 40), (16, 90)]),
            ("Draw window", [(36, 24), (62, 24), (62, 50), (36, 50), (36, 24)]),
            ("Draw ground", [(-170, 91), (170, 91)]),
        ):
            stroke = _line(_dense(points), width=3.0)
            index = len(page.strokes)
            self.scene.insert_model(page, STROKE, stroke, index)
            self.scene.push_command(AddItems([Entry(STROKE, stroke, index)], text=words))

    # ── Pasting ──────────────────────────────────────────────────────

    def _add_picture(self, image: QImage, at: QPointF) -> None:
        if image.isNull():
            return
        size = QSizeF(image.size()).scaled(QSizeF(300, 220), Qt.AspectRatioMode.KeepAspectRatio)
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        self.scene.add_media_item(MediaItem(
            kind="image", x=at.x() - size.width() / 2, y=at.y() - size.height() / 2,
            width=size.width(), height=size.height(), source_name="picture.png",
            asset_bytes=data.data()))
        feature_use.mark("paste_image")

    def _on_image_pasted(self, image: QImage, at: QPointF) -> None:
        self._on_touched()
        self._add_picture(image, at)

    def _on_files_dropped(self, paths, at: QPointF) -> None:
        self._on_touched()
        for path in paths:
            self._add_picture(QImage(str(path)), at)

    # ── Layout and colours ───────────────────────────────────────────

    def _look_at_middle(self) -> None:
        self.view.resetTransform()
        room = self.view.viewport().size()
        span = self.exercise.span if self.exercise is not None else W
        fit = min(1.0, room.width() / span, room.height() / H)
        if fit < 1.0:
            self.view.scale(fit, fit)
        self.view.centerOn(0, 0)

    def _raise_controls(self) -> None:
        for widget in (self._label, self._again, self._bar):
            widget.raise_()

    def _place(self) -> None:
        width = self.width()
        again = self._again.sizeHint()
        self._again.setGeometry(width - again.width() - 12, 12, again.width(), 30)
        if width < 200:  # not laid out yet
            return
        self._label.setMaximumWidth(width - 24 - (again.width() + 10 if not self._again.isHidden() else 0))
        self._label.setWordWrap(self._label.fontMetrics().horizontalAdvance(self._label.text()) + 26
                                > self._label.maximumWidth())
        self._label.adjustSize()
        self._label.move(12, 12)
        self._bar.adjustSize()
        self._bar.move(QPoint((width - self._bar.width()) // 2, self.height() - self._bar.height() - 14))

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(event)
        inside = self.rect().adjusted(1, 1, -1, -1)
        self.view.setGeometry(inside)
        self._demo.setGeometry(inside)
        self._look_at_middle()
        self._place()

    def set_theme(self, theme: Theme) -> None:
        self._theme = theme
        self._setup(self.scene, self.view)
        r = css_radius
        self.setStyleSheet(f"""
            QFrame#practiceArea {{ border: 1px solid {theme.border}; background: transparent; }}
            QLabel#practiceLabel, QPushButton#practiceButton, QFrame#practiceBar {{
                background: {theme.card}; color: {theme.text};
                border: 1px solid {theme.border}; border-radius: {r(10)}px;
                font-size: 13px;
            }}
            QLabel#practiceLabel {{ padding: 6px 12px; font-weight: 600; }}
            QPushButton#practiceButton {{ padding: 0 12px; }}
            QPushButton#practiceButton:hover {{ background: {theme.hover}; }}
            QToolButton#practiceTool {{
                background: transparent; border: none; border-radius: {r(8)}px;
                color: {theme.text}; padding: 5px 8px; font-size: 13px;
            }}
            QToolButton#practiceTool:hover {{ background: {theme.hover}; }}
            QToolButton#practiceTool:checked {{ background: {css_color(theme.pill_fill)}; }}
            QToolButton#practiceTool:disabled {{ color: {theme.faint}; }}
            QToolButton::menu-indicator {{ image: none; }}
        """)
        if self.exercise is not None:
            self.start_over()  # the icons and the default ink are the theme's
