"""Canvas scene — the data-bearing layer beneath the view.

Bridges the data model (Page) and the Qt graphics items, and owns undo/redo.
The paper under the page is painted by core/paper_background.py.
"""

from __future__ import annotations

import math
import re
import time
import uuid
from collections.abc import Callable
from contextlib import contextmanager, suppress
from typing import Any

from PySide6.QtCore import (
    QByteArray,
    QLineF,
    QMimeData,
    QPoint,
    QPointF,
    QRectF,
    QSizeF,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QTextCursor,
    QTextListFormat,
)
from .qt_compat import hand_clipboard_back, is_deleted, parent_item
from PySide6.QtWidgets import QApplication, QGraphicsItem, QGraphicsScene

from . import arrivals, feature_use, motion, paint_stats
from .canvas_audit import CanvasAudit

from ..io.templates import FillIns
from ..model import page_links
from ..model.media_item import MediaItem
from ..model.page import (
    COLUMN_LAYOUTS,
    Page,
    PageLayout,
    PageLink,
    RulerStyle,
)
from ..model.stroke import Stroke
from ..model.text_box import TextBox
from . import pdf_render
from .accent import accent
from .media_item_graphics import MediaGraphicsItem
from .navigation_controller import Candidate, LinkPages
from .page_header_item import PageHeaderItem
from .example_tips import Tip, TipItem
from .page_metadata_item import PageMetadataItem
from . import page_bounds, ruler
from .paper_background import PaperBackground
from .paste_ghost import PasteGhost, render_items
from . import text_commands, text_dpi
from .preferences import get_pref
from .spell_checker import resolve_language
from .stroke_item import StrokeItem, view_device_scale
from .text_box_item import TextBoxItem, changed_span
from .undo import (
    MEDIA,
    STROKE,
    TEXT,
    AddItems,
    ChangeItems,
    Command,
    Entry,
    Patch,
    RemoveItems,
    Steps,
    UndoStack,
)


_KIND_NAMES = {STROKE: "stroke", TEXT: "text box", MEDIA: "image"}


def _describe(entries: list[Entry], verb: str) -> str:
    """A label for the history, e.g. "Delete 3 items"."""
    if len(entries) == 1:
        return f"{verb} {_KIND_NAMES.get(entries[0].kind, 'item')}"
    return f"{verb} {len(entries)} items"


_FIXED_PAGE_PADDING = 220.0
# Side of one leaf of the hit-test index, in scene units. Qt's automatic depth
# stays at 5 whatever the scene holds, which on an infinite page (10000 wide)
# put every stroke in the same leaf: each hover, click, scroll step and region
# redraw then asked every item for its bounds, in Python.
_INDEX_LEAF_SIDE = 128.0
_INDEX_DEPTH_RANGE = (5, 16)
_NON_FIXED_INITIAL_HALF_SPAN = 5000.0
_NON_FIXED_SCENE_MARGIN = 220.0
# Someone else's writing landing in the open page — an assistant over MCP,
# a sync from another device — is marked by a slim bar in the margin beside
# the new lines, the way a collaborative editor marks a change. Sizes are in
# screen pixels: an indicator is chrome, and does not grow with the zoom.
_ARRIVAL_BAR_PX = 3.0
_ARRIVAL_GAP_PX = 8.0
_ARRIVAL_ICON_PX = 13.0
_ARRIVAL_ICON_GAP_PX = 5.0
_ARRIVAL_IN_MS = 200  # appearing with the text
_ARRIVAL_OUT_MS = 900  # stepping aside once the page is worked on again
# A mark is on screen at least this long before an edit can dismiss it.
_ARRIVAL_MIN_S = 4.0

_HEADER_TOP_MARGIN = 34.0
_HEADER_LEFT_MARGIN = 26.0

_SCENE_THEME_LIGHT = {
    "empty": "#ece9df",
    "fixed_workspace": "#e6e2d6",
    "fixed_shadow": QColor(60, 50, 40, 28),
    "page_fill": "#fbfaf4",
    "fixed_border": "#dad9d4",
    "template_surround": "#ece9df",
    "template_strip": "#fbfaf4",
    "template_border": "#e1ded2",
    "grid": "#e6e2d5",
    "dot_grid": "#cdc9bb",
    "lined": "#ddd9c9",
    "rule": "#d0ccbb",
    "music": "#d4cfbd",
    "text_default": "#2a2620",
}

_SCENE_THEME_DARK = {
    "empty": "#1f1e1d",
    "fixed_workspace": "#1b1b19",
    "fixed_shadow": QColor(0, 0, 0, 50),
    "page_fill": "#2a2a27",
    "fixed_border": "#3e3e38",
    "template_surround": "#1b1b19",
    "template_strip": "#2a2a27",
    "template_border": "#3e3e38",
    "grid": "#34332e",
    "dot_grid": "#45443d",
    "lined": "#3a3933",
    "rule": "#454339",
    "music": "#45443d",
    "text_default": "#ece9e1",
}


def _arrived_span(before: str | None, after: str) -> tuple[int, int] | None:
    """The run of *after* that was not in *before*, as (start, end).

    Common prefix and suffix, which is all an append or an insertion needs:
    whatever is left in the middle is what appeared. A box that is new to
    the page is new all through, and text that only shrank marks nothing —
    there is no line left to put a bar beside.
    """
    if before is None:
        return (0, len(after)) if after else None
    if before == after:
        return None
    limit = min(len(before), len(after))
    head = 0
    while head < limit and before[head] == after[head]:
        head += 1
    tail = 0
    while tail < limit - head and before[-1 - tail] == after[-1 - tail]:
        tail += 1
    end = len(after) - tail
    # A run starting at a paragraph break is text in the block *after* it —
    # keeping the break would put a bar beside the line above the new one.
    while head < end and after[head] == "\n":
        head += 1
    return (head, end) if end > head else None


def _paint_arrival_icon(painter: QPainter, colour: QColor, by_assistant: bool) -> None:
    """Who wrote the lines beside it, on a 16-unit square: a spark for an
    assistant, two arrows going round for sync."""
    path = QPainterPath()
    if by_assistant:
        for cx, cy, r, w in ((6.8, 9.0, 6.4, 1.5), (13.2, 3.2, 2.6, 0.7)):
            path.moveTo(cx, cy - r)
            path.quadTo(cx + w, cy - w, cx + r, cy)
            path.quadTo(cx + w, cy + w, cx, cy + r)
            path.quadTo(cx - w, cy + w, cx - r, cy)
            path.quadTo(cx - w, cy - w, cx, cy - r)
        painter.drawPath(path)
        return
    ring = QRectF(2.5, 2.5, 11.0, 11.0)
    for start in (20.0, 200.0):
        path.arcMoveTo(ring, start)
        path.arcTo(ring, start, 130.0)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(colour, 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
    painter.drawPath(path)
    # A head where each arc sets out, pointing back along it.
    heads = QPainterPath()
    for side in (1.0, -1.0):
        heads.moveTo(8.0 + side * 2.6, 8.0 - side * 2.4)
        heads.lineTo(8.0 + side * 7.8, 8.0 - side * 2.4)
        heads.lineTo(8.0 + side * 5.2, 8.0 + side * 1.6)
        heads.closeSubpath()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(colour)
    painter.drawPath(heads)


# One clipboard for every canvas, not one per scene. Split the window and there
# are two scenes and still only one user: a clipboard per scene means copying
# in one half and pasting in the other quietly does nothing.
_SHARED_CLIPBOARD: list[dict[str, Any]] = []


class _TextSession:
    """A text box open for editing, as of its last undo step."""

    def __init__(self, box: TextBox, html: str, plain: str, new: bool, depth: int):
        self.box = box
        self.html = html
        self.equations = dict(box.equations)
        self.plain = plain
        # Blank when opened: its first words bring the box into being, so they
        # undo to no box at all rather than an empty one.
        self.new = new
        self.depth = depth  # the history's length as the session opened


def _describe_typing(before: str, after: str) -> str:
    """A history label for one run of typing, e.g. 'Type "hello world"'."""
    start, old_end, new_end = changed_span(before, after)
    gone, came = before[start:old_end], after[start:new_end]
    if came and gone:
        return "Edit text"
    raw = came or gone
    if not raw:
        return "Format text"
    shown = " ".join(raw.split())
    if not shown:
        return "New line" if "\n" in raw or "\u2029" in raw else "Type space"
    if len(shown) > 24:
        shown = shown[:23] + "…"
    return f'{"Type" if came else "Delete"} "{shown}"'


class _CopyExtras:
    """What a paste needs beyond the payload: the scene rect the copy spanned,
    so it can be centred somewhere new, and a picture of it to place by."""

    bounds = QRectF()
    preview: QPixmap | None = None


_SHARED_COPY = _CopyExtras()
# Put on the system clipboard by a canvas copy. Its absence at paste time means
# something was copied since — a screenshot, a file — and that is what to paste.
CANVAS_COPY_MIME = "application/x-penultimate-canvas-copy"


class CanvasScene(QGraphicsScene):
    """Custom scene that draws page backgrounds and manages undo."""

    # (media item, selected text) -> [(label, callback)]: extra entries for a
    # PDF card's menu, from a feature the window owns. None while it is off.
    context_extras = None
    # () -> None: ask the AI Studio about what is selected. None while it is off,
    # and the selection pill only offers Ask while it is set.
    ask_about_selection = None

    stroke_added = Signal()
    ruler_center_changed = Signal()
    ruler_angle_changed = Signal(float)
    media_changed = Signal()
    # A PDF card's menu asking for its selected text to be highlighted; the
    # window knows the highlighter's colour.
    pdf_highlight_requested = Signal(object)
    page_title_changed = Signal(str)
    add_page_below_requested = Signal(str)
    remove_last_sheet_requested = Signal()
    delete_current_page_requested = Signal()
    text_format_changed = Signal(bool, bool, bool)
    text_color_state_changed = Signal(str)  # caret/selection ink for toolbar
    navigation_requested = Signal(str, str)  # "page"|"tag"|"*_uid"|"url", target
    connection_add_requested = Signal(QPointF)  # scene anchor for the picker
    history_requested = Signal(str)  # page uid
    # The open notebook's pages, for scenes no window wires up: previews, print
    # and export show the links of the pages they load too.
    notebook_links: LinkPages | None = None

    link_hovered = Signal(str, QRectF)  # page uid ("" on leaving), the chip
    contents_requested = Signal()  # the files and links of the current page
    tip_pressed = Signal(str)  # an example page's label, by its kind
    plot_table_requested = Signal(object)  # a table_series.TableData
    title_chip_pressed = Signal(int, QPoint)  # a template title's: where in it, on screen
    content_changed = Signal()  # text edited/formatted — for save-status
    undo_availability_changed = Signal()  # undo/redo buttons enable state
    # A tool asking the window to hand the canvas to another one (ToolType).
    tool_change_requested = Signal(object)
    # A select gesture finished having put everything down. Not the same as
    # clearSelection, which also fires halfway through starting a new lasso.
    selection_emptied = Signal()
    # The scene now holds a different page (or none). Anything keeping its own
    # items in the scene must rebuild: load_page clear()s them out from under it.
    page_loaded = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.current_page: Page | None = None
        # The page that is a template being edited, when one is: its title is
        # made of parts, and it has no tags or links of its own.
        self.template_page: Page | None = None
        self.template_fill: tuple[FillIns, str] | None = None
        self.sceneRectChanged.connect(self._fit_index_to_rect)
        self._audit = CanvasAudit(self)
        self.stroke_added.connect(self._audit.schedule)
        # The selected text box, if any — asked on every hover, and finding it
        # meant walking selectedItems(), which is every stroke of a big lasso.
        self._selected_box: TextBoxItem | None = None
        self._selected_box_known = False
        self.selectionChanged.connect(self._forget_selected_box)
        self._spell_check_enabled = False
        self.saves_words = True  # False hides Add to Dictionary, for practice
        self._spell_check_language = resolve_language(get_pref("spell_language"))
        self._selection_outline_color = QColor(0, 120, 215, 220)
        self._selection_handle_fill_color = QColor("#ffffff")
        self._selection_handle_border_color = QColor(0, 120, 215, 240)
        self._selection_guide_color = QColor(0, 120, 215, 200)
        self._theme_is_dark = False
        self._paper = PaperBackground(_SCENE_THEME_LIGHT)
        self._theme_colors = dict(_SCENE_THEME_LIGHT)
        # {text box uid: (start, end)} for text that arrived from outside,
        # and the one fade they share. Held by uid rather than by item so a
        # page reload does not take them with it.
        self._arrivals: dict[str, list[arrivals.Run]] = {}
        self._arrival_page: str | None = None
        self._arrival_born = 0.0
        self._arrival_alpha = 0.0
        self._arrival_anim: QVariantAnimation | None = None
        self._arrival_then = None
        self._arrival_dismissing = False
        self._arrival_dismiss_timer: QTimer | None = None
        # A search hit in handwriting: the index knows where the words are but
        # there is no item to ask, so the flash is the scene's to paint.
        self._flash_rect: QRectF | None = None
        self._flash_alpha = 0.0
        self._flash_anim: QVariantAnimation | None = None
        self._suppress_interactive_foreground = False
        # Export-only: drops UI affordances that are not page content (the
        # connections row's "+" chip). Distinct from the foreground flag, which
        # the pan render buffer also sets and re-draws over.
        self._suppress_ui_affordances = False
        self._suppress_media_badges = False
        # Export-only: leaves out the page title and the connections row
        # entirely. They are content rather than chrome, so this is a choice the
        # user makes per print/export, not something an export scene assumes.
        self._suppress_page_header = False
        # Set by prepare_media_for_export(): this scene is rendered once into a
        # pixmap and never repainted, so media renders here must be synchronous.
        self._is_offscreen_render_target = False
        self._skip_background = False  # see render_content
        self._ruler_handles = ruler.Handles()
        self._page_header_item: PageHeaderItem | None = None
        self._page_metadata_item: PageMetadataItem | None = None
        self._tips: list[TipItem] = []
        # Point size applied to newly created text boxes (chosen in the toolbar).
        self._default_text_point_size: float | None = None
        self._default_text_family = ""
        # Injected by the window, which alone knows the notebook: uid -> title
        # for the connection chips, and the pages a link in text can name.
        self._connection_resolver: Callable[[str, str], str | None] | None = None
        self._link_pages: LinkPages | None = None

        # One history per page, kept across page switches and keyed by uid.
        # Commands address model objects, not items, so a stack outliving the
        # items its page was showing is fine — see core/undo.py.
        self._undo_stacks: dict[str, UndoStack] = {}
        self._undo: UndoStack | None = None
        # uid → live graphics item, so a command can find what shows its model.
        self._items_by_uid: dict[str, Any] = {}
        self._text_session: _TextSession | None = None

        # Deferred stroke-path simplification (see StrokeItem.ensure_simplified):
        # debounced so page loads and drags never pay the cost inline, then
        # chewed through in small time-budgeted batches.
        self._simplify_timer = QTimer(self)
        self._simplify_timer.setSingleShot(True)
        self._simplify_timer.timeout.connect(self._simplify_stroke_batch)
        # Strokes waiting for it. A queue rather than a sweep of items(): each
        # batch used to re-walk every stroke from the top to find the next one.
        self._simplify_pending: set[StrokeItem] = set()
        self._cache_modes_stale = False

    def _fit_index_to_rect(self, rect: QRectF) -> None:
        area = max(rect.width() * rect.height(), 1.0)
        depth = math.ceil(math.log2(area / (_INDEX_LEAF_SIDE * _INDEX_LEAF_SIDE)))
        low, high = _INDEX_DEPTH_RANGE
        depth = max(low, min(high, depth))
        if depth != self.bspTreeDepth():
            self.setBspTreeDepth(depth)

    # ── Deferred stroke simplification ───────────────────────────────

    _SIMPLIFY_DEBOUNCE_MS = 200
    _SIMPLIFY_BUDGET_S = 0.008

    def schedule_stroke_simplification(self) -> None:
        """(Re)arm the idle pass after the zoom settles or a page loads: both
        change the device size each stroke's cache would allocate, so every
        stroke's cache mode is re-evaluated as well."""
        self._cache_modes_stale = True
        self._simplify_timer.start(self._SIMPLIFY_DEBOUNCE_MS)

    def queue_stroke_simplification(self, item: StrokeItem) -> None:
        """A settled stroke path (re)entered the scene or was rebuilt."""
        self._simplify_pending.add(item)
        self._simplify_timer.start(self._SIMPLIFY_DEBOUNCE_MS)

    def resume_stroke_simplification(self) -> None:
        """The view moved: strokes it skipped as off-screen may be on it now."""
        if self._simplify_pending and not self._simplify_timer.isActive():
            self._simplify_timer.start(self._SIMPLIFY_DEBOUNCE_MS)

    def _visible_scene_rect(self) -> QRectF:
        rect = QRectF()
        for view in self.views():
            viewport = view.viewport()
            if viewport is not None and view.isVisible():
                rect = rect.united(view.mapToScene(viewport.rect()).boundingRect())
        return rect

    def _simplify_stroke_batch(self) -> None:
        if self._cache_modes_stale:
            self._cache_modes_stale = False
            views = self.views()
            view_scale = view_device_scale(views[0]) if views else 1.0
            for item in self.items():
                if isinstance(item, StrokeItem):
                    item.refresh_cache_mode(view_scale)
        pending = self._simplify_pending
        if not pending:
            return
        # Only what is on screen: a simplified path pays off when its cache is
        # re-rasterised, which an off-screen stroke never is. The rest wait for
        # the view to come to them (resume_stroke_simplification).
        visible = self._visible_scene_rect()
        if visible.isEmpty():
            return
        deadline = time.perf_counter() + self._SIMPLIFY_BUDGET_S
        for item in self.items(visible, Qt.ItemSelectionMode.IntersectsItemBoundingRect):
            if item not in pending:
                continue
            pending.discard(item)
            if item.ensure_simplified() and time.perf_counter() >= deadline:
                self._simplify_timer.start(16)
                return
        pending.difference_update(
            [item for item in pending if is_deleted(item) or item.scene() is not self]
        )

    # ── Page loading ─────────────────────────────────────────────────

    def load_page(self, page: Page) -> None:
        """Clear the scene and load all strokes from *page*."""
        if self.current_page is not None:
            self.commit_page_header_edit()
            self.sync_text_items_to_model()
        # Marks belong to the page they were made on. A reload of the same
        # one keeps them — that is the whole reason they are held by uid.
        if page.uid != self._arrival_page:
            self.clear_text_arrivals()
        self.clear()
        self._simplify_pending.clear()
        self.current_page = page
        self._ruler_handles = ruler.Handles()
        self._use_undo_stack_for(page)

        sz = page.size_px
        if sz is not None:
            page_rect = QRectF(0.0, 0.0, float(sz[0]), float(sz[1]))
            self.setSceneRect(
                page_rect.adjusted(
                    -_FIXED_PAGE_PADDING,
                    -_FIXED_PAGE_PADDING,
                    _FIXED_PAGE_PADDING,
                    _FIXED_PAGE_PADDING,
                )
            )
        else:
            self.setSceneRect(self._initial_non_fixed_scene_rect(page))

        # Media first, so strokes and text boxes can find their parents.
        self._items_by_uid = {}
        for media_item in page.media_items:
            self._build_item(MEDIA, media_item)
        for stroke in page.strokes:
            self._build_item(STROKE, stroke)
        for text_box in page.text_boxes:
            self._build_item(TEXT, text_box)

        self._page_header_item = None
        self._page_metadata_item = None
        self._tips = []
        if page is self.template_page and self.template_fill is not None:
            from .template_title import TemplateTitleItem

            title_item = TemplateTitleItem(page.title, *self.template_fill)
            title_item.apply_theme_text_color(self._theme_colors["text_default"])
            self.addItem(title_item)
            self._page_header_item = title_item
            self._position_page_header_item()
        elif not self._suppress_page_header:
            header_item = PageHeaderItem(page.title)
            header_item.apply_theme_text_color(self._theme_colors["text_default"])
            self.addItem(header_item)
            self._page_header_item = header_item

            metadata_item = PageMetadataItem()
            metadata_item.apply_theme_text_color(self._theme_colors["text_default"])
            self.addItem(metadata_item)
            metadata_item.set_theme_mode(self._theme_is_dark)
            self._page_metadata_item = metadata_item
            # After addItem: resolving a link's title goes back through the scene.
            metadata_item.set_connections(page.tags, page.links)

            self._position_page_header_item()

        self.ensure_scene_rect_covers_non_fixed_content()
        self._repaint_all_views()
        # Evaluate each stroke's cache mode at the current zoom (an oversized
        # stroke loaded zoomed-in must drop the device cache), even if none
        # needs simplification.
        self.schedule_stroke_simplification()
        self._audit.schedule()
        self.page_loaded.emit()

    @staticmethod
    def _template_scene_x_bounds(
        page: Page, side_margin: float = _FIXED_PAGE_PADDING
    ) -> tuple[float, float] | None:
        if page.layout not in COLUMN_LAYOUTS:
            return None
        template_size = page.layout_template_size_px
        if template_size is None:
            return None
        width = float(template_size[0])
        return (-side_margin, width + side_margin)

    def horizontal_edges(self) -> tuple[float | None, float | None]:
        """(left, right) of the paper in scene x, None on a side that is open.

        The view asks so it can stop handing out a screen of empty canvas past
        an edge. See core/page_bounds.py for which layouts have which.
        """
        left, _, right, _ = page_bounds.edges(self.current_page)
        return left, right

    def vertical_edges(self) -> tuple[float | None, float | None]:
        """(top, bottom) of the paper in scene y, None on a side that is open."""
        _, top, _, bottom = page_bounds.edges(self.current_page)
        return top, bottom

    def has_bounded_width(self) -> bool:
        """True when the page is a column of a known width, not an open plane."""
        left, right = self.horizontal_edges()
        return left is not None and right is not None

    def recalculate_scene_rect(self) -> None:
        if self.current_page is None:
            return
        sz = self.current_page.size_px
        if sz is not None:
            page_rect = QRectF(0.0, 0.0, float(sz[0]), float(sz[1]))
            self.setSceneRect(
                page_rect.adjusted(
                    -_FIXED_PAGE_PADDING,
                    -_FIXED_PAGE_PADDING,
                    _FIXED_PAGE_PADDING,
                    _FIXED_PAGE_PADDING,
                )
            )
        else:
            self.ensure_scene_rect_covers_non_fixed_content()

    def _initial_non_fixed_scene_rect(self, page: Page) -> QRectF:
        if page.layout == PageLayout.SEMI_INFINITE:
            return QRectF(
                0.0, 0.0, _NON_FIXED_INITIAL_HALF_SPAN, _NON_FIXED_INITIAL_HALF_SPAN
            )
        x_bounds = self._template_scene_x_bounds(page)
        if x_bounds is not None:
            left, right = x_bounds
            return QRectF(
                left,
                -_NON_FIXED_INITIAL_HALF_SPAN,
                right - left,
                _NON_FIXED_INITIAL_HALF_SPAN * 2.0,
            )
        return QRectF(
            -_NON_FIXED_INITIAL_HALF_SPAN,
            -_NON_FIXED_INITIAL_HALF_SPAN,
            _NON_FIXED_INITIAL_HALF_SPAN * 2.0,
            _NON_FIXED_INITIAL_HALF_SPAN * 2.0,
        )

    def _header_anchor_x_for_page(self, page: Page) -> tuple[float, bool]:
        # The same axis text written in from outside is placed on, so the
        # title is never off to one side of the note beneath it.
        anchor, centered = page.content_anchor_x()
        return (anchor if centered else anchor + _HEADER_LEFT_MARGIN), centered

    def _header_width_for_page(self, page: Page) -> float:
        if page.layout in COLUMN_LAYOUTS:
            template = page.layout_template_size_px
            if template is not None:
                return float(template[0])
        size = page.size_px
        if size is not None:
            return float(size[0])
        return PageHeaderItem.DEFAULT_MAX_WIDTH

    def reflow_page_header(self) -> None:
        """Public hook the header item calls as its text wraps mid-edit."""
        self._position_page_header_item()

    def _position_page_header_item(self) -> None:
        page = self.current_page
        header = self._page_header_item
        metadata = self._page_metadata_item
        if page is None or header is None:
            return
        header.set_max_width(self._header_width_for_page(page))
        x_anchor, centered = self._header_anchor_x_for_page(page)
        # The chip row below is anchored, not centred, so the title has to be
        # laid out on the same axis or the two do not line up.
        header.set_alignment(centered)
        y = _HEADER_TOP_MARGIN
        width = header.boundingRect().width()
        x = x_anchor - (width * 0.5) if centered else x_anchor
        header.setPos(QPointF(x, y))

        if metadata is not None:
            # Clear of the title's underline, which is drawn inside the header's
            # own bounding rect — 4px used to run it straight through the chips.
            my = y + header.boundingRect().height() + 10.0
            m_width = metadata.boundingRect().width()
            mx = x_anchor - (m_width * 0.5) if centered else x_anchor
            metadata.setPos(QPointF(mx, my))

    def commit_page_header_edit(self) -> None:
        """A title still being typed is kept when the page goes, not dropped
        with the item — the title only reaches the model on commit."""
        header = self._page_header_item
        if header is not None and not is_deleted(header):
            header.commit_if_editing()

    def set_page_header_title(self, title: str, *, emit_signal: bool = True) -> None:
        page = self.current_page
        if page is None:
            return
        normalized = title.strip() or "Untitled"
        changed = page.title != normalized
        page.title = normalized
        if self._page_header_item is not None:
            self._page_header_item.set_title_from_model(normalized)
            self._position_page_header_item()
        if changed and emit_signal:
            self.page_title_changed.emit(normalized)

    @property
    def page_title_item(self) -> PageHeaderItem | None:
        return self._page_header_item

    def set_template_title(self, raw: str) -> None:
        """The template's title was edited: *raw* is it with its fill-ins."""
        page = self.current_page
        if page is None or page is not self.template_page or page.title == raw:
            return
        page.title = raw
        self.content_changed.emit()

    def edit_title_blank(self, blank: str) -> bool:
        """Open the title for typing with its first *blank* selected."""
        header = self._page_header_item
        at = header.toPlainText().find(blank) if header is not None else -1
        if at < 0:
            return False
        header.begin_editing()
        cursor = header.textCursor()
        cursor.setPosition(at)
        cursor.setPosition(at + len(blank), QTextCursor.MoveMode.KeepAnchor)
        header.setTextCursor(cursor)
        return True

    # ── Connections (the tag/link chip row) ──────────────────────────
    def set_connection_resolver(self, resolver) -> None:
        """Inject uid -> title lookup; only MainWindow knows the notebook."""
        self._connection_resolver = resolver

    def resolve_connection_title(self, kind: str, uid: str) -> str:
        resolver = self._connection_resolver
        return (resolver(kind, uid) or "") if resolver is not None else ""

    def request_connection_picker(self, scene_pos: QPointF) -> None:
        self.connection_add_requested.emit(scene_pos)

    def request_page_history(self) -> None:
        if self.current_page is not None:
            self.history_requested.emit(self.current_page.uid)

    def add_page_connection(self, kind: str, value: str) -> None:
        page = self.current_page
        if page is None or not value:
            return
        if kind == "tag":
            if value in page.tags:
                return
            page.tags.append(value)
        elif kind in {"page", "section"}:
            if any(link.kind == kind and link.uid == value for link in page.links):
                return
            page.links.append(PageLink(kind=kind, uid=value))
        else:
            return
        self.refresh_page_connections()

    def remove_page_connection(self, kind: str, value: str) -> None:
        page = self.current_page
        if page is None:
            return
        if kind == "tag":
            if value not in page.tags:
                return
            page.tags = [tag for tag in page.tags if tag != value]
        else:
            before = len(page.links)
            page.links = [
                link
                for link in page.links
                if not (link.kind == kind and link.uid == value)
            ]
            if len(page.links) == before:
                return
        self.refresh_page_connections()

    @property
    def connections_row(self) -> PageMetadataItem | None:
        """The chips under the page title, where this scene shows a title."""
        return self._page_metadata_item

    def set_contents_count(self, count: int) -> None:
        """Show how many files and links the page has, under the title."""
        page, item = self.current_page, self._page_metadata_item
        if page is None or item is None or not item.set_contents_count(count):
            return
        item.set_connections(page.tags, page.links)
        self._position_page_header_item()

    def show_tips(self, tips: list[Tip]) -> None:
        """Label the page with *tips*; one that is no longer among them fades."""
        for item in [item for item in self._tips if item.tip not in tips]:
            self._tips.remove(item)
            item.leave()
        shown = [item.tip for item in self._tips]
        for tip in tips:
            if tip not in shown:
                item = TipItem(tip)
                self.addItem(item)
                self._tips.append(item)

    def tip_at(self, pos: QPointF, slop: float = 0.0) -> int:
        """Index of the label at *pos*, or -1."""
        return next(
            (
                index for index, item in enumerate(self._tips)
                if item.label_rect.adjusted(-slop, -slop, slop, slop).contains(pos)
            ),
            -1,
        )

    def press_tip(self, index: int) -> None:
        if 0 <= index < len(self._tips):
            self.tip_pressed.emit(self._tips[index].tip.kind)

    def tip_rect(self, kind: str) -> QRectF | None:
        """Where the label of that kind is on the page, if it is on it."""
        return next((item.label_rect for item in self._tips if item.tip.kind == kind), None)

    def refresh_page_connections(self) -> None:
        page = self.current_page
        item = self._page_metadata_item
        if page is None or item is None:
            return
        item.set_connections(page.tags, page.links)
        self.media_changed.emit()  # marks dirty so the change is autosaved
        self._position_page_header_item()

    def header_anchor_position(self) -> QPointF | None:
        page = self.current_page
        if page is None:
            return None
        x_anchor, _ = self._header_anchor_x_for_page(page)
        return QPointF(x_anchor, _HEADER_TOP_MARGIN)

    def placement_snap(
        self, centre: QPointF, size: QSizeF, reach: float
    ) -> tuple[QPointF, list[QLineF]]:
        """Where a card of *size* aimed at *centre* should land.

        Within *reach* its middle snaps onto a centred title's axis (its left
        edge under a left-aligned title, on Semi-Infinite) and its top to just
        under the title band; anywhere else it lands exactly where it is aimed,
        except that it never covers the title. Returns that point and the
        guide lines that show a snap.
        """
        page = self.current_page
        if page is None:
            return centre, []
        half_w, half_h = size.width() / 2.0, size.height() / 2.0
        x, y = centre.x(), centre.y()
        anchor, centred = self._header_anchor_x_for_page(page)
        target_x = anchor if centred else anchor + half_w
        snapped_x = abs(x - target_x) <= reach
        if snapped_x:
            x = target_x
        top = self.content_safe_top_y()
        card = QRectF(x - half_w, y - half_h, size.width(), size.height())
        band = QRectF()
        for item in (self._page_header_item, self._page_metadata_item):
            if item is not None:
                band = band.united(item.sceneBoundingRect())
        band.setBottom(top)
        snapped_y = abs(card.top() - top) <= reach or (
            not band.isEmpty() and card.intersects(band)
        )
        if snapped_y:
            y = top + half_h
        guides = []
        if snapped_x:
            guides.append(
                QLineF(anchor, y - half_h - reach, anchor, y + half_h + reach)
            )
        if snapped_y:
            guides.append(QLineF(x - half_w - reach, top, x + half_w + reach, top))
        return QPointF(x, y), guides

    def content_safe_top_y(self) -> float:
        """Y just below the page title/tag band.

        Used to keep freshly inserted content (e.g. a multi-page PDF dropped at
        the top of an infinite canvas) from landing on top of the header.
        """
        y = _HEADER_TOP_MARGIN
        header = self._page_header_item
        if header is not None:
            y = max(y, header.pos().y() + header.boundingRect().height())
        metadata = self._page_metadata_item
        if metadata is not None:
            y = max(y, metadata.pos().y() + metadata.boundingRect().height())
        return y + 16.0

    def _expanded_non_fixed_scene_rect(
        self, target: QRectF, padding: float = _NON_FIXED_SCENE_MARGIN
    ) -> QRectF | None:
        page = self.current_page
        if page is None or page.size_px is not None:
            return None

        padded = target.adjusted(-padding, -padding, padding, padding)
        current = self.sceneRect()

        if page.layout == PageLayout.SEMI_INFINITE:
            right = max(current.right(), padded.right())
            bottom = max(current.bottom(), padded.bottom())
            return QRectF(0.0, 0.0, max(right, 0.0), max(bottom, 0.0))

        x_bounds = self._template_scene_x_bounds(page)
        if x_bounds is not None:
            left, right = x_bounds
            top = min(current.top(), padded.top())
            bottom = max(current.bottom(), padded.bottom())
            return QRectF(left, top, right - left, bottom - top)

        left = min(current.left(), padded.left())
        top = min(current.top(), padded.top())
        right = max(current.right(), padded.right())
        bottom = max(current.bottom(), padded.bottom())
        return QRectF(left, top, right - left, bottom - top)

    def ensure_scene_rect_covers_point(
        self, point: QPointF, padding: float = _NON_FIXED_SCENE_MARGIN
    ) -> bool:
        target = QRectF(point.x(), point.y(), 0.0, 0.0)
        expanded = self._expanded_non_fixed_scene_rect(target, padding=padding)
        if expanded is None:
            return False
        current = self.sceneRect()
        if (
            abs(current.left() - expanded.left()) <= 1e-6
            and abs(current.top() - expanded.top()) <= 1e-6
            and abs(current.right() - expanded.right()) <= 1e-6
            and abs(current.bottom() - expanded.bottom()) <= 1e-6
        ):
            return False
        self.setSceneRect(expanded)
        return True

    def ensure_scene_rect_covers_rect(
        self, rect: QRectF, padding: float = _NON_FIXED_SCENE_MARGIN
    ) -> bool:
        if rect.isNull() or rect.isEmpty():
            return False
        expanded = self._expanded_non_fixed_scene_rect(rect, padding=padding)
        if expanded is None:
            return False
        current = self.sceneRect()
        if (
            abs(current.left() - expanded.left()) <= 1e-6
            and abs(current.top() - expanded.top()) <= 1e-6
            and abs(current.right() - expanded.right()) <= 1e-6
            and abs(current.bottom() - expanded.bottom()) <= 1e-6
        ):
            return False
        self.setSceneRect(expanded)
        return True

    def ensure_scene_rect_covers_non_fixed_content(self) -> bool:
        page = self.current_page
        if page is None or page.size_px is not None:
            return False

        changed = False
        content_rect = self.itemsBoundingRect()
        if not content_rect.isNull() and not content_rect.isEmpty():
            changed = self.ensure_scene_rect_covers_rect(content_rect) or changed

        # Frames are read off the page rather than off the scene: a deck is
        # laid out across the canvas long before anything draws it, and the
        # canvas has to reach the last frame either way.
        for frame in page.frames:
            changed = (
                self.ensure_scene_rect_covers_rect(
                    QRectF(frame.x, frame.y, frame.width, frame.height)
                )
                or changed
            )

        if page.ruler_style != RulerStyle.OFF:
            changed = (
                self.ensure_scene_rect_covers_point(
                    QPointF(page.ruler_center_x, page.ruler_center_y)
                )
                or changed
            )
        return changed

    def page_bounds_rect(self) -> QRectF | None:
        return page_bounds.page_rect(self.current_page)

    def add_page_button_rect(self) -> QRectF | None:
        bounds = self.page_bounds_rect()
        if bounds is None:
            return None
        button_size = 24.0
        x = bounds.center().x() - button_size / 2.0
        y = bounds.bottom() + 20.0
        return QRectF(x, y, button_size, button_size)

    def is_inside_page_bounds(self, pos: QPointF, margin: float = 0.0) -> bool:
        return page_bounds.contains(self.current_page, pos, margin)

    def clip_segment_to_page_bounds(
        self, start: QPointF, end: QPointF, margin: float = 0.0
    ) -> tuple[QPointF, QPointF] | None:
        return page_bounds.clip_segment(self.current_page, start, end, margin)

    def prepare_media_for_export(self) -> None:
        """Force synchronous, high-res media renders before scene.render().

        PDF cards normally rasterise lazily and async — an export would
        otherwise embed loading placeholders (or screen-res cached pixmaps).

        Every item is also pinned to NoCache, because a DeviceCoordinateCache
        item reaches the output device as a pixmap sized boundingRect × the
        *device* scale rather than as the vectors it drew.  On a printer that
        scale is dpi/96 — at QPrinter's 1200 dpi HighResolution each stroke
        asked for a ~12x pixmap, which is what made a whole-notebook print
        preview allocate ~240 MB per page and get the app OOM-killed.  It also
        cost quality everywhere else: an SVG export came out as one embedded
        raster with no <path> in it at all.

        Calling this is also what marks the scene an offscreen render target:
        nothing will ever repaint it, so a card must not queue async work whose
        result arrives after the render is over. The live canvas never calls it.
        """
        self._is_offscreen_render_target = True
        for item in self.items():
            item.setCacheMode(QGraphicsItem.CacheMode.NoCache)
            if isinstance(item, MediaGraphicsItem):
                item.ensure_export_render()

    def clear_active_page(self) -> None:
        """Reset scene state when no page is selected."""
        self.commit_page_header_edit()
        self.sync_text_items_to_model()
        self.clear()
        self.current_page = None
        self._ruler_handles = ruler.Handles()
        self._page_header_item = None
        self._page_metadata_item = None
        self._tips = []
        self._items_by_uid = {}
        self._use_undo_stack_for(None)
        self._repaint_all_views()
        self.page_loaded.emit()

    def _repaint_all_views(self) -> None:
        """Force a full repaint after swapping pages.

        Views run BoundingRectViewportUpdate, so they only repaint what items
        marked dirty. A page swap changes the *background* everywhere without
        touching an item, which leaves bands of the previous page's backdrop
        on screen wherever the scroll blit carried them.
        """
        self.invalidate(QRectF(), QGraphicsScene.SceneLayer.AllLayers)
        self._flush_view_repaint()
        # Callers re-centre or re-zoom right after loading; that scrolls the
        # backing store again, so claim the frame after they're done too.
        QTimer.singleShot(0, self._flush_view_repaint)

    def _flush_view_repaint(self) -> None:
        for view in self.views():
            viewport = view.viewport()
            if viewport is not None:
                viewport.update()

    def add_text_box(self, pos: QPointF) -> None:
        page = self.current_page
        if page is None:
            return
        pos = self.clamp_point_to_page_bounds(pos)

        from .media_item_graphics import MediaGraphicsItem

        best_media = None
        for item in self.items(pos):
            if isinstance(item, MediaGraphicsItem):
                best_media = item
                break

        if best_media is not None:
            local_pos = best_media.mapFromScene(pos)
            text_box = TextBox(
                x=local_pos.x(), y=local_pos.y(), parent_uid=best_media.media_item.uid
            )
        else:
            text_box = TextBox(x=pos.x(), y=pos.y())

        page.text_boxes.append(text_box)
        item = TextBoxItem(text_box)
        if self._default_text_point_size is not None:
            item.set_base_point_size(self._default_text_point_size)
        if self._default_text_family:
            item.set_base_family(self._default_text_family)
        # The I-beam cursor's hotspot is vertically centred, so a click lands at
        # the caret's middle; lift the box by half a line so the text sits at the
        # click point instead of a bit below it.
        y_lift = text_dpi.metrics(item.font()).height() / 2.0
        item.setPos(item.x(), item.y() - y_lift)
        if best_media is not None:
            item.setParentItem(best_media)
        else:
            self.addItem(item)

        item.apply_theme_text_color(self._theme_colors["text_default"])
        item.set_theme_mode(self._theme_is_dark)
        self._apply_spell_config_to_text_item(item)
        self._register_text_item(item)
        self.register_item(TEXT, item)
        if best_media is None:
            self.clamp_item_to_page_bounds(item, arriving=True)
        item.sync_to_model()
        self.clearSelection()
        item.setSelected(True)
        item.begin_editing()
        cursor = item.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        item.setTextCursor(cursor)

    def place_text_box(self, text_box: TextBox) -> TextBoxItem:
        """Put a box made elsewhere on the page, as a step that can be undone."""
        page = self.current_page
        index = len(page.text_boxes)
        self.insert_model(page, TEXT, text_box, index)
        self.push_command(AddItems([Entry(TEXT, text_box, index)], text="Add hint"))
        return self.item_for(TEXT, text_box)

    def is_export_target(self) -> bool:
        """Drawn for a printer or a file, where a hint is not on the page."""
        return self._suppress_ui_affordances

    def add_media_item(self, media_item: MediaItem) -> None:
        page = self.current_page
        if page is None:
            return
        index = len(page.media_items)
        self.insert_model(page, MEDIA, media_item, index)
        item = self.item_for(MEDIA, media_item)
        if item is None:
            return
        # Only a brand-new card is placed to fit the paper; rebuilding one (a
        # page load, a redo) must leave it exactly where it was — see
        # _build_item.
        self.clamp_item_to_page_bounds(item, arriving=True)
        item.sync_to_model()
        self.clearSelection()
        item.setSelected(True)
        self.push_command(
            AddItems(
                [Entry(MEDIA, media_item, index)], text=f"Insert {media_item.kind}"
            )
        )

    def card_under(self, rect: QRectF) -> MediaGraphicsItem | None:
        """The card ink covering *rect* belongs to: one under over half of it."""
        best, most = None, rect.width() * rect.height() * 0.5
        for item in self.items(rect):
            if isinstance(item, MediaGraphicsItem):
                shared = item.sceneBoundingRect().intersected(rect)
                area = shared.width() * shared.height()
                if area > most:
                    best, most = item, area
        return best

    def add_figure(self, stroke: Stroke) -> None:
        """Put a ready-made *stroke* on the page, selected, as one undo step."""
        page = self.current_page
        if page is None:
            return
        rect = QRectF(*stroke.bounding_rect())
        if page.size_px is None:
            self.ensure_scene_rect_covers_rect(rect)
        shift = self.page_bounds_correction(rect, anchor_oversized=True)
        card = self.card_under(rect.translated(shift))
        for point in stroke.points:
            at = QPointF(point.x, point.y) + shift
            if card is not None:
                at = card.mapFromScene(at)
            point.x, point.y = at.x(), at.y()
        if card is not None:
            stroke.parent_uid = card.media_item.uid
        index = len(page.strokes)
        self.insert_model(page, STROKE, stroke, index)
        self.clearSelection()
        item = self.item_for(STROKE, stroke)
        if item is not None:
            item.setSelected(True)
        self.push_command(AddItems([Entry(STROKE, stroke, index)], text="Insert figure"))

    def notify_media_changed(self) -> None:
        self.media_changed.emit()

    def resolve_media_asset_bytes(self, media_item: MediaItem) -> bytes | None:
        page = self.current_page
        if page is None:
            return None
        for candidate in page.media_items:
            if candidate is media_item:
                continue
            if (
                media_item.asset_path
                and candidate.asset_path == media_item.asset_path
                and candidate.asset_bytes
            ):
                return candidate.asset_bytes
            if (
                media_item.pdf_source_uid
                and candidate.pdf_source_uid == media_item.pdf_source_uid
                and candidate.asset_bytes
            ):
                return candidate.asset_bytes
        return None

    def show_arrived_media(self, media_items: list[MediaItem]) -> None:
        """Redraw the cards whose file only landed after the page was open."""
        for item in self.items():
            if isinstance(item, MediaGraphicsItem) and any(
                item.media_item is media for media in media_items
            ):
                item.take_arrived_asset()

    def delete_pdf_group_items(self, media_item: MediaItem) -> None:
        page = self.current_page
        if page is None or media_item.kind != "pdf":
            return

        targets: list[MediaGraphicsItem] = []
        source_uid = media_item.pdf_source_uid
        asset_path = media_item.asset_path
        for item in self.items():
            if not isinstance(item, MediaGraphicsItem):
                continue
            target = item.media_item
            if target.kind != "pdf":
                continue
            same_source_uid = bool(source_uid) and target.pdf_source_uid == source_uid
            same_asset_path = bool(asset_path) and target.asset_path == asset_path
            if same_source_uid or same_asset_path:
                targets.append(item)

        if not targets:
            return
        self.delete_selected_items(targets)
        pdf_render.drop_document(targets[0]._pdf_cache_key())

    def select_pdf_group_page_item(
        self,
        media_item: MediaItem,
        page_number_one_based: int,
        *,
        y_fraction: float | None = None,
        select: bool = True,
    ) -> bool:
        """Bring the card showing that page of the same PDF into view.

        *y_fraction* (0 = top edge, 1 = foot) centres on one spot of the page
        rather than the whole card — where a link points.
        """
        page = self.current_page
        if page is None or media_item.kind != "pdf":
            return False

        target_index = max(0, page_number_one_based - 1)
        source_uid = media_item.pdf_source_uid
        asset_path = media_item.asset_path

        target_item: MediaGraphicsItem | None = None
        for item in self.items():
            if not isinstance(item, MediaGraphicsItem):
                continue
            candidate = item.media_item
            if candidate.kind != "pdf":
                continue
            same_source_uid = (
                bool(source_uid) and candidate.pdf_source_uid == source_uid
            )
            same_asset_path = bool(asset_path) and candidate.asset_path == asset_path
            if not (same_source_uid or same_asset_path):
                continue
            if candidate.page_index == target_index:
                target_item = item
                break

        if target_item is None:
            return False

        if select:
            self.clearSelection()
            target_item.setSelected(True)
        views = self.views()
        if views:
            rect = target_item.boundingRect()
            if y_fraction is not None:
                y = rect.height() * min(max(y_fraction, 0.0), 1.0)
                views[0].centerOn(target_item.mapToScene(rect.center().x(), y))
            else:
                views[0].centerOn(target_item)
        return True

    @staticmethod
    def copy_text_to_clipboard(text: str) -> None:
        if not text:
            return
        app = QApplication.instance()
        if app is None:
            return
        clipboard = app.clipboard()
        if clipboard is not None:
            clipboard.setText(text)

    def clamp_item_to_page_bounds(
        self, item: TextBoxItem | MediaGraphicsItem, *, arriving: bool = False
    ) -> bool:
        """Shift *item* back onto the page; True if it moved.

        Only an *arriving* item (inserted or pasted, nothing under the pointer
        yet) that is bigger than the page is anchored to its left/top edge.
        Once placed, an oversized item is left to overflow: moving it while it
        is typed into or dragged would yank it out from under the user.
        """
        page = self.current_page
        rect = (
            item.placement_rect()
            if isinstance(item, TextBoxItem)
            else item.sceneBoundingRect()
        )
        if page is not None and page.size_px is None:
            # Non-fixed layouts grow to fit their content; expand the scene rect
            # so inserted media (e.g. a multi-page PDF) stays scrollable instead
            # of falling outside the reachable area.
            self.ensure_scene_rect_covers_rect(rect)
        if rect.isNull():
            return False
        shift = self.page_bounds_correction(rect, anchor_oversized=arriving)
        if abs(shift.x()) <= 1e-6 and abs(shift.y()) <= 1e-6:
            return False
        item.setPos(item.pos() + shift)
        return True

    def clamp_point_to_page_bounds(self, pos: QPointF) -> QPointF:
        return page_bounds.clamp_point(self.current_page, pos)

    def _is_text_item_empty(self, item: TextBoxItem) -> bool:
        """Nothing in it to keep it for. A hint is something, except on the
        template itself, where the hint is the text."""
        return not item.toPlainText().strip() and not item.shown_hint()

    def _is_text_box_model_empty(self, text_box: TextBox) -> bool:
        if text_box.hint and self.current_page is not self.template_page:
            return False
        html = text_box.html or ""
        if not html.strip():
            return True
        plain = re.sub(r"<[^>]+>", "", html)
        plain = plain.replace("&nbsp;", " ").replace("\u200b", "")
        return not plain.strip()

    def _remove_text_item(self, item: TextBoxItem) -> None:
        rect = item.sceneBoundingRect().adjusted(-6.0, -6.0, 6.0, 6.0)
        page = self.current_page
        if page is not None and item.text_box in page.text_boxes:
            page.text_boxes.remove(item.text_box)
        self.removeItem(item)
        self.update(rect)
        self.update()
        for view in self.views():
            viewport = view.viewport()
            if viewport is not None:
                viewport.update()

    def _cleanup_stale_empty_text_items(self) -> int:
        page = self.current_page
        removed = 0

        text_items = [item for item in self.items() if isinstance(item, TextBoxItem)]
        for item in text_items:
            if not self._is_text_item_empty(item):
                continue
            self._remove_text_item(item)
            removed += 1

        if page is None:
            return removed

        live_model_ids = {
            id(item.text_box) for item in self.items() if isinstance(item, TextBoxItem)
        }
        retained = [
            text_box
            for text_box in page.text_boxes
            if id(text_box) in live_model_ids
            or not self._is_text_box_model_empty(text_box)
        ]
        removed += len(page.text_boxes) - len(retained)
        page.text_boxes[:] = retained
        return removed

    def note_text_edit_start(self, item: TextBoxItem) -> None:
        """Open the history's view of an editing session on *item*.

        Typing lands in the history a phrase at a time — the box decides where
        one ends (TextBoxItem._break_typing_run) and calls
        :meth:`checkpoint_text_edit`.
        """
        item.sync_to_model()
        # Blankness comes from Qt's plain-text view, not the html: an "empty"
        # QTextDocument still serialises a <style> block, whose CSS survives
        # tag-stripping and reads as content.
        self._text_session = _TextSession(
            item.text_box,
            item.text_box.html,
            item.toPlainText(),
            self._is_text_item_empty(item),
            self.undo_depth(),
        )

    def _session_item(self) -> TextBoxItem | None:
        session = self._text_session
        if session is None:
            return None
        item = self.item_for(TEXT, session.box)
        return item if isinstance(item, TextBoxItem) and item.is_editing() else None

    def note_text_pending(self, item: TextBoxItem) -> None:
        """The box has typing no undo step holds yet: Ctrl+Z has work to do."""
        if self._text_session is not None and item.text_box is self._text_session.box:
            self.undo_availability_changed.emit()

    def _text_pending(self) -> bool:
        item = self._session_item()
        return item is not None and item.document().isUndoAvailable()

    def checkpoint_text_edit(
        self, item: TextBoxItem | None = None, *, label: str | None = None
    ) -> None:
        """Record what was typed since the last step as an undo step."""
        session = self._text_session
        item = item or self._session_item()
        if item is None:
            return
        item.reset_typing_run()
        page = self.current_page
        if session is None or session.box is not item.text_box or page is None:
            return
        item.sync_to_model()
        box = item.text_box
        # A formula edited in place keeps its marker, so the html alone misses it.
        if box.html == session.html and box.equations == session.equations:
            return
        plain = item.toPlainText()
        if label is None and box.html == session.html:
            label = "Edit equation"
        label = label or _describe_typing(session.plain, plain)
        if session.new:
            index = next(
                (i for i, existing in enumerate(page.text_boxes) if existing is box),
                None,
            )
            if index is None:
                return
            command: Command = AddItems([Entry(TEXT, box, index)], text=label)
            session.new = False
        else:
            command = ChangeItems(
                [
                    Patch(
                        TEXT,
                        box,
                        {"html": session.html, "equations": session.equations},
                        {"html": box.html, "equations": dict(box.equations)},
                    )
                ],
                text=label,
            )
        session.html, session.plain = box.html, plain
        session.equations = dict(box.equations)
        self.push_command(command)

    def _rebaseline_text_session(self) -> None:
        """After a history step, the open box's current text is the new base."""
        session = self._text_session
        if session is None:
            return
        item = self._session_item()
        page = self.current_page
        if (
            item is None
            or page is None
            or not any(existing is session.box for existing in page.text_boxes)
        ):
            self._text_session = None
            return
        item.reset_typing_run()
        item.sync_to_model()
        session.html, session.plain = session.box.html, item.toPlainText()
        session.equations = dict(session.box.equations)
        self.undo_availability_changed.emit()

    def _close_text_session(self, item: TextBoxItem) -> None:
        """Settle the history as an editing session ends."""
        self.checkpoint_text_edit(item)
        item.end_editing()  # may close an equation: one last step
        session, self._text_session = self._text_session, None
        page = self.current_page
        if (
            session is None
            or session.box is not item.text_box
            or session.new  # never recorded, so there is nothing to take back
            or self._undo is None
            or page is None
            or not self._is_text_item_empty(item)
        ):
            return
        # The box is about to go for being empty. That has to be a step too, or
        # the undo after it would edit a box that is no longer on the page.
        box = session.box
        taken = self._undo.take_since(session.depth)
        if all(t is box for c in taken for t in c.targets()):
            if any(type(c) is AddItems for c in taken):
                return  # a new box typed into and emptied again: nothing happened
            last = taken[-1] if taken else None
            if isinstance(last, ChangeItems):
                # Fold the step that emptied it into the removal, so one undo
                # brings the box back with the text it had.
                taken.pop()
                for name, value in last.patches[0].before.items():
                    setattr(box, name, value)
        for command in taken:
            self._undo.push(command)
        index = next((i for i, b in enumerate(page.text_boxes) if b is box), None)
        if index is None:
            return
        self.push_command(RemoveItems([Entry(TEXT, box, index)], text="Delete text box"))

    def push_text_html_change(
        self, item: TextBoxItem, html_before: str, *, text: str = "Edit text"
    ) -> None:
        """Record an undo step for a text edit made outside an editing session.

        Editing sessions record themselves (see :meth:`checkpoint_text_edit`);
        one-shot edits like ticking a checkbox have to push their own.
        """
        if self.current_page is None or item.text_box.html == html_before:
            return
        self.push_command(
            ChangeItems(
                [
                    Patch(
                        TEXT,
                        item.text_box,
                        {"html": html_before},
                        {"html": item.text_box.html},
                    )
                ],
                text=text,
            )
        )

    def finalize_text_item(
        self, item: TextBoxItem, clear_selection: bool = False
    ) -> None:
        if item.scene() is not self:
            if clear_selection:
                self.clearSelection()
                self.clearFocus()
                self._cleanup_stale_empty_text_items()
            return

        item.sync_to_model()
        self._close_text_session(item)
        item.clearFocus()
        # No caret anymore — snap the toolbar swatch back to the default ink.
        self.notify_text_color(text_commands.THEME_INK)

        # end_editing() takes the box's focus, and its focusOutEvent finalizes
        # it in turn: an empty box may already be gone.
        if item.scene() is not self or self._is_text_item_empty(item):
            if item.scene() is self:
                self._remove_text_item(item)
            if clear_selection:
                self.clearSelection()
            self.clearFocus()
            return

        if clear_selection:
            item.setSelected(False)
            self.clearSelection()
            self.clearFocus()

        item.update()
        self.update(item.sceneBoundingRect().adjusted(-6.0, -6.0, 6.0, 6.0))

    def finalize_active_text_item(self, clear_selection: bool = False) -> None:
        item = self.active_text_item()
        if item is None:
            if clear_selection:
                self.clearSelection()
                self.clearFocus()
                self._cleanup_stale_empty_text_items()
            return
        self.finalize_text_item(item, clear_selection=clear_selection)

    def active_text_item(self) -> TextBoxItem | None:
        focus_item = self.focusItem()
        if isinstance(focus_item, TextBoxItem):
            return focus_item
        box = self._selected_box
        if self._selected_box_known and (
            box is None
            or (not is_deleted(box) and box.scene() is self and box.isSelected())
        ):
            return box
        box = next(
            (item for item in self.selectedItems() if isinstance(item, TextBoxItem)),
            None,
        )
        self._selected_box, self._selected_box_known = box, True
        return box

    def _forget_selected_box(self) -> None:
        self._selected_box, self._selected_box_known = None, False

    def is_text_editing_active(self) -> bool:
        item = self.active_text_item()
        return item is not None and item.is_editing()

    def adopt_text_box(self, text_box: TextBox) -> Any:
        """Put a text box that arrived from outside onto the open page.

        Built through the same path a page load uses, so a box that appeared
        while someone was looking at the page is indistinguishable from one
        that had been there all along.
        """
        page = self.current_page
        if page is None:
            return None
        # By uid, never identity: this one was just parsed off disk.
        if not any(existing.uid == text_box.uid for existing in page.text_boxes):
            page.text_boxes.append(text_box)
        return self._build_item(TEXT, text_box)

    def adopt_media_item(self, media_item: MediaItem) -> Any:
        """Put a picture that arrived from outside onto the open page.

        Shown where the file says, never clamped — the writer placed it.
        """
        page = self.current_page
        if page is None:
            return None
        if not any(existing.uid == media_item.uid for existing in page.media_items):
            page.media_items.append(media_item)
        item = self._build_item(MEDIA, media_item)
        self.media_changed.emit()
        return item

    def take_media_changes(self, media_item: MediaItem, incoming: MediaItem) -> Any:
        """Copy *incoming* — the same card, redrawn elsewhere — onto ours.

        Field by field rather than swapping the object, so undo entries that
        hold this model still address it.
        """
        item = self.item_for(MEDIA, media_item)
        if item is not None:
            # Before the size changes: boundingRect reads the model.
            item.prepareGeometryChange()
        for key, value in vars(incoming).items():
            if key != "uid":
                setattr(media_item, key, value)
        if item is not None:
            item.reload_from_model()
        self.media_changed.emit()
        return item

    def refresh_text_box(self, text_box: TextBox) -> Any:
        """Re-read a box whose html changed under its item."""
        item = self.item_for(TEXT, text_box)
        if item is None:
            return None
        item.reload_html_from_model()
        item.apply_theme_text_color(self._theme_colors["text_default"])
        item.set_theme_mode(self._theme_is_dark)
        return item

    # ── Marking text that arrived from outside ───────────────────────
    #
    # The marks are *data*, not references to the items they sit beside: an
    # external change to a page with nothing unsaved reloads it wholesale, and
    # a mark holding an item would be thrown away with the item it held — so
    # the second assistant note in a row would erase the first one's bar.

    def text_snapshot(self) -> dict[str, str]:
        """What every box on the page reads right now, by uid.

        Taken before an external change is applied and handed back to
        :meth:`mark_text_arrivals` after, which is the only way to know
        which words are the new ones.
        """
        return {
            item.text_box.uid: item.toPlainText()
            for item in self.items()
            if isinstance(item, TextBoxItem)
        }

    def mark_text_arrivals(
        self, before: dict[str, str], wrote: frozenset[str] = frozenset()
    ) -> None:
        """Mark whatever the page gained since *before* was taken, *wrote*
        being the lines an assistant is known for (:mod:`core.arrivals`)."""
        marked = False
        for item in self.items():
            if not isinstance(item, TextBoxItem):
                continue
            uid = item.text_box.uid
            old, new = before.get(uid), item.toPlainText()
            span = _arrived_span(old, new)
            if span is not None:
                # What is marked already moves along with the text above it.
                shift = len(new) - len(old or "")
                held = [
                    run._replace(
                        start=run.start + (shift if run.start >= span[0] else 0),
                        end=run.end + (shift if run.end > span[0] else 0),
                    )
                    for run in self._arrivals.get(uid, [])
                ]
                self._arrivals[uid] = [run for run in held if run.start < run.end]
                for run in arrivals.runs(old, new, wrote):
                    self._record_arrival(uid, run)
                marked = True
        if marked:
            self._show_arrivals()

    def mark_text_arrival(self, item: TextBoxItem, start: int, end: int) -> None:
        """Mark [start, end) of *item* as text that arrived from elsewhere."""
        if end <= start:
            return
        self._record_arrival(item.text_box.uid, arrivals.Run(start, end, False))
        self._show_arrivals()

    def _record_arrival(self, uid: str, new: arrivals.Run) -> None:
        """Add to what that box is already marked for.

        Lines one writer added in two goes, one right after the other, share a
        bar. Where a line is marked for both, its last writer has it.
        """
        kept: list[arrivals.Run] = []
        for run in self._arrivals.get(uid, []):
            if run.by_assistant == new.by_assistant:
                if run.start <= new.end + 1 and new.start <= run.end + 1:
                    new = new._replace(start=min(run.start, new.start), end=max(run.end, new.end))
                else:
                    kept.append(run)
                continue
            if run.start < min(run.end, new.start):
                kept.append(run._replace(end=min(run.end, new.start)))
            if max(run.start, new.end) < run.end:
                kept.append(run._replace(start=max(run.start, new.end)))
        self._arrivals[uid] = sorted([*kept, new])

    def _show_arrivals(self) -> None:
        page = self.current_page
        self._arrival_page = page.uid if page is not None else None
        self._arrival_born = time.monotonic()
        self._cancel_arrival_dismissal()
        self._fade_arrivals(1.0, _ARRIVAL_IN_MS)

    def dismiss_text_arrivals(self) -> None:
        """Let the marks go: the page is being worked on again.

        Nothing here is on a timer. A bar that timed out was the one thing
        the user could miss by looking away, so it stays until they make an
        edit of their own — held on screen for a moment first, or a stroke
        landing as the text does would wipe it before it was ever seen.
        """
        if not self._arrivals or self._arrival_dismissing:
            return
        waited = time.monotonic() - self._arrival_born
        if waited < _ARRIVAL_MIN_S:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._begin_arrival_dismissal)
            self._arrival_dismiss_timer = timer
            timer.start(int((_ARRIVAL_MIN_S - waited) * 1000))
            return
        self._begin_arrival_dismissal()

    def _begin_arrival_dismissal(self) -> None:
        if not self._arrivals:
            return
        self._arrival_dismissing = True
        self._fade_arrivals(0.0, _ARRIVAL_OUT_MS, then=self.clear_text_arrivals)

    def _cancel_arrival_dismissal(self) -> None:
        timer = self._arrival_dismiss_timer
        self._arrival_dismiss_timer = None
        if timer is not None:
            timer.stop()
            timer.deleteLater()
        self._arrival_dismissing = False

    def clear_text_arrivals(self) -> None:
        self._stop_arrival_fade()
        self._cancel_arrival_dismissal()
        if not self._arrivals:
            return
        dirty = self._arrival_dirty_rect()
        self._arrivals = {}
        self._arrival_page = None
        self._arrival_alpha = 0.0
        if dirty is not None:
            self.update(dirty)

    def _fade_arrivals(self, target: float, ms: int, then=None) -> None:
        self._stop_arrival_fade()
        anim = QVariantAnimation(self)
        motion.timed(anim, ms)
        anim.setStartValue(self._arrival_alpha)
        anim.setEndValue(target)
        anim.valueChanged.connect(self._on_arrival_value)
        if then is not None:
            anim.finished.connect(then)
        self._arrival_anim = anim
        self._arrival_then = then
        anim.start()

    def _stop_arrival_fade(self) -> None:
        anim = self._arrival_anim
        then = self._arrival_then
        self._arrival_anim = None
        self._arrival_then = None
        if anim is None:
            return
        # Disconnected before it is stopped: stopping can announce itself as
        # finished, and what hangs off that clears the marks a second arrival
        # is in the middle of adding to. Named rather than blanket-disconnected
        # because an appearing fade has nothing hanging off ``finished``, and
        # asking to drop a connection that was never made is a no-op that still
        # warns.
        anim.valueChanged.disconnect(self._on_arrival_value)
        if then is not None:
            anim.finished.disconnect(then)
        anim.stop()
        anim.deleteLater()

    def _on_arrival_value(self, value) -> None:
        alpha = float(value)
        if abs(alpha - self._arrival_alpha) < 0.01:
            return
        self._arrival_alpha = alpha
        dirty = self._arrival_dirty_rect()
        if dirty is not None:
            self.update(dirty)

    def _live_arrivals(self) -> list[tuple[TextBoxItem, arrivals.Run]]:
        """The marks whose box is on the page now, resolved to their items."""
        live: list[tuple[TextBoxItem, arrivals.Run]] = []
        for uid, runs in self._arrivals.items():
            item = self._items_by_uid.get(uid)
            if (
                isinstance(item, TextBoxItem)
                and not is_deleted(item)
                and item.scene() is self
            ):
                live.extend((item, run) for run in runs)
        return live

    def _arrival_dirty_rect(self) -> QRectF | None:
        rect: QRectF | None = None
        # Left of the box: the bar and its icon hang outside its bounds, at a
        # size that is fixed on screen.
        zooms = [math.hypot(v.transform().m11(), v.transform().m12()) for v in self.views()]
        reach = 40.0 / max(min(zooms, default=1.0), 0.01)
        for item, _run in self._live_arrivals():
            box = item.sceneBoundingRect()
            box = box.adjusted(-reach, -reach, reach, reach) if item.rotation() else box.adjusted(-reach, -4.0, 4.0, 4.0)
            rect = box if rect is None else rect.united(box)
        return rect

    def flash_region(self, rect: QRectF) -> None:
        """Glow over *rect* for a moment, then fade.

        For a search hit in recognised handwriting. ``TextBoxItem`` has its own
        version of this for typed text, and the colour and the 1600 ms are
        deliberately the same — from the user's side it is one feature, and two
        different flashes for two kinds of hit would read as a bug.
        """
        if rect is None or rect.isNull():
            return
        if self._flash_anim is not None:
            self._flash_anim.stop()
        self._flash_rect = QRectF(rect)
        self._flash_alpha = 1.0
        anim = QVariantAnimation(self)
        anim.setStartValue(1.0)
        anim.setEndValue(0.0)
        anim.setDuration(1600)
        anim.valueChanged.connect(self._on_flash_value)
        anim.finished.connect(self._on_flash_done)
        self._flash_anim = anim
        anim.start()
        self.update(self._flash_padded())

    def _flash_padded(self) -> QRectF:
        rect = self._flash_rect
        return QRectF() if rect is None else rect.adjusted(-12, -12, 12, 12)

    def _on_flash_value(self, value) -> None:
        self._flash_alpha = float(value)
        self.update(self._flash_padded())

    def _on_flash_done(self) -> None:
        stale = self._flash_padded()
        self._flash_rect = None
        self._flash_alpha = 0.0
        self._flash_anim = None
        self.update(stale)

    def _draw_search_flash(self, painter: QPainter) -> None:
        rect = self._flash_rect
        if rect is None or self._flash_alpha <= 0.0:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(224, 135, 95, int(150 * self._flash_alpha)))
        pad = min(6.0, rect.height() * 0.2)
        painter.drawRoundedRect(rect.adjusted(-pad, -pad, pad, pad), 6.0, 6.0)
        painter.restore()

    def _draw_arrival_marks(self, painter: QPainter) -> None:
        if self._arrival_alpha <= 0.0 or not self._arrivals:
            return
        colour = QColor(accent("border"))
        colour.setAlpha(int(215 * self._arrival_alpha))
        per_px = self._scene_per_pixel(painter)
        width = _ARRIVAL_BAR_PX * per_px
        for item, run in self._live_arrivals():
            band = item.text_span_bounds(run.start, run.end)
            if band is None:
                continue
            top, bottom = band
            painter.save()
            # In the box's own frame, so the bar follows a rotated one.
            painter.setTransform(item.sceneTransform(), True)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colour)
            painter.drawRoundedRect(
                QRectF(
                    -(_ARRIVAL_GAP_PX * per_px) - width,
                    top,
                    width,
                    bottom - top,
                ),
                width / 2.0,
                width / 2.0,
            )
            icon = min(_ARRIVAL_ICON_PX * per_px, bottom - top)
            painter.translate(
                -((_ARRIVAL_GAP_PX + _ARRIVAL_ICON_GAP_PX) * per_px) - width - icon, top
            )
            painter.scale(icon / 16.0, icon / 16.0)
            _paint_arrival_icon(painter, colour, run.by_assistant)
            painter.restore()
    def sync_text_items_to_model(self) -> None:
        for item in self.items():
            if isinstance(item, (TextBoxItem, MediaGraphicsItem)):
                item.sync_to_model()

    def set_spell_check_enabled(self, enabled: bool) -> None:
        self.set_spell_check_config(enabled=enabled)

    def set_spell_check_language(self, language: str) -> None:
        self.set_spell_check_config(language=language)

    def set_spell_check_config(
        self,
        *,
        enabled: bool | None = None,
        language: str | None = None,
    ) -> None:
        if enabled is not None:
            self._spell_check_enabled = enabled
        if language is not None:
            self._spell_check_language = language

        for item in self.items():
            if isinstance(item, TextBoxItem):
                self._apply_spell_config_to_text_item(item)

    def _apply_spell_config_to_text_item(self, item: TextBoxItem) -> None:
        with suppress(ValueError):
            item.set_spell_language(self._spell_check_language)

        if self._spell_check_enabled:
            item.enable_spell_check()
        else:
            item.disable_spell_check()

    def _register_text_item(self, item: TextBoxItem) -> None:
        """Relay a text box's content edits to ``content_changed`` so the UI can
        flag unsaved changes. The connection is made after construction, so the
        initial setHtml never counts as an edit."""
        doc = item.document()
        if doc is not None:
            doc.contentsChanged.connect(self.content_changed)

    def set_default_text_point_size(self, point_size: float | None) -> None:
        """Set the font size used for text typed into newly created boxes."""
        self._default_text_point_size = (
            float(point_size) if point_size else None
        )

    def set_default_text_family(self, family: str) -> None:
        """Set the font family newly created boxes are written in ("" = system)."""
        self._default_text_family = family

    def set_selection_theme_colors(
        self,
        *,
        outline: QColor,
        handle_fill: QColor,
        handle_border: QColor,
        guide: QColor,
    ) -> None:
        self._selection_outline_color = QColor(outline)
        self._selection_handle_fill_color = QColor(handle_fill)
        self._selection_handle_border_color = QColor(handle_border)
        self._selection_guide_color = QColor(guide)
        self.update()

    @property
    def selection_outline_color(self) -> QColor:
        return QColor(self._selection_outline_color)

    @property
    def selection_handle_fill_color(self) -> QColor:
        return QColor(self._selection_handle_fill_color)

    @property
    def selection_handle_border_color(self) -> QColor:
        return QColor(self._selection_handle_border_color)

    @property
    def selection_guide_color(self) -> QColor:
        return QColor(self._selection_guide_color)

    def notify_text_format(self, bold: bool, italic: bool, underline: bool) -> None:
        self.text_format_changed.emit(bold, italic, underline)

    def notify_text_color(self, color: str) -> None:
        self.text_color_state_changed.emit(color)

    def request_navigation(self, nav_type: str, target: str) -> None:
        """Route a navigation request (from a link/tag click) to the main window."""
        self.navigation_requested.emit(nav_type, target)

    def hide_completers(self) -> None:
        """Hide any active autocompletion popups on the canvas."""
        for item in self.items():
            if isinstance(item, TextBoxItem):
                item._hide_completer()

    def set_link_pages(self, pages: LinkPages | None) -> None:
        self._link_pages = pages

    def link_choices(self, query: str) -> list[Candidate]:
        """The pages to offer for what was typed after an @."""
        if self._link_pages is None:
            return []
        page = self.current_page
        return self._link_pages.choices(query, page.uid if page is not None else None)

    def page_named(self, title: str) -> str:
        """The uid of the page called *title*, or ""."""
        return self._link_pages.uid_of(title.strip()) if self._link_pages else ""

    def can_make_linked_page(self) -> bool:
        return self._link_pages is not None and self._link_pages.make is not None

    def make_linked_page(self, title: str) -> str:
        """Add an empty page to link to; its uid, or "" if that failed."""
        if self._link_pages is None or self._link_pages.make is None:
            return ""
        return self._link_pages.make(title)

    def settled_links(self, html: str) -> str:
        """*html* with its links to pages of this notebook up to date."""
        pages = self._link_pages or self.notebook_links
        if pages is None or "[[" not in html:
            return html
        return page_links.settle(html, pages.title_of, pages.uid_of)

    def refresh_text_links(self) -> None:
        """Show the linked pages' titles as they are now, after a rename."""
        for item in self.items():
            if isinstance(item, TextBoxItem) and not item.is_editing():
                html = self.settled_links(item.text_box.html)
                if html != item.text_box.html:
                    item.text_box.html = html
                    self.refresh_text_box(item.text_box)

    def apply_text_style(
        self,
        bold: bool | None = None,
        italic: bool | None = None,
        underline: bool | None = None,
    ) -> None:
        item = self.active_text_item()
        if item is not None:
            if item.is_editing():
                item.close_typing_run()
            text_commands.set_char_style(
                item, bold=bold, italic=italic, underline=underline
            )

    def apply_text_color(self, color: str) -> None:
        item = self.active_text_item()
        if item is not None and item.mark_math(color=color):
            return
        if item is not None:
            if item.is_editing():
                item.close_typing_run()
            text_commands.set_char_color(item, color)

    def apply_text_size(self, point_size: int) -> None:
        item = self.active_text_item()
        if item is not None:
            if item.is_editing():
                item.close_typing_run()
            text_commands.set_char_point_size(item, point_size)

    @property
    def theme_is_dark(self) -> bool:
        return self._theme_is_dark

    @property
    def pdf_night(self) -> tuple[str, str]:
        """The (paper, ink) a PDF page is redrawn in on a dark page.

        A step lighter than the paper it lies on, so the sheet still has an
        edge.
        """
        paper = QColor(self._theme_colors["page_fill"]).lighter(118)
        return paper.name(), self._theme_colors["text_default"]

    @property
    def text_ink(self) -> str:
        """What text with no colour of its own is drawn in."""
        return self._theme_colors["text_default"]

    def set_theme_mode(self, *, dark: bool) -> None:
        if self._theme_is_dark == dark:
            return
        self._theme_is_dark = dark
        self._adopt_theme_colors(_SCENE_THEME_DARK if dark else _SCENE_THEME_LIGHT)
        for item in self.items():
            if isinstance(item, TextBoxItem):
                item.apply_theme_text_color(self._theme_colors["text_default"])
                item.set_theme_mode(dark)
            elif isinstance(item, PageHeaderItem):
                item.apply_theme_text_color(self._theme_colors["text_default"])
            elif isinstance(item, PageMetadataItem):
                item.apply_theme_text_color(self._theme_colors["text_default"])
                item.set_theme_mode(dark)
            elif isinstance(item, StrokeItem):
                item.set_theme_mode(dark)
        self.update()

    # ── Text-box editing commands ────────────────────────────────────
    # The work is in core/text_commands.py. The window's menus and a table's
    # own dropdown reach it through here, which finds the box being edited
    # and opens it for editing if it wasn't. Typing in the box calls
    # text_commands directly (see core/text_markdown.py).

    def _active_text_item_for_editing(self) -> TextBoxItem | None:
        item = self.active_text_item()
        if item is None:
            return None
        if not item.is_editing():
            item.begin_editing()
        item.close_typing_run()
        return item

    def _edit_active_text(self, command: Callable[..., bool], *args, **kwargs) -> bool:
        item = self._active_text_item_for_editing()
        return item is not None and command(item, *args, **kwargs)

    def insert_bullet_list(self) -> bool:
        return self._edit_active_text(
            text_commands.insert_list, QTextListFormat.Style.ListDisc
        )

    def insert_numbered_list(self) -> bool:
        return self._edit_active_text(
            text_commands.insert_list, QTextListFormat.Style.ListDecimal
        )

    def insert_checklist(self, *, checked: bool = False) -> bool:
        return self._edit_active_text(text_commands.insert_checklist, checked=checked)

    def insert_text_table(self, columns: int = 2) -> bool:
        return self._edit_active_text(text_commands.insert_table, columns)

    def edit_table(
        self,
        change: Callable[[TextBoxItem, text_commands.TableAtCaret], bool],
        *,
        label: str,
        item: TextBoxItem | None = None,
    ) -> bool:
        """Change the table at *item*'s caret, or the one in the box being edited.

        The change is an undo step of its own, named *label*.
        """
        if item is not None:
            item.close_typing_run()
            found = text_commands.table_at_caret(item)
        else:
            item = self._active_text_item_for_editing()
            found = None if item is None else text_commands.table_to_edit(item)
        if found is None or not change(item, found):
            return False
        self.checkpoint_text_edit(item, label=label)
        self._position_page_header_item()
        return True

    def add_table_row_after_cursor(self, item: TextBoxItem | None = None) -> bool:
        return self.edit_table(
            text_commands.add_table_row, label="Insert row", item=item
        )

    def remove_table_row_at_cursor(self, item: TextBoxItem | None = None) -> bool:
        return self.edit_table(
            text_commands.remove_table_row, label="Delete row", item=item
        )

    def add_table_column_after_cursor(self, item: TextBoxItem | None = None) -> bool:
        return self.edit_table(
            text_commands.add_table_column, label="Insert column", item=item
        )

    def remove_table_column_at_cursor(self, item: TextBoxItem | None = None) -> bool:
        return self.edit_table(
            text_commands.remove_table_column, label="Delete column", item=item
        )

    # ── Undo / Redo ──────────────────────────────────────────────────
    #
    # The scene is the bridge between a command and what you see: commands
    # move model objects in and out of the page's lists and patch their
    # fields, and the three ``*_model`` methods below make the view agree.
    # When the command's page isn't the one on screen there is no view to
    # correct — the model edit alone is the whole job, and the items get
    # built to match when that page is next opened.

    _MODEL_ATTR = {STROKE: "stroke", TEXT: "text_box", MEDIA: "media_item"}
    _PAGE_LIST = {STROKE: "strokes", TEXT: "text_boxes", MEDIA: "media_items"}

    def model_list(self, page: Page, kind: str) -> list[Any]:
        return getattr(page, self._PAGE_LIST[kind])

    def _entry_for_item(
        self, page: Page, item: Any, indexes: dict[str, dict[Any, int]] | None = None
    ) -> Entry | None:
        """An item's model object and the slot it holds in its page list.

        *indexes* is scratch space shared across one bulk operation: pass a dict
        and the id→slot maps are built once instead of re-scanning the page's
        model list for every item (300 of 5000 measured 37.6 ms → 0.73 ms).

        Identity first, uid second. The two part company whenever the page's
        model list is rebuilt under a live item — a reload, a history restore —
        which leaves an on-screen item holding the object's twin. ``item_for``
        has always resolved the other direction by uid; matching that here is
        what stops a selected item from quietly refusing to be deleted, since
        an entry nobody can build is an edit that silently does nothing.
        """
        if isinstance(item, StrokeItem):
            kind, obj = STROKE, item.stroke
        elif isinstance(item, TextBoxItem):
            item.sync_to_model()
            kind, obj = TEXT, item.text_box
        elif isinstance(item, MediaGraphicsItem):
            item.sync_to_model()
            kind, obj = MEDIA, item.media_item
        else:
            return None
        models = self.model_list(page, kind)
        if indexes is None:
            for index, existing in enumerate(models):
                if existing is obj:
                    return Entry(kind, obj, index)
            for index, existing in enumerate(models):
                if existing.uid == obj.uid:
                    return Entry(kind, existing, index)
            return None
        by_id = indexes.get(kind)
        if by_id is None:
            by_id = {id(existing): index for index, existing in enumerate(models)}
            indexes[kind] = by_id
        index = by_id.get(id(obj))
        if index is not None:
            return Entry(kind, obj, index)
        by_uid = indexes.get(f"{kind}#uid")
        if by_uid is None:
            by_uid = {
                existing.uid: index for index, existing in enumerate(models)
            }
            indexes[f"{kind}#uid"] = by_uid
        index = by_uid.get(obj.uid)
        return None if index is None else Entry(kind, models[index], index)

    def _reindex_items(self) -> None:
        self._items_by_uid = {}
        for item in self.items():
            for attr in self._MODEL_ATTR.values():
                model = getattr(item, attr, None)
                if model is not None:
                    self._items_by_uid[model.uid] = item
                    break

    def uid_item_index(self) -> dict[str, Any]:
        """A freshly reseated model-uid → live-item map.

        For callers holding uids rather than model objects and resolving a lot
        of them at once: one scene scan for the whole batch, where looking each
        one up by walking ``items()`` is a scan apiece.
        """
        self._reindex_items()
        return dict(self._items_by_uid)

    def item_for(self, kind: str, obj: Any) -> Any:
        """The live graphics item showing *obj*, or None."""
        item = self._items_by_uid.get(obj.uid)
        if item is not None and not is_deleted(item) and item.scene() is self:
            return item
        # Items built outside _build_item (a tool's live stroke, say) are only
        # noticed here; one rescan re-seats the whole map.
        self._reindex_items()
        item = self._items_by_uid.get(obj.uid)
        if item is not None and not is_deleted(item) and item.scene() is self:
            return item
        return None

    def _build_item(self, kind: str, obj: Any) -> Any:
        """Construct the graphics item for a model object and show it.

        The single place items are made from models: page loads and redone
        additions both come through here, so a rebuilt item is indistinguishable
        from a freshly loaded one.
        """
        item: Any
        if kind == MEDIA:
            item = MediaGraphicsItem(obj)
            self.addItem(item)
            # Shown where the model says, never moved to fit. This runs on every
            # page load, so clamping here quietly rewrote a card's position each
            # time the page was opened on a smaller sheet — which is how
            # changing the page format walked an inserted PDF across the page.
            # Placing a *new* card is add_media_item's job.
        elif kind == STROKE:
            item = StrokeItem(obj)
            item.set_theme_mode(self._theme_is_dark)
            self._parent_or_add(item, obj)
        elif kind == TEXT:
            obj.html = self.settled_links(obj.html)
            item = TextBoxItem(obj)
            # A box off disk keeps the font it was saved with; one that names
            # none gets the size a new box would, or the moment the caret falls
            # back to the document default — the line after a heading, say — it
            # types at Qt's 9pt.
            if not item.has_written_font:
                if self._default_text_point_size is not None:
                    item.set_base_point_size(self._default_text_point_size)
                if self._default_text_family:
                    item.set_base_family(self._default_text_family)
            item.apply_theme_text_color(self._theme_colors["text_default"])
            self._apply_spell_config_to_text_item(item)
            self._parent_or_add(item, obj)
            item.set_theme_mode(self._theme_is_dark)
            self._register_text_item(item)
        else:
            return None
        self._items_by_uid[obj.uid] = item
        return item

    def _parent_or_add(self, item: Any, obj: Any) -> None:
        """Re-home an item under the media item it was drawn onto, if any."""
        parent_uid = getattr(obj, "parent_uid", None)
        parent = self._items_by_uid.get(parent_uid) if parent_uid else None
        if isinstance(parent, MediaGraphicsItem):
            item.setParentItem(parent)
        else:
            self.addItem(item)

    def register_item(self, kind: str, item: Any) -> None:
        """Adopt an item a tool built itself, so commands can find it later."""
        model = getattr(item, self._MODEL_ATTR[kind], None)
        if model is not None:
            self._items_by_uid[model.uid] = item

    def insert_model(self, page: Page, kind: str, obj: Any, index: int) -> None:
        models = self.model_list(page, kind)
        if not any(existing is obj for existing in models):
            models.insert(max(0, min(index, len(models))), obj)
        if page is not self.current_page:
            return
        if self.item_for(kind, obj) is None:
            self._build_item(kind, obj)
        if kind == MEDIA:
            self.media_changed.emit()

    def remove_model(self, page: Page, kind: str, obj: Any) -> None:
        models = self.model_list(page, kind)
        for index, existing in enumerate(models):
            if existing is obj:
                del models[index]
                break
        if page is not self.current_page:
            return
        item = self.item_for(kind, obj)
        if item is None:
            return
        # removeItem alone can leave the item's cached pixels in the viewport,
        # which blit back into view on the next pan. Read the bounds before it
        # goes, then force the vacated region to repaint.
        dirty = item.sceneBoundingRect()
        self._items_by_uid.pop(obj.uid, None)
        self.removeItem(item)
        self.repaint_vacated(dirty)
        if kind == MEDIA:
            self.media_changed.emit()

    def refresh_model(self, page: Page, kind: str, obj: Any) -> None:
        """Push a model object's fields back onto the item showing it."""
        if page is not self.current_page:
            return
        item = self.item_for(kind, obj)
        if item is None:
            return
        if kind == STROKE:
            item.set_color(obj.color)
            item.update_path()
        elif kind == TEXT:
            if item.toHtml() != obj.html or not item.shows_equations(obj.equations):
                item.show_model_html()
            item.setPos(obj.x, obj.y)
            item.setRotation(obj.rotation)
            item.setTextWidth(obj.width)
        elif kind == MEDIA:
            item.setPos(obj.x, obj.y)
            item.setRotation(obj.rotation)
            item.set_display_size(obj.width, obj.height)
            item.highlights_changed()

    # ── History ──────────────────────────────────────────────────────

    def _use_undo_stack_for(self, page: Page | None) -> None:
        if page is None:
            self._undo = None
        else:
            stack = self._undo_stacks.get(page.uid)
            if stack is None:
                stack = UndoStack(page)
                stack.changed.connect(self.stroke_added)
                stack.availability_changed.connect(self.undo_availability_changed)
                self._undo_stacks[page.uid] = stack
            stack.page = page  # a reloaded page is a new object with the old uid
            self._undo = stack
        self.undo_availability_changed.emit()

    def discard_undo_history(self, page_uid: str) -> None:
        """Forget a page's undo stack — its commands address models by identity.

        Called when a page's content is replaced wholesale (restoring a stored
        version), where undoing "add this stroke" would target a stroke object
        the page no longer contains.
        """
        stack = self._undo_stacks.pop(page_uid, None)
        if stack is None:
            return
        stack.clear()
        if self._undo is stack:
            self._undo = None
        self.undo_availability_changed.emit()

    def push_command(self, command: Command) -> None:
        """Record an edit that has already been applied to the scene."""
        # The one place every edit passes through, and so where "they are
        # working on this page again" is known.
        self.dismiss_text_arrivals()
        if self._undo is not None:
            self._undo.push(command)

    def can_undo(self) -> bool:
        return self._undo is not None and (self._undo.can_undo() or self._text_pending())

    def can_redo(self) -> bool:
        # Typing nobody has recorded yet is still typing after the undone
        # steps, so it rules out redo just as a recorded step would.
        return (
            self._undo is not None and self._undo.can_redo() and not self._text_pending()
        )

    def history_labels(self) -> tuple[list[str], list[str]]:
        """Undo steps then redo steps, each nearest first."""
        if self._undo is None:
            return ([], [])
        undos, redos = self._undo.labels()
        if self._text_pending():
            return (["Typing", *undos], [])
        return (undos, redos)

    def undo(self, steps: int = 1) -> None:
        if steps == 1:
            feature_use.note("undo", self.can_undo())
        self._settle_text_run()
        if self._undo is not None and self._undo.undo(self, steps):
            self._after_history_step()

    def redo(self, steps: int = 1) -> None:
        self._settle_text_run()
        if self._undo is not None and self._undo.redo(self, steps):
            self._after_history_step()

    def _settle_text_run(self) -> None:
        """Make the typing in progress a step, so a history step can see it."""
        item = self._session_item()
        if item is None:
            return
        # An open formula is live state over the document; close it first.
        item.end_math_edit()
        self.checkpoint_text_edit(item)

    def _after_history_step(self) -> None:
        if self._session_item() is None:
            self._dismiss_selection_overlay()
        self._rebaseline_text_session()
        self._position_page_header_item()

    def _dismiss_selection_overlay(self) -> None:
        """A history step can pull items out from under the selection handles,
        so drop the frame rather than leave it drawn around nothing. The select
        tool rebuilds it on the next interaction."""
        self.clearSelection()
        for item in self.items():
            if hasattr(item, "set_targets"):
                item.set_targets([])
                item.hide()

    def undo_depth(self) -> int:
        """A mark a caller can hand back to :meth:`undo_erasures` later."""
        return self._undo.depth() if self._undo is not None else 0

    def undo_erasures(self, since: int, only: set[str]) -> None:
        """Put back strokes erased since the *since* mark whose uid is in *only*.

        The presentation's exit sweep. Filtered by uid because ink the presenter
        both drew *and* rubbed out during a talk is meant to stay gone — only
        what the page already held is theirs to get back.
        """
        if self._undo is not None:
            self._undo.undo_removals(self, since, only)

    def delete_selected_items(
        self, targets: list[StrokeItem | TextBoxItem | MediaGraphicsItem] | None = None
    ) -> None:
        page = self.current_page
        if page is None:
            return
        from .highlight_marks import MarkItem, remove

        pool = self.selectedItems() if targets is None else targets
        # Highlights leave their words, not the page: a change, not a removal.
        marks = remove([item for item in pool if isinstance(item, MarkItem)])

        selected: list[StrokeItem | TextBoxItem | MediaGraphicsItem]
        if targets is None:
            selected = [
                item
                for item in self.selectedItems()
                if isinstance(item, StrokeItem | TextBoxItem | MediaGraphicsItem)
            ]
        else:
            selected = []
            seen_ids: set[int] = set()
            for item in targets:
                if isinstance(item, MarkItem):
                    continue
                iid = id(item)
                if iid in seen_ids:
                    continue
                seen_ids.add(iid)
                selected.append(item)

        # Ink and text drawn on a card leave with it. Left behind they were
        # out of the scene but still in the page: undo brought the card back
        # bare, and a reload put them back with nothing under them.
        chosen = set(selected)
        for item in list(selected):
            if isinstance(item, MediaGraphicsItem):
                selected.extend(
                    child
                    for child in item.childItems()
                    if isinstance(child, StrokeItem | TextBoxItem) and child not in chosen
                )

        indexes: dict[str, dict[Any, int]] = {}
        entries: list[Entry] = []
        orphans: list[StrokeItem | TextBoxItem | MediaGraphicsItem] = []
        for item in selected:
            entry = self._entry_for_item(page, item, indexes)
            if entry is None:
                orphans.append(item)
            else:
                entries.append(entry)

        # An item the page's model knows nothing about cannot be saved and will
        # not survive the next reload, so it is already lost — but it is on
        # screen and selectable, and leaving it there is how "delete does
        # nothing" happens. Take it out. There is nothing to undo: undo restores
        # models, and this had none.
        for item in orphans:
            vacated = item.sceneBoundingRect()  # gone once it leaves the scene
            self.removeItem(item)
            self.repaint_vacated(vacated)

        if marks:
            from .highlight_marks import clear

            clear(self)
        if not entries and not marks:
            return
        steps: list[Command] = []
        if entries:
            removal = RemoveItems(entries, text=_describe(entries, "Delete"))
            removal.redo(self, page)
            steps.append(removal)
        if marks:
            steps.append(ChangeItems(marks, text="Delete highlight" if len(marks) == 1 else "Delete highlights"))
        self.clearSelection()
        self.push_command(steps[0] if len(steps) == 1 else Steps(steps, text="Delete"))

    def repaint_vacated(self, dirty: QRectF) -> None:
        """Force a repaint of a region items were just removed from."""
        if dirty.isNull():
            return
        self.update(dirty.adjusted(-2.0, -2.0, 2.0, 2.0))
        for view in self.views():
            viewport = view.viewport()
            if viewport is not None:
                viewport.update()

    def copy_selected_items(self) -> None:
        payload, bounds = self.selection_payload()
        _SHARED_CLIPBOARD[:] = payload
        _SHARED_COPY.bounds = QRectF(bounds)
        _SHARED_COPY.preview = render_items(
            [
                item
                for item in self.selectedItems()
                if isinstance(item, StrokeItem | TextBoxItem | MediaGraphicsItem)
            ],
            bounds,
        )
        clipboard = QApplication.clipboard()
        if not _SHARED_CLIPBOARD or clipboard is None:
            return
        marker = QMimeData()
        marker.setData(CANVAS_COPY_MIME, QByteArray(b"1"))
        clipboard.setMimeData(marker)
        hand_clipboard_back()

    def selection_payload(self) -> tuple[list[dict[str, Any]], QRectF]:
        """The current selection as plain data, with the scene rect it spans.

        The rect is what lets a paste land somewhere in particular rather than
        a fixed nudge from where it was cut — a selection dropped on the other
        half of a split arrives centred on the point it was let go.
        """
        self.sync_text_items_to_model()
        payload: list[dict[str, Any]] = []
        bounds = QRectF()
        selected = [
            item
            for item in self.selectedItems()
            if isinstance(item, StrokeItem | TextBoxItem | MediaGraphicsItem)
        ]

        for item in selected:
            bounds = bounds.united(item.sceneBoundingRect())
            if isinstance(item, StrokeItem):
                stroke_data = item.stroke.to_dict()
                stroke_data["parent_uid"] = None
                if parent_item(item) is not None:
                    points = []
                    for point in item.stroke.points:
                        scene_point = item.mapToScene(QPointF(point.x, point.y))
                        points.append(
                            (
                                scene_point.x(),
                                scene_point.y(),
                                point.pressure,
                                point.timestamp,
                            )
                        )
                    stroke_data["points"] = points
                payload.append({"kind": "stroke", "data": stroke_data})
            elif isinstance(item, TextBoxItem):
                text_data = item.text_box.to_dict()
                text_data["parent_uid"] = None
                scene_pos = item.scenePos()
                text_data["x"] = scene_pos.x()
                text_data["y"] = scene_pos.y()
                payload.append({"kind": "text", "data": text_data})
            elif isinstance(item, MediaGraphicsItem):
                media_data = item.media_item.to_dict()
                media_data["asset_bytes"] = item.media_item.asset_bytes
                payload.append({"kind": "media", "data": media_data})

        return payload, bounds

    @staticmethod
    def copied_ghost() -> PasteGhost | None:
        """The canvas copy as something to place, if there is one."""
        if not _SHARED_CLIPBOARD:
            return None
        return PasteGhost(_SHARED_COPY.bounds.size(), _SHARED_COPY.preview)

    def paste_copied_items(self, at: QPointF | None = None) -> None:
        """Paste the canvas copy centred on *at*, or nudged off the original."""
        if not _SHARED_CLIPBOARD or self.current_page is None:
            return
        if at is not None and not _SHARED_COPY.bounds.isNull():
            self.drop_payload(list(_SHARED_CLIPBOARD), _SHARED_COPY.bounds, at)
            return
        self._paste_clipboard_payload(list(_SHARED_CLIPBOARD))

    def drop_payload(
        self, payload: list[dict[str, Any]], bounds: QRectF, at: QPointF
    ) -> None:
        """Place a serialised selection with its middle on *at*."""
        if not payload or self.current_page is None:
            return
        offset = at - bounds.center() if not bounds.isNull() else QPointF()
        self._paste_clipboard_payload(payload, offset=offset)

    def _paste_clipboard_payload(
        self,
        clipboard_payload: list[dict[str, Any]],
        offset: QPointF | None = None,
    ) -> None:
        page = self.current_page
        if page is None:
            return

        # A paste on top of the original would look like nothing happened.
        offset = QPointF(24.0, 24.0) if offset is None else offset
        pasted: list[Entry] = []
        self.clearSelection()

        for entry in clipboard_payload:
            if not isinstance(entry, dict):
                continue
            kind = entry.get("kind")
            data = entry.get("data")
            if not isinstance(data, dict):
                continue

            model: Any
            if kind == "stroke":
                stroke_data = dict(data)
                stroke_data["uid"] = uuid.uuid4().hex[:12]
                copied_points = []
                for point in stroke_data.get("points", []):
                    if not isinstance(point, (list, tuple)) or len(point) < 2:
                        continue
                    pressure = point[2] if len(point) >= 3 else 1.0
                    timestamp = point[3] if len(point) >= 4 else 0.0
                    copied_points.append(
                        (
                            float(point[0]) + offset.x(),
                            float(point[1]) + offset.y(),
                            pressure,
                            timestamp,
                        )
                    )
                stroke_data["points"] = copied_points
                stroke_data["parent_uid"] = None
                model, model_kind = Stroke.from_dict(stroke_data), STROKE
            elif kind == "text":
                text_data = dict(data)
                text_data["uid"] = uuid.uuid4().hex[:12]
                text_data["x"] = float(text_data.get("x", 0.0)) + offset.x()
                text_data["y"] = float(text_data.get("y", 0.0)) + offset.y()
                text_data["parent_uid"] = None
                model, model_kind = TextBox.from_dict(text_data), TEXT
            elif kind == "media":
                media_data = dict(data)
                asset_bytes = media_data.pop("asset_bytes", None)
                media_data["uid"] = uuid.uuid4().hex[:12]
                media_data["x"] = float(media_data.get("x", 0.0)) + offset.x()
                media_data["y"] = float(media_data.get("y", 0.0)) + offset.y()
                model = MediaItem.from_dict(media_data)
                if isinstance(asset_bytes, bytes):
                    model.asset_bytes = asset_bytes
                model_kind = MEDIA
            else:
                continue

            index = len(self.model_list(page, model_kind))
            self.insert_model(page, model_kind, model, index)
            pasted.append(Entry(model_kind, model, index))
            item = self.item_for(model_kind, model)
            if item is None:
                continue
            if model_kind == TEXT:
                self.clamp_item_to_page_bounds(item, arriving=True)
                item.sync_to_model()
            item.setSelected(True)

        if pasted:
            self.push_command(AddItems(pasted, text=_describe(pasted, "Paste")))

    # ── Background drawing ───────────────────────────────────────────

    def _adopt_theme_colors(self, colors: dict) -> None:
        self._theme_colors = dict(colors)
        self._paper.set_colors(colors)

    def refresh_paper(self) -> None:
        """Repaint the paper after a change to how it is ruled."""
        self._paper.set_colors(self._theme_colors)
        self.update()

    def surround_color(self) -> QColor:
        """The colour past the page content — what the view fills freshly
        exposed edges with during its zoom-preview blit."""
        return self._paper.surround_color(self.current_page)

    def drawBackground(self, painter: QPainter | None, rect: QRectF) -> None:
        if painter is None or self._skip_background:
            return
        if not paint_stats.ENABLED:
            self._paper.paint(painter, rect, self.current_page, self.sceneRect)
            return
        t0 = time.perf_counter()
        self._paper.paint(painter, rect, self.current_page, self.sceneRect)
        paint_stats.record("bg", (time.perf_counter() - t0) * 1000.0)

    def render_content(self, painter: QPainter, target: QRectF, source: QRectF) -> None:
        """Draw what is written on the page and nothing else.

        For small pictures of it (the page map): at that scale the ruling is
        noise, so the caller paints the paper, and the live scene must not
        downgrade a PDF card's raster to the picture's size.
        """
        saved = (
            self._skip_background,
            self._suppress_interactive_foreground,
            self._is_offscreen_render_target,
        )
        self._skip_background = True
        self._suppress_interactive_foreground = True
        self._is_offscreen_render_target = True
        try:
            self.render(painter, target, source, Qt.AspectRatioMode.IgnoreAspectRatio)
        finally:
            (
                self._skip_background,
                self._suppress_interactive_foreground,
                self._is_offscreen_render_target,
            ) = saved

    def paper_regions(self, rect: QRectF) -> tuple[QColor, list[QRectF], QColor]:
        """Desk colour, paper rects and paper colour of the page over *rect*."""
        return self._paper.paper_regions(self.current_page, rect)

    @contextmanager
    def suppress_foreground(self):
        """Hide the interactive foreground (add-page button, ruler) for
        offscreen renders — the render buffer draws it live on top of its
        blits, and exports don't want it at all."""
        prev = self._suppress_interactive_foreground
        self._suppress_interactive_foreground = True
        try:
            yield
        finally:
            self._suppress_interactive_foreground = prev

    def drawForeground(self, painter: QPainter | None, rect: QRectF) -> None:
        if not paint_stats.ENABLED:
            self._draw_foreground_impl(painter, rect)
            return
        t0 = time.perf_counter()
        self._draw_foreground_impl(painter, rect)
        paint_stats.record("fg", (time.perf_counter() - t0) * 1000.0)

    def _draw_foreground_impl(self, painter: QPainter | None, rect: QRectF) -> None:
        super().drawForeground(painter, rect)
        if painter is None:
            return
        if self._suppress_interactive_foreground:
            return
        self._draw_arrival_marks(painter)
        self._draw_search_flash(painter)
        page = self.current_page

        button_rect = self.add_page_button_rect()
        draw_button = button_rect is not None and rect.intersects(button_rect)
        ruler_on = page is not None and page.ruler_style != RulerStyle.OFF
        if not draw_button and not ruler_on:
            # The common pan/zoom frame: nothing to draw, don't touch the painter.
            return

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if draw_button and button_rect is not None:
            painter.setPen(QPen(QColor(180, 180, 180), 1.5))
            painter.setBrush(QColor(255, 255, 255, 200))
            painter.drawEllipse(button_rect)
            painter.setPen(QPen(QColor(100, 100, 100), 2.0))
            c = button_rect.center()
            painter.drawLine(QLineF(c.x() - 6, c.y(), c.x() + 6, c.y()))
            painter.drawLine(QLineF(c.x(), c.y() - 6, c.x(), c.y() + 6))

        if ruler_on:
            ruler.draw(
                painter,
                page,
                self._ruler_handles,
                QColor(self._theme_colors["text_default"]),
                self._scene_per_pixel(painter),
            )
        painter.restore()

    @staticmethod
    def _scene_per_pixel(painter: QPainter) -> float:
        """Scene units one screen pixel covers, for chrome drawn at a fixed size."""
        transform = painter.worldTransform()
        zoom = math.hypot(transform.m11(), transform.m12())
        return 1.0 / zoom if zoom > 1e-6 else 1.0

    # ── The ruler (its geometry and drawing: core/ruler.py) ──────────

    def ruler_center_point(self) -> QPointF | None:
        return ruler.center_point(self.current_page)

    def ruler_rotation_handle_point(self) -> QPointF | None:
        return ruler.rotation_handle_point(self.current_page)

    def is_near_ruler_center(self, point: QPointF, tolerance: float) -> bool:
        return ruler.is_near_center(self.current_page, point, tolerance)

    def is_near_ruler_rotation_handle(self, point: QPointF, tolerance: float) -> bool:
        return ruler.is_near_rotation_handle(self.current_page, point, tolerance)

    def set_ruler_handle_state(
        self, *, hovered: bool | None = None, active: bool | None = None
    ) -> None:
        handles = self._ruler_handles
        changed = False
        if hovered is not None and hovered != handles.center_hovered:
            handles.center_hovered = hovered
            changed = True
        if active is not None and active != handles.center_active:
            handles.center_active = active
            changed = True
        if changed:
            self.update()

    def set_ruler_rotation_handle_state(
        self, *, hovered: bool | None = None, active: bool | None = None
    ) -> None:
        handles = self._ruler_handles
        changed = False
        if hovered is not None and hovered != handles.rotation_hovered:
            handles.rotation_hovered = hovered
            changed = True
        if active is not None and active != handles.rotation_active:
            handles.rotation_active = active
            changed = True
        if changed:
            self.update()

    def set_ruler_center(self, center: QPointF) -> bool:
        page = self.current_page
        if page is None:
            return False
        x = float(center.x())
        y = float(center.y())
        if (
            abs(page.ruler_center_x - x) <= 1e-6
            and abs(page.ruler_center_y - y) <= 1e-6
        ):
            return False
        page.ruler_center_x = x
        page.ruler_center_y = y
        self.ensure_scene_rect_covers_point(QPointF(x, y))
        self.ruler_center_changed.emit()
        self.update()
        return True

    def set_ruler_angle(self, angle_deg: float) -> bool:
        page = self.current_page
        if page is None:
            return False
        if abs(page.ruler_angle_deg - angle_deg) <= 1e-6:
            return False
        page.ruler_angle_deg = float(angle_deg)
        self.ruler_angle_changed.emit(angle_deg)
        self.update()
        return True

    def project_point_to_ruler_edge(self, point: QPointF) -> QPointF | None:
        return ruler.project_to_edge(self.current_page, point)

    def snap_point_to_ruler_edge(
        self, point: QPointF, threshold: float = ruler.SNAP_DISTANCE
    ) -> QPointF | None:
        return ruler.snap_to_edge(self.current_page, point, threshold)

    def page_bounds_correction(
        self, rect: QRectF, *, anchor_oversized: bool = False
    ) -> QPointF:
        """The rigid shift that brings *rect* (scene coords) back onto the page."""
        return page_bounds.correction(
            self.current_page, rect, anchor_oversized=anchor_oversized
        )

    def clamp_selection_items_to_page_bounds(
        self, items: list[StrokeItem | TextBoxItem | MediaGraphicsItem]
    ) -> bool:
        """Nudge a whole selection back onto the page without deforming it.

        Clamping the *points* of a stroke individually — which this used to do —
        folds every outlying point onto the page edge: a grown shape silently
        stops growing at the margin, and a rotated one comes back kinked, with
        neighbouring points piled up close enough that the spline through them
        overshoots into visible zigzag.  Ink can only move rigidly, so the
        correction is computed once for the selection and applied as one shift.
        """
        if not items:
            return False
        rect = items[0].sceneBoundingRect()
        for item in items[1:]:
            rect = rect.united(item.sceneBoundingRect())
        shift = self.page_bounds_correction(rect)
        moved = abs(shift.x()) > 1e-6 or abs(shift.y()) > 1e-6

        selected = set(items)
        for item in items:
            parent = parent_item(item)
            # A selected parent already carries its children along.
            if moved and (parent is None or parent not in selected):
                # Ink attached to a PDF/image lives in that item's coordinates,
                # so a scene-space shift has to be expressed in its parent's.
                local = shift
                if parent is not None:
                    origin = parent.mapFromScene(QPointF())
                    local = parent.mapFromScene(shift) - origin
                if isinstance(item, StrokeItem):
                    item.translate_by(local.x(), local.y())
                else:
                    item.setPos(item.pos() + local)
            if not isinstance(item, StrokeItem):
                item.sync_to_model()
        return moved

