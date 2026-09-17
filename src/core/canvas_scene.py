"""Canvas scene — the data-bearing layer beneath the view.

Manages background drawing (grid/dots/lines), undo/redo, and
acts as the bridge between the data model (Page) and the
Qt graphics items.
"""

from __future__ import annotations

import html
import math
import re
import time
import uuid
from contextlib import contextmanager
from typing import Any

from PySide6.QtCore import (
    QByteArray,
    QLineF,
    QMimeData,
    QPointF,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QPaintEngine,
    QPainter,
    QPen,
    QTextCharFormat,
    QTextCursor,
    QTextFrameFormat,
    QTextLength,
    QTextListFormat,
    QTextTable,
    QTextTableFormat,
    QFontMetricsF,
    QPixmap,
    QPolygonF,
    QPainterPath,
)
from .qt_compat import hand_clipboard_back, is_deleted
from PySide6.QtWidgets import QApplication, QGraphicsItem, QGraphicsScene

from . import paint_stats

from ..model.media_item import MediaItem
from ..model.page import (
    BackgroundStyle,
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
from .page_header_item import PageHeaderItem
from .page_metadata_item import PageMetadataItem
from .preferences import get_pref
from .spell_checker import resolve_language
from .stroke_item import StrokeItem, view_device_scale
from .text_box_item import TextBoxItem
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
    UndoStack,
)


_KIND_NAMES = {STROKE: "stroke", TEXT: "text box", MEDIA: "image"}


def _describe(entries: list[Entry], verb: str) -> str:
    """A label for the history, e.g. "Delete 3 items"."""
    if len(entries) == 1:
        return f"{verb} {_KIND_NAMES.get(entries[0].kind, 'item')}"
    return f"{verb} {len(entries)} items"


_GRID_SPACING = 25.0  # px between grid lines / dots

# Ceiling on a background pattern tile, device px per side. Fractional display
# scaling needs several periods per tile to land on the pixel grid, and at a
# deep zoom several periods is a big pixmap for little gain.
_MAX_TILE_PX = 384
_FIXED_PAGE_PADDING = 220.0
_RULER_SNAP_DISTANCE = 18.0
_RULER_HALF_LENGTH = 480.0
_RULER_GRAB_RADIUS = 9.0
_NON_FIXED_INITIAL_HALF_SPAN = 5000.0
_NON_FIXED_SCENE_MARGIN = 220.0
# Someone else's writing landing in the open page — an assistant over MCP,
# a sync from another device — is marked by a slim bar in the margin beside
# the new lines, the way a collaborative editor marks a change. Sizes are in
# screen pixels: an indicator is chrome, and does not grow with the zoom.
_ARRIVAL_BAR_PX = 3.0
_ARRIVAL_GAP_PX = 8.0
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


# One clipboard for every canvas, not one per scene. Split the window and there
# are two scenes and still only one user: a clipboard per scene means copying
# in one half and pasting in the other quietly does nothing.
_SHARED_CLIPBOARD: list[dict[str, Any]] = []
# Put on the system clipboard by a canvas copy. Its absence at paste time means
# something was copied since — a screenshot, a file — and that is what to paste.
CANVAS_COPY_MIME = "application/x-penultimate-canvas-copy"


class CanvasScene(QGraphicsScene):
    """Custom scene that draws page backgrounds and manages undo."""

    stroke_added = Signal()
    ruler_center_changed = Signal()
    ruler_angle_changed = Signal(float)
    media_changed = Signal()
    pdf_text_requested = Signal(object, str)
    page_title_changed = Signal(str)
    add_page_below_requested = Signal(str)
    remove_last_sheet_requested = Signal()
    delete_current_page_requested = Signal()
    text_format_changed = Signal(bool, bool, bool)
    text_color_state_changed = Signal(str)  # caret/selection ink for toolbar
    navigation_requested = Signal(str, str)  # "page"|"tag"|"*_uid"|"url", target
    connection_add_requested = Signal(QPointF)  # scene anchor for the picker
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
        self._spell_check_enabled = False
        self._spell_check_language = resolve_language(get_pref("spell_language"))
        self._custom_bg_cache_path: str | None = None
        self._custom_bg_cache: QPixmap | None = None
        self._selection_outline_color = QColor(0, 120, 215, 220)
        self._selection_handle_fill_color = QColor("#ffffff")
        self._selection_handle_border_color = QColor(0, 120, 215, 240)
        self._selection_guide_color = QColor(0, 120, 215, 200)
        self._theme_is_dark = False
        self._adopt_theme_colors(_SCENE_THEME_LIGHT)
        # {text box uid: (start, end)} for text that arrived from outside,
        # and the one fade they share. Held by uid rather than by item so a
        # page reload does not take them with it.
        self._arrivals: dict[str, tuple[int, int]] = {}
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
        self._ruler_handle_hovered = False
        self._ruler_handle_active = False
        self._ruler_rotation_handle_hovered = False
        self._ruler_rotation_handle_active = False
        self._page_header_item: PageHeaderItem | None = None
        self._page_metadata_item: PageMetadataItem | None = None
        # Point size applied to newly created text boxes (chosen in the toolbar).
        self._default_text_point_size: float | None = None

        # One history per page, kept across page switches and keyed by uid.
        # Commands address model objects, not items, so a stack outliving the
        # items its page was showing is fine — see core/undo.py.
        self._undo_stacks: dict[str, UndoStack] = {}
        self._undo: UndoStack | None = None
        # uid → live graphics item, so a command can find what shows its model.
        self._items_by_uid: dict[str, Any] = {}
        # (text_box, html, was_blank) as an editing session opened.
        self._text_edit_before: tuple[TextBox, str, bool] | None = None

        # Deferred stroke-path simplification (see StrokeItem.ensure_simplified):
        # debounced so page loads and drags never pay the cost inline, then
        # chewed through in small time-budgeted batches.
        self._simplify_timer = QTimer(self)
        self._simplify_timer.setSingleShot(True)
        self._simplify_timer.timeout.connect(self._simplify_stroke_batch)

        # Cached one-period tiles for the periodic background patterns,
        # keyed by (pattern, spacing, device px) — cleared on theme change.
        self._bg_tile_cache: dict[tuple, QPixmap] = {}

    # ── Deferred stroke simplification ───────────────────────────────

    _SIMPLIFY_DEBOUNCE_MS = 200
    _SIMPLIFY_BUDGET_S = 0.008

    def schedule_stroke_simplification(self) -> None:
        """(Re)arm the idle simplify + cache-mode pass; called when settled stroke
        paths (re)enter the scene or get rebuilt, and when the zoom settles (the
        zoom changes the device size each stroke's cache would allocate)."""
        self._simplify_timer.start(self._SIMPLIFY_DEBOUNCE_MS)

    def _simplify_stroke_batch(self) -> None:
        deadline = time.perf_counter() + self._SIMPLIFY_BUDGET_S
        views = self.views()
        view_scale = view_device_scale(views[0]) if views else 1.0
        for item in self.items():
            if not isinstance(item, StrokeItem):
                continue
            item.refresh_cache_mode(view_scale)
            if item.ensure_simplified() and time.perf_counter() >= deadline:
                self._simplify_timer.start(16)
                return

    # ── Page loading ─────────────────────────────────────────────────

    def load_page(self, page: Page) -> None:
        """Clear the scene and load all strokes from *page*."""
        if self.current_page is not None:
            self.sync_text_items_to_model()
        # Marks belong to the page they were made on. A reload of the same
        # one keeps them — that is the whole reason they are held by uid.
        if page.uid != self._arrival_page:
            self.clear_text_arrivals()
        self.clear()
        self.current_page = page
        self._ruler_handle_hovered = False
        self._ruler_handle_active = False
        self._ruler_rotation_handle_hovered = False
        self._ruler_rotation_handle_active = False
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
        if not self._suppress_page_header:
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
        self.page_loaded.emit()

    @staticmethod
    def _template_scene_x_bounds(
        page: Page, side_margin: float = _FIXED_PAGE_PADDING
    ) -> tuple[float, float] | None:
        if page.layout not in {PageLayout.A4_INFINITE, PageLayout.A5_INFINITE}:
            return None
        template_size = page.layout_template_size_px
        if template_size is None:
            return None
        width = float(template_size[0])
        return (-side_margin, width + side_margin)

    def horizontal_edges(self) -> tuple[float | None, float | None]:
        """(left, right) of the paper in scene x, None on a side that is open.

        Every fixed sheet and the A4/A5 templates that repeat downwards have
        both; Semi-Infinite has a left edge and runs on to the right; Infinite
        has neither. The view asks so it can stop handing out a screen of empty
        canvas past an edge.
        """
        page = self.current_page
        if page is None:
            return None, None
        size = page.size_px
        if size is not None:
            return 0.0, float(size[0])
        if self._template_scene_x_bounds(page) is not None:
            template = page.layout_template_size_px
            return 0.0, float(template[0])
        if page.layout == PageLayout.SEMI_INFINITE:
            return 0.0, None
        return None, None

    def vertical_edges(self) -> tuple[float | None, float | None]:
        """(top, bottom) of the paper in scene y, None on a side that is open.

        A fixed sheet has both. Semi-Infinite has a top at the origin and runs
        down for ever — the same shape as its left edge, and the reason ink,
        text and media on such a page are all already held to y >= 0.

        The A4/A5 columns are *not* bounded at the top, however much they look
        it: their scene rect has always reached above the origin, so pages
        exist with writing up there, and claiming an edge would strand it.
        """
        page = self.current_page
        if page is None:
            return None, None
        size = page.size_px
        if size is not None:
            return 0.0, float(size[1])
        if page.layout == PageLayout.SEMI_INFINITE:
            return 0.0, None
        return None, None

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
        if page.layout in {PageLayout.A4_INFINITE, PageLayout.A5_INFINITE}:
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

    # ── Connections (the tag/link chip row) ──────────────────────────
    def set_connection_resolver(self, resolver) -> None:
        """Inject uid -> title lookup; only MainWindow knows the notebook."""
        self._connection_resolver = resolver

    def resolve_connection_title(self, kind: str, uid: str) -> str:
        resolver = getattr(self, "_connection_resolver", None)
        return (resolver(kind, uid) or "") if resolver is not None else ""

    def request_connection_picker(self, scene_pos: QPointF) -> None:
        self.connection_add_requested.emit(scene_pos)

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

    def refresh_page_connections(self) -> None:
        page = self.current_page
        item = self._page_metadata_item
        if page is None or item is None:
            return
        item.set_connections(page.tags, page.links)
        self.media_changed.emit()  # marks dirty so the change is autosaved
        self._position_page_header_item()

    def update_page_tags(self, tags: list[str]) -> None:
        if self.current_page is None:
            return
        self.current_page.tags = tags
        self.refresh_page_connections()

    def header_anchor_position(self) -> QPointF | None:
        page = self.current_page
        if page is None:
            return None
        x_anchor, _ = self._header_anchor_x_for_page(page)
        return QPointF(x_anchor, _HEADER_TOP_MARGIN)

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
        page = self.current_page
        if page is None:
            return None
        size = page.size_px
        if size is None:
            return None
        return QRectF(0.0, 0.0, float(size[0]), float(size[1]))

    def add_page_button_rect(self) -> QRectF | None:
        bounds = self.page_bounds_rect()
        if bounds is None:
            return None
        button_size = 24.0
        x = bounds.center().x() - button_size / 2.0
        y = bounds.bottom() + 20.0
        return QRectF(x, y, button_size, button_size)

    def _sheet_rect_at_y(self, y: float) -> QRectF | None:
        """The stacked sheet spanning ``y``, or the nearest one in a gap."""
        page = self.current_page
        if page is None:
            return None
        nearest: QRectF | None = None
        nearest_dist = float("inf")
        for x, top, w, h in page.sheet_rects():
            if top <= y <= top + h:
                return QRectF(x, top, w, h)
            dist = min(abs(y - top), abs(y - (top + h)))
            if dist < nearest_dist:
                nearest_dist = dist
                nearest = QRectF(x, top, w, h)
        return nearest

    def is_inside_page_bounds(self, pos: QPointF, margin: float = 0.0) -> bool:
        page = self.current_page
        if page is not None:
            if page.layout == PageLayout.SEMI_INFINITE:
                return pos.x() >= margin and pos.y() >= margin
            if page.layout in {PageLayout.A4_INFINITE, PageLayout.A5_INFINITE}:
                template_size = page.layout_template_size_px
                if template_size is None:
                    return True
                width = float(template_size[0])
                return margin <= pos.x() <= (width - margin)
        sheets = page.sheet_rects() if page is not None else []
        if not sheets:
            return True

        for x, y, w, h in sheets:
            sheet = QRectF(x, y, w, h)
            if margin > 0.0:
                sheet = sheet.adjusted(margin, margin, -margin, -margin)
                if sheet.isEmpty():
                    continue
            if sheet.contains(pos):
                return True
        return False

    def clip_segment_to_page_bounds(
        self, start: QPointF, end: QPointF, margin: float = 0.0
    ) -> tuple[QPointF, QPointF] | None:
        page = self.current_page
        if page is not None and page.layout == PageLayout.SEMI_INFINITE:
            left = margin
            top = margin
            x0, y0 = start.x(), start.y()
            x1, y1 = end.x(), end.y()
            dx = x1 - x0
            dy = y1 - y0

            u1 = 0.0
            u2 = 1.0

            if abs(dx) < 1e-12:
                if x0 < left:
                    return None
            else:
                tx = (left - x0) / dx
                if dx > 0.0:
                    u1 = max(u1, tx)
                else:
                    u2 = min(u2, tx)

            if abs(dy) < 1e-12:
                if y0 < top:
                    return None
            else:
                ty = (top - y0) / dy
                if dy > 0.0:
                    u1 = max(u1, ty)
                else:
                    u2 = min(u2, ty)

            if u1 > u2:
                return None
            clipped_start = QPointF(x0 + u1 * dx, y0 + u1 * dy)
            clipped_end = QPointF(x0 + u2 * dx, y0 + u2 * dy)
            return clipped_start, clipped_end

        if page is not None and page.layout in {
            PageLayout.A4_INFINITE,
            PageLayout.A5_INFINITE,
        }:
            template_size = page.layout_template_size_px
            if template_size is None:
                return start, end
            left = margin
            right = float(template_size[0]) - margin
            if right < left:
                return None
            x0, y0 = start.x(), start.y()
            x1, y1 = end.x(), end.y()
            dx = x1 - x0
            dy = y1 - y0

            u1 = 0.0
            u2 = 1.0

            if abs(dx) < 1e-12:
                if x0 < left or x0 > right:
                    return None
            else:
                tx_left = (left - x0) / dx
                tx_right = (right - x0) / dx
                if dx > 0.0:
                    u1 = max(u1, tx_left)
                    u2 = min(u2, tx_right)
                else:
                    u1 = max(u1, tx_right)
                    u2 = min(u2, tx_left)

            if u1 > u2:
                return None
            clipped_start = QPointF(x0 + u1 * dx, y0 + u1 * dy)
            clipped_end = QPointF(x0 + u2 * dx, y0 + u2 * dy)
            return clipped_start, clipped_end

        bounds = self.page_bounds_rect()
        if bounds is None:
            return start, end

        # A stack can mix formats, so the widest sheet sets the page bounds.
        # Ink must stay within the sheet it started on horizontally, or it
        # spills onto the workspace beside a narrower one.
        sheet = self._sheet_rect_at_y(start.y())
        if sheet is not None:
            bounds = QRectF(
                sheet.left(), bounds.top(), sheet.width(), bounds.height()
            )

        if margin > 0.0:
            bounds = bounds.adjusted(margin, margin, -margin, -margin)
            if bounds.isEmpty():
                return None

        x0, y0 = start.x(), start.y()
        x1, y1 = end.x(), end.y()
        dx = x1 - x0
        dy = y1 - y0

        p = [-dx, dx, -dy, dy]
        q = [
            x0 - bounds.left(),
            bounds.right() - x0,
            y0 - bounds.top(),
            bounds.bottom() - y0,
        ]

        u1 = 0.0
        u2 = 1.0
        for pi, qi in zip(p, q):
            if abs(pi) < 1e-12:
                if qi < 0.0:
                    return None
                continue
            t = qi / pi
            if pi < 0:
                if t > u2:
                    return None
                u1 = max(u1, t)
            else:
                if t < u1:
                    return None
                u2 = min(u2, t)

        if u1 > u2:
            return None

        clipped_start = QPointF(x0 + u1 * dx, y0 + u1 * dy)
        clipped_end = QPointF(x0 + u2 * dx, y0 + u2 * dy)
        return clipped_start, clipped_end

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
        self.sync_text_items_to_model()
        self.clear()
        self.current_page = None
        self._ruler_handle_hovered = False
        self._ruler_handle_active = False
        self._ruler_rotation_handle_hovered = False
        self._ruler_rotation_handle_active = False
        self._page_header_item = None
        self._page_metadata_item = None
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
        # The I-beam cursor's hotspot is vertically centred, so a click lands at
        # the caret's middle; lift the box by half a line so the text sits at the
        # click point instead of a bit below it.
        y_lift = QFontMetricsF(item.font()).height() / 2.0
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
            self.clamp_text_item_to_page_bounds(item)
        item.sync_to_model()
        self.clearSelection()
        item.setSelected(True)
        item.begin_editing()
        cursor = item.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        item.setTextCursor(cursor)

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
        self.clamp_media_item_to_page_bounds(item)
        item.sync_to_model()
        self.clearSelection()
        item.setSelected(True)
        self.push_command(
            AddItems(
                [Entry(MEDIA, media_item, index)], text=f"Insert {media_item.kind}"
            )
        )

    def notify_media_changed(self) -> None:
        self.media_changed.emit()

    def request_pdf_text_selector(self, media_item: MediaItem, text: str) -> None:
        self.pdf_text_requested.emit(media_item, text)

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
        self, media_item: MediaItem, page_number_one_based: int
    ) -> bool:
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

        self.clearSelection()
        target_item.setSelected(True)
        views = self.views()
        if views:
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

    def clamp_text_item_to_page_bounds(self, item: TextBoxItem) -> bool:
        page = self.current_page
        if page is not None and page.size_px is None:
            self.ensure_scene_rect_covers_rect(item.sceneBoundingRect())

        if page is not None and page.layout == PageLayout.SEMI_INFINITE:
            rect = item.sceneBoundingRect()
            if rect.isNull():
                return False
            dx = max(0.0 - rect.left(), 0.0)
            dy = max(0.0 - rect.top(), 0.0)
            if abs(dx) <= 1e-6 and abs(dy) <= 1e-6:
                return False
            item.setPos(item.pos() + QPointF(dx, dy))
            return True

        if page is not None and page.layout in {
            PageLayout.A4_INFINITE,
            PageLayout.A5_INFINITE,
        }:
            template_size = page.layout_template_size_px
            if template_size is None:
                return False
            rect = item.sceneBoundingRect()
            if rect.isNull():
                return False

            bounds = QRectF(0.0, rect.top(), float(template_size[0]), rect.height())
            x_min_shift = bounds.left() - rect.left()
            x_max_shift = bounds.right() - rect.right()
            if x_min_shift <= x_max_shift:
                dx = min(max(0.0, x_min_shift), x_max_shift)
            else:
                dx = x_min_shift

            if abs(dx) <= 1e-6:
                return False
            item.setPos(item.pos() + QPointF(dx, 0.0))
            return True

        bounds = self.page_bounds_rect()
        if bounds is None:
            return False
        rect = item.sceneBoundingRect()
        if rect.isNull():
            return False

        x_min_shift = bounds.left() - rect.left()
        x_max_shift = bounds.right() - rect.right()
        if x_min_shift <= x_max_shift:
            dx = min(max(0.0, x_min_shift), x_max_shift)
        else:
            # Impossible fit: anchor deterministically to the left edge.
            dx = x_min_shift

        y_min_shift = bounds.top() - rect.top()
        y_max_shift = bounds.bottom() - rect.bottom()
        if y_min_shift <= y_max_shift:
            dy = min(max(0.0, y_min_shift), y_max_shift)
        else:
            # Impossible fit: anchor deterministically to the top edge.
            dy = y_min_shift

        if abs(dx) <= 1e-6 and abs(dy) <= 1e-6:
            return False

        item.setPos(item.pos() + QPointF(dx, dy))
        return True

    def clamp_media_item_to_page_bounds(self, item: MediaGraphicsItem) -> bool:
        page = self.current_page
        if page is not None and page.size_px is None:
            # Non-fixed layouts grow to fit their content; expand the scene rect
            # so inserted media (e.g. a multi-page PDF) stays scrollable instead
            # of falling outside the reachable area.
            self.ensure_scene_rect_covers_rect(item.sceneBoundingRect())

        if page is not None and page.layout == PageLayout.SEMI_INFINITE:
            rect = item.sceneBoundingRect()
            if rect.isNull():
                return False
            dx = max(0.0 - rect.left(), 0.0)
            dy = max(0.0 - rect.top(), 0.0)
            if abs(dx) <= 1e-6 and abs(dy) <= 1e-6:
                return False
            item.setPos(item.pos() + QPointF(dx, dy))
            return True

        if page is not None and page.layout in {
            PageLayout.A4_INFINITE,
            PageLayout.A5_INFINITE,
        }:
            template_size = page.layout_template_size_px
            if template_size is None:
                return False
            rect = item.sceneBoundingRect()
            if rect.isNull():
                return False

            bounds = QRectF(0.0, rect.top(), float(template_size[0]), rect.height())
            x_min_shift = bounds.left() - rect.left()
            x_max_shift = bounds.right() - rect.right()
            if x_min_shift <= x_max_shift:
                dx = min(max(0.0, x_min_shift), x_max_shift)
            else:
                dx = x_min_shift

            if abs(dx) <= 1e-6:
                return False
            item.setPos(item.pos() + QPointF(dx, 0.0))
            return True

        bounds = self.page_bounds_rect()
        if bounds is None:
            return False
        rect = item.sceneBoundingRect()
        if rect.isNull():
            return False

        x_min_shift = bounds.left() - rect.left()
        x_max_shift = bounds.right() - rect.right()
        if x_min_shift <= x_max_shift:
            dx = min(max(0.0, x_min_shift), x_max_shift)
        else:
            dx = x_min_shift

        y_min_shift = bounds.top() - rect.top()
        y_max_shift = bounds.bottom() - rect.bottom()
        if y_min_shift <= y_max_shift:
            dy = min(max(0.0, y_min_shift), y_max_shift)
        else:
            dy = y_min_shift

        if abs(dx) <= 1e-6 and abs(dy) <= 1e-6:
            return False

        item.setPos(item.pos() + QPointF(dx, dy))
        return True

    def clamp_point_to_page_bounds(self, pos: QPointF) -> QPointF:
        page = self.current_page
        if page is None:
            return QPointF(pos)
        if page.layout == PageLayout.SEMI_INFINITE:
            return QPointF(max(0.0, pos.x()), max(0.0, pos.y()))
        if page.layout in {PageLayout.A4_INFINITE, PageLayout.A5_INFINITE}:
            template_size = page.layout_template_size_px
            if template_size is None:
                return QPointF(pos)
            max_x = float(template_size[0])
            return QPointF(max(0.0, min(pos.x(), max_x)), pos.y())
        bounds = self.page_bounds_rect()
        if bounds is None:
            return QPointF(pos)
        return QPointF(
            max(bounds.left(), min(pos.x(), bounds.right())),
            max(bounds.top(), min(pos.y(), bounds.bottom())),
        )

    def _is_text_item_empty(self, item: TextBoxItem) -> bool:
        return not item.toPlainText().strip()

    @staticmethod
    def _is_text_box_model_empty(text_box: TextBox) -> bool:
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
        """Remember a text box's contents as an editing session opens.

        Qt's own Ctrl+Z handles keystrokes while the caret is in the box, so
        the history only wants the session as a whole: one step per visit, not
        one per letter.
        """
        item.sync_to_model()
        # Blankness comes from Qt's plain-text view, not the html: an "empty"
        # QTextDocument still serialises a <style> block, whose CSS survives
        # tag-stripping and reads as content.
        self._text_edit_before = (
            item.text_box,
            item.text_box.html,
            self._is_text_item_empty(item),
        )

    def _push_text_edit_command(self, item: TextBoxItem) -> None:
        page = self.current_page
        before = self._text_edit_before
        self._text_edit_before = None
        if page is None or before is None or before[0] is not item.text_box:
            return
        text_box, html_before, was_blank = before
        if text_box.html == html_before:
            return
        # A box that was blank when the session opened only exists because of
        # what was typed into it, so the honest inverse is to take it away —
        # not to leave an empty box behind.
        if was_blank:
            for index, existing in enumerate(page.text_boxes):
                if existing is text_box:
                    self.push_command(
                        AddItems([Entry(TEXT, text_box, index)], text="Add text box")
                    )
                    return
            return
        self.push_command(
            ChangeItems(
                [Patch(TEXT, text_box, {"html": html_before}, {"html": text_box.html})],
                text="Edit text",
            )
        )

    def push_text_html_change(
        self, item: TextBoxItem, html_before: str, *, text: str = "Edit text"
    ) -> None:
        """Record an undo step for a text edit made outside an editing session.

        Editing sessions bookend themselves (see :meth:`_push_text_edit_command`);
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
        self._push_text_edit_command(item)
        item.end_editing()
        item.clearFocus()
        # No caret anymore — snap the toolbar swatch back to the default ink.
        self.notify_text_color(self._theme_colors["text_default"])

        if self._is_text_item_empty(item):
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
        for item in self.selectedItems():
            if isinstance(item, TextBoxItem):
                return item
        return None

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

    def mark_text_arrivals(self, before: dict[str, str]) -> None:
        """Mark whatever the page gained since *before* was taken."""
        marked = False
        for item in self.items():
            if not isinstance(item, TextBoxItem):
                continue
            span = _arrived_span(
                before.get(item.text_box.uid), item.toPlainText()
            )
            if span is not None:
                self._record_arrival(item.text_box.uid, span)
                marked = True
        if marked:
            self._show_arrivals()

    def mark_text_arrival(self, item: TextBoxItem, start: int, end: int) -> None:
        """Mark [start, end) of *item* as text that arrived from elsewhere."""
        if end <= start:
            return
        self._record_arrival(item.text_box.uid, (start, end))
        self._show_arrivals()

    def _record_arrival(self, uid: str, span: tuple[int, int]) -> None:
        """Union with what that box is already marked for.

        A box written into twice holds one span covering both: the whole of
        what an assistant put there stays marked, rather than only its last
        sentence.
        """
        held = self._arrivals.get(uid)
        if held is not None:
            span = (min(held[0], span[0]), max(held[1], span[1]))
        self._arrivals[uid] = span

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
        anim.setDuration(ms)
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

    def _live_arrivals(self) -> list[tuple[TextBoxItem, int, int]]:
        """The marks whose box is on the page now, resolved to their items."""
        live: list[tuple[TextBoxItem, int, int]] = []
        for uid, (start, end) in self._arrivals.items():
            item = self._items_by_uid.get(uid)
            if (
                isinstance(item, TextBoxItem)
                and not is_deleted(item)
                and item.scene() is self
            ):
                live.append((item, start, end))
        return live

    def _arrival_dirty_rect(self) -> QRectF | None:
        rect: QRectF | None = None
        for item, _start, _end in self._live_arrivals():
            # Left of the box: the bar hangs outside its bounds.
            box = item.sceneBoundingRect().adjusted(-40.0, -4.0, 4.0, 4.0)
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
        for item, start, end in self._live_arrivals():
            band = item.text_span_bounds(start, end)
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
            painter.restore()
    def sync_text_items_to_model(self) -> None:
        for item in self.items():
            if isinstance(item, TextBoxItem):
                item.sync_to_model()
            elif isinstance(item, MediaGraphicsItem):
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
        try:
            item.set_spell_language(self._spell_check_language)
        except ValueError:
            pass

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
            if hasattr(item, "_hide_completer"):
                getattr(item, "_hide_completer")()

    def get_page_title_suggestions(self, prefix: str) -> list[str]:
        """Fetch page title suggestions from the notebook (via MainWindow)."""
        # We'll use a signal or direct call if we have a reference.
        # Actually, let's add a signal for this too or just assume the scene can reach up.
        # It's better if MainWindow injects a provider.
        if hasattr(self, "_title_suggestion_provider"):
            return self._title_suggestion_provider(prefix)
        return []

    def set_title_suggestion_provider(self, provider: callable) -> None:
        self._title_suggestion_provider = provider

    def apply_text_style(
        self,
        bold: bool | None = None,
        italic: bool | None = None,
        underline: bool | None = None,
    ) -> None:
        item = self.active_text_item()
        if item is None:
            return
        cursor = item.textCursor()
        fmt = QTextCharFormat()
        if bold is not None:
            fmt.setFontWeight(700 if bold else 400)
        if italic is not None:
            fmt.setFontItalic(italic)
        if underline is not None:
            fmt.setFontUnderline(underline)
        cursor.mergeCharFormat(fmt)
        item.setTextCursor(cursor)
        item.text_box.modified_at = time.time()

    def apply_text_color(self, color: str) -> None:
        item = self.active_text_item()
        if item is None:
            return
        item.mark_text_color_custom()
        cursor = item.textCursor()
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color))
        cursor.mergeCharFormat(fmt)
        item.setTextCursor(cursor)
        item.text_box.modified_at = time.time()

    @property
    def theme_is_dark(self) -> bool:
        return self._theme_is_dark

    def set_theme_mode(self, *, dark: bool) -> None:
        if self._theme_is_dark == dark:
            return
        self._theme_is_dark = dark
        self._adopt_theme_colors(_SCENE_THEME_DARK if dark else _SCENE_THEME_LIGHT)
        self._bg_tile_cache.clear()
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

    def apply_text_size(self, point_size: int) -> None:
        item = self.active_text_item()
        if item is None:
            return
        cursor = item.textCursor()
        fmt = QTextCharFormat()
        fmt.setFontPointSize(float(point_size))
        cursor.mergeCharFormat(fmt)
        item.setTextCursor(cursor)
        item.text_box.modified_at = time.time()

    def _active_text_item_for_editing(self) -> TextBoxItem | None:
        item = self.active_text_item()
        if item is None:
            return None
        if not item.is_editing():
            item.begin_editing()
        return item

    @staticmethod
    def create_list_at_cursor(
        cursor: QTextCursor, style: QTextListFormat.Style
    ) -> bool:
        if cursor.isNull():
            return False
        # A line already indented with Tab must hand its indent over to the list
        # rather than stack under it, or the bullet lands a level further out
        # than the text it replaces.
        block_fmt = cursor.blockFormat()
        carried = 0 if cursor.hasSelection() else block_fmt.indent()
        depth = max(1, carried + 1)
        fmt = QTextListFormat()
        fmt.setStyle(CanvasScene.list_style_for_depth(style, depth))
        fmt.setIndent(depth)
        cursor.beginEditBlock()
        if carried:
            block_fmt.setIndent(0)
            cursor.setBlockFormat(block_fmt)
        cursor.createList(fmt)
        cursor.endEditBlock()
        return True

    @staticmethod
    def move_to_adjacent_table_cell(cursor: QTextCursor, forward: bool):
        """Cursor in the next/previous cell, or ``None`` when there isn't one.

        Tab past the last cell appends a row, the way every other table editor
        behaves. Qt itself does nothing here, so Tab would drop a literal tab
        into the cell instead of moving.
        """
        table = cursor.currentTable()
        if table is None or table.columns() <= 0:
            return None
        cell = table.cellAt(cursor)
        if not cell.isValid():
            return None
        index = cell.row() * table.columns() + cell.column()
        index += 1 if forward else -1
        if index < 0:
            return None
        if index >= table.rows() * table.columns():
            if not forward:
                return None
            table.appendRows(1)
        row, column = divmod(index, table.columns())
        target = table.cellAt(row, column)
        if not target.isValid():
            return None
        return target.firstCursorPosition()

    @staticmethod
    def prefix_checklist_blocks_at_cursor(
        cursor: QTextCursor, prefix: str = "☐ "
    ) -> bool:
        if cursor.isNull() or not prefix:
            return False
        doc = cursor.document()
        if doc is None:
            return False

        start = cursor.selectionStart()
        end = cursor.selectionEnd()
        if not cursor.hasSelection():
            block_cursor = QTextCursor(cursor)
            block_cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
            block_cursor.insertText(prefix)
            return True

        first = doc.findBlock(start)
        last = doc.findBlock(end)
        if not first.isValid() or not last.isValid():
            return False

        positions: list[int] = []
        block = first
        while block.isValid():
            positions.append(block.position())
            if block == last:
                break
            block = block.next()

        cursor.beginEditBlock()
        for position in reversed(positions):
            block_cursor = QTextCursor(doc)
            block_cursor.setPosition(position)
            block_cursor.insertText(prefix)
        cursor.endEditBlock()
        return bool(positions)

    @staticmethod
    def _spanned_block_positions(cursor: QTextCursor) -> list[int]:
        """Document positions of every block the *cursor* touches."""
        doc = cursor.document()
        if doc is None:
            return []
        first = doc.findBlock(cursor.selectionStart())
        last = doc.findBlock(cursor.selectionEnd())
        if not first.isValid() or not last.isValid():
            return []
        positions: list[int] = []
        block = first
        while block.isValid():
            positions.append(block.position())
            if block == last:
                break
            block = block.next()
        return positions

    @staticmethod
    def apply_block_indent_at_cursor(cursor: QTextCursor, delta: int) -> bool:
        if cursor.isNull() or delta == 0:
            return False
        doc = cursor.document()
        if doc is None:
            return False
        positions = CanvasScene._spanned_block_positions(cursor)
        if not positions:
            return False

        cursor.beginEditBlock()
        for position in positions:
            block_cursor = QTextCursor(doc)
            block_cursor.setPosition(position)
            block_fmt = block_cursor.blockFormat()
            indent = max(0, block_fmt.indent() + delta)
            block_fmt.setIndent(indent)
            block_cursor.setBlockFormat(block_fmt)
        cursor.endEditBlock()
        return True

    # Nesting depth cycles the marker the way Word/Obsidian do, so a nested
    # list reads as nested even where the indent alone is ambiguous.
    _BULLET_CYCLE: tuple[QTextListFormat.Style, ...] = (
        QTextListFormat.Style.ListDisc,
        QTextListFormat.Style.ListCircle,
        QTextListFormat.Style.ListSquare,
    )
    _NUMBER_CYCLE: tuple[QTextListFormat.Style, ...] = (
        QTextListFormat.Style.ListDecimal,
        QTextListFormat.Style.ListLowerAlpha,
        QTextListFormat.Style.ListLowerRoman,
    )
    _ORDERED_STYLES = frozenset(
        {
            QTextListFormat.Style.ListDecimal,
            QTextListFormat.Style.ListLowerAlpha,
            QTextListFormat.Style.ListUpperAlpha,
            QTextListFormat.Style.ListLowerRoman,
            QTextListFormat.Style.ListUpperRoman,
        }
    )

    @classmethod
    def list_style_for_depth(
        cls, style: QTextListFormat.Style, depth: int
    ) -> QTextListFormat.Style:
        cycle = cls._NUMBER_CYCLE if style in cls._ORDERED_STYLES else cls._BULLET_CYCLE
        return cycle[max(0, depth - 1) % len(cycle)]

    @staticmethod
    def _adjacent_list(block, indent: int, style: QTextListFormat.Style):
        """A list at *indent*/*style* run-adjacent to *block*, or ``None``.

        Only contiguous list blocks are crossed, so nesting rejoins the list it
        came out of instead of a same-shaped list further down the document.
        """
        for direction in ("previous", "next"):
            probe = getattr(block, direction)()
            while probe.isValid():
                candidate = probe.textList()
                if candidate is None:
                    break
                fmt = candidate.format()
                if fmt.indent() == indent and fmt.style() == style:
                    return candidate
                probe = getattr(probe, direction)()
        return None

    @classmethod
    def _shift_list_block(cls, block_cursor: QTextCursor, delta: int) -> None:
        current = block_cursor.currentList()
        if current is None:
            return
        block = block_cursor.block()
        target = current.format().indent() + delta
        if target < 1:
            # QTextList.remove() folds the list indent back into the block, which
            # leaves a plain line hanging at a phantom indent. Flush it left.
            current.remove(block)
            block_fmt = block_cursor.blockFormat()
            block_fmt.setIndent(0)
            block_cursor.setBlockFormat(block_fmt)
            return
        style = cls.list_style_for_depth(current.format().style(), target)
        sibling = cls._adjacent_list(block, target, style)
        if sibling is not None:
            sibling.add(block)
            return
        list_fmt = QTextListFormat()
        list_fmt.setStyle(style)
        list_fmt.setIndent(target)
        block_cursor.createList(list_fmt)

    @staticmethod
    def apply_indent_at_cursor(cursor: QTextCursor, delta: int) -> bool:
        """Tab-style indentation: nest list items, indent everything else.

        A list item's depth lives in its *list* format, not the block's, so
        indenting one as a plain block only shifts the label and leaves the item
        un-nested — hence the split.
        """
        if cursor.isNull() or delta == 0:
            return False
        doc = cursor.document()
        if doc is None:
            return False
        positions = CanvasScene._spanned_block_positions(cursor)
        if not positions:
            return False

        cursor.beginEditBlock()
        for position in positions:
            block_cursor = QTextCursor(doc)
            block_cursor.setPosition(position)
            if block_cursor.currentList() is not None:
                CanvasScene._shift_list_block(block_cursor, delta)
            else:
                block_fmt = block_cursor.blockFormat()
                block_fmt.setIndent(max(0, block_fmt.indent() + delta))
                block_cursor.setBlockFormat(block_fmt)
        cursor.endEditBlock()
        return True

    @staticmethod
    def insert_table_at_cursor(
        cursor: QTextCursor, columns: int, rows: int = 2
    ) -> bool:
        if cursor.isNull() or columns < 2:
            return False
        table_fmt = QTextTableFormat()
        table_fmt.setBorderStyle(QTextFrameFormat.BorderStyle.BorderStyle_Solid)
        table_fmt.setBorderBrush(QBrush(QColor("#4b5563")))
        table_fmt.setBorder(1.3)
        table_fmt.setBorderCollapse(True)
        table_fmt.setCellPadding(6.0)
        table_fmt.setCellSpacing(0.0)
        table_fmt.setWidth(QTextLength(QTextLength.Type.PercentageLength, 100.0))
        cursor.beginEditBlock()
        cursor.insertTable(max(1, rows), columns, table_fmt)
        cursor.endEditBlock()
        return True

    def _active_table_cursor_context(self):
        item = self._active_text_item_for_editing()
        if item is None:
            return None
        cursor = item.textCursor()
        if cursor.isNull():
            return None
        table = cursor.currentTable()
        if table is None:
            table = self._first_table_in_document(cursor)
            if table is None:
                return None
            anchored_cursor = self._anchor_cursor_to_table_cell(item, table, 0, 0)
            if anchored_cursor is None:
                return None
            cursor = anchored_cursor
            table = cursor.currentTable()
            if table is None:
                return None
        return item, cursor, table

    @staticmethod
    def _first_table_in_document(cursor: QTextCursor):
        doc = cursor.document()
        if doc is None:
            return None
        root = doc.rootFrame()
        if root is None:
            return None
        stack = [root]
        while stack:
            frame = stack.pop()
            for child in frame.childFrames():
                if isinstance(child, QTextTable):
                    return child
                stack.append(child)
        return None

    @staticmethod
    def _resolve_table_cell_position(
        table, cursor: QTextCursor
    ) -> tuple[int, int] | None:
        cell = table.cellAt(cursor)
        if cell.isValid():
            return cell.row(), cell.column()
        if table.rows() <= 0 or table.columns() <= 0:
            return None
        fallback = table.cellAt(0, 0)
        if not fallback.isValid():
            return None
        return fallback.row(), fallback.column()

    @staticmethod
    def _anchor_cursor_to_table_cell(item: TextBoxItem, table, row: int, col: int):
        if table.rows() <= 0 or table.columns() <= 0:
            return None
        safe_row = min(max(row, 0), table.rows() - 1)
        safe_col = min(max(col, 0), table.columns() - 1)
        cell = table.cellAt(safe_row, safe_col)
        if not cell.isValid():
            return None
        anchored_cursor = cell.firstCursorPosition()
        if anchored_cursor.isNull():
            return None
        item.setTextCursor(anchored_cursor)
        return item.textCursor()

    def insert_bullet_list(self) -> bool:
        item = self._active_text_item_for_editing()
        if item is None:
            return False
        cursor = item.textCursor()
        changed = self.create_list_at_cursor(cursor, QTextListFormat.Style.ListDisc)
        if changed:
            item.setTextCursor(cursor)
            item.text_box.modified_at = time.time()
        return changed

    def insert_numbered_list(self) -> bool:
        item = self._active_text_item_for_editing()
        if item is None:
            return False
        cursor = item.textCursor()
        changed = self.create_list_at_cursor(cursor, QTextListFormat.Style.ListDecimal)
        if changed:
            item.setTextCursor(cursor)
            item.text_box.modified_at = time.time()
        return changed

    def insert_checklist(self, *, checked: bool = False) -> bool:
        item = self._active_text_item_for_editing()
        if item is None:
            return False
        cursor = item.textCursor()
        changed = self.prefix_checklist_blocks_at_cursor(
            cursor, "☑ " if checked else "☐ "
        )
        if changed:
            item.setTextCursor(cursor)
            item.text_box.modified_at = time.time()
        return changed

    def insert_text_table(self, columns: int = 2) -> bool:
        item = self._active_text_item_for_editing()
        if item is None:
            return False
        col_count = 2 if columns <= 2 else 3
        cursor = item.textCursor()
        changed = self.insert_table_at_cursor(cursor, col_count, rows=2)
        if changed:
            item.setTextCursor(cursor)
            item.text_box.modified_at = time.time()
        return changed

    def add_table_row_after_cursor(self, item=None) -> bool:
        if item is not None:
            cursor = item.textCursor()
            table = cursor.currentTable()
            context = (item, cursor, table) if table is not None else None
        else:
            context = self._active_table_cursor_context()
        if context is None:
            return False
        item, cursor, table = context
        cell_pos = self._resolve_table_cell_position(table, cursor)
        if cell_pos is None:
            return False
        row, col = cell_pos
        table.insertRows(row + 1, 1)
        anchored_cursor = self._anchor_cursor_to_table_cell(item, table, row + 1, col)
        if anchored_cursor is not None:
            item.setTextCursor(anchored_cursor)
            item.setFocus(Qt.FocusReason.MouseFocusReason)
        item.sync_to_model()
        self._position_page_header_item()
        return True

    def remove_table_row_at_cursor(self, item=None) -> bool:
        if item is not None:
            cursor = item.textCursor()
            table = cursor.currentTable()
            context = (item, cursor, table) if table is not None else None
        else:
            context = self._active_table_cursor_context()
        if context is None:
            return False
        item, cursor, table = context
        if table.rows() <= 1:
            return False
        cell_pos = self._resolve_table_cell_position(table, cursor)
        if cell_pos is None:
            return False
        row, col = cell_pos
        table.removeRows(row, 1)
        anchored_cursor = self._anchor_cursor_to_table_cell(item, table, row, col)
        if anchored_cursor is not None:
            item.setTextCursor(anchored_cursor)
            item.setFocus(Qt.FocusReason.MouseFocusReason)
        item.sync_to_model()
        self._position_page_header_item()
        return True

    def add_table_column_after_cursor(self, item=None) -> bool:
        if item is not None:
            cursor = item.textCursor()
            table = cursor.currentTable()
            context = (item, cursor, table) if table is not None else None
        else:
            context = self._active_table_cursor_context()
        if context is None:
            return False
        item, cursor, table = context
        cell_pos = self._resolve_table_cell_position(table, cursor)
        if cell_pos is None:
            return False
        row, column = cell_pos
        table.insertColumns(column + 1, 1)
        anchored_cursor = self._anchor_cursor_to_table_cell(
            item, table, row, column + 1
        )
        if anchored_cursor is not None:
            item.setTextCursor(anchored_cursor)
            item.setFocus(Qt.FocusReason.MouseFocusReason)
        item.sync_to_model()
        self._position_page_header_item()
        return True

    def remove_table_column_at_cursor(self, item=None) -> bool:
        if item is not None:
            cursor = item.textCursor()
            table = cursor.currentTable()
            context = (item, cursor, table) if table is not None else None
        else:
            context = self._active_table_cursor_context()
        if context is None:
            return False
        item, cursor, table = context
        if table.columns() <= 1:
            return False
        cell_pos = self._resolve_table_cell_position(table, cursor)
        if cell_pos is None:
            return False
        row, column = cell_pos
        table.removeColumns(column, 1)
        anchored_cursor = self._anchor_cursor_to_table_cell(item, table, row, column)
        if anchored_cursor is not None:
            item.setTextCursor(anchored_cursor)
            item.setFocus(Qt.FocusReason.MouseFocusReason)
        item.sync_to_model()
        self._position_page_header_item()
        return True

    def _shift_text_indent(self, delta: int) -> bool:
        item = self._active_text_item_for_editing()
        if item is None:
            return False
        cursor = item.textCursor()
        changed = self.apply_indent_at_cursor(cursor, delta)
        if changed:
            item.setTextCursor(cursor)
            item.text_box.modified_at = time.time()
        return changed

    def indent_text_blocks(self) -> bool:
        return self._shift_text_indent(1)

    def outdent_text_blocks(self) -> bool:
        return self._shift_text_indent(-1)

    def move_text_table_cell(self, forward: bool = True) -> bool:
        item = self._active_text_item_for_editing()
        if item is None:
            return False
        moved = self.move_to_adjacent_table_cell(item.textCursor(), forward)
        if moved is None:
            return False
        item.setTextCursor(moved)
        item.text_box.modified_at = time.time()
        return True

    def insert_latex(self, expression: str) -> None:
        item = self.active_text_item()
        if item is None:
            return
        converted = self.convert_latex_to_html(expression)
        cursor = item.textCursor()
        typing_format = QTextCharFormat(cursor.charFormat())
        typing_format.setVerticalAlignment(
            QTextCharFormat.VerticalAlignment.AlignNormal
        )
        cursor.insertHtml(converted)
        cursor.setCharFormat(typing_format)
        item.setTextCursor(cursor)
        item.text_box.modified_at = time.time()

    @staticmethod
    def convert_latex_to_html(expression: str) -> str:
        if not expression:
            return ""

        greek = {
            r"\alpha": "\u03b1",
            r"\beta": "\u03b2",
            r"\gamma": "\u03b3",
            r"\delta": "\u03b4",
            r"\epsilon": "\u03b5",
            r"\theta": "\u03b8",
            r"\lambda": "\u03bb",
            r"\mu": "\u03bc",
            r"\pi": "\u03c0",
            r"\sigma": "\u03c3",
            r"\omega": "\u03c9",
            r"\Gamma": "\u0393",
            r"\Delta": "\u0394",
            r"\Theta": "\u0398",
            r"\Lambda": "\u039b",
            r"\Pi": "\u03a0",
            r"\Sigma": "\u03a3",
            r"\Omega": "\u03a9",
        }
        symbols = {
            r"\cdot": "\u00b7",
            r"\times": "\u00d7",
            r"\pm": "\u00b1",
            r"\mp": "\u2213",
            r"\neq": "\u2260",
            r"\leq": "\u2264",
            r"\geq": "\u2265",
            r"\approx": "\u2248",
            r"\infty": "\u221e",
            r"\rightarrow": "\u2192",
            r"\leftarrow": "\u2190",
            r"\Rightarrow": "\u21d2",
            r"\Leftarrow": "\u21d0",
            r"\to": "\u2192",
            r"\sum": "\u2211",
            r"\prod": "\u220f",
            r"\int": "\u222b",
        }
        command_map = {**greek, **symbols}

        def _skip_ws(source: str, index: int) -> int:
            while index < len(source) and source[index].isspace():
                index += 1
            return index

        def _extract_braced_raw(source: str, index: int) -> tuple[str, int] | None:
            if index >= len(source) or source[index] != "{":
                return None
            depth = 0
            start = index + 1
            cursor = index
            while cursor < len(source):
                ch = source[cursor]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        return source[start:cursor], cursor + 1
                cursor += 1
            return None

        def _build_fraction_html(numerator: str, denominator: str) -> str:
            return (
                '<span style="display:inline-block; vertical-align:middle; white-space:nowrap; margin:0 1px;">'
                f'<span style="font-size:0.85em; vertical-align:super;">{numerator}</span>'
                "&#8260;"
                f'<span style="font-size:0.85em; vertical-align:sub;">{denominator}</span>'
                "</span>"
            )

        def _parse_expression(
            source: str, index: int = 0, *, stop_at_brace: bool = False
        ) -> tuple[str, int]:
            out: list[str] = []
            cursor = index
            while cursor < len(source):
                ch = source[cursor]
                if stop_at_brace and ch == "}":
                    return "".join(out), cursor + 1
                if ch == "{":
                    group = _extract_braced_raw(source, cursor)
                    if group is None:
                        out.append(html.escape(ch))
                        cursor += 1
                        continue
                    group_text, next_index = group
                    nested, _ = _parse_expression(group_text)
                    out.append(nested)
                    cursor = next_index
                    continue
                if ch == "\\":
                    rendered, cursor = _parse_command(source, cursor)
                    out.append(rendered)
                    continue
                if ch in {"^", "_"}:
                    tag = "sup" if ch == "^" else "sub"
                    arg, next_cursor = _parse_script_arg(source, cursor + 1)
                    if arg is None:
                        out.append(html.escape(ch))
                        cursor += 1
                        continue
                    cursor = next_cursor
                    if arg:
                        out.append(f"<{tag}>{arg}</{tag}>")
                    continue
                out.append(html.escape(ch))
                cursor += 1
            return "".join(out), cursor

        def _parse_script_arg(source: str, index: int) -> tuple[str | None, int]:
            if index >= len(source):
                return None, index
            ch = source[index]
            if ch == "{":
                group = _extract_braced_raw(source, index)
                if group is None:
                    return None, index
                group_text, next_index = group
                nested, _ = _parse_expression(group_text)
                return nested, next_index
            if ch == "\\":
                return _parse_command(source, index)
            return html.escape(ch), index + 1

        def _parse_command(source: str, index: int) -> tuple[str, int]:
            cursor = index + 1
            while cursor < len(source) and source[cursor].isalpha():
                cursor += 1

            if cursor == index + 1:
                if cursor < len(source):
                    return html.escape(source[index : cursor + 1]), cursor + 1
                return html.escape(source[index:cursor]), cursor

            command = source[index:cursor]
            if command in {r"\left", r"\right"}:
                return "", cursor

            if command == r"\text":
                content = _extract_braced_raw(source, _skip_ws(source, cursor))
                if content is None:
                    return html.escape(command), cursor
                text_content, next_index = content
                return html.escape(text_content), next_index

            if command == r"\frac":
                arg_start = _skip_ws(source, cursor)
                if arg_start >= len(source) or source[arg_start] != "{":
                    return html.escape(command), cursor
                numerator_raw = _extract_braced_raw(source, arg_start)
                if numerator_raw is None:
                    return html.escape(source[index:]), len(source)
                numerator_text, after_num = numerator_raw
                numerator, _ = _parse_expression(numerator_text)
                arg_start = _skip_ws(source, after_num)
                if arg_start >= len(source) or source[arg_start] != "{":
                    return html.escape(source[index:after_num]), after_num
                denominator_raw = _extract_braced_raw(source, arg_start)
                if denominator_raw is None:
                    return html.escape(source[index:]), len(source)
                denominator_text, after_den = denominator_raw
                denominator, _ = _parse_expression(denominator_text)
                return _build_fraction_html(numerator, denominator), after_den

            if command == r"\sqrt":
                arg_start = _skip_ws(source, cursor)
                if arg_start < len(source) and source[arg_start] == "{":
                    inner_raw = _extract_braced_raw(source, arg_start)
                    if inner_raw is None:
                        return html.escape(source[index:]), len(source)
                    inner_text, next_index = inner_raw
                    inner, _ = _parse_expression(inner_text)
                    return f"&#8730;({inner})", next_index
                inner, next_index = _parse_script_arg(source, arg_start)
                if not inner:
                    return "&#8730;", cursor
                return f"&#8730;({inner})", next_index

            mapped = command_map.get(command)
            if mapped is not None:
                return html.escape(mapped), cursor

            next_cursor = _skip_ws(source, cursor)
            literal_end = cursor
            while next_cursor < len(source) and source[next_cursor] == "{":
                group = _extract_braced_raw(source, next_cursor)
                if group is None:
                    break
                _, next_cursor = group
                literal_end = next_cursor
                next_cursor = _skip_ws(source, next_cursor)

            if literal_end > cursor:
                return html.escape(source[index:literal_end]), literal_end
            return html.escape(command), cursor

        converted, _ = _parse_expression(expression)
        return converted

    @staticmethod
    def convert_latex_to_text(expression: str) -> str:
        if not expression:
            return ""
        greek = {
            r"\alpha": "α",
            r"\beta": "β",
            r"\gamma": "γ",
            r"\delta": "δ",
            r"\epsilon": "ε",
            r"\theta": "θ",
            r"\lambda": "λ",
            r"\mu": "μ",
            r"\pi": "π",
            r"\sigma": "σ",
            r"\omega": "ω",
            r"\Gamma": "Γ",
            r"\Delta": "Δ",
            r"\Theta": "Θ",
            r"\Lambda": "Λ",
            r"\Pi": "Π",
            r"\Sigma": "Σ",
            r"\Omega": "Ω",
        }
        symbols = {
            r"\cdot": "·",
            r"\times": "×",
            r"\pm": "±",
            r"\mp": "∓",
            r"\neq": "≠",
            r"\leq": "≤",
            r"\geq": "≥",
            r"\approx": "≈",
            r"\infty": "∞",
            r"\rightarrow": "→",
            r"\leftarrow": "←",
            r"\Rightarrow": "⇒",
            r"\Leftarrow": "⇐",
            r"\to": "→",
            r"\sum": "∑",
            r"\prod": "∏",
            r"\int": "∫",
        }
        command_map = {**greek, **symbols}

        def _replace_simple_commands(text: str) -> str:
            return re.sub(
                r"\\[A-Za-z]+",
                lambda m: command_map.get(m.group(0), m.group(0)),
                text,
            )

        def _extract_braced(text: str, start: int) -> tuple[str, int] | None:
            if start >= len(text) or text[start] != "{":
                return None
            depth = 0
            content_start = start + 1
            i = start
            while i < len(text):
                ch = text[i]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        return text[content_start:i], i + 1
                i += 1
            return None

        def _replace_frac(text: str) -> str:
            out_parts: list[str] = []
            i = 0
            while i < len(text):
                if not text.startswith(r"\frac", i):
                    out_parts.append(text[i])
                    i += 1
                    continue

                cursor = i + len(r"\frac")
                while cursor < len(text) and text[cursor].isspace():
                    cursor += 1

                numerator = _extract_braced(text, cursor)
                if numerator is None:
                    out_parts.append(text[i])
                    i += 1
                    continue

                num_value, cursor = numerator
                while cursor < len(text) and text[cursor].isspace():
                    cursor += 1

                denominator = _extract_braced(text, cursor)
                if denominator is None:
                    out_parts.append(text[i])
                    i += 1
                    continue

                den_value, cursor = denominator
                num_text = _replace_frac(num_value).strip()
                den_text = _replace_frac(den_value).strip()
                out_parts.append(f"({num_text})/({den_text})")
                i = cursor

            return "".join(out_parts)

        out = _replace_simple_commands(expression)

        out = re.sub(r"\\text\{([^{}]*)\}", lambda m: m.group(1), out)
        out = re.sub(r"\\sqrt\{([^{}]+)\}", lambda m: f"√({m.group(1)})", out)
        out = re.sub(r"\\sqrt([A-Za-z0-9])", lambda m: f"√({m.group(1)})", out)

        out = _replace_frac(out)

        sup = str.maketrans(
            {
                "0": "⁰",
                "1": "¹",
                "2": "²",
                "3": "³",
                "4": "⁴",
                "5": "⁵",
                "6": "⁶",
                "7": "⁷",
                "8": "⁸",
                "9": "⁹",
                "+": "⁺",
                "-": "⁻",
                "=": "⁼",
                "(": "⁽",
                ")": "⁾",
                "n": "ⁿ",
                "i": "ⁱ",
            }
        )
        sub = str.maketrans(
            {
                "0": "₀",
                "1": "₁",
                "2": "₂",
                "3": "₃",
                "4": "₄",
                "5": "₅",
                "6": "₆",
                "7": "₇",
                "8": "₈",
                "9": "₉",
                "+": "₊",
                "-": "₋",
                "=": "₌",
                "(": "₍",
                ")": "₎",
                "a": "ₐ",
                "e": "ₑ",
                "o": "ₒ",
                "x": "ₓ",
                "h": "ₕ",
                "i": "ᵢ",
                "k": "ₖ",
                "l": "ₗ",
                "m": "ₘ",
                "n": "ₙ",
                "p": "ₚ",
                "s": "ₛ",
                "t": "ₜ",
            }
        )

        out = re.sub(r"\^\{([^{}]+)\}", lambda m: m.group(1).translate(sup), out)
        out = re.sub(r"_\{([^{}]+)\}", lambda m: m.group(1).translate(sub), out)
        out = re.sub(r"\^([A-Za-z0-9+\-=()])", lambda m: m.group(1).translate(sup), out)
        out = re.sub(r"_([A-Za-z0-9+\-=()])", lambda m: m.group(1).translate(sub), out)
        return out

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
            item = TextBoxItem(obj)
            # A box off disk needs the body size a new one gets, or the moment
            # the caret falls back to the document default — the line after a
            # heading, say — it types at Qt's 9pt.
            if self._default_text_point_size is not None:
                item.set_base_point_size(self._default_text_point_size)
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
            if item.toHtml() != obj.html:
                item.setHtml(obj.html)
            item.setPos(obj.x, obj.y)
            item.setRotation(obj.rotation)
            item.setTextWidth(obj.width)
        elif kind == MEDIA:
            item.setPos(obj.x, obj.y)
            item.setRotation(obj.rotation)
            item.set_display_size(obj.width, obj.height)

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
        return self._undo is not None and self._undo.can_undo()

    def can_redo(self) -> bool:
        return self._undo is not None and self._undo.can_redo()

    def undo(self) -> None:
        if self._undo is not None and self._undo.undo(self):
            self._after_history_step()

    def redo(self) -> None:
        if self._undo is not None and self._undo.redo(self):
            self._after_history_step()

    def _after_history_step(self) -> None:
        self._dismiss_selection_overlay()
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
                iid = id(item)
                if iid in seen_ids:
                    continue
                seen_ids.add(iid)
                selected.append(item)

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

        if not entries:
            return

        command = RemoveItems(entries, text=_describe(entries, "Delete"))
        command.redo(self, page)
        self.clearSelection()
        self.push_command(command)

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
        _SHARED_CLIPBOARD[:] = self.selection_payload()[0]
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
                if item.parentItem() is not None:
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

    def paste_copied_items(self) -> None:
        if not _SHARED_CLIPBOARD or self.current_page is None:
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
                self.clamp_text_item_to_page_bounds(item)
                item.sync_to_model()
            item.setSelected(True)

        if pasted:
            self.push_command(AddItems(pasted, text=_describe(pasted, "Paste")))

    # ── Background drawing ───────────────────────────────────────────

    def _adopt_theme_colors(self, colors: dict) -> None:
        """Take a scene palette, and pre-build what drawBackground paints with.

        ``_theme_colors`` holds hex strings, so every fill re-parsed one per
        paint and the sheet border pen was rebuilt *inside* the per-sheet loop.
        These are set once per theme change instead. The pattern drawers keep
        parsing their own — pre-building those measured as a no-op.
        """
        self._theme_colors = dict(colors)
        self._theme_paint = {
            "empty": QColor(colors["empty"]),
            "fixed_workspace": QColor(colors["fixed_workspace"]),
            "page_fill": QColor(colors["page_fill"]),
            "template_surround": QColor(colors["template_surround"]),
            "template_strip": QColor(colors["template_strip"]),
            "fixed_border_pen": QPen(QColor(colors["fixed_border"]), 1.2),
            "template_border_pen": QPen(QColor(colors["template_border"]), 1.0),
        }

    def surround_color(self) -> QColor:
        """The colour past the page content — what the view fills freshly
        exposed edges with during its zoom-preview blit."""
        page = self.current_page
        if page is None:
            return QColor(self._theme_colors["empty"])
        if page.size_px is not None:
            return QColor(self._theme_colors["fixed_workspace"])
        if page.layout_template_size_px is not None and page.layout in {
            PageLayout.A4_INFINITE,
            PageLayout.A5_INFINITE,
        }:
            return QColor(self._theme_colors["template_surround"])
        return QColor(self._theme_colors["page_fill"])

    def drawBackground(self, painter: QPainter | None, rect: QRectF) -> None:
        if not paint_stats.ENABLED:
            self._draw_background_impl(painter, rect)
            return
        t0 = time.perf_counter()
        self._draw_background_impl(painter, rect)
        paint_stats.record("bg", (time.perf_counter() - t0) * 1000.0)

    def _draw_background_impl(self, painter: QPainter | None, rect: QRectF) -> None:
        """Called by the view to paint the area behind items."""
        if painter is None:
            return
        paint = self._theme_paint
        page = self.current_page
        if page is None:
            painter.fillRect(rect, paint["empty"])
            return

        page_rect = self.page_bounds_rect()
        clip_applied = False
        sz = page.size_px
        if sz is not None:
            if page_rect is None:
                return
            sheets = page.sheet_rects()
            # A viewport sitting entirely inside one sheet — the zoom people
            # write at — is about to have every one of its pixels filled with
            # the opaque page colour. The workspace colour under that, and the
            # sheet's drop shadow, are then a whole viewport of paint each that
            # nothing ever sees.
            #
            # Only the whole-viewport case is worth skipping. Filling just the
            # margin the sheet leaves was measured *slower* than filling
            # everything: a fillRect covering the clip is a memset, and a
            # handful of antialiased bands adding up to less area are not.
            enclosed = any(
                x <= rect.left()
                and y <= rect.top()
                and x + w >= rect.right()
                and y + h >= rect.bottom()
                for x, y, w, h in sheets
            )
            if not enclosed:
                painter.fillRect(rect, paint["fixed_workspace"])

            clip_path = QPainterPath()
            page_fill = paint["page_fill"]
            shadow = self._theme_colors["fixed_shadow"]
            border_pen = paint["fixed_border_pen"]

            for x, y, sheet_w, sheet_h in sheets:
                sheet_rect = QRectF(x, y, sheet_w, sheet_h)
                # A sheet outside the exposed rect can neither be painted nor
                # narrow the clip (the painter is already clipped to rect and
                # every pattern draws inside `visible`), so it is skipped whole
                # — a 30-sheet page was rebuilding a 30-rect path per paint.
                if not rect.intersects(sheet_rect):
                    continue

                if not enclosed:
                    painter.fillRect(sheet_rect.translated(2.0, 3.0), shadow)
                painter.fillRect(sheet_rect, page_fill)

                painter.setPen(border_pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(sheet_rect)

                clip_path.addRect(sheet_rect)

            visible = rect.intersected(page_rect)
            if visible.isEmpty():
                return
            painter.save()
            painter.setClipPath(clip_path)
            clip_applied = True
        else:
            template_size = page.layout_template_size_px
            if template_size is not None and page.layout in {
                PageLayout.A4_INFINITE,
                PageLayout.A5_INFINITE,
            }:
                strip_width = float(template_size[0])
                strip_rect = QRectF(0.0, rect.top(), strip_width, rect.height())
                visible = rect.intersected(strip_rect)

                # Only the gutters get the surround colour. Filling the whole
                # exposed rect and then painting the strip back over it meant
                # repainting ~90% of the frame twice at a typical zoom.
                surround = paint["template_surround"]
                left_w = max(0.0, min(rect.right(), 0.0) - rect.left())
                if left_w > 0.0:
                    painter.fillRect(
                        QRectF(rect.left(), rect.top(), left_w, rect.height()), surround
                    )
                right_x = max(rect.left(), strip_width)
                right_w = max(0.0, rect.right() - right_x)
                if right_w > 0.0:
                    painter.fillRect(
                        QRectF(right_x, rect.top(), right_w, rect.height()), surround
                    )
                if not visible.isEmpty():
                    painter.fillRect(visible, paint["template_strip"])

                painter.setPen(paint["template_border_pen"])
                painter.drawLine(
                    QLineF(QPointF(0.0, rect.top()), QPointF(0.0, rect.bottom()))
                )
                painter.drawLine(
                    QLineF(
                        QPointF(strip_width, rect.top()),
                        QPointF(strip_width, rect.bottom()),
                    )
                )

                painter.save()
                painter.setClipRect(strip_rect)
                clip_applied = True
            else:
                painter.fillRect(rect, paint["page_fill"])
                visible = rect

        # Background pattern
        style = page.background
        if style == BackgroundStyle.BLANK:
            if clip_applied:
                painter.restore()
            return

        if style == BackgroundStyle.GRID:
            self._draw_grid(painter, visible)
        elif style == BackgroundStyle.DOT_GRID:
            self._draw_dot_grid(painter, visible)
        elif style == BackgroundStyle.LINED:
            self._draw_lined(painter, visible)
        elif style == BackgroundStyle.CORNELL:
            self._draw_cornell(painter, visible)
        elif style == BackgroundStyle.SQUARES:
            self._draw_squares(painter, visible)
        elif style == BackgroundStyle.MUSIC_LINES:
            self._draw_music_lines(painter, visible)
        elif style == BackgroundStyle.CUSTOM:
            self._draw_custom_background(painter, visible, page.background_image_path)

        if clip_applied:
            painter.restore()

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

        if not ruler_on:
            painter.restore()
            return

        edge = self.ruler_edge_line()
        if edge is None:
            painter.restore()
            return

        if page.ruler_style == RulerStyle.FLAT:
            self._draw_ruler_flat(painter, edge)
        elif page.ruler_style == RulerStyle.PROTRACTOR:
            self._draw_ruler_protractor(painter, edge, page.ruler_angle_deg)
        elif page.ruler_style == RulerStyle.TRIANGLE:
            self._draw_ruler_triangle(painter, edge)
        self._draw_ruler_center_handle(painter)
        self._draw_ruler_rotation_handle(painter)
        painter.restore()

    @staticmethod
    def _scene_per_pixel(painter: QPainter) -> float:
        """Scene units one screen pixel covers, for chrome drawn at a fixed size."""
        transform = painter.worldTransform()
        zoom = math.hypot(transform.m11(), transform.m12())
        return 1.0 / zoom if zoom > 1e-6 else 1.0

    def _ruler_readout_color(self, alpha: int) -> QColor:
        """Ink for the ruler's angle readout, in the page's own text colour."""
        color = QColor(self._theme_colors["text_default"])
        color.setAlpha(alpha)
        return color

    def _draw_ruler_center_handle(self, painter: QPainter) -> None:
        center = self.ruler_center_point()
        if center is None:
            return

        if self._ruler_handle_active:
            fill = QColor(37, 99, 235, 220)
            border = QColor(255, 255, 255, 230)
        elif self._ruler_handle_hovered:
            fill = QColor(59, 130, 246, 185)
            border = QColor(255, 255, 255, 220)
        else:
            fill = QColor(30, 64, 175, 145)
            border = QColor(255, 255, 255, 200)

        # Drawn in screen pixels: the grab tolerance is a pixel radius too
        # (see CanvasView._RULER_GRAB_PX_*), so the dot only matches the target
        # it advertises if it holds its size across the zoom range.
        scale = self._scene_per_pixel(painter)
        painter.save()
        painter.translate(center)
        painter.scale(scale, scale)

        outer_rect = QRectF(
            -_RULER_GRAB_RADIUS,
            -_RULER_GRAB_RADIUS,
            _RULER_GRAB_RADIUS * 2.0,
            _RULER_GRAB_RADIUS * 2.0,
        )
        inner_rect = QRectF(-2.4, -2.4, 4.8, 4.8)

        painter.setPen(QPen(border, 1.3))
        painter.setBrush(fill)
        painter.drawEllipse(outer_rect)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 220))
        painter.drawEllipse(inner_rect)
        painter.restore()

    def _draw_ruler_rotation_handle(self, painter: QPainter) -> None:
        pos = self.ruler_rotation_handle_point()
        if pos is None:
            return

        page = self.current_page
        if page is None:
            return

        if self._ruler_rotation_handle_active:
            fill = QColor(16, 185, 129, 220)
            border = QColor(255, 255, 255, 230)
        elif self._ruler_rotation_handle_hovered:
            fill = QColor(52, 211, 153, 185)
            border = QColor(255, 255, 255, 220)
        else:
            fill = QColor(5, 150, 105, 145)
            border = QColor(255, 255, 255, 200)

        scale = self._scene_per_pixel(painter)
        painter.save()
        painter.translate(pos)
        painter.scale(scale, scale)

        outer_rect = QRectF(
            -_RULER_GRAB_RADIUS,
            -_RULER_GRAB_RADIUS,
            _RULER_GRAB_RADIUS * 2.0,
            _RULER_GRAB_RADIUS * 2.0,
        )
        inner_rect = QRectF(-2.4, -2.4, 4.8, 4.8)

        painter.setPen(QPen(border, 1.3))
        painter.setBrush(fill)
        painter.drawEllipse(outer_rect)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 220))
        painter.drawEllipse(inner_rect)

        # Draw the current angle dynamically next to the handle
        if self._ruler_rotation_handle_active or self._ruler_rotation_handle_hovered:
            painter.setPen(QPen(self._ruler_readout_color(220), 1.0))
            painter.drawText(QPointF(12.0, -12.0), f"{page.ruler_angle_deg:.1f}°")
        painter.restore()

    def ruler_edge_line(self) -> QLineF | None:
        page = self.current_page
        if page is None or page.ruler_style == RulerStyle.OFF:
            return None
        angle_rad = math.radians(page.ruler_angle_deg)
        dx = math.cos(angle_rad)
        dy = math.sin(angle_rad)
        center = QPointF(page.ruler_center_x, page.ruler_center_y)
        p1 = QPointF(
            center.x() - dx * _RULER_HALF_LENGTH, center.y() - dy * _RULER_HALF_LENGTH
        )
        p2 = QPointF(
            center.x() + dx * _RULER_HALF_LENGTH, center.y() + dy * _RULER_HALF_LENGTH
        )
        return QLineF(p1, p2)

    def ruler_center_point(self) -> QPointF | None:
        page = self.current_page
        if page is None:
            return None
        return QPointF(page.ruler_center_x, page.ruler_center_y)

    def ruler_rotation_handle_point(self) -> QPointF | None:
        page = self.current_page
        if page is None or page.ruler_style == RulerStyle.OFF:
            return None
        center = self.ruler_center_point()
        if center is None:
            return None
        angle_rad = math.radians(page.ruler_angle_deg)
        # Position handle at center + offset along ruler length
        offset = _RULER_HALF_LENGTH * 0.7
        dx = math.cos(angle_rad)
        dy = math.sin(angle_rad)
        return QPointF(center.x() + dx * offset, center.y() + dy * offset)

    def is_near_ruler_center(self, point: QPointF, tolerance: float) -> bool:
        page = self.current_page
        if page is None or page.ruler_style == RulerStyle.OFF:
            return False
        center = self.ruler_center_point()
        if center is None:
            return False
        return math.hypot(point.x() - center.x(), point.y() - center.y()) <= max(
            tolerance, 0.0
        )

    def is_near_ruler_rotation_handle(self, point: QPointF, tolerance: float) -> bool:
        page = self.current_page
        if page is None or page.ruler_style == RulerStyle.OFF:
            return False
        handle_pos = self.ruler_rotation_handle_point()
        if handle_pos is None:
            return False
        return math.hypot(
            point.x() - handle_pos.x(), point.y() - handle_pos.y()
        ) <= max(tolerance, 0.0)

    def set_ruler_handle_state(
        self, *, hovered: bool | None = None, active: bool | None = None
    ) -> None:
        changed = False
        if hovered is not None and hovered != self._ruler_handle_hovered:
            self._ruler_handle_hovered = hovered
            changed = True
        if active is not None and active != self._ruler_handle_active:
            self._ruler_handle_active = active
            changed = True
        if changed:
            self.update()

    def set_ruler_rotation_handle_state(
        self, *, hovered: bool | None = None, active: bool | None = None
    ) -> None:
        changed = False
        if hovered is not None and hovered != self._ruler_rotation_handle_hovered:
            self._ruler_rotation_handle_hovered = hovered
            changed = True
        if active is not None and active != self._ruler_rotation_handle_active:
            self._ruler_rotation_handle_active = active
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
        edge = self.ruler_edge_line()
        if edge is None:
            return None
        x1 = edge.x1()
        y1 = edge.y1()
        x2 = edge.x2()
        y2 = edge.y2()
        dx = x2 - x1
        dy = y2 - y1
        denom = dx * dx + dy * dy
        if denom <= 1e-6:
            return None
        t = ((point.x() - x1) * dx + (point.y() - y1) * dy) / denom
        t = max(0.0, min(1.0, t))
        return QPointF(x1 + t * dx, y1 + t * dy)

    def snap_point_to_ruler_edge(
        self, point: QPointF, threshold: float = _RULER_SNAP_DISTANCE
    ) -> QPointF | None:
        projected = self.project_point_to_ruler_edge(point)
        if projected is None:
            return None
        if math.hypot(projected.x() - point.x(), projected.y() - point.y()) > threshold:
            return None
        return projected

    @staticmethod
    def _axis_correction(low: float, high: float, min_v: float, max_v: float) -> float:
        """Shift that shoves the span [low, high] inside [min_v, max_v].

        A span longer than the range cannot be contained, and picking an edge to
        align it to would yank it sideways out from under the pointer, so it is
        left alone: overflowing is better than jumping.
        """
        if high - low > max_v - min_v:
            return 0.0
        if low < min_v:
            return min_v - low
        if high > max_v:
            return max_v - high
        return 0.0

    def page_bounds_correction(self, rect: QRectF) -> QPointF:
        """The rigid shift that brings *rect* (scene coords) back onto the page."""
        page = self.current_page
        if page is None:
            return QPointF()
        inf = float("inf")
        if page.layout == PageLayout.SEMI_INFINITE:
            min_x = min_y = 0.0
            max_x = max_y = inf
        elif page.layout in {PageLayout.A4_INFINITE, PageLayout.A5_INFINITE}:
            template_size = page.layout_template_size_px
            if template_size is None:
                return QPointF()
            min_x, max_x = 0.0, float(template_size[0])
            min_y, max_y = -inf, inf  # the page grows downward without limit
        else:
            bounds = self.page_bounds_rect()
            if bounds is None:
                return QPointF()
            min_x, max_x = bounds.left(), bounds.right()
            min_y, max_y = bounds.top(), bounds.bottom()
        return QPointF(
            self._axis_correction(rect.left(), rect.right(), min_x, max_x),
            self._axis_correction(rect.top(), rect.bottom(), min_y, max_y),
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
            parent = item.parentItem()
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

    @staticmethod
    def _draw_ruler_flat(painter: QPainter, edge: QLineF) -> None:
        painter.setPen(QPen(QColor(37, 99, 235, 170), 1.6, Qt.PenStyle.SolidLine))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawLine(edge)
        painter.setPen(QPen(QColor(30, 64, 175, 120), 1.0, Qt.PenStyle.DashLine))
        normal = edge.normalVector()
        normal.setLength(24.0)
        painter.drawLine(QLineF(edge.p1(), normal.p2()))

    def _draw_ruler_protractor(
        self, painter: QPainter, edge: QLineF, angle_deg: float
    ) -> None:
        center = edge.pointAt(0.5)
        radius = 52.0
        arc_rect = QRectF(
            center.x() - radius, center.y() - radius, radius * 2.0, radius * 2.0
        )
        painter.setPen(QPen(QColor(16, 185, 129, 160), 1.4, Qt.PenStyle.SolidLine))
        painter.setBrush(QColor(16, 185, 129, 28))
        painter.drawChord(arc_rect, 0, 180 * 16)
        painter.setPen(QPen(QColor(5, 150, 105, 190), 1.5, Qt.PenStyle.SolidLine))
        painter.drawLine(edge)
        painter.setPen(QPen(self._ruler_readout_color(180), 1.0))
        painter.drawText(center + QPointF(10.0, -10.0), f"{angle_deg:.0f}°")

    @staticmethod
    def _draw_ruler_triangle(painter: QPainter, edge: QLineF) -> None:
        p1 = edge.p1()
        p2 = edge.p2()
        dx = p2.x() - p1.x()
        dy = p2.y() - p1.y()
        length = math.hypot(dx, dy)
        if length <= 1e-6:
            return
        nx = dy / length
        ny = -dx / length
        mid = edge.pointAt(0.5)
        height = 80.0
        p3 = QPointF(mid.x() + nx * height, mid.y() + ny * height)
        painter.setPen(QPen(QColor(99, 102, 241, 170), 1.4, Qt.PenStyle.SolidLine))
        painter.setBrush(QColor(99, 102, 241, 32))
        painter.drawPolygon(QPolygonF([p1, p2, p3]))
        painter.setPen(QPen(QColor(67, 56, 202, 180), 1.7, Qt.PenStyle.SolidLine))
        painter.drawLine(edge)

    # ── Background pattern level-of-detail ───────────────────────────
    # Each pattern element (dot/line) is rasterized individually with
    # antialiasing, so cost scales with the *count* of visible elements — not
    # the number of draw calls.  When zoomed out far enough that elements fall
    # below a few device px apart they read as sub-pixel mush anyway, so the
    # spacing is doubled until elements stay at least ~min_px apart on screen.
    # This caps the worst case (a whole zoomed-out viewport went 20–50 ms/frame
    # → ~5 ms) and leaves normal zooms (≳0.4×) pixel-identical.  Draw calls are
    # also batched (one drawPoints/drawLines) to drop per-call Python overhead.
    @staticmethod
    def _lod_spacing(base: float, scale: float, min_px: float) -> float:
        sp = base
        if scale > 1e-6:
            while sp * scale < min_px:
                sp *= 2.0
        return sp

    @staticmethod
    def _device_scale(painter: QPainter) -> float:
        t = painter.transform()
        return math.hypot(t.m11(), t.m12()) or 1.0

    # On raster targets (the viewport, PNG exports) periodic patterns are
    # painted by tiling one pre-rendered period across the visible rect in
    # scene space: one blit instead of thousands of antialiased vector
    # elements (~14 ms → ~3 ms for a full dot-grid viewport pass, and it's
    # most of every scroll/zoom background repaint).  The tile is rasterized
    # at the current device resolution and given a devicePixelRatio that makes
    # its logical size exactly one period, so tiling stays mathematically
    # anchored to the scene grid at any zoom — no cumulative drift.  Vector
    # targets (PDF export) keep the loop-drawn elements: a tiled bitmap would
    # print pixelated.
    @staticmethod
    def _is_raster_target(painter: QPainter) -> bool:
        engine = painter.paintEngine()
        return engine is not None and engine.type() == QPaintEngine.Type.Raster

    @staticmethod
    def _target_scale(painter: QPainter) -> float:
        """Device pixels per scene unit — zoom *and* the display's own scaling.

        ``_device_scale`` deliberately stops at logical pixels because that is
        the unit the level-of-detail thresholds are written in.  Rasterizing to
        it is a different question and the tile got it wrong: on a 2x display it
        was drawn at half the resolution it would be shown at and Qt scaled it
        up, which is why the grid read softer there than the loop-drawn version
        it replaced (measured 12-28/255 against it at 2x, worse at 3x).
        """
        device = painter.device()
        dpr = device.devicePixelRatioF() if device is not None else 1.0
        return CanvasScene._device_scale(painter) * (dpr or 1.0)

    @staticmethod
    def _tile_periods(sp: float, scale: float, limit: int = 8) -> int:
        """Periods to bake into one tile so its edge lands on a whole pixel.

        A one-period tile only does when ``sp * scale`` is itself whole, which
        it is at integer display scaling and is not at 1.25x: there a 25-unit
        grid is 31.25 device pixels, the tile rounds to 31, and Qt then resizes
        every repetition by that 0.8% — the pattern comes out soft and each cell
        differently so.  Four periods at 1.25x measure exactly whole, two at
        1.5x, and the tile is drawn 1:1.  An arbitrary zoom has no such period,
        and falls back to the single cell it uses today — as does one zoomed far
        enough in that several periods would be a large pixmap, where the cells
        are big and sparse and there was little to win by tiling anyway.
        """
        period = sp * scale
        for n in range(1, limit + 1):
            if n * period > _MAX_TILE_PX:
                break
            if abs(n * period - round(n * period)) < 1e-6 * max(1.0, n * period):
                return n
        return 1

    def _pattern_tile(
        self, kind: str, sp: float, scale: float, draw_cells
    ) -> tuple[QPixmap, float, float]:
        """Return (tile, logical offset of the first element, tiling period).

        The first element is drawn at an *integer* pixel coordinate inside the
        tile — the loop-drawn patterns land on integer device positions at the
        common zoom stops, and matching that phase keeps the antialiasing
        character (e.g. a 0.5 px grid line feathering across two pixels)
        identical.  Any further elements sit at the true fractional period after
        it, which is what the loop-drawn pattern would have done too.
        """
        scale = max(scale, 1e-3)
        periods = self._tile_periods(sp, scale)
        period_px = sp * scale
        ipx = max(2, round(periods * period_px))
        epx = float(round(period_px) // 2)  # first element, device px
        positions = [epx + i * period_px for i in range(periods)]
        span = periods * sp  # tiling period, scene units
        dpr = ipx / span  # device px per scene unit inside the tile
        key = (kind, round(sp, 3), ipx, periods)
        tile = self._bg_tile_cache.get(key)
        if tile is None:
            tile = QPixmap(ipx, ipx)
            tile.fill(Qt.GlobalColor.transparent)
            p = QPainter(tile)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            draw_cells(p, float(ipx), positions, dpr)
            p.end()
            tile.setDevicePixelRatio(dpr)
            # Fewer entries than before, because each is now up to a whole
            # display ratio larger per side; a handful are live at any moment.
            if len(self._bg_tile_cache) > 16:
                self._bg_tile_cache.clear()
            self._bg_tile_cache[key] = tile
        return tile, epx / dpr, span

    def _draw_pattern_tiled(
        self,
        painter: QPainter,
        rect: QRectF,
        span: float,
        tile: QPixmap,
        off: float,
    ) -> None:
        # Offset the tiling so each cell's element lands on integer multiples
        # of sp, where the loop-drawn patterns put them.
        left = math.floor(rect.left() / span) * span - off
        top = math.floor(rect.top() / span) * span - off
        target = QRectF(
            left, top, rect.right() - left + span, rect.bottom() - top + span
        )
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawTiledPixmap(target, tile, QPointF(0.0, 0.0))
        painter.restore()

    def _draw_grid(self, painter: QPainter, rect: QRectF) -> None:
        color = QColor(self._theme_colors["grid"])
        scale = self._device_scale(painter)
        sp = self._lod_spacing(_GRID_SPACING, scale, 8.0)

        if self._is_raster_target(painter):

            def cells(p: QPainter, size: float, at: list[float], dpr: float) -> None:
                p.setPen(QPen(color, 0.5 * dpr))
                for e in at:
                    p.drawLine(QLineF(e, 0.0, e, size))
                    p.drawLine(QLineF(0.0, e, size, e))

            tile, off, span = self._pattern_tile(
                "grid", sp, self._target_scale(painter), cells
            )
            self._draw_pattern_tiled(painter, rect, span, tile, off)
            return

        painter.setPen(QPen(color, 0.5))

        left = math.floor(rect.left() / sp) * sp
        top = math.floor(rect.top() / sp) * sp
        right = rect.right()
        bottom = rect.bottom()

        lines: list[QLineF] = []
        x = left
        while x <= right:
            lines.append(QLineF(x, rect.top(), x, rect.bottom()))
            x += sp
        y = top
        while y <= bottom:
            lines.append(QLineF(rect.left(), y, rect.right(), y))
            y += sp
        if lines:
            painter.drawLines(lines)

    def _draw_dot_grid(self, painter: QPainter, rect: QRectF) -> None:
        color = QColor(self._theme_colors["dot_grid"])
        scale = self._device_scale(painter)
        sp = self._lod_spacing(_GRID_SPACING, scale, 9.0)

        if self._is_raster_target(painter):

            def cells(p: QPainter, size: float, at: list[float], dpr: float) -> None:
                p.setPen(
                    QPen(
                        color,
                        2.0 * dpr,
                        Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap,
                    )
                )
                for y in at:
                    for x in at:
                        p.drawPoint(QPointF(x, y))

            tile, off, span = self._pattern_tile(
                "dot", sp, self._target_scale(painter), cells
            )
            self._draw_pattern_tiled(painter, rect, span, tile, off)
            return

        painter.setPen(
            QPen(color, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        )

        left = math.floor(rect.left() / sp) * sp
        top = math.floor(rect.top() / sp) * sp
        right = rect.right()
        bottom = rect.bottom()

        dots = QPolygonF()
        y = top
        while y <= bottom:
            x = left
            while x <= right:
                dots.append(QPointF(x, y))
                x += sp
            y += sp
        if not dots.isEmpty():
            painter.drawPoints(dots)

    def _draw_squares(self, painter: QPainter, rect: QRectF) -> None:
        color = QColor(self._theme_colors["dot_grid"])
        scale = self._device_scale(painter)
        sp = self._lod_spacing(_GRID_SPACING, scale, 9.0)
        square_size = 2.4

        if self._is_raster_target(painter):

            def cells(p: QPainter, size: float, at: list[float], dpr: float) -> None:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(color)
                half = square_size * dpr / 2.0
                for y in at:
                    for x in at:
                        p.drawRect(QRectF(x - half, y - half, 2.0 * half, 2.0 * half))

            tile, off, span = self._pattern_tile(
                "squares", sp, self._target_scale(painter), cells
            )
            self._draw_pattern_tiled(painter, rect, span, tile, off)
            return

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)

        left = math.floor(rect.left() / sp) * sp
        top = math.floor(rect.top() / sp) * sp
        right = rect.right()
        bottom = rect.bottom()

        squares: list[QRectF] = []
        y = top
        while y <= bottom:
            x = left
            while x <= right:
                squares.append(
                    QRectF(
                        x - square_size / 2.0,
                        y - square_size / 2.0,
                        square_size,
                        square_size,
                    )
                )
                x += sp
            y += sp
        if squares:
            painter.drawRects(squares)

    def _draw_lined(self, painter: QPainter, rect: QRectF) -> None:
        color = QColor(self._theme_colors["lined"])
        scale = self._device_scale(painter)
        base = _GRID_SPACING * 1.2  # slightly wider for lines
        sp = self._lod_spacing(base, scale, 6.0)

        if self._is_raster_target(painter):

            def cells(p: QPainter, size: float, at: list[float], dpr: float) -> None:
                p.setPen(QPen(color, 0.8 * dpr))
                for y in at:
                    p.drawLine(QLineF(0.0, y, size, y))

            tile, off, span = self._pattern_tile(
                "lined", sp, self._target_scale(painter), cells
            )
            self._draw_pattern_tiled(painter, rect, span, tile, off)
            return

        painter.setPen(QPen(color, 0.8))

        top = math.floor(rect.top() / sp) * sp
        bottom = rect.bottom()

        lines: list[QLineF] = []
        y = top
        while y <= bottom:
            lines.append(QLineF(rect.left(), y, rect.right(), y))
            y += sp
        if lines:
            painter.drawLines(lines)

    def _draw_cornell(self, painter: QPainter, rect: QRectF) -> None:
        title_y = 120.0
        summary_margin = 150.0
        cue_width = 170.0

        bounds = self.page_bounds_rect()
        if bounds is None:
            bottom_y = max(rect.bottom(), title_y + 1000.0)
            page_left = rect.left()
            page_right = rect.right()
            page_top = rect.top()
        else:
            bottom_y = bounds.bottom() - summary_margin
            page_left = bounds.left()
            page_right = bounds.right()
            page_top = bounds.top()

        rule_pen = QPen(QColor(self._theme_colors["rule"]), 1.2)
        painter.setPen(rule_pen)

        painter.drawLine(
            QLineF(page_left, page_top + title_y, page_right, page_top + title_y)
        )

        if bounds is not None:
            painter.drawLine(QLineF(page_left, bottom_y, page_right, bottom_y))

        painter.drawLine(
            QLineF(
                page_left + cue_width,
                page_top + title_y,
                page_left + cue_width,
                bottom_y,
            )
        )

        notes_rect = QRectF(
            page_left + cue_width,
            page_top + title_y,
            page_right - (page_left + cue_width),
            bottom_y - (page_top + title_y),
        )

        visible_notes_rect = rect.intersected(notes_rect)
        if not visible_notes_rect.isEmpty():
            pen = QPen(QColor(self._theme_colors["lined"]), 0.8)
            painter.setPen(pen)
            sp = _GRID_SPACING * 1.2

            top = math.ceil((page_top + title_y) / sp) * sp
            lines: list[QLineF] = []
            y = top
            while y <= bottom_y:
                if visible_notes_rect.top() <= y <= visible_notes_rect.bottom():
                    lines.append(QLineF(notes_rect.left(), y, notes_rect.right(), y))
                y += sp
            if lines:
                painter.drawLines(lines)

    def _draw_music_lines(self, painter: QPainter, rect: QRectF) -> None:
        pen = QPen(QColor(self._theme_colors["music"]), 0.8)
        painter.setPen(pen)
        line_gap = 12.0
        group_gap = 28.0
        group_height = line_gap * 4
        pitch = group_height + group_gap

        start = math.floor(rect.top() / pitch) * pitch
        lines: list[QLineF] = []
        y = start
        while y <= rect.bottom():
            for i in range(5):
                ly = y + i * line_gap
                lines.append(QLineF(rect.left(), ly, rect.right(), ly))
            y += pitch
        if lines:
            painter.drawLines(lines)

    def _draw_custom_background(
        self, painter: QPainter, rect: QRectF, image_path: str | None
    ) -> None:
        if not image_path:
            return

        pix = self._load_custom_background(image_path)
        if pix is None or pix.isNull():
            return

        target_rect = self.sceneRect()
        if self.current_page and self.current_page.size_px is not None:
            w, h = self.current_page.size_px
            target_rect = QRectF(0, 0, w, h)
        elif self.current_page and self.current_page.layout in {
            PageLayout.A4_INFINITE,
            PageLayout.A5_INFINITE,
        }:
            template_size = self.current_page.layout_template_size_px
            if template_size is not None:
                scene_rect = self.sceneRect()
                target_rect = QRectF(
                    0.0,
                    scene_rect.top(),
                    float(template_size[0]),
                    scene_rect.height(),
                )

        scaled = pix.scaled(
            target_rect.size().toSize(),
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        painter.drawPixmap(target_rect.toRect(), scaled)

    def _load_custom_background(self, image_path: str) -> QPixmap | None:
        if self._custom_bg_cache_path == image_path:
            return self._custom_bg_cache
        pix = QPixmap(image_path)
        self._custom_bg_cache_path = image_path
        self._custom_bg_cache = pix if not pix.isNull() else None
        return self._custom_bg_cache
