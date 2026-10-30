"""The app's own print dialog, drawn from the same glass as everything else.

``QPrintPreviewDialog`` is a platform window dropped into the middle of a
program that is otherwise one continuous material, and it offers the settings
Qt happens to expose rather than the ones a page of notes needs — nothing in it
knows that "fit the sheet to the paper" or "leave the page title off" are the
two questions people actually ask when they print from here.

So this is a modal glass card over the main window: a live sheet preview on the
left, the settings on the right, and a nested event loop so the caller still
reads as ``request = PrintDialog(...).exec()``. It hands back a configured
:class:`QPrinter` and the pages to put on it; the actual painting stays with
the window that owns the scene.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import (
    QCoreApplication,
    QEasingCurve,
    QEvent,
    QEventLoop,
    QMarginsF,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QImage,
    QPageLayout,
    QPageSize,
    QPainter,
    QPixmap,
)
from PySide6.QtPrintSupport import QPrinter, QPrinterInfo
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFileDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core import motion
from ..core.emoji_font import font_stack_css
from ..core.glass_menu import GlassMenu, popup_below
from ..core.glass_popup import (
    blur_pixmap,
    close_active_popups,
    css_color,
    css_radius,
    is_plain,
    mean_color,
    paint_glass,
    tinted,
)
from ..core.island import paint_shadow
from ..core.preferences import get_pref, set_pref
from ..core.sliding_pill import spring_curve
from ..core.smooth_scroll import attach_smooth_scrolling
from ..core.theme import SANS, Theme, of

RADIUS = 18.0
_FADE_MS = 150
_RISE = 10
_PREVIEW_DEBOUNCE_MS = 90
_SIDEBAR_W = 264
_ZOOM_MAX = 5.0
_ZOOM_STEP = 1.35
# A zoomed sheet is re-rendered at its new size rather than scaled up, so this
# caps what one preview may cost: 4000 px a side is ~64 MB at 32 bpp.
_MAX_PREVIEW_PX = 4000
_CACHE_LIMIT = 8  # zoomed previews are large; keep only a working set

# Input the rest of the app must not see while the dialog is up.
_BLOCKED = {
    QEvent.Type.KeyPress,
    QEvent.Type.KeyRelease,
    QEvent.Type.ShortcutOverride,
    QEvent.Type.Shortcut,
    QEvent.Type.MouseButtonPress,
    QEvent.Type.MouseButtonRelease,
    QEvent.Type.MouseButtonDblClick,
    QEvent.Type.Wheel,
    QEvent.Type.TabletPress,
    QEvent.Type.TabletRelease,
    QEvent.Type.TabletMove,
}

# Offered when the output is a PDF file, where no printer dictates the list.
_PDF_PAPERS = [
    QPageSize.PageSizeId.A3,
    QPageSize.PageSizeId.A4,
    QPageSize.PageSizeId.A5,
    QPageSize.PageSizeId.Letter,
    QPageSize.PageSizeId.Legal,
    QPageSize.PageSizeId.Tabloid,
]

# The destinations that are a file rather than a printer: label, menu value,
# the save dialog's filter, the action button. PDF keeps "" — it goes through
# the printer like paper does. The others are exports, one file per page (or
# one site), marked with a NUL no printer name can contain.
_FILE_TARGETS = [
    ("Save as PDF…", "", "PDF document (*.pdf)", "Save PDF"),
    ("Save as PNG images…", "\0png", "PNG image (*.png)", "Save PNG"),
    ("Save as SVG images…", "\0svg", "SVG vector image (*.svg)", "Save SVG"),
    ("Save as web page…", "\0html", "Web page (*.html)", "Save page"),
]
# Rows that only mean something on paper; hidden for an image or a web page.
_PAPER_ROWS = ("Copies", "Order", "Paper", "Layout", "Sides", "Margins", "Sheets", "Scale", "Ink")

# label, stored value. "min" leaves the printer's own minimum in place; "none"
# goes edge to edge (full-page mode), which is what an A4 note on A4 paper
# wants when it should come out the size it was drawn.
_MARGIN_CHOICES = [
    ("Minimum", "min"),
    ("None", "none"),
    ("5 mm", "5"),
    ("10 mm", "10"),
    ("20 mm", "20"),
]

# Offered only where the chosen printer says it can do them.
_DUPLEX_CHOICES = [
    ("One-sided", "none"),
    ("Two-sided, long edge", "long"),
    ("Two-sided, short edge", "short"),
]
_DUPLEX_MODES = {
    "none": QPrinter.DuplexMode.DuplexNone,
    "long": QPrinter.DuplexMode.DuplexLongSide,
    "short": QPrinter.DuplexMode.DuplexShortSide,
}


@dataclass
class PrintOptions:
    """What the caller has to know to paint the pages the way they were previewed."""

    include_header: bool = True
    fit: bool = True  # fit each page to the paper, rather than printing 1:1
    split: bool = True  # give each sheet of a page its own piece of paper


@dataclass
class PrintRequest:
    printer: QPrinter
    pages: list[int]  # indices into the page list the dialog was given
    options: PrintOptions
    pdf_path: str = ""  # non-empty when the output is a file rather than a printer
    # "png", "svg" or "html" when the pages are to be exported rather than
    # printed; export_path is then where to, and nothing was printed.
    export_format: str = ""
    export_path: str = ""


# (page index, sheet index, printer, target size, options) -> that sheet drawn.
RenderFn = Callable[[int, int, QPrinter, QSize, PrintOptions], QPixmap | None]
# (page index, options) -> how many pieces of paper that page needs. Answering
# it may cost a page load, so it is asked once per page and only when one is
# navigated to. It takes the options because hiding the title can shorten an
# endless page — and because reading that back from the preference instead
# would reload the page whenever the two disagreed.
SheetCountFn = Callable[[int, PrintOptions], int]


def _literal(text: str) -> str:
    """No control here carries a mnemonic, so "&" in a printer name is just "&"."""
    return text.replace("&", "&&")


_printer_names: list[str] | None = None


def _available_printer_names() -> list[str]:
    """Every printer CUPS knows about, asked for once per session.

    Each round trip costs a couple of hundred milliseconds here — enough that
    doing it while the dialog opens is felt, and the list does not change often
    enough to be worth paying for twice.
    """
    global _printer_names
    if _printer_names is None:
        _printer_names = [info.printerName() for info in QPrinterInfo.availablePrinters()]
    return _printer_names


def forget_printers() -> None:
    """Drop the cached list so the next look asks CUPS again.

    A printer plugged in (or a queue added) after the app started is invisible
    until something calls this — which is what the menu's *Look again* does.
    """
    global _printer_names
    _printer_names = None


def _parse_pages(text: str, count: int) -> list[int] | None:
    """``"1-3, 5"`` -> ``[0, 1, 2, 4]``; ``None`` if it doesn't parse or fit."""
    picked: list[int] = []
    seen: set[int] = set()
    for chunk in text.replace(" ", "").split(","):
        if not chunk:
            continue
        if "-" in chunk:
            first, _, last = chunk.partition("-")
            if not first.isdigit() or not last.isdigit():
                return None
            low, high = int(first), int(last)
        elif chunk.isdigit():
            low = high = int(chunk)
        else:
            return None
        if low < 1 or high > count or low > high:
            return None
        for number in range(low, high + 1):
            if number - 1 not in seen:
                seen.add(number - 1)
                picked.append(number - 1)
    return picked or None


class _Sheet(QWidget):
    """The paper. Draws whatever pixmap it was last handed, centred and shadowed.

    It also zooms past the size of the card, which is the only way to actually
    read a preview: wheel or the ``+``/``−`` buttons to magnify, drag to move
    the sheet under the window. The zoom is not a scale-up of the fitted image
    — :meth:`render_size` asks for a bigger render — so magnifying shows more
    detail rather than bigger pixels.
    """

    zoom_changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self._pixmap: QPixmap | None = None
        self._dark = True
        self._zoom = 1.0
        self._pan = QPoint()
        self._drag_from: QPoint | None = None

    def set_pixmap(self, pixmap: QPixmap | None) -> None:
        self._pixmap = pixmap
        self._clamp_pan()
        self._sync_cursor()
        self.update()

    def set_dark(self, dark: bool) -> None:
        self._dark = dark
        self.update()

    # ── zoom ─────────────────────────────────────────────────────────
    def zoom(self) -> float:
        return self._zoom

    def set_zoom(self, zoom: float) -> None:
        zoom = max(1.0, min(_ZOOM_MAX, zoom))
        if abs(zoom - self._zoom) < 1e-3:
            return
        # Keep whatever is under the middle of the window there.
        factor = zoom / self._zoom
        self._pan = QPoint(
            round(self._pan.x() * factor), round(self._pan.y() * factor)
        )
        self._zoom = zoom
        self._clamp_pan()
        self._sync_cursor()
        self.zoom_changed.emit()
        self.update()

    def fit_size(self) -> QSize:
        """The box a sheet fills at zoom 1 — the widget, less a shadow margin."""
        return QSize(max(1, self.width() - 24), max(1, self.height() - 24))

    def render_size(self) -> QSize:
        size = self.fit_size()
        return QSize(
            max(1, min(_MAX_PREVIEW_PX, round(size.width() * self._zoom))),
            max(1, min(_MAX_PREVIEW_PX, round(size.height() * self._zoom))),
        )

    # ── panning ──────────────────────────────────────────────────────
    def _drawn_rect(self) -> QRectF:
        if self._pixmap is None:
            return QRectF()
        size = self._pixmap.deviceIndependentSize()
        return QRectF(
            (self.width() - size.width()) * 0.5 + self._pan.x(),
            (self.height() - size.height()) * 0.5 + self._pan.y(),
            size.width(),
            size.height(),
        )

    def _pannable(self) -> bool:
        if self._pixmap is None:
            return False
        size = self._pixmap.deviceIndependentSize()
        return size.width() > self.width() or size.height() > self.height()

    def _clamp_pan(self) -> None:
        """Never drag the sheet so far that the window looks past its edge."""
        if self._pixmap is None:
            self._pan = QPoint()
            return
        size = self._pixmap.deviceIndependentSize()
        limit_x = max(0.0, (size.width() - self.width()) * 0.5)
        limit_y = max(0.0, (size.height() - self.height()) * 0.5)
        self._pan = QPoint(
            round(max(-limit_x, min(limit_x, float(self._pan.x())))),
            round(max(-limit_y, min(limit_y, float(self._pan.y())))),
        )

    def _sync_cursor(self) -> None:
        if not self._pannable():
            self.unsetCursor()
        elif self._drag_from is None:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mousePressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if a0 is None:
            return
        a0.accept()  # or the card's outside-click would read this as "cancel"
        if a0.button() == Qt.MouseButton.LeftButton and self._pannable():
            self._drag_from = a0.position().toPoint()
            self._sync_cursor()

    def mouseMoveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if a0 is None or self._drag_from is None:
            return
        here = a0.position().toPoint()
        self._pan += here - self._drag_from
        self._drag_from = here
        self._clamp_pan()
        self.update()

    def mouseReleaseEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self._drag_from = None
        self._sync_cursor()

    def mouseDoubleClickEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self.set_zoom(1.0 if self._zoom > 1.0 else 2.0)

    def wheelEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if a0 is None:
            return
        delta = a0.angleDelta().y()
        if delta:
            self.set_zoom(self._zoom * (_ZOOM_STEP if delta > 0 else 1 / _ZOOM_STEP))
        a0.accept()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if self._pixmap is None or self._pixmap.isNull():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        rect = self._drawn_rect()
        paint_shadow(painter, rect, 2.0, self._dark)
        painter.drawPixmap(rect.topLeft(), self._pixmap)
        painter.end()


class PrintDialog(QWidget):
    """Modal print setup with a live preview. Run it with :meth:`exec`.

    *render* is called whenever the preview goes stale, with the printer as the
    dialog currently has it configured — the sheet you see is drawn through the
    same page layout the print itself will use, so margins and orientation are
    honest rather than approximated.
    """

    def __init__(
        self,
        host: QWidget,
        *,
        title: str,
        page_count: int,
        render: RenderFn,
        sheet_count: SheetCountFn | None = None,
        can_split: bool = False,
        doc_name: str = "notebook",
        start_dir: str = "",
    ) -> None:
        super().__init__(host)
        self.setObjectName("printDialog")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._host = host
        self._render = render
        self._sheet_count = sheet_count
        self._can_split = can_split and sheet_count is not None
        self._page_count = max(1, page_count)
        self._doc_name = doc_name
        self._start_dir = start_dir
        self._result: PrintRequest | None = None
        self._loop: QEventLoop | None = None
        self._index = 0
        self._sheet_no = 0
        self._sheet_counts: dict[int, int] = {}
        self._rows: dict[str, QWidget] = {}
        self._cache: dict[tuple, QPixmap] = {}
        self._backdrop: QPixmap | None = None
        self._backdrop_mean: QColor | None = None

        self._printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        self._printer.setDocName(doc_name)
        # A fresh QPrinter already carries the system default; asking
        # QPrinterInfo for it again is a second trip to CUPS for the same answer.
        self._printer_name = self._printer.printerName()
        self._file_format = ""  # set only for the export destinations
        self._margins = str(get_pref("print_margins"))
        self._options = PrintOptions(
            include_header=bool(get_pref("export_page_header")),
            fit=bool(get_pref("print_fit_to_page")),
            split=bool(get_pref("print_split_sheets")) and self._can_split,
        )

        theme = of(host)
        self._dark = theme.dark
        # Deeper than the app's other scrims: the point of a print dialog is
        # the sheet, and the page it covers is not meant to compete with it.
        self._scrim = QColor(0, 0, 0, 165 if self._dark else 105)

        # Before _build: reflecting the stored settings into the widgets can
        # already ask for a preview, and an exception in a Qt slot aborts.
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(_PREVIEW_DEBOUNCE_MS)
        self._preview_timer.timeout.connect(self._render_preview)

        self._build(title)
        self._apply_theme(theme)
        self._sync_printer()
        self._refresh_paper_menu()

        self._fade_effect = QGraphicsOpacityEffect(self)
        self._fade_effect.setOpacity(1.0)
        self._fade_effect.setEnabled(False)
        self.setGraphicsEffect(self._fade_effect)
        self._fade = QPropertyAnimation(self._fade_effect, b"opacity", self)
        motion.timed(self._fade, _FADE_MS)
        self._slide = QPropertyAnimation(self._card, b"pos", self)
        motion.timed(self._slide, _FADE_MS)
        self._open_anim = QParallelAnimationGroup(self)
        self._open_anim.addAnimation(self._fade)
        self._open_anim.addAnimation(self._slide)
        self._open_anim.finished.connect(self._on_open_done)

    # ── construction ─────────────────────────────────────────────────
    def _build(self, title: str) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        card = QWidget(self)
        card.setObjectName("printCard")
        self._card = card
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addStretch(1)
        row.addWidget(card)
        row.addStretch(1)
        root.addStretch(3)
        root.addLayout(row)
        root.addStretch(4)

        inner = QVBoxLayout(card)
        inner.setContentsMargins(20, 16, 20, 16)
        inner.setSpacing(12)

        head = QHBoxLayout()
        heading = QLabel(title, card)
        heading.setObjectName("prTitle")
        head.addWidget(heading)
        head.addStretch(1)
        close_btn = QToolButton(card)
        close_btn.setObjectName("prClose")
        close_btn.setText("✕")
        close_btn.setFixedSize(26, 26)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self._cancel)
        head.addWidget(close_btn)
        inner.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(18)
        body.addLayout(self._build_preview(card), 1)
        body.addWidget(self._build_settings(card))
        inner.addLayout(body, 1)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self._hint = QLabel("", card)
        self._hint.setObjectName("prHint")
        bar.addWidget(self._hint)
        bar.addStretch(1)
        cancel = QPushButton("Cancel", card)
        cancel.setObjectName("prGhost")
        cancel.setFixedHeight(34)
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.clicked.connect(self._cancel)
        bar.addWidget(cancel)
        self._print_btn = QPushButton("Print", card)
        self._print_btn.setObjectName("prPrimary")
        self._print_btn.setFixedHeight(34)
        self._print_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._print_btn.clicked.connect(self._accept)
        bar.addWidget(self._print_btn)
        inner.addLayout(bar)

    def _build_preview(self, card: QWidget) -> QVBoxLayout:
        column = QVBoxLayout()
        column.setSpacing(8)

        self._sheet = _Sheet(card)
        self._sheet.setMinimumWidth(300)
        self._sheet.zoom_changed.connect(self._on_zoom_changed)
        column.addWidget(self._sheet, 1)

        nav = QHBoxLayout()
        nav.setSpacing(8)
        # Balances the zoom cluster on the right, so the page counter sits in
        # the middle of the sheet rather than the middle of what is left.
        spacer = QWidget(card)
        spacer.setFixedWidth(112)
        nav.addWidget(spacer)
        nav.addStretch(1)
        self._prev_btn = QToolButton(card)
        self._prev_btn.setObjectName("prNav")
        self._prev_btn.setText("‹")
        self._prev_btn.setFixedSize(26, 26)
        self._prev_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._prev_btn.clicked.connect(lambda: self._step(-1))
        nav.addWidget(self._prev_btn)
        self._counter = QLabel("", card)
        self._counter.setObjectName("prCounter")
        self._counter.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._counter.setMinimumWidth(84)
        nav.addWidget(self._counter)
        self._next_btn = QToolButton(card)
        self._next_btn.setObjectName("prNav")
        self._next_btn.setText("›")
        self._next_btn.setFixedSize(26, 26)
        self._next_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._next_btn.clicked.connect(lambda: self._step(1))
        nav.addWidget(self._next_btn)
        nav.addStretch(1)

        zoom_out = QToolButton(card)
        zoom_out.setObjectName("prNav")
        zoom_out.setText("−")
        zoom_out.setFixedSize(26, 26)
        zoom_out.setCursor(Qt.CursorShape.PointingHandCursor)
        zoom_out.setToolTip("Zoom out")
        zoom_out.clicked.connect(lambda: self._zoom_by(1 / _ZOOM_STEP))
        nav.addWidget(zoom_out)
        self._zoom_label = QToolButton(card)
        self._zoom_label.setObjectName("prZoom")
        self._zoom_label.setFixedSize(52, 26)
        self._zoom_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self._zoom_label.setToolTip("Back to the whole sheet")
        self._zoom_label.clicked.connect(lambda: self._sheet.set_zoom(1.0))
        nav.addWidget(self._zoom_label)
        zoom_in = QToolButton(card)
        zoom_in.setObjectName("prNav")
        zoom_in.setText("+")
        zoom_in.setFixedSize(26, 26)
        zoom_in.setCursor(Qt.CursorShape.PointingHandCursor)
        zoom_in.setToolTip("Zoom in — drag the sheet to move it")
        zoom_in.clicked.connect(lambda: self._zoom_by(_ZOOM_STEP))
        nav.addWidget(zoom_in)
        column.addLayout(nav)

        self._sync_zoom_label()
        self._sync_nav()
        return column

    def _build_settings(self, card: QWidget) -> QWidget:
        scroll = QScrollArea(card)
        scroll.setObjectName("prScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setFixedWidth(_SIDEBAR_W)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.viewport().setAutoFillBackground(False)
        attach_smooth_scrolling(scroll, px_per_notch=55.0, smoothing=0.25)

        content = QWidget()
        content.setObjectName("prSettings")
        scroll.setWidget(content)
        form = QVBoxLayout(content)
        form.setContentsMargins(0, 0, 8, 0)  # room for the scrollbar groove
        form.setSpacing(10)

        self._printer_btn, self._printer_menu = self._menu_row(
            content,
            form,
            "Printer",
            [],
            self._on_printer_picked,
            opener=self._open_printer_menu,
        )

        self._printer_note = QLabel("", content)
        self._printer_note.setObjectName("prNote")
        self._printer_note.setWordWrap(True)
        self._printer_note.setVisible(False)
        form.addWidget(self._printer_note)

        copies_row = self._row(form, "Copies")
        self._copies = QSpinBox(content)
        self._copies.setObjectName("prSpin")
        self._copies.setRange(1, 99)
        self._copies.setFixedWidth(64)
        self._copies.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self._copies.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._copies.valueChanged.connect(self._on_copies_changed)
        copies_row.addWidget(self._copies)
        copies_row.addStretch(1)

        # Only ever a question with more than one copy on the way out.
        order_row = self._row(form, "Order")
        self._collate_chip, self._group_chip = self._chip_pair(
            content, order_row, "Collate", "Group", self._on_collate
        )
        self._collate_chip.setChecked(True)
        self._collate_chip.setToolTip("Whole copies in order: 1 2 3, 1 2 3")
        self._group_chip.setToolTip("All the copies of each sheet together: 1 1, 2 2")
        order_row.addStretch(1)
        self._rows["Order"].setVisible(False)

        if self._page_count > 1:
            pages_row = self._row(form, "Pages")
            self._all_chip, self._range_chip = self._chip_pair(
                content, pages_row, "All", "Range", self._on_range_mode
            )
            self._all_chip.setChecked(True)
            pages_row.addStretch(1)
            self._range_edit = QLineEdit(content)
            self._range_edit.setObjectName("prRange")
            self._range_edit.setPlaceholderText(f"e.g. 1-3, 5   (of {self._page_count})")
            self._range_edit.setVisible(False)
            self._range_edit.textChanged.connect(lambda _text: self._sync_hint())
            form.addWidget(self._range_edit)
        else:
            self._all_chip = self._range_chip = None
            self._range_edit = None

        self._paper_btn, self._paper_menu = self._menu_row(
            content, form, "Paper", [], self._on_paper_picked
        )

        layout_row = self._row(form, "Layout")
        self._portrait_chip, self._landscape_chip = self._chip_pair(
            content, layout_row, "Portrait", "Landscape", self._on_orientation
        )
        layout_row.addStretch(1)

        self._duplex_btn, self._duplex_menu = self._menu_row(
            content, form, "Sides", _DUPLEX_CHOICES, self._on_duplex_picked
        )
        self._duplex = "none"
        self._rows["Sides"].setVisible(False)  # until a printer says it can

        self._margin_btn, self._margin_menu = self._menu_row(
            content, form, "Margins", _MARGIN_CHOICES, self._on_margins_picked
        )
        self._margin_btn.setToolTip(
            "How much white the printer keeps around the sheet. “None” prints "
            "edge to edge, so an A4 page comes out at A4."
        )

        sheets_row = self._row(form, "Sheets")
        self._split_chip, self._one_chip = self._chip_pair(
            content, sheets_row, "Separate", "Together", self._on_split
        )
        sheets_row.addStretch(1)
        self._split_chip.setToolTip(
            "A page that is several sheets tall prints one sheet per piece of "
            "paper, at the size it was drawn"
        )
        self._one_chip.setToolTip(
            "The whole page on a single piece of paper, however tall it is"
        )
        self._rows["Sheets"].setVisible(self._can_split)

        scale_row = self._row(form, "Scale")
        self._fit_chip, self._actual_chip = self._chip_pair(
            content, scale_row, "Fit", "Actual size", self._on_scale
        )
        scale_row.addStretch(1)
        self._fit_chip.setToolTip("Shrink or grow each page to fill the paper")
        self._actual_chip.setToolTip(
            "Print at the size the page was drawn; anything past the paper is cut off"
        )

        ink_row = self._row(form, "Ink")
        self._colour_chip, self._grey_chip = self._chip_pair(
            content, ink_row, "Colour", "Greyscale", self._on_colour
        )
        self._colour_chip.setChecked(True)
        ink_row.addStretch(1)

        title_row = self._row(form, "Title")
        self._header_chip, self._hide_header_chip = self._chip_pair(
            content, title_row, "Show", "Hide", self._on_header_choice
        )
        title_row.addStretch(1)
        for chip in (self._header_chip, self._hide_header_chip):
            chip.setToolTip(
                "The page's title and the tag/link row under it. Hidden leaves "
                "the sheet as plain content — what a form handed to someone "
                "else usually wants."
            )

        form.addStretch(1)

        # Reflect the stored state once every widget exists. setChecked() emits
        # no `clicked`, so none of this reads as the user changing anything.
        (
            self._header_chip
            if self._options.include_header
            else self._hide_header_chip
        ).setChecked(True)
        (self._fit_chip if self._options.fit else self._actual_chip).setChecked(True)
        (self._split_chip if self._options.split else self._one_chip).setChecked(True)
        landscape = (
            self._printer.pageLayout().orientation()
            == QPageLayout.Orientation.Landscape
        )
        (self._landscape_chip if landscape else self._portrait_chip).setChecked(True)
        self._margin_btn.setText(f"{self._margin_label()}  ▾")
        self._check_margin_action()
        return scroll

    def _row(self, form: QVBoxLayout, caption: str) -> QHBoxLayout:
        """A captioned settings row, kept in ``_rows`` so it can be hidden.

        Several of these only apply to some targets — a printer that cannot
        turn the paper over should not be asked about two-sided printing — and
        hiding a bare layout means hiding every widget in it one at a time.
        """
        holder = QWidget()
        holder.setObjectName("prRow")
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        label = QLabel(caption)
        label.setObjectName("prCaption")
        label.setFixedWidth(58)
        row.addWidget(label)
        form.addWidget(holder)
        self._rows[caption] = holder
        return row

    def _menu_row(
        self,
        parent: QWidget,
        form: QVBoxLayout,
        caption: str,
        choices: list[tuple[str, object]],
        handler,
        opener=None,
    ) -> tuple[QPushButton, GlassMenu]:
        """A captioned dropdown: a chip that opens one of the app's glass menus."""
        row = self._row(form, caption)
        button = QPushButton("", parent)
        button.setObjectName("prDrop")
        button.setMinimumHeight(30)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        menu = GlassMenu(button)
        self._fill_menu(menu, choices, handler)
        button.clicked.connect(opener or (lambda: popup_below(menu, button)))
        row.addWidget(button, 1)
        return button, menu

    def _open_printer_menu(self) -> None:
        """Enumerate printers on the first drop rather than on the way in."""
        if not self._printer_menu.actions():
            self._build_printer_menu()
        popup_below(self._printer_menu, self._printer_btn)

    def _build_printer_menu(self) -> None:
        names = _available_printer_names()
        self._fill_menu(
            self._printer_menu, self._printer_labels(), self._on_printer_picked
        )
        for action in self._printer_menu.actions():
            action.setChecked(action.data() == self._target_value())
        if not names:
            first = self._printer_menu.actions()[0]
            note = QAction("No printers found", self._printer_menu)
            note.setEnabled(False)
            self._printer_menu.insertAction(first, note)
        self._printer_menu.addSeparator()
        again = QAction("Look for printers again", self._printer_menu)
        again.triggered.connect(self._rescan_printers)
        self._printer_menu.addAction(again)
        self._sync_printer_note()

    def _rescan_printers(self) -> None:
        """Ask CUPS again — a printer switched on since launch is invisible."""
        forget_printers()
        # Next turn of the loop: rebuilding clears the menu, and the action
        # whose signal we are standing in is one of the ones it deletes.
        QTimer.singleShot(0, self._reload_printers)

    def _reload_printers(self) -> None:
        if self._printer_name and self._printer_name not in _available_printer_names():
            self._printer_name = ""
        self._build_printer_menu()
        self._on_printer_picked(self._printer_name)

    def _sync_printer_note(self) -> None:
        """Say why the list is one entry long, rather than letting it look broken."""
        empty = not _available_printer_names()
        self._printer_note.setVisible(empty)
        if empty:
            self._printer_note.setText(
                "No printers are set up on this computer, so this can only "
                "save a file: a PDF, images or a web page."
            )

    def _fill_menu(self, menu: GlassMenu, choices, handler) -> None:
        menu.clear()
        group = QActionGroup(menu)
        group.setExclusive(True)
        for label, value in choices:
            action = QAction(_literal(label), menu)
            action.setCheckable(True)
            action.setData(value)
            action.triggered.connect(
                lambda _checked=False, v=value: handler(v)
            )
            group.addAction(action)
            menu.addAction(action)

    def _chip_pair(
        self, parent: QWidget, row: QHBoxLayout, left: str, right: str, handler
    ) -> tuple[QPushButton, QPushButton]:
        group = QButtonGroup(parent)
        group.setExclusive(True)
        chips = []
        for text in (left, right):
            chip = QPushButton(text, parent)
            chip.setObjectName("prChip")
            chip.setCheckable(True)
            chip.setMinimumHeight(30)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.clicked.connect(lambda _checked=False, t=text: handler(t))
            group.addButton(chip)
            row.addWidget(chip)
            chips.append(chip)
        return chips[0], chips[1]

    # ── printer configuration ────────────────────────────────────────
    def _printer_labels(self) -> list[tuple[str, str]]:
        return [(name, name) for name in _available_printer_names()] + [
            (label, value) for label, value, _filter, _button in _FILE_TARGETS
        ]

    def _target_value(self) -> str:
        return f"\0{self._file_format}" if self._file_format else self._printer_name

    def _file_target(self) -> tuple[str, str, str, str]:
        value = self._target_value()
        return next(t for t in _FILE_TARGETS if t[1] == value)

    def _sync_printer(self) -> None:
        """Push every current choice onto the QPrinter, in the order Qt needs."""
        if self._printer_name:
            self._printer.setOutputFormat(QPrinter.OutputFormat.NativeFormat)
            self._printer.setPrinterName(self._printer_name)
            self._printer_btn.setText(f"{_literal(self._printer_name)}  ▾")
        else:
            self._printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            self._printer_btn.setText(f"{self._file_target()[0]}  ▾")

        if self._margins == "none":
            self._printer.setFullPage(True)
        else:
            self._printer.setFullPage(False)
            width = 0.0 if self._margins == "min" else float(self._margins)
            # Qt clamps this up to the printer's own minimum, which is exactly
            # what "Minimum" means — a 0 mm request is never honoured literally.
            self._printer.setPageMargins(
                QMarginsF(width, width, width, width), QPageLayout.Unit.Millimeter
            )

        self._printer.setCopyCount(self._copies.value())
        self._sync_hint()

    def _refresh_paper_menu(self) -> None:
        """Rebuild the paper list for the current target and keep the choice if we can."""
        if self._printer_name:
            info = QPrinterInfo.printerInfo(self._printer_name)
            sizes = [] if info.isNull() else list(info.supportedPageSizes())
        else:
            sizes = [QPageSize(size_id) for size_id in _PDF_PAPERS]
        if not sizes:
            sizes = [QPageSize(size_id) for size_id in _PDF_PAPERS]

        current = self._printer.pageLayout().pageSize()
        choices = [(size.name(), size.key()) for size in sizes]
        self._paper_sizes = {size.key(): size for size in sizes}
        self._fill_menu(self._paper_menu, choices, self._on_paper_picked)

        key = current.key() if current.key() in self._paper_sizes else None
        if key is None:
            preferred = next(
                (k for k in self._paper_sizes if k.lower() in {"a4", "iso_a4"}), None
            )
            key = preferred or next(iter(self._paper_sizes), "")
            if key:
                self._printer.setPageSize(self._paper_sizes[key])
        self._paper_btn.setText(
            f"{_literal(self._paper_sizes[key].name())}  ▾" if key else "—  ▾"
        )
        for action in self._paper_menu.actions():
            action.setChecked(action.data() == key)

    def _margin_label(self) -> str:
        return next(
            (label for label, value in _MARGIN_CHOICES if value == self._margins),
            "Minimum",
        )

    def _check_margin_action(self) -> None:
        for action in self._margin_menu.actions():
            action.setChecked(action.data() == self._margins)

    # ── handlers ─────────────────────────────────────────────────────
    def _on_printer_picked(self, name: str) -> None:
        self._file_format = name[1:] if name.startswith("\0") else ""
        if self._file_format:
            name = ""
        self._printer_name = name
        self._sync_printer()
        self._refresh_paper_menu()
        # Qt's PDF engine ignores the colour mode, so don't pretend to offer it
        # — and don't leave a greyscale preview standing over a colour file.
        if not name:
            self._printer.setColorMode(QPrinter.ColorMode.Color)
            self._colour_chip.setChecked(True)
        for chip in (self._colour_chip, self._grey_chip):
            chip.setEnabled(bool(name))
            chip.setToolTip(
                "" if name else "A PDF keeps its colours; convert when you print it"
            )
        self._refresh_duplex_menu()
        self._print_btn.setText("Print" if name else self._file_target()[3])
        self._sync_paper_rows()
        self._invalidate()

    def _sync_paper_rows(self) -> None:
        paper = not self._file_format
        for caption in _PAPER_ROWS:
            row = self._rows.get(caption)
            if row is None or (paper and caption == "Sides"):
                continue  # _refresh_duplex_menu decides that one
            if not paper:
                row.setVisible(False)
            elif caption == "Order":
                row.setVisible(self._copies.value() > 1)
            elif caption == "Sheets":
                row.setVisible(self._can_split)
            else:
                row.setVisible(True)

    def _refresh_duplex_menu(self) -> None:
        """Offer only the ways this printer can actually turn the paper over."""
        info = (
            QPrinterInfo.printerInfo(self._printer_name)
            if self._printer_name
            else QPrinterInfo()
        )
        supported = set() if info.isNull() else set(info.supportedDuplexModes())
        choices = [
            (label, value)
            for label, value in _DUPLEX_CHOICES
            if _DUPLEX_MODES[value] in supported
        ]
        offered = len(choices) > 1
        self._rows["Sides"].setVisible(offered)
        if not offered:
            self._duplex = "none"
            self._printer.setDuplex(QPrinter.DuplexMode.DuplexNone)
            return
        if self._duplex not in {value for _label, value in choices}:
            self._duplex = "none"
        self._fill_menu(self._duplex_menu, choices, self._on_duplex_picked)
        self._on_duplex_picked(self._duplex)

    def _on_duplex_picked(self, value: str) -> None:
        self._duplex = value
        self._printer.setDuplex(
            _DUPLEX_MODES.get(value, QPrinter.DuplexMode.DuplexNone)
        )
        label = next(
            (text for text, key in _DUPLEX_CHOICES if key == value), "One-sided"
        )
        self._duplex_btn.setText(f"{_literal(label)}  ▾")
        for action in self._duplex_menu.actions():
            action.setChecked(action.data() == value)

    def _on_collate(self, label: str) -> None:
        self._printer.setCollateCopies(label == "Collate")

    def _on_split(self, label: str) -> None:
        self._options.split = label == "Separate"
        set_pref("print_split_sheets", self._options.split)
        self._sheet_no = 0
        self._invalidate()
        self._sync_nav()

    def _on_paper_picked(self, key: str) -> None:
        size = self._paper_sizes.get(key)
        if size is None:
            return
        self._printer.setPageSize(size)
        self._paper_btn.setText(f"{_literal(size.name())}  ▾")
        for action in self._paper_menu.actions():
            action.setChecked(action.data() == key)
        self._invalidate()

    def _on_margins_picked(self, value: str) -> None:
        self._margins = value
        set_pref("print_margins", value)
        self._margin_btn.setText(f"{self._margin_label()}  ▾")
        self._check_margin_action()
        self._sync_printer()
        self._invalidate()

    def _on_orientation(self, label: str) -> None:
        self._printer.setPageOrientation(
            QPageLayout.Orientation.Landscape
            if label == "Landscape"
            else QPageLayout.Orientation.Portrait
        )
        self._invalidate()

    def _on_scale(self, label: str) -> None:
        self._options.fit = label == "Fit"
        set_pref("print_fit_to_page", self._options.fit)
        self._invalidate()

    def _on_colour(self, label: str) -> None:
        self._printer.setColorMode(
            QPrinter.ColorMode.GrayScale
            if label == "Greyscale"
            else QPrinter.ColorMode.Color
        )
        self._invalidate()

    def _on_header_choice(self, label: str) -> None:
        self._options.include_header = label == "Show"
        # Shared with PDF/PNG/SVG export: the same row is either page content
        # or it isn't, whichever door you left through.
        set_pref("export_page_header", self._options.include_header)
        self._invalidate()

    def _on_range_mode(self, label: str) -> None:
        if self._range_edit is not None:
            self._range_edit.setVisible(label == "Range")
            if label == "Range":
                self._range_edit.setFocus()
        self._sync_hint()

    def _step(self, delta: int) -> None:
        """Walk the sheets in order, crossing into the next page at the end."""
        nxt = self._sheet_no + delta
        if 0 <= nxt < self._sheets_for(self._index):
            self._sheet_no = nxt
        else:
            self._index = (self._index + delta) % self._page_count
            self._sheet_no = 0 if delta > 0 else self._sheets_for(self._index) - 1
        self._schedule_preview()

    def _sheets_for(self, index: int) -> int:
        """How many pieces of paper page *index* needs — asked once per page."""
        if not self._options.split or self._sheet_count is None:
            return 1
        count = self._sheet_counts.get(index)
        if count is None:
            count = max(1, int(self._sheet_count(index, self._options)))
            self._sheet_counts[index] = count
        return count

    def _sync_nav(self) -> None:
        sheets = self._sheets_for(self._index)
        self._sheet_no = min(self._sheet_no, sheets - 1)
        if self._page_count > 1 and sheets > 1:
            text = (
                f"Page {self._index + 1}/{self._page_count}"
                f" · sheet {self._sheet_no + 1}/{sheets}"
            )
        elif self._page_count > 1:
            text = f"{self._index + 1} of {self._page_count}"
        else:
            text = f"Sheet {self._sheet_no + 1} of {sheets}"
        visible = self._page_count > 1 or sheets > 1
        self._counter.setText(text if visible else "")
        for widget in (self._prev_btn, self._counter, self._next_btn):
            widget.setVisible(visible)

    def _zoom_by(self, factor: float) -> None:
        self._sheet.set_zoom(self._sheet.zoom() * factor)

    def _on_zoom_changed(self) -> None:
        self._sync_zoom_label()
        self._schedule_preview()

    def _sync_zoom_label(self) -> None:
        zoom = self._sheet.zoom()
        self._zoom_label.setText("Fit" if zoom <= 1.001 else f"{round(zoom * 100)}%")

    def _selection(self) -> list[int] | None:
        if self._range_chip is None or not self._range_chip.isChecked():
            return list(range(self._page_count))
        text = self._range_edit.text() if self._range_edit is not None else ""
        return _parse_pages(text, self._page_count)

    def _sync_hint(self) -> None:
        selection = self._selection()
        if selection is None:
            self._hint.setText("That page range doesn't fit this notebook.")
            self._hint.setProperty("bad", "true")
            self._print_btn.setEnabled(False)
        elif self._file_format:
            count = len(selection)
            noun = "page" if self._file_format == "html" else "image"
            self._hint.setText(f"{count} {noun}{'' if count == 1 else 's'}")
            self._hint.setProperty("bad", "false")
            self._print_btn.setEnabled(True)
        else:
            copies = self._copies.value()
            # A page's sheet count is only known once it has been looked at, so
            # away from that the honest thing to count is pages.
            if all(index in self._sheet_counts for index in selection) or not (
                self._options.split and self._sheet_count is not None
            ):
                sheets = sum(self._sheets_for(index) for index in selection) * copies
                self._hint.setText(f"{sheets} sheet{'' if sheets == 1 else 's'}")
            else:
                pages = len(selection)
                suffix = f" × {copies}" if copies > 1 else ""
                self._hint.setText(f"{pages} page{'' if pages == 1 else 's'}{suffix}")
            self._hint.setProperty("bad", "false")
            self._print_btn.setEnabled(True)
        style = self._hint.style()
        if style is not None:
            style.unpolish(self._hint)
            style.polish(self._hint)

    # ── preview ──────────────────────────────────────────────────────
    def _invalidate(self) -> None:
        self._cache.clear()
        # Hiding the title can shorten an endless page by a band, so the counts
        # go too; the host caches the page behind them, so re-asking is cheap.
        self._sheet_counts.clear()
        self._schedule_preview()

    def _schedule_preview(self) -> None:
        self._sync_nav()
        self._sync_hint()
        self._preview_timer.start()

    def _render_preview(self) -> None:
        size = self._sheet.render_size()
        key = (self._index, self._sheet_no, size.width(), size.height())
        pixmap = self._cache.get(key)
        if pixmap is None:
            pixmap = self._render(
                self._index, self._sheet_no, self._printer, size, self._options
            )
            if pixmap is None:
                return
            if self._printer.colorMode() == QPrinter.ColorMode.GrayScale:
                image = pixmap.toImage()
                ratio = image.devicePixelRatio()
                image = image.convertToFormat(QImage.Format.Format_Grayscale8)
                image.setDevicePixelRatio(ratio)
                pixmap = QPixmap.fromImage(image)
            if len(self._cache) >= _CACHE_LIMIT:
                self._cache.clear()
            self._cache[key] = pixmap
        self._sheet.set_pixmap(pixmap)

    def resizeEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(a0)
        self._schedule_preview()

    # ── running ──────────────────────────────────────────────────────
    def exec(self) -> PrintRequest | None:
        """Show the dialog and block until it is answered."""
        # Nothing can be clicked while a popup holds the grab (see there).
        close_active_popups()

        self.setGeometry(self._host.rect())
        # As much of the window as can be had without the card stopping being
        # a card: the sheet is what people are here to look at.
        self._card.setFixedSize(
            max(560, min(1240, self._host.width() - 72)),
            max(420, min(900, self._host.height() - 56)),
        )
        layout = self.layout()
        if layout is not None:
            layout.activate()
        self._capture_backdrop()

        self.show()
        self.raise_()
        self._print_btn.setFocus(Qt.FocusReason.OtherFocusReason)
        self._on_printer_picked(self._printer_name)

        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
            app.aboutToQuit.connect(self._cancel)
        self._play_open()

        loop = QEventLoop()
        self._loop = loop
        loop.exec()
        self._loop = None

        if app is not None:
            app.removeEventFilter(self)
            app.aboutToQuit.disconnect(self._cancel)
        self.hide()
        result = self._result
        # Deleted here rather than left on the queue — see GlassDialog.exec, on
        # which this window is modelled: a pending DeferredDelete is run by
        # whichever loop turns next, which may be after its parent has gone.
        self.deleteLater()
        QCoreApplication.sendPostedEvents(self, QEvent.Type.DeferredDelete)
        return result

    def _on_copies_changed(self, _value: int = 0) -> None:
        self._printer.setCopyCount(self._copies.value())
        order = self._rows.get("Order")
        if order is not None:
            order.setVisible(self._copies.value() > 1)
        self._sync_hint()

    def _capture_backdrop(self) -> None:
        geo = self._card.geometry()
        if geo.width() <= 0 or geo.height() <= 0:
            return
        if is_plain():
            self._backdrop = None
            self._backdrop_mean = None
            return
        self._backdrop = blur_pixmap(self._host.grab(geo), radius=22.0)
        self._backdrop_mean = mean_color(self._backdrop)

    def _play_open(self) -> None:
        end = self._card.pos()
        self._fade_effect.setEnabled(True)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide.setStartValue(end + QPoint(0, _RISE))
        self._slide.setEndValue(end)
        self._slide.setEasingCurve(spring_curve())
        self._open_anim.start()

    def _on_open_done(self) -> None:
        self._fade_effect.setEnabled(False)
        self._fade_effect.setOpacity(1.0)
        self._schedule_preview()
        # Deliberately after the first preview: enumerating printers is a trip
        # to CUPS, and the answer only changes a line of small print.
        QTimer.singleShot(260, self._sync_printer_note)

    def _cancel(self) -> None:
        self._result = None
        if self._loop is not None:
            self._loop.quit()

    def _accept(self) -> None:
        selection = self._selection()
        if selection is None:
            return

        if self._file_format:
            path = self._ask_output_path()
            if not path:
                return
            self._result = PrintRequest(
                printer=self._printer,
                pages=selection,
                options=PrintOptions(**vars(self._options)),
                export_format=self._file_format,
                export_path=path,
            )
            if self._loop is not None:
                self._loop.quit()
            return

        pdf_path = ""
        if not self._printer_name:
            pdf_path = self._ask_output_path()
            if not pdf_path:
                return
            self._printer.setOutputFileName(pdf_path)
        else:
            self._printer.setOutputFileName("")

        self._printer.setCopyCount(self._copies.value())
        self._result = PrintRequest(
            printer=self._printer,
            pages=selection,
            options=PrintOptions(**vars(self._options)),
            pdf_path=pdf_path,
        )
        if self._loop is not None:
            self._loop.quit()

    def _ask_output_path(self) -> str:
        """Pick the output file — with our input filter off, so it can be used."""
        label, _value, file_filter, _button = self._file_target()
        suffix = "." + (self._file_format or "pdf")
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        try:
            base = f"{self._start_dir}/{self._doc_name}{suffix}" if self._start_dir else ""
            path, _ = QFileDialog.getSaveFileName(
                self, label.rstrip("…"), base, file_filter
            )
        finally:
            if app is not None:
                app.installEventFilter(self)
        if path and not path.lower().endswith(suffix):
            path += suffix
        return path

    # ── events ───────────────────────────────────────────────────────
    def _is_ours(self, widget: QWidget) -> bool:
        if widget is self or self.isAncestorOf(widget):
            return True
        # A GlassMenu is its own top-level window, so isAncestorOf() stops at it.
        popup = QApplication.activePopupWidget()
        return popup is not None and (widget is popup or popup.isAncestorOf(widget))

    def eventFilter(self, a0, a1) -> bool:  # noqa: N802 (Qt override)
        if a1 is None or not isinstance(a0, QWidget):
            return False
        if self._is_ours(a0):
            if a1.type() == QEvent.Type.KeyPress:
                key = a1.key()
                if key == Qt.Key.Key_Escape:
                    self._cancel()
                    return True
                if key in {Qt.Key.Key_Return, Qt.Key.Key_Enter} and not isinstance(
                    a0, QLineEdit
                ):
                    self._accept()
                    return True
            return False
        # Everything behind the dialog is inert until it is answered — a stray
        # tablet press would otherwise land on the page as a stroke.
        return a1.type() in _BLOCKED

    def mousePressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if a0 is not None and not self._card.geometry().contains(a0.pos()):
            self._cancel()
            return
        if a0 is not None:
            a0.accept()

    # ── theme & paint ────────────────────────────────────────────────
    def _apply_theme(self, t: Theme) -> None:
        dark = t.dark
        text, muted, border, accent = t.text, t.muted, t.border, t.accent
        hover_fill, hover_edge = t.hover_fill, t.hover_edge
        field, field_edge = t.chip_fill, t.chip_edge
        groove = "rgba(0, 0, 0, 45)" if dark else "rgba(61, 57, 41, 28)"
        handle = "rgba(255, 255, 255, 60)" if dark else "rgba(61, 57, 41, 60)"

        # Near-solid, unlike the app's other glass: this card is a workspace of
        # its own, and the page showing through it competes with the sheet.
        self._tint = t.card_tint(247, 244)
        self._sheet.set_dark(dark)

        r = css_radius
        self.setStyleSheet(f"""
            QWidget#printDialog, QWidget#printCard, QWidget#prSettings,
            QWidget#prRow {{
                background: transparent;
            }}
            QLabel {{
                background: transparent; color: {text}; font-size: 13px;
                font-family: {font_stack_css(SANS)};
            }}
            QLabel#prTitle {{ font-size: 15px; font-weight: 600; }}
            QLabel#prCaption {{ color: {muted}; font-size: 12px; }}
            QLabel#prCounter {{ color: {muted}; font-size: 12px; }}
            QLabel#prHint {{ color: {muted}; font-size: 12px; }}
            QLabel#prNote {{
                color: {muted}; font-size: 11px; padding: 0px 0px 2px 0px;
            }}
            QLabel#prHint[bad="true"] {{ color: {accent}; }}
            QPushButton, QToolButton {{
                font-size: 12px; border-radius: {r(9)}px; padding: 0px 10px;
                background: {css_color(field)};
                border: 1px solid {css_color(field_edge)};
                color: {text};
            }}
            QPushButton:hover, QToolButton:hover {{
                background: {css_color(hover_fill)};
                border-color: {css_color(hover_edge)};
            }}
            QPushButton:disabled {{ color: {muted}; }}
            QPushButton#prDrop {{ text-align: left; padding: 0px 10px; }}
            QPushButton#prChip:checked {{
                background: {accent}; border-color: {accent};
                color: #fffaf6; font-weight: 600;
            }}
            QPushButton#prPrimary {{
                background: {accent}; border: none; color: #fffaf6;
                font-size: 13px; font-weight: 600; padding: 0px 18px;
                border-radius: {r(10)}px;
            }}
            QPushButton#prPrimary:disabled {{
                background: {css_color(field)}; color: {muted};
            }}
            QPushButton#prGhost {{
                background: transparent; border: 1px solid {border};
                color: {muted}; font-size: 13px; padding: 0px 16px;
                border-radius: {r(10)}px;
            }}
            QPushButton#prGhost:hover {{
                color: {text}; background: {css_color(hover_fill)};
            }}
            QToolButton#prClose, QToolButton#prNav, QToolButton#prZoom {{
                background: transparent; border: none; color: {muted};
                font-size: 15px; border-radius: {r(13)}px; padding: 0px;
            }}
            QToolButton#prZoom {{ font-size: 12px; }}
            QToolButton#prClose:hover, QToolButton#prNav:hover,
            QToolButton#prZoom:hover {{
                color: {text}; background: {css_color(hover_fill)};
            }}
            QSpinBox#prSpin, QLineEdit#prRange {{
                background: {css_color(field)};
                border: 1px solid {css_color(field_edge)};
                border-radius: {r(9)}px; color: {text}; padding: 5px 8px;
                font-size: 12px;
                selection-background-color: {accent}; selection-color: #fffaf6;
            }}
            QSpinBox#prSpin:focus, QLineEdit#prRange:focus {{
                border-color: {accent};
            }}
            QScrollArea#prScroll {{ border: none; background: transparent; }}
            QScrollBar:vertical {{
                border: none; width: 8px; margin: 0px; border-radius: {r(4)}px;
                background: {groove};
            }}
            QScrollBar::handle:vertical {{
                background: {handle}; min-height: 20px; border-radius: {r(4)}px;
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0px;
            }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
                background: transparent;
            }}
        """)

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), self._scrim)
        card = QRectF(self._card.geometry()).adjusted(0.5, 0.5, -0.5, -0.5)
        paint_shadow(painter, card, RADIUS, self._dark)
        paint_glass(
            painter,
            card,
            RADIUS,
            self._backdrop,
            tinted(self._tint, self._backdrop_mean),
            self._dark,
        )
        painter.end()
