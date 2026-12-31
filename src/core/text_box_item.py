"""Graphics item that binds editable text to a TextBox model."""

from __future__ import annotations

import json
import re
import time

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, NamedTuple, cast

import uuid
import weakref

from PySide6.QtCore import (
    QEasingCurve,
    Qt,
    QMimeData,
    QRectF,
    QEvent,
    QPoint,
    QPointF,
    QSettings,
    QTimer,
    QVariantAnimation,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QKeyEvent,
    QPainter,
    QPainterPath,
    QPen,
    QTextBlock,
    QTextFormat,
    QTextImageFormat,
    QTextLayout,
    QTextOption,
    QTextCursor,
    QTextCharFormat,
    QTextTable,
)
from PySide6.QtGui import QTextDocument, QContextMenuEvent, QKeySequence, QRegion
from PySide6.QtWidgets import QApplication, QGraphicsItem, QGraphicsTextItem, QWidget, QMenu, QListWidget, QListWidgetItem, QFrame

from .accent import accent as accent_color
from ..model.text_box import TextBox
from . import (
    calc,
    feature_use,
    motion,
    note_font,
    table_series,
    text_commands,
    text_decor,
    text_dpi,
    text_links,
    text_markdown,
)
from .canvas_of import canvas_of
from .link_picker import LinkPicker
from .preferences import get_pref
from .math_edit import CARET_MARK, MathEditController, iter_slots
from .math_model import (
    ExtArrow,
    MATRIX_DELIMS,
    MathNode,
    PALETTE,
    Row,
    SYMBOL_GLYPHS,
    from_latex,
    new_accent,
    new_bigop,
    new_brace,
    new_limit,
    new_fraction,
    new_matrix,
    new_root,
    new_script,
    new_stack,
    new_wrap,
    symbol_atom,
)
from .hidpi import blank_pixmap
from .glass_popup import GlassPopup, blur_pixmap, css_radius, is_plain
from .math_layout import (
    GRID_BAR,
    GRID_BAR_GAP,
    LBox,
    grid_controls,
    layout_formula,
    slot_map,
)
from .math_object import (
    MathPainter,
    alignment_for,
    typing_format,
    equation_font,
    equation_html,
    equation_name,
    iter_equations,
    placement,
)
from .glass_menu import GlassMenu, add_glass_submenu
from .qt_compat import hand_clipboard_back, parent_item
from .render_buffer import repaint_cached
from .text_damage import EditDamage
from .theme import build as build_theme, of as theme_of
from .math_source import SourceStrip, SourceText
from .spell_checker import MultiLanguageSpellChecker, iter_url_spans, normalize_url
from . import paint_stats

# Tab stop for the text document, in px. Half of Qt's 80px default.
_TAB_STOP_PX = 40.0
# Indent per level, in px: Qt's default.
_INDENT_PX = 40.0

# Clipboard payload carrying the models of copied inline equations. The document
# only stores each equation as an ``eqn:<id>`` marker; the model itself lives in
# a per-text-box registry, so a plain rich-text copy pastes an empty glyph. We
# ride the models alongside on this format and re-key them on paste.
_EQUATION_MIME = "application/x-penultimate-equations"

# Clipboard payload for a run copied from *inside* an equation, as a serialised
# `Row`. Copying also puts the latex on the clipboard as plain text, so the same
# copy pastes usefully into any other app; this format is what makes a paste
# back into an equation lossless rather than a re-parse.
_MATH_NODES_MIME = "application/x-penultimate-math-nodes"

# Line-leading checklist glyphs and what clicking one turns them into.
_CHECKBOX_TOGGLE = {"☐": "☑", "☑": "☐"}
# Extra px around the glyph so the box stays a usable stylus target.
_CHECKBOX_HIT_PAD = 2.0

# Typing that stops this long is a phrase finished: the next key starts a new
# undo step.
_RUN_PAUSE_S = 1.0
_SENTENCE_END = re.compile(r"[.!?]\s+$")
# The font a box was saved with, as Qt writes it on <body>.
_BODY_STYLE = re.compile(r"<body\b[^>]*\bstyle=\"([^\"]*)\"")
_BODY_FAMILIES = re.compile(r"font-family:([^;]*)")
_BODY_SIZE = re.compile(r"font-size:\s*([\d.]+)pt")
# How strongly an answer to a calculation shows before it is kept.
_CALC_GHOST_ALPHA = 0.42


class _Ghost(NamedTuple):
    """An answer shown after a line's "=" until Tab or a tap keeps it."""

    answer: calc.Answer
    origin: QPointF  # where its text starts, on the line's baseline
    rect: QRectF
    font: QFont


class _FillGhost(NamedTuple):
    """How a run typed into a table goes on, shown in the empty cells after it
    until Tab or a tap keeps it."""

    cells: tuple[tuple[int, int], ...]  # (row, column) of each empty cell
    texts: tuple[str, ...]
    origins: tuple[QPointF, ...]
    rects: tuple[QRectF, ...]
    font: QFont

    def hit(self, pos: QPointF) -> bool:
        return any(rect.contains(pos) for rect in self.rects)


def _cell_text(cell) -> str:
    cursor = cell.firstCursorPosition()
    cursor.setPosition(
        cell.lastCursorPosition().position(), QTextCursor.MoveMode.KeepAnchor
    )
    return cursor.selectedText()


_MODIFIER_KEYS = frozenset(
    {
        Qt.Key.Key_Shift,
        Qt.Key.Key_Control,
        Qt.Key.Key_Alt,
        Qt.Key.Key_AltGr,
        Qt.Key.Key_Meta,
        Qt.Key.Key_Super_L,
        Qt.Key.Key_Super_R,
        Qt.Key.Key_CapsLock,
    }
)


def history_key(event: QKeyEvent) -> str | None:
    """"undo" or "redo" if *event* is one of the history keys, else None."""
    if event.matches(QKeySequence.StandardKey.Undo):
        return "undo"
    if event.matches(QKeySequence.StandardKey.Redo) or (
        event.key() == Qt.Key.Key_Y
        and event.modifiers() == Qt.KeyboardModifier.ControlModifier
    ):
        return "redo"
    return None


def _typing_kind(event: QKeyEvent) -> str | None:
    """What a key does to a run of typing: "type", "delete", "newline", or
    "other" (anything that might edit or move the caret). None for a bare
    modifier, which does neither."""
    key = event.key()
    if key in _MODIFIER_KEYS:
        return None
    if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
        return "newline"
    if key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
        return "delete"
    text = event.text()
    chord = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
    if text and text.isprintable() and not event.modifiers() & chord:
        return "type"
    return "other"


def changed_span(before: str, after: str) -> tuple[int, int, int]:
    """Where *before* and *after* differ: (start, end in before, end in after)."""
    limit = min(len(before), len(after))
    start = 0
    while start < limit and before[start] == after[start]:
        start += 1
    tail = 0
    while tail < limit - start and before[-1 - tail] == after[-1 - tail]:
        tail += 1
    return start, len(before) - tail, len(after) - tail


def canonical_html(html: str) -> str:
    """*html* as Qt would write it back.

    Two versions of the same text reach us in different dialects: what a box
    holds has been through a QTextDocument (which rewrites a fragment into a
    whole document the moment an item is built from it), while what is in the
    file may be the fragment an assistant composed by hand. Comparing them
    raw says "changed" about text nobody touched, so both sides come through
    here first.
    """
    doc = QTextDocument()
    doc.setHtml(html)
    # Loading a box repairs its list markers (see TextBoxItem.setHtml); the
    # file's copy has to be read the same way, or the repair reads as an edit.
    text_commands.match_list_markers(doc)
    # An equation's alignment follows from how deep its formula is, which the
    # html cannot see, and is re-chosen whenever a box loads — not part of the
    # text, and older files wrote every one as ``middle``.
    plain = QTextCharFormat()
    plain.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignNormal)
    cursor = QTextCursor(doc)
    for _eqid, pos, _fmt in list(iter_equations(doc)):
        cursor.setPosition(pos)
        cursor.setPosition(pos + 1, QTextCursor.MoveMode.KeepAnchor)
        cursor.mergeCharFormat(plain)
    return equation_html(doc)


class TextBoxItem(QGraphicsTextItem):
    @staticmethod
    def shortcut_action_for_event(event: QKeyEvent | None) -> str | None:
        if event is None:
            return None
        modifiers = event.modifiers()
        key = event.key()
        if modifiers == Qt.KeyboardModifier.ControlModifier:
            if key == Qt.Key.Key_Period or key == Qt.Key.Key_Minus:
                return "bullet"
            if key == Qt.Key.Key_1:
                return "numbered"
            if key == Qt.Key.Key_T:
                return "table_2"
        if (
            modifiers
            == (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
            and key == Qt.Key.Key_9
        ):
            return "checklist"
        return None

    @staticmethod
    def is_inline_equation_shortcut(event: QKeyEvent | None) -> bool:
        if event is None:
            return False
        return (
            event.modifiers() == Qt.KeyboardModifier.ControlModifier
            and event.key() == Qt.Key.Key_Backslash
        )

    @staticmethod
    def is_backslash_input_event(event: QKeyEvent | None) -> bool:
        if event is None:
            return False
        if event.text() == "\\":
            return True
        return (
            event.key() == Qt.Key.Key_Backslash
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
        )

    def __init__(self, text_box: TextBox, parent: QGraphicsItem | None = None):
        super().__init__(parent)
        # Before anything can call update(); see update and text_damage.
        self.edit_damage = EditDamage(self)
        # While auto-width changes the width; see _note_reflow.
        self._reflowing = False
        self.setAcceptHoverEvents(True)
        # The row handle beside the caret's table row; see _sync_table_handle.
        self._table_handle: QRectF | None = None
        # The caret's cell, glowing for a moment after the caret enters it.
        self._table_cell: QRectF | None = None
        self._table_cell_key: tuple[int, int, int] | None = None
        self._cell_glow = 0.0
        self._cell_glow_hold: QTimer | None = None
        self._cell_glow_fade: QVariantAnimation | None = None
        self._table_btn_hovered = False
        self._table_btn_pressed = False
        # The add-row and add-column bars of the caret's or hovered table, and
        # that table's first position; see _sync_table_handle.
        # With a matrix open it is the matrix's, its brackets after them.
        self._grid_bars: tuple[QRectF, ...] | None = None
        self._table_bars_at = -1
        self._grid_bar_hovered = -1  # 0 = row bar, 1 = column bar, 2, 3 = brackets
        self._table_hover_at = -1  # first position of the table under the pointer
        # Where the empty line after a closing table is drawn while the caret
        # is on it; see _table_tail_for_caret.
        self._table_tail: QRectF | None = None
        self._calc_ghost: _Ghost | None = None
        self._fill_ghost: _FillGhost | None = None
        # (table, line index, edges at the press) while a column line is dragged.
        self._column_drag: tuple[QTextTable, int, list[float]] | None = None
        self.text_box = text_box
        self._sync_in_progress = False
        # True while a selection resize/rotate drag is previewing on this item
        # (see begin_transform_preview).
        self._transform_preview = False
        self._auto_fitting = False
        # See set_overlay_outlined.
        self._overlay_outlined = False
        # Auto-width fast path: see _auto_fit_width_inner.
        self._auto_at_cap = False
        self._auto_last_chars = 0
        # A formula got wider without the text changing; see reserve.
        self._auto_widened = False
        # Coalesce per-keystroke model sync: toHtml()/equation-rescan/layout-size
        # are costly, so debounce them and flush immediately at structural points
        # (blur, paste, table ops) via direct sync_to_model() calls. Created early
        # because overridden setters below (e.g. setTextWidth) call sync_to_model.
        self._sync_timer = QTimer(self)
        self._sync_timer.setSingleShot(True)
        self._sync_timer.setInterval(180)
        self._sync_timer.timeout.connect(self.sync_to_model)
        self._last_tab_keypress_monotonic = 0.0
        self._spell_highlighter: MultiLanguageSpellChecker | None = None
        self._dark = False
        # True while one of our QMenus is open: suppresses the focus-out
        # finalize so an empty box isn't removed before the chosen action runs.
        self._editing_held = False

        # Transient highlight painted over a match when search jumps here.
        self._search_flash_range: tuple[int, int] | None = None
        self._search_flash_alpha = 0.0
        self._search_flash_anim: Any = None

        # Interactive equations: the renderer and the stored models have to
        # exist *before* setHtml, so the <img src="eqn:id"> markers in the saved
        # html are given their room and drawn on the very first paint.
        self._equations: dict[str, Row] = {}
        # Each formula laid out once per font, rather than on every paint and
        # keystroke; see equation_box.
        self._equation_boxes: dict[tuple[str, str], LBox] = {}
        self._math_editor: MathEditController | None = None
        self._math_edit_pos: int | None = None
        # True between press and release of a drag-select inside an equation.
        self._math_dragging = False
        # Last painted geometry per equation (LBox, ox, baseline_y) in item
        # coords, so a double-click can land the caret in the slot it hit.
        self._equation_geometry: dict[str, tuple] = {}
        self._math_painter = MathPainter(self)
        # Guards the re-entry from markContentsDirty back into contentsChanged.
        self._reserving_math = False
        # The run of typing the next undo step will hold (see
        # _break_typing_run). Qt's own undo stack only says *that* something
        # changed since the last step; the app's history is what Ctrl+Z replays.
        self._run_kind: str | None = None
        self._run_caret = -1
        self._run_at = 0.0
        self._keyed_edit = False
        self._hydrate_equations(text_box.equations)

        # Read before setHtml: laying the box out can sync the model, writing
        # Qt's default font and the unplaced item's (0, 0) over what was saved.
        written = text_box.html
        # The same size on every screen; see text_dpi.
        cast(QTextDocument, self.document()).documentLayout().setPaintDevice(
            text_dpi.layout_device()
        )
        x, y, rotation, width = text_box.x, text_box.y, text_box.rotation, text_box.width
        self.setHtml(written)
        self.has_written_font = self._keep_written_font(written)
        self.setPos(x, y)
        self.setRotation(rotation)
        self.setTextWidth(width)
        self.setTabChangesFocus(False)
        doc = cast(QTextDocument, self.document())
        # Drop the default 4px margin so the caret/text render at the item's
        # top-left (i.e. exactly where the user clicked), not inset from it.
        doc.setDocumentMargin(0)
        text_option = QTextOption(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        # Tighter tab stop: Qt's 80px default felt oversized, so halve it.
        text_option.setTabStopDistance(text_dpi.tab_stop(_TAB_STOP_PX))
        # Qt's default WordWrap needs a break opportunity, and a long run of
        # letters offers none, so it draws past the box instead: once auto-width
        # hit its cap (or the page edge capped it), such a word kept marching
        # sideways off the page rather than wrapping onto the next line.
        text_option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        doc.setDefaultTextOption(text_option)
        doc.setIndentWidth(text_dpi.length(_INDENT_PX))
        doc.contentsChange.connect(self._on_contents_change)
        doc.undoCommandAdded.connect(self._on_doc_edit)
        # Formats that never touch the text (a highlight, spelling underlines)
        # reach the item only through the layout's repaint request.
        doc.documentLayout().update.connect(self._on_layout_update)
        # After the item's own handler, so the bounds read are the new ones.
        doc.documentLayout().documentSizeChanged.connect(
            lambda _size: self.edit_damage.saw_bounds()
        )
        doc.contentsChanged.connect(self._schedule_sync)
        doc.contentsChanged.connect(self._auto_fit_width)
        # Also after the window's own Ctrl+Z, which never passes keyPressEvent.
        doc.contentsChanged.connect(self._refresh_ghosts)
        self._auto_fit_width()

        # Initialize spell checker (disabled by default)
        self._spell_highlighter = MultiLanguageSpellChecker(
            doc, language="en", enabled=False
        )
        
        self._link_picker: LinkPicker | None = None
        self._picker_dismissed = -1  # where the @ is whose list Escape closed
        self._hovered_link: text_links.Link | None = None
        # Frosted-glass \command suggestion popup for the inline equation
        # editor: a GlassPopup container hosting the list below.
        self._math_suggest_popup: QListWidget | None = None
        self._math_suggest_glass: GlassPopup | None = None
        self._math_suggest_enabled = True
        self._math_source: SourceStrip | None = None
        self._math_source_enabled = True
        # The glass above an open formula sits out a pan or zoom: a window
        # chasing the canvas trails it and frosts a half-drawn backdrop.
        self._math_glass_settle = QTimer(self)
        self._math_glass_settle.setSingleShot(True)
        self._math_glass_settle.setInterval(160)
        self._math_glass_settle.timeout.connect(self._show_math_glass_again)
        self._math_glass_was: tuple[bool, bool] = (False, False)
        # Set while typing goes into the LaTeX strip rather than the formula.
        self._source: SourceText | None = None

        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsFocusable, True)
        # Without it the view hands paint the whole box as exposed, and a
        # one-line repaint draws every line and formula in it.
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemUsesExtendedStyleOption, True)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        # Qt's raster glyph cache only holds glyphs up to 64 *device* px, so
        # once view-zoom × DPR pushes text past that (~200% on a 1.5× display),
        # every repaint re-fills each glyph as a vector path and panning over
        # text tanks (measured 60ms/frame vs 9ms). Caching the rendered box at
        # device resolution makes repaints a blit; dropped while editing so the
        # caret/IME churn doesn't re-render the whole pixmap per blink.
        self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)

    def _get_link_or_tag_at_pos(self, pos: int) -> tuple[str, str] | None:
        if pos < 0:
            return None
        plain_text = self.toPlainText()
        for start, end, url in iter_url_spans(plain_text):
            if start <= pos < end:
                return ("url", normalize_url(url))
        link = text_links.link_at(cast(QTextDocument, self.document()), pos)
        if link is not None:
            return ("page_uid", link.uid)
        for match in re.finditer(r'\[\[(.*?)\]\]', plain_text):
            if match.start() <= pos < match.end():
                if not match.group(1).strip():
                    continue
                return ("page", match.group(1))
        for match in re.finditer(r'#(\w+)', plain_text):
            if match.start() <= pos < match.end():
                return ("tag", match.group(1))
        return None

    def apply_theme_text_color(self, color: str) -> None:
        qcolor = QColor(color)
        if not qcolor.isValid():
            return
        self.setDefaultTextColor(qcolor)
        repaint_cached(self)

    def _on_layout_update(self, rect=None) -> None:
        if not self._reflowing:
            self.edit_damage.add(rect)
        if self.cacheMode() != QGraphicsItem.CacheMode.NoCache:
            repaint_cached(self)

    def _repaint_checklist_title(self, position: int) -> None:
        """A tick, or an item added or taken away, changes the progress bar
        on the checklist's title line — a line the edit itself never touched."""
        doc = cast(QTextDocument, self.document())
        block = doc.findBlock(position)
        for candidate in (block, block.next(), block.previous()):
            title = text_decor.title_of(candidate)
            if title is not None:
                self.update(doc.documentLayout().blockBoundingRect(title))
                return

    def update(self, *args) -> None:  # type: ignore[override]
        # Only Python callers pass through here; Qt's own repaints reach the
        # ledger through the layout, or through the state it compares.
        if len(args) == 4:
            self.edit_damage.add(QRectF(*args))
        else:
            self.edit_damage.add(args[0] if args else None)
        super().update(*args)

    def set_theme_mode(self, dark: bool) -> None:
        """Update highlighter and completer colors for the current theme."""
        self._dark = dark
        if self._spell_highlighter is not None:
            self._spell_highlighter.set_theme_mode(dark, self.defaultTextColor())

    def set_base_point_size(self, point_size: float) -> None:
        """Set the document's default font size so text typed into an empty box
        uses *point_size* (without needing an explicit per-character format)."""
        doc = cast(QTextDocument, self.document())
        font = doc.defaultFont()
        font.setPointSizeF(float(point_size))
        doc.setDefaultFont(font)
        # A formula without a size of its own is set in the default font, so
        # the room it was given was measured in the old one.
        self._reserve_equation_space(force=True)

    def set_base_family(self, family: str) -> None:
        """Write text typed into this box in *family* (a new box, see set_base_point_size)."""
        doc = cast(QTextDocument, self.document())
        font = doc.defaultFont()
        font.setFamilies([family])
        doc.setDefaultFont(font)
        self._reserve_equation_space(force=True)

    def _keep_written_font(self, html: str) -> bool:
        """Lay a saved box out in the font it was saved with; False if it names none.

        Formulas and words without a size of their own are set in the document
        font, and that font is what the next save writes back. Taking it from
        the "Text size" setting, or from another device's default, quietly
        resized every formula in the box on the next open, and left the ink
        drawn around them pointing at nothing.
        """
        body = _BODY_STYLE.search(note_font.led_by_installed(html or ""))
        size = _BODY_SIZE.search(body.group(1)) if body else None
        if size is None or float(size.group(1)) <= 0:
            return False
        doc = cast(QTextDocument, self.document())
        font = doc.defaultFont()
        families = _BODY_FAMILIES.search(body.group(1))
        if families is not None:
            names = [name.strip().strip("'\"") for name in families.group(1).split(",")]
            if any(names):
                font.setFamilies([name for name in names if name])
        font.setPointSizeF(float(size.group(1)))
        doc.setDefaultFont(font)
        self._reserve_equation_space(force=True)
        return True

    def toHtml(self) -> str:  # noqa: N802 (Qt override)
        return equation_html(cast(QTextDocument, self.document()))

    def setHtml(self, text: str) -> None:  # noqa: N802 (Qt override)
        super().setHtml(note_font.led_by_installed(text))
        self._keep_written_sizes()
        # Notes written before bullets followed their words keep a marker in
        # whatever size the line was made at.
        text_commands.match_list_markers(cast(QTextDocument, self.document()))
        # New document, so no resources: without this every equation would lay
        # out against a missing image and draw as a broken-image icon.
        self._reserve_equation_space(force=True)
        if text_links.SCHEME in text:
            text_links.forget_imported_look(cast(QTextDocument, self.document()))
        # The passes above may rewrite formats; a freshly loaded document has
        # no history, and Ctrl+Z must not find those fixes on it.
        cast(QTextDocument, self.document()).clearUndoRedoStacks()

    def _keep_written_sizes(self) -> None:
        """Give a saved heading back the size it was written at.

        Qt's html reader marks ``<h1>``…``<h6>`` with a *font size adjustment*,
        and that adjustment overrules the ``font-size`` written on the run: the
        heading comes back as a multiple of the document's default font
        instead, which is how a 32pt title reopened at 18pt. Wherever a size
        was actually written down, the adjustment goes and the written size
        stands. A heading with none of its own — html composed by hand rather
        than typed here — keeps Qt's scaling, which is all it has to go on.
        """
        adjustment = QTextFormat.Property.FontSizeAdjustment
        written = QTextFormat.Property.FontPointSize

        def pinned(fmt: QTextCharFormat) -> QTextCharFormat | None:
            if fmt.isImageFormat() or not fmt.hasProperty(adjustment):
                return None
            if not fmt.hasProperty(written):
                return None
            fmt.clearProperty(adjustment)
            return fmt

        # Gathered first: rewriting a fragment's format invalidates the
        # iterator walking the block it is in.
        runs: list[tuple[int, int, QTextCharFormat]] = []
        blocks: list[tuple[int, QTextCharFormat]] = []
        doc = cast(QTextDocument, self.document())
        block = doc.begin()
        while block.isValid():
            clean = pinned(block.charFormat())
            if clean is not None:
                blocks.append((block.position(), clean))
            fragments = block.begin()
            while not fragments.atEnd():
                fragment = fragments.fragment()
                fragments += 1
                clean = pinned(fragment.charFormat())
                if clean is not None:
                    runs.append((fragment.position(), fragment.length(), clean))
            block = block.next()
        if not runs and not blocks:
            return

        cursor = QTextCursor(doc)
        cursor.beginEditBlock()
        for position, clean in blocks:
            cursor.setPosition(position)
            cursor.setBlockCharFormat(clean)
        for position, length, clean in runs:
            cursor.setPosition(position)
            cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
            cursor.setCharFormat(clean)
        cursor.endEditBlock()

    def begin_editing(self) -> None:
        self.reset_typing_run()
        canvas = canvas_of(self)
        if canvas is not None:
            canvas.note_text_edit_start(self)
        self.prepareGeometryChange()
        self.setCacheMode(QGraphicsItem.CacheMode.NoCache)
        self.edit_damage.reset()
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextEditorInteraction)
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self._last_tab_keypress_monotonic = 0.0
        # Deferred: the caller places the caret right after begin_editing, and
        # the toolbar should reflect the format at that caret, not the old one.
        QTimer.singleShot(0, self, self._notify_format_change)

    def end_editing(self) -> None:
        if self._math_editor is not None:
            self._end_math_edit()
        if self.is_editing():
            # What was typed, for the hints that look for maths or columns
            # written out by hand.
            typed = self.document().toPlainText()
            if typed.strip():
                feature_use.mark("write")
            feature_use.note("text_done", typed)
        self.prepareGeometryChange()
        cursor = self.textCursor()
        if cursor.hasSelection():
            cursor.clearSelection()
            self.setTextCursor(cursor)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self._table_hover_at = -1
        self._sync_table_handle()
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, True)
        self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
        self._last_tab_keypress_monotonic = 0.0
        self._refresh_ghosts()

    def is_editing(self) -> bool:
        return bool(
            self.textInteractionFlags() & Qt.TextInteractionFlag.TextEditorInteraction
        )

    @contextmanager
    def keep_editing(self) -> Iterator[None]:
        """Stay in editing, selection intact, while something else has focus.

        For a menu or prompt that applies to the text: losing focus to it would
        otherwise finalize the box and drop the selection it was opened for.
        """
        self._editing_held = True
        try:
            yield
        finally:
            self._editing_held = False

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        # Back from another window with the formula still open.
        if self._math_editor is not None:
            self._update_math_source()

    def focusOutEvent(self, event) -> None:
        self._hide_completer()
        self._hide_math_suggestions()
        # A top-level strip would otherwise float over whatever window is next.
        self._hide_math_source()
        self._math_glass_settle.stop()
        if self._editing_held or event.reason() in (
            Qt.FocusReason.ActiveWindowFocusReason,
            Qt.FocusReason.PopupFocusReason,
        ):
            # A popup (toolbar text-size menu, combo, etc.) or window switch took
            # focus; keep the editing state — and the text selection — intact so
            # the box isn't finalized away and the chosen format still applies.
            super().focusOutEvent(event)
            return
        if self._math_editor is not None:
            self._end_math_edit()

        canvas = canvas_of(self)
        super().focusOutEvent(event)
        if canvas is not None:
            canvas.finalize_text_item(self, clear_selection=False)
        else:
            self.sync_to_model()
            self.end_editing()

    def _apply_list_or_table_action(self, action: str) -> bool:
        return text_markdown.apply_list_or_table_action(self, action)

    @staticmethod
    def _is_indent_event(event: QKeyEvent) -> bool:
        """True for a bare Tab / Shift+Tab, whichever key code the platform sends."""
        if event.key() not in {Qt.Key.Key_Tab, Qt.Key.Key_Backtab}:
            return False
        blocked = (
            Qt.KeyboardModifier.ControlModifier
            | Qt.KeyboardModifier.AltModifier
            | Qt.KeyboardModifier.MetaModifier
        )
        return not (event.modifiers() & blocked)

    def _handle_tab_indent(self, *, forward: bool) -> bool:
        """Tab nests the current list item / indents the block; Shift+Tab reverses.

        Falling through to Qt inserts a literal tab, which in a bullet reads as
        an extra indent level while the item itself stays put — so every context
        Tab can land in, tables included, is answered here. From inside a
        paragraph what's wanted is a tab stop, not a block indent — see
        ``text_markdown.caret_tab_stop``.
        """
        cursor = self.textCursor()
        if cursor.currentTable() is not None:
            return text_commands.move_table_cell(self, forward)
        if text_markdown.caret_tab_stop(self, cursor, forward=forward):
            self._last_tab_keypress_monotonic = 0.0
            return True

        now = time.monotonic()
        quick_repeat = (now - self._last_tab_keypress_monotonic) <= 0.45
        self._last_tab_keypress_monotonic = now if forward else 0.0
        if forward and quick_repeat and text_markdown.tab_table_gesture(self, cursor):
            self._last_tab_keypress_monotonic = 0.0
            return True
        return text_commands.shift_indent(self, 1 if forward else -1)

    # ── Interactive equations ────────────────────────────────────────
    def _hydrate_equations(self, data: dict | None) -> None:
        self._equations = {}
        self._equation_boxes = {}
        for eqid, payload in (data or {}).items():
            try:
                node = MathNode.from_dict(payload)
            except Exception:
                continue
            self._equations[eqid] = node if isinstance(node, Row) else Row([node])

    def shows_equations(self, data: dict) -> bool:
        return {k: m.to_dict() for k, m in self._equations.items()} == data

    # MathHost protocol used by the inline object renderer.
    def resolve_equation(self, eqid: str) -> Row | None:
        return self._equations.get(eqid)

    def equation_box(self, eqid: str, font: QFont) -> LBox | None:
        """*eqid*'s formula laid out in *font*, cached.

        Laying a formula out is the dear part of drawing one, and a finished
        formula only changes by being opened in the editor — which is why the
        one under edit is laid out afresh each time and dropped from the cache
        when the editor lets it go.
        """
        model = self._equations.get(eqid)
        if model is None:
            return None
        editor = self._math_editor
        if editor is not None and editor.equation_id == eqid:
            return layout_formula(model, font, editing=True, grids=editor.grids)
        key = (eqid, font.key())
        box = self._equation_boxes.get(key)
        if box is None:
            box = self._equation_boxes[key] = layout_formula(model, font)
        return box

    def _forget_equation_layout(self, eqid: str) -> None:
        self._equation_boxes = {
            key: box for key, box in self._equation_boxes.items() if key[0] != eqid
        }

    def record_equation_geometry(self, eqid, box, ox, baseline_y) -> None:
        self._equation_geometry[eqid] = (box, ox, baseline_y)

    def active_math_editor(self) -> MathEditController | None:
        return self._math_editor

    def mark_math(self, *, highlight: str | None = None, color: str | None = None) -> bool:
        """Highlight (a toggle) or colour the part of the open formula that is
        selected — all of it, with nothing selected. False with none open."""
        editor = self._math_editor
        if editor is None:
            return False
        if highlight is not None:
            tint = QColor(highlight).name()
            on = not editor.is_marked(tint)
            editor.set_marks(mark=tint if on else None, clear_mark=not on)
        if color is not None:
            auto = color == text_commands.THEME_INK
            editor.set_marks(color=None if auto else QColor(color).name(), clear_color=auto)
        return True

    def math_ink_color(self) -> QColor:
        return self.defaultTextColor()

    def insert_math(self, model: Row | None = None, start_editing: bool = True) -> str:
        """Insert an interactive equation at the cursor and start editing it.

        ``start_editing=False`` drops it in as finished content — what a paste
        wants, so the caret carries on in the text after the formula."""
        if start_editing:
            feature_use.mark("equations")
        if not self.is_editing():
            self.begin_editing()
        self.close_typing_run()
        if model is None:
            model = Row()
        eqid = uuid.uuid4().hex[:8]
        self._equations[eqid] = model
        cursor = self.textCursor()
        fmt = QTextImageFormat()
        fmt.setName(equation_name(eqid))
        font = cursor.charFormat().font()
        fmt.setFont(font)
        # Aligned before it goes in: a retag afterwards would be an undo step
        # of its own, since a bare insertion is no edit block to join.
        fmt.setVerticalAlignment(alignment_for(layout_formula(model, font), font))
        cursor.insertImage(fmt)
        self.setTextCursor(cursor)
        self.sync_to_model()
        if start_editing:
            self._begin_math_edit(eqid)
        return eqid

    def _start_inline_equation(self) -> None:
        """Type-`\\` entry point: open an inline equation already in \\command
        capture, so ``\\frac``/``\\alpha``/``\\bmatrix`` + space build directly.

        The backslash is flagged as a trigger, so it disappears again if what
        follows turns out to be plain maths rather than a command."""
        self.insert_math(Row())
        editor = self._math_editor
        if editor is not None:
            editor.begin_command(trigger=True)

    def _discard_active_equation(self, replacement: str = "") -> None:
        """Throw away the equation being edited (no commit) and remove its
        marker from the text, optionally leaving *replacement* in its place.

        Used when the user backs out of an auto-started equation, so a bare
        ``\\`` never lingers in the document — or, when they meant the
        backslash literally, so it lands as plain text."""
        editor = self._math_editor
        if editor is None:
            return
        self._source = None
        self._hide_math_suggestions()
        self._hide_math_source()
        eqid = editor.equation_id
        pos = self._math_edit_pos
        editor.detach()
        self._math_editor = None
        self._math_edit_pos = None
        self._equations.pop(eqid, None)
        self._forget_equation_layout(eqid)
        if pos is not None:
            doc = cast(QTextDocument, self.document())
            cursor = self.textCursor()
            cursor.setPosition(min(pos, doc.characterCount() - 1))
            cursor.setPosition(
                min(pos + 1, doc.characterCount() - 1),
                QTextCursor.MoveMode.KeepAnchor,
            )
            cursor.removeSelectedText()
            if replacement:
                cursor.insertText(replacement)
            self.setTextCursor(cursor)
        self.update()
        self.sync_to_model()

    def _on_doc_edit(self) -> None:
        if not self._keyed_edit:
            # A paste, a toolbar format, a list: the next keystroke starts a
            # fresh run rather than joining this edit's step.
            self._run_kind = "other"
        if cast(QTextDocument, self.document()).availableUndoSteps() == 1:
            canvas = canvas_of(self)
            if canvas is not None:
                canvas.note_text_pending(self)

    def close_typing_run(self) -> None:
        """Make what was typed since the last undo step a step of its own."""
        canvas = canvas_of(self)
        if canvas is not None:
            canvas.checkpoint_text_edit(self)
        else:
            self.reset_typing_run()

    def reset_typing_run(self) -> None:
        self._run_kind = None
        self._run_caret = -1
        cast(QTextDocument, self.document()).clearUndoRedoStacks()

    def _break_typing_run(self, kind: str, text: str) -> None:
        """Close the run before this key if the key starts something new.

        A run is what one Ctrl+Z takes back — roughly a phrase. It ends at a
        pause, a new line, the end of a sentence, a switch between typing and
        deleting, the caret moving elsewhere, and around any edit that isn't
        plain typing.
        """
        if not cast(QTextDocument, self.document()).isUndoAvailable():
            return  # nothing since the last step
        cursor = self.textCursor()
        typed = cursor.block().text()[: cursor.positionInBlock()]
        if (
            kind in ("other", "newline")
            or kind != self._run_kind
            or cursor.hasSelection()
            or cursor.position() != self._run_caret
            or time.monotonic() - self._run_at > _RUN_PAUSE_S
            or (kind == "type" and not text.isspace() and _SENTENCE_END.search(typed))
        ):
            self.close_typing_run()

    def _on_contents_change(self, position: int, removed: int, added: int) -> None:
        self._repaint_checklist_title(position)
        self._reserve_for_edit(position, added)

    def _reserve_for_edit(self, position: int, added: int) -> None:
        """Re-measure the equations when an edit reached one.

        An equation's size follows only from its formula and its own format,
        so typing beside one leaves it as it was. Only an edit whose range
        holds a marker — pasting one, restyling across one, undoing its
        deletion — can change what it needs.
        """
        if not self._equations or added <= 0:
            return
        doc = cast(QTextDocument, self.document())
        cursor = QTextCursor(doc)
        cursor.setPosition(min(position, doc.characterCount() - 1))
        cursor.setPosition(
            min(position + added, doc.characterCount() - 1),
            QTextCursor.MoveMode.KeepAnchor,
        )
        if "\ufffc" in cursor.selectedText():
            self._reserve_equation_space()

    def _iter_equation_positions(self):
        doc = cast(QTextDocument, self.document())
        for eqid, pos, _fmt in iter_equations(doc):
            yield eqid, pos

    def _reserve_equation_space(
        self, force: bool = False, at: int | None = None
    ) -> None:
        """Resize the blank each equation stands in — or only the one at *at* —
        and relayout if it moved.

        Skipped outright for a box holding no equations, which is nearly all of
        them, so ordinary typing never pays for the walk. ``force`` is for the
        one case that has to look anyway: fresh html, which can carry a marker
        whose model did not come with it.
        """
        if self._reserving_math or not (force or self._equations):
            return
        doc = cast(QTextDocument, self.document())
        self._reserving_math = True
        try:
            moved, misaligned, widened = self._math_painter.reserve(doc, at)
            if misaligned:
                self._retag_equations(doc, misaligned)
                moved, _, again = self._math_painter.reserve(doc, at)
                widened = widened or again
            for pos in moved:
                doc.markContentsDirty(pos, 1)
        finally:
            self._reserving_math = False
        if moved:
            # markContentsDirty does not emit contentsChanged, so nothing else
            # re-measures the box: a formula outgrowing it used to wrap onto the
            # next line mid-expression rather than widen the box around itself.
            self._auto_widened = self._auto_widened or widened
            self._auto_fit_width()

    @staticmethod
    def _retag_equations(doc: QTextDocument, misaligned) -> None:
        """Give each marker the alignment its formula now wants.

        Joined onto the edit block that made it necessary, such as a paste, so
        a single Ctrl+Z takes both back together.
        """
        cursor = QTextCursor(doc)
        cursor.joinPreviousEditBlock()
        for pos, alignment in misaligned:
            fmt = QTextCharFormat()
            fmt.setVerticalAlignment(alignment)
            cursor.setPosition(pos)
            cursor.setPosition(pos + 1, QTextCursor.MoveMode.KeepAnchor)
            cursor.mergeCharFormat(fmt)
        cursor.endEditBlock()

    def _find_equation_pos(self, eqid: str) -> int | None:
        for found, pos in self._iter_equation_positions():
            if found == eqid:
                return pos
        return None

    # ── Equation-aware clipboard ─────────────────────────────────────
    def _selected_equation_ids(self) -> list[str]:
        cursor = self.textCursor()
        if not cursor.hasSelection():
            return []
        start, end = cursor.selectionStart(), cursor.selectionEnd()
        return [
            eqid
            for eqid, pos in self._iter_equation_positions()
            if start <= pos < end
        ]

    def _copy_selection_with_equations(self, event: QKeyEvent) -> None:
        """Let Qt copy/cut, then attach the models of any equations copied.

        Read before the cut removes them from the registry — the plain
        rich-text Qt puts on the clipboard only carries the markers."""
        ids = self._selected_equation_ids()
        payload = {
            eqid: self._equations[eqid].to_dict()
            for eqid in ids
            if eqid in self._equations
        }
        super().keyPressEvent(event)
        if not payload:
            return
        clipboard = QApplication.clipboard()
        source = clipboard.mimeData()
        if source is None:
            return
        carrier = QMimeData()
        for fmt in source.formats():
            carrier.setData(fmt, source.data(fmt))
        carrier.setData(_EQUATION_MIME, json.dumps(payload).encode("utf-8"))
        clipboard.setMimeData(carrier)
        hand_clipboard_back()

    def _paste_math_run_as_equation(self, source: QMimeData) -> bool:
        """Paste a run copied from *inside* a formula as its own equation.

        Such a copy also carries its latex as plain text (for other apps), and
        that is what Qt's paste would take — dropping raw ``\\begin{bmatrix}``
        into the prose. In our own text the rendered formula is what was meant.
        """
        try:
            data = json.loads(bytes(source.data(_MATH_NODES_MIME)).decode("utf-8"))
            run = Row.from_dict(data)
        except (ValueError, UnicodeDecodeError, KeyError):
            return False
        if not run.children:
            return False
        self.insert_math(run, start_editing=False)
        self.update()
        return True

    def _paste_with_equations(self, event: QKeyEvent) -> None:
        clipboard = QApplication.clipboard()
        source = clipboard.mimeData()
        if source is not None and source.hasFormat(_MATH_NODES_MIME):
            if self._paste_math_run_as_equation(source):
                return
        if (
            source is None
            or not source.hasFormat(_EQUATION_MIME)
            or not source.hasHtml()
        ):
            super().keyPressEvent(event)
            return
        try:
            payload = json.loads(bytes(source.data(_EQUATION_MIME)).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            super().keyPressEvent(event)
            return

        # Re-key every pasted equation so a copy never shares a model with its
        # original (editing one would otherwise change both); register the fresh
        # models before insertion so the renderer resolves them immediately.
        remap: dict[str, str] = {}
        for old_id, model_dict in payload.items():
            try:
                node = MathNode.from_dict(model_dict)
            except Exception:
                continue
            new_id = uuid.uuid4().hex[:8]
            self._equations[new_id] = node if isinstance(node, Row) else Row([node])
            remap[old_id] = new_id

        html_body = source.html()
        html_body = re.sub(
            r"eqn:([0-9a-fA-F]+)",
            lambda m: equation_name(remap.get(m.group(1), m.group(1))),
            html_body,
        )
        cursor = self.textCursor()
        cursor.insertHtml(html_body)
        self.setTextCursor(cursor)
        self.sync_to_model()
        self.update()

    # ── Clipboard from the context menu ──────────────────────────────
    # Routed through the same equation-aware helpers as Ctrl+X/C/V, which need
    # a key event to hand to Qt's text control for the document work itself.
    def _clipboard_key_event(self, key: Qt.Key) -> QKeyEvent:
        return QKeyEvent(
            QEvent.Type.KeyPress, key, Qt.KeyboardModifier.ControlModifier
        )

    def cut(self) -> None:
        self._copy_selection_with_equations(self._clipboard_key_event(Qt.Key.Key_X))

    def copy(self) -> None:
        self._copy_selection_with_equations(self._clipboard_key_event(Qt.Key.Key_C))

    def paste(self) -> None:
        self._paste_with_equations(self._clipboard_key_event(Qt.Key.Key_V))

    # ── Clipboard inside one equation ────────────────────────────────
    def _copy_math_selection(self, cut: bool) -> bool:
        """Put the selected run of the live equation on the clipboard.

        Two payloads: the serialised nodes, so a paste back into an equation
        rebuilds exactly what was copied, and the latex as plain text, so the
        same Ctrl+C is worth something in a terminal or a LaTeX document.
        """
        editor = self._math_editor
        if editor is None:
            return False
        nodes = editor.selected_nodes()
        if not nodes:
            return False
        run = Row(nodes)
        carrier = QMimeData()
        carrier.setText(run.to_latex())
        carrier.setData(
            _MATH_NODES_MIME, json.dumps(run.to_dict()).encode("utf-8")
        )
        clipboard = QApplication.clipboard()
        if clipboard is None:
            return False
        clipboard.setMimeData(carrier)
        hand_clipboard_back()
        if cut and editor.delete_selection():
            self._discard_if_emptied()
        return True

    def _math_nodes_from_clipboard(self) -> list[MathNode]:
        """Whatever the clipboard holds, read as a run of math nodes."""
        clipboard = QApplication.clipboard()
        source = clipboard.mimeData() if clipboard is not None else None
        if source is None:
            return []
        if source.hasFormat(_MATH_NODES_MIME):
            try:
                data = json.loads(bytes(source.data(_MATH_NODES_MIME)).decode("utf-8"))
                return Row.from_dict(data).children
            except (ValueError, UnicodeDecodeError, KeyError):
                pass
        if source.hasFormat(_EQUATION_MIME):
            # A whole equation copied from the document, pasted inside another:
            # unwrap it rather than nesting a formula in a formula.
            try:
                payload = json.loads(bytes(source.data(_EQUATION_MIME)).decode("utf-8"))
                models = list(payload.values())
                if len(models) == 1:
                    node = MathNode.from_dict(models[0])
                    return node.children if isinstance(node, Row) else [node]
            except (ValueError, UnicodeDecodeError, KeyError):
                pass
        text = source.text() if source.hasText() else ""
        # The object-replacement char is what Qt puts on the clipboard in place
        # of an equation glyph — a marker, not content to paste in.
        text = text.replace("\ufffc", "").strip()
        return from_latex(text).children if text else []

    def _paste_into_math(self) -> bool:
        editor = self._math_editor
        if editor is None:
            return False
        nodes = self._math_nodes_from_clipboard()
        if not nodes:
            return False
        editor.insert_nodes(nodes)
        return True

    def _discard_if_emptied(self) -> None:
        """Drop an equation whose last content was just cut away."""
        editor = self._math_editor
        if editor is not None and not editor.root.children:
            self._discard_active_equation()

    def _equation_id_at_point(self, point: QPointF) -> str | None:
        doc = cast(QTextDocument, self.document())
        layout = doc.documentLayout()
        if layout is None:
            return None
        hit = layout.hitTest(point, Qt.HitTestAccuracy.FuzzyHit)
        if hit < 0:
            return None
        for eqid, pos in self._iter_equation_positions():
            if pos <= hit <= pos + 1:
                return eqid
        return None

    def _math_local_point(self, point: QPointF) -> tuple[Any, float, float] | None:
        """``(box, x, y)`` for *point* in the live equation's own coordinates."""
        editor = self._math_editor
        if editor is None:
            return None
        geom = self._equation_geometry.get(editor.equation_id)
        if geom is None:
            return None
        box, ox, baseline_y = geom
        return box, point.x() - ox, point.y() - baseline_y

    def _begin_math_drag(self, point: QPointF) -> bool:
        """A press inside the live equation: place the caret and arm a
        drag-select. False when the press landed outside it, so the click goes
        on to mean what it always did in the text."""
        editor = self._math_editor
        target = self._math_local_point(point)
        if editor is None or target is None:
            return False
        box, x, y = target
        if self._source is not None:
            self._leave_source(place_caret=False)
        if not editor.move_to_point(box, x, y):
            return False
        self._math_dragging = True
        return True

    def _begin_math_edit(self, eqid: str, at_point: QPointF | None = None) -> None:
        self._end_math_edit()
        self.close_typing_run()
        model = self._equations.get(eqid)
        if model is None:
            return
        self._math_suggest_enabled = bool(
            QSettings("Penultimate", "NoteTaking").value(
                "math_suggestions", True, type=bool
            )
        )
        self._math_source_enabled = bool(get_pref("math_source"))
        self._math_edit_pos = self._find_equation_pos(eqid)
        editor = MathEditController(eqid, model, on_change=self._on_math_changed)
        # Land where the user clicked if we can map it onto a slot; otherwise
        # fall back to the first empty box.
        placed = False
        geom = self._equation_geometry.get(eqid)
        if at_point is not None and geom is not None:
            box, ox, baseline_y = geom
            placed = editor.move_to_point(
                box, at_point.x() - ox, at_point.y() - baseline_y
            )
        if not placed:
            empty = next((s for s in iter_slots(model) if s.is_empty()), None)
            if empty is not None:
                editor.cursor_row = empty
                editor.cursor_index = 0
        self._math_editor = editor
        feature_use.note("formula_opened")
        editor.attach_blink(self._on_math_blink)
        # Open, it shows the empty limits it hides when closed.
        self._reserve_equation_space(at=self._math_edit_pos)
        self.update()
        self._update_math_source()

    def end_math_edit(self) -> None:
        if self._math_editor is not None:
            self._end_math_edit()

    def _end_math_edit(self) -> None:
        if self._source is not None and self._math_editor is not None:
            self._math_editor.take_source(from_latex(self._source.text))
        self._source = None
        self._hide_math_suggestions()
        self._hide_math_source()
        self._math_dragging = False
        editor = self._math_editor
        if editor is not None:
            # Finalize any half-typed \command so its literal run isn't left
            # tinted green/red after the editor closes.
            if editor.command_active and not editor.commit_command():
                editor.cancel_command()
            if not editor.root.children:
                # Nothing was ever written into it — a bare `\` that opened an
                # equation and went nowhere. Take the empty box with us.
                self._discard_active_equation()
                return
            editor.detach()
            self._math_editor = None
            self._forget_equation_layout(editor.equation_id)
            self._sync_table_handle()
        if self._math_edit_pos is not None:
            self._reserve_equation_space(at=self._math_edit_pos)
            self._math_edit_pos = None
            self.update()
            self.sync_to_model()
        if editor is not None:
            self.close_typing_run()

    def _exit_math_to_doc(self, after: bool) -> None:
        pos = self._math_edit_pos
        editor = self._math_editor
        eqid = editor.equation_id if editor is not None else None
        self._end_math_edit()
        if pos is None:
            return
        # An equation that was dropped on the way out took its character with
        # it, so there is no longer anything at `pos` to step over.
        dropped = eqid is not None and eqid not in self._equations
        doc = cast(QTextDocument, self.document())
        target = pos + (1 if after and not dropped else 0)
        target = max(0, min(target, doc.characterCount() - 1))
        cursor = self.textCursor()
        cursor.setPosition(target)
        self.setTextCursor(cursor)

    def _on_math_changed(self) -> None:
        # A keystroke inside a formula changes its width without touching the
        # text, so nothing else asks the document to lay that line out again.
        # That relayout is also what repaints the formula's line.
        pos = self._math_edit_pos
        if pos is None:
            self._reserve_equation_space()
            self.update()
        else:
            self._reserve_equation_space(at=pos)
            cast(QTextDocument, self.document()).markContentsDirty(pos, 1)
        # The formula is its model, not the html; the html only holds its
        # marker, so this can wait for the pause like any other keystroke.
        self._schedule_sync()
        self._update_math_source()

    # ── The open formula's latex, under it ───────────────────────────
    #
    # The strip and the \\command list are children of the canvas, not windows
    # of their own: a separate window floated over other apps after Alt+Tab
    # (XWayland left it on screen though Qt had hidden it), and flashed black
    # for a frame when it first appeared.
    def _canvas_view(self):
        scene_obj = self.scene()
        if scene_obj is None or not scene_obj.views():
            return None
        return scene_obj.views()[0]

    def _equation_anchor(self) -> QPoint | None:
        """Canvas (viewport) point just under the open formula's line, at its left."""
        pos = self._math_edit_pos
        view = self._canvas_view()
        if pos is None or view is None:
            return None
        doc = cast(QTextDocument, self.document())
        where = placement(doc, pos)
        block = doc.findBlock(pos)
        layout = block.layout()
        if where is None or layout is None:
            return None
        line = layout.lineForTextPosition(pos - block.position())
        if not line.isValid():
            return None
        top = doc.documentLayout().blockBoundingRect(block).top()
        bottom = top + line.y() + line.height()
        if self._grid_bars is not None:
            bottom = max(bottom, self._grid_bars[0].bottom())
        local = QPointF(where[0], bottom)
        return view.mapFromScene(self.mapToScene(local))

    @staticmethod
    def _seat_glass(view, glass: GlassPopup, at: QPoint) -> None:
        viewport = view.viewport()
        if glass.parentWidget() is not viewport:
            glass.setParent(viewport)  # also drops its window flags
        glass.move(at)
        glass.raise_()

    def _update_math_source(self) -> None:
        editor = self._math_editor
        self._sync_table_handle()
        if editor is None or not self._math_source_enabled:
            self._hide_math_source()
            return
        anchor = self._equation_anchor()
        view = self._canvas_view()
        if anchor is None or view is None:
            self._hide_math_source()
            return
        if self._math_source is None:
            self._math_source = SourceStrip()
            self._math_source.glass.keep_while(self._glass_guard())
            self._math_source.line.on_press = self._on_source_press
            self._math_source.line.on_drag = self._on_source_drag
        strip = self._math_source
        self._show_source_line()
        m = GlassPopup.MARGIN
        room = view.viewport().width() - strip.glass.width()
        left = max(0, min(anchor.x() - m - 4, room))
        self._seat_glass(view, strip.glass, QPoint(left, anchor.y() + 2))
        self._refresh_glass_backdrop(view, strip.glass)
        if not strip.glass.isVisible():
            strip.glass.show()

    def _show_source_line(self) -> None:
        editor, strip = self._math_editor, self._math_source
        if editor is None or strip is None:
            return
        if self._source is not None:
            strip.show_parts(self._source.parts(), self._dark, editor.caret_visible, editing=True)
        else:
            strip.show_parts(editor.source_parts(), self._dark, caret=True)

    # ── Typing into the LaTeX ────────────────────────────────────────
    def _enter_source(self, index: int | None = None, select: bool = False) -> None:
        editor = self._math_editor
        if editor is None:
            return
        if editor.command_active and not editor.commit_command():
            editor.cancel_command()
        self._hide_math_suggestions()
        if self._source is None:
            before, selected, after = editor.source_parts()
            self._source = SourceText(
                before + selected + after, len(before) + len(selected), len(before)
            )
            editor.passive = True
            feature_use.note("formula_as_latex")
        if index is not None:
            self._source.place(index, select)
        self._math_source_enabled = True
        editor.caret_visible = True
        self._on_math_blink()
        self._update_math_source()

    def _leave_source(self, place_caret: bool = True) -> None:
        editor, source = self._math_editor, self._source
        self._source = None
        if editor is None or source is None:
            return
        editor.passive = False
        # Back where the caret was in the LaTeX, as near as the formula has it.
        mark = CARET_MARK if place_caret else ""
        editor.take_source(from_latex(source.with_mark(mark) if mark else source.text))

    def _source_changed(self) -> None:
        editor, source = self._math_editor, self._source
        if editor is None or source is None:
            return
        editor.take_source(from_latex(source.settled()))  # relays out, refreshes the strip

    def _source_moved(self) -> None:
        if self._math_editor is not None:
            self._math_editor.caret_visible = True
        self._show_source_line()

    def _on_source_press(self, index: int, shift: bool) -> None:
        if self._source is None:
            self._enter_source(index)
        else:
            self._source.place(index, select=shift)
            self._source_moved()

    def _on_source_drag(self, index: int) -> None:
        if self._source is not None:
            self._source.place(index, select=True)
            self._source_moved()

    def _handle_source_key(self, event: QKeyEvent) -> bool:  # noqa: C901
        source = self._source
        assert source is not None
        key = event.key()
        mods = event.modifiers()
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        alt = bool(mods & Qt.KeyboardModifier.AltModifier)
        command = (ctrl and not alt) or bool(mods & Qt.KeyboardModifier.MetaModifier)
        if key == Qt.Key.Key_Escape or (command and key == Qt.Key.Key_L):
            self._leave_source()
            return True
        if key in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            self._leave_source(place_caret=False)
            self._exit_math_to_doc(after=True)
            return True
        if command and key == Qt.Key.Key_A:
            source.select_all()
        elif command and key in {Qt.Key.Key_C, Qt.Key.Key_X}:
            if source.selected():
                QApplication.clipboard().setText(source.selected())
                if key == Qt.Key.Key_X:
                    source.backspace()
                    self._source_changed()
                    return True
        elif command and key == Qt.Key.Key_V:
            pasted = QApplication.clipboard().text().replace("\n", " ")
            if pasted:
                source.insert(pasted)
                self._source_changed()
                return True
        elif key == Qt.Key.Key_Backspace:
            source.backspace(word=command)
            self._source_changed()
            return True
        elif key == Qt.Key.Key_Delete:
            source.delete(word=command)
            self._source_changed()
            return True
        elif key in {Qt.Key.Key_Left, Qt.Key.Key_Right}:
            source.move(key == Qt.Key.Key_Right, word=command, select=shift)
        elif key == Qt.Key.Key_Home:
            source.place(0, select=shift)
        elif key == Qt.Key.Key_End:
            source.place(len(source.text), select=shift)
        else:
            text = event.text()
            if text and text.isprintable() and not command:
                source.insert(text)
                self._source_changed()
                return True
        # Anything else (Tab, Up, Down, shortcuts) stays out of the text.
        self._source_moved()
        return True

    def _math_glass_ok(self) -> bool:
        """Whether the glass over the open formula may show at all."""
        return self._math_editor is not None and self.scene() is not None

    def _link_picker_ok(self) -> bool:
        return self.is_editing() and self.scene() is not None

    def _glass_guard(self, ok: Callable[[], bool] | None = None):
        alive = weakref.WeakMethod(ok or self._math_glass_ok)

        def guard() -> bool:
            check = alive()
            return check is not None and check()

        return guard

    def itemChange(self, change, value):  # noqa: N802 (Qt override)
        if (
            change == QGraphicsItem.GraphicsItemChange.ItemSceneHasChanged
            and hasattr(self, "_math_glass_settle")
        ):
            # Off its page (a tab switched away): the glass goes with it.
            self._math_glass_settle.stop()
            self._hide_math_source()
            self._hide_math_suggestions()
            self._hide_completer()
        return super().itemChange(change, value)

    def _hide_math_source(self) -> None:
        if self._math_source is not None:
            self._math_source.hide()

    def _on_math_blink(self) -> None:
        editor = self._math_editor
        if self._source is not None and self._math_source is not None:
            self._show_source_line()  # the caret blinks in the LaTeX now
        geom = self._equation_geometry.get(editor.equation_id) if editor else None
        if geom is None:
            self.update()
            return
        box, ox, baseline_y = geom
        self.update(
            QRectF(ox, baseline_y - box.ascent, box.width, box.height).adjusted(
                -4.0, -4.0, 4.0, 4.0
            )
        )

    def _handle_math_key(self, event: QKeyEvent) -> bool:  # noqa: C901
        editor = self._math_editor
        if editor is None:
            return False
        key = event.key()
        mods = event.modifiers()
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        # AltGr reaches us as Ctrl+Alt on some platforms, and on layouts like
        # the German one that is how you type `\`, `[`, `]`, `{`, `}` — the
        # characters an equation needs most. Only a lone Ctrl/Meta means
        # "shortcut, not typing".
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        alt = bool(mods & Qt.KeyboardModifier.AltModifier)
        command = (ctrl and not alt) or bool(mods & Qt.KeyboardModifier.MetaModifier)
        if self._source is not None:
            return self._handle_source_key(event)
        if command and key == Qt.Key.Key_L:
            self._enter_source()
            return True
        popup = self._math_suggest_popup
        if popup is not None and popup.isVisible():
            # The suggestion popup grabs navigation/accept keys; everything else
            # (letters, backspace) falls through and refreshes it below.
            if key == Qt.Key.Key_Down:
                popup.setCurrentRow(min(popup.count() - 1, popup.currentRow() + 1))
                return True
            if key == Qt.Key.Key_Up or key == Qt.Key.Key_Backtab or (
                key == Qt.Key.Key_Tab and shift
            ):
                popup.setCurrentRow(max(0, popup.currentRow() - 1))
                return True
            if key in {Qt.Key.Key_Return, Qt.Key.Key_Enter} or (
                key == Qt.Key.Key_Tab and not shift
            ):
                self._accept_math_suggestion()
                return True
            if key == Qt.Key.Key_Escape:
                # Dismiss the popup only; the \command keeps capturing.
                self._hide_math_suggestions()
                return True
        if editor.command_active:
            # A trigger `\` with nothing after it was never meant to open an
            # equation: space turns it back into a literal backslash in the text.
            if (
                event.text() == " "
                and not editor.command_buffer
                and editor.command_is_trigger
                and editor.command_is_whole_equation()
            ):
                self._discard_active_equation("\\ ")
                return True
            # While typing a \command, navigation/confirm keys resolve it rather
            # than acting on the equation. Escape abandons it (keeps literal text,
            # unless the \command is the whole of an auto-started equation -> drop
            # it so a bare backslash isn't left in the document).
            if key == Qt.Key.Key_Escape:
                whole = editor.command_is_whole_equation()
                editor.cancel_command()
                if whole:
                    self._discard_active_equation()
                return True
            if key in {
                Qt.Key.Key_Return,
                Qt.Key.Key_Enter,
                Qt.Key.Key_Tab,
                Qt.Key.Key_Left,
                Qt.Key.Key_Right,
                Qt.Key.Key_Up,
                Qt.Key.Key_Down,
            }:
                editor.commit_command()
                self._update_math_suggestions()
                return True
        # ── Selection + clipboard, inside the one equation ──
        clipboard_key = command and key in {
            Qt.Key.Key_A,
            Qt.Key.Key_C,
            Qt.Key.Key_V,
            Qt.Key.Key_X,
        }
        if editor.command_active and (clipboard_key or key == Qt.Key.Key_Delete):
            # Resolve a half-typed \command first: it tracks a literal run by
            # index, which a paste or a cut would move out from under it.
            editor.commit_command()
            self._hide_math_suggestions()
        if command and key == Qt.Key.Key_A:
            editor.select_all()
            return True
        if command and key in {Qt.Key.Key_C, Qt.Key.Key_X}:
            self._copy_math_selection(cut=key == Qt.Key.Key_X)
            return True
        if command and key == Qt.Key.Key_V:
            self._paste_into_math()
            return True
        if command and key in {Qt.Key.Key_Left, Qt.Key.Key_Right}:
            right = key == Qt.Key.Key_Right
            if shift:
                editor.extend_word(right=right)
            elif not editor.move_word(right=right):
                self._exit_math_to_doc(after=right)
            return True
        if shift and key in {Qt.Key.Key_Left, Qt.Key.Key_Right}:
            editor.extend_horizontal(right=key == Qt.Key.Key_Right)
            return True
        if key == Qt.Key.Key_Delete:
            editor.delete()
            self._discard_if_emptied()
            return True
        if key == Qt.Key.Key_Escape:
            self._end_math_edit()
            return True
        if key in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            # Inside a matrix, Enter is the next row. Shift+Enter still exits
            # to the document.
            if not shift and editor.next_matrix_row():
                feature_use.mark("matrices")
                return True
            self._exit_math_to_doc(after=True)
            return True
        if key == Qt.Key.Key_Backtab or (key == Qt.Key.Key_Tab and shift):
            editor.tab(forward=False)
            return True
        if key == Qt.Key.Key_Tab:
            editor.tab(forward=True)
            return True
        if key == Qt.Key.Key_Backspace:
            editor.backspace()
            # Backspacing past the start of an auto-started equation empties it;
            # drop the now-empty equation and fall back to the text caret.
            if not editor.root.children:
                self._discard_active_equation()
            else:
                self._update_math_suggestions()
            return True
        if key == Qt.Key.Key_Right:
            if not editor.move_horizontal(right=True):
                self._exit_math_to_doc(after=True)
            return True
        if key == Qt.Key.Key_Left:
            if not editor.move_horizontal(right=False):
                self._exit_math_to_doc(after=False)
            return True
        if key == Qt.Key.Key_Up:
            editor.move_vertical(down=False)
            return True
        if key == Qt.Key.Key_Down:
            editor.move_vertical(down=True)
            return True
        text = event.text()
        if text and text.isprintable() and not command:
            editor.type_char(text)
            self._update_math_suggestions()
            return True
        # Swallow anything else so it doesn't leak into the text document.
        return True

    # ── Equation \command suggestions ────────────────────────────────
    def _update_math_suggestions(self) -> None:
        """Show/refresh/hide the suggestion popup to match the editor state."""
        editor = self._math_editor
        if editor is None or not self._math_suggest_enabled or not editor.command_active:
            self._hide_math_suggestions()
            return
        items = editor.suggestions()
        if not items:
            self._hide_math_suggestions()
            return
        self._show_math_suggestions(items)

    def _ensure_math_suggest_popup(self) -> QListWidget:
        popup = self._math_suggest_popup
        if popup is not None:
            return popup
        popup = QListWidget()
        popup.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        popup.setFrameShape(QFrame.Shape.NoFrame)
        popup.setUniformItemSizes(True)
        popup.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        popup.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # Transparent so the glass backdrop shows through the rows.
        popup.viewport().setAutoFillBackground(False)
        popup.itemClicked.connect(lambda item: self._accept_math_suggestion())

        glass = GlassPopup()
        glass.set_content(popup)
        glass.keep_while(self._glass_guard())
        self._math_suggest_popup = popup
        self._math_suggest_glass = glass
        return popup

    def _style_math_suggest_popup(self, popup: QListWidget) -> None:
        """Transparent rows over the frosted glass — only the selection/hover
        get a fill, so the blurred backdrop reads through in both themes."""
        if self._dark:
            text, hover = "#f0ede4", "rgba(255, 255, 255, 0.10)"
        else:
            text, hover = "#3d3929", "rgba(120, 110, 95, 0.14)"
        r = css_radius
        popup.setStyleSheet(f"""
            QListWidget {{
                background: transparent;
                border: none;
                outline: none;
                color: {text};
            }}
            QListWidget::item {{
                padding: 5px 12px;
                border-radius: {r(7)}px;
                margin: 1px 2px;
            }}
            QListWidget::item:hover {{
                background-color: {hover};
            }}
            QListWidget::item:selected {{
                background-color: rgba(201, 100, 66, 0.92);
                color: #fffaf6;
            }}
        """)
        if self._math_suggest_glass is not None:
            self._math_suggest_glass.set_theme(self._dark)

    def _show_math_suggestions(self, items: list[tuple[str, str]]) -> None:
        pos = self._math_edit_pos
        scene_obj = self.scene()
        if pos is None or scene_obj is None or not scene_obj.views():
            self._hide_math_suggestions()
            return
        popup = self._ensure_math_suggest_popup()
        previous = (
            popup.currentItem().data(Qt.ItemDataRole.UserRole)
            if popup.currentItem() is not None
            else None
        )
        popup.clear()
        select_row = 0
        for row, (name, preview) in enumerate(items):
            label = f"{preview}  \\{name}" if preview else f"\\{name}"
            list_item = QListWidgetItem(label)
            list_item.setData(Qt.ItemDataRole.UserRole, name)
            popup.addItem(list_item)
            if name == previous:
                select_row = row
        popup.setCurrentRow(select_row)

        # Anchor just below the caret, mapped to the view's screen.
        doc = cast(QTextDocument, self.document())
        cursor = QTextCursor(doc)
        cursor.setPosition(pos)
        block = cursor.block()
        block_rect = doc.documentLayout().blockBoundingRect(block)
        x, y = block_rect.left(), block_rect.bottom()
        top = block_rect.top()
        layout = block.layout()
        if layout is not None:
            pos_in_block = pos - block.position()
            line = layout.lineForTextPosition(pos_in_block)
            if line.isValid():
                x = block_rect.left() + line.cursorToX(pos_in_block)[0]
                top = block_rect.top() + line.y()
                y = top + line.height()
        caret_x = self._math_caret_x(doc, pos)
        if caret_x is not None:
            x = caret_x
        view = scene_obj.views()[0]
        at = view.mapFromScene(self.mapToScene(QPointF(x, y)))

        self._style_math_suggest_popup(popup)
        glass = self._math_suggest_glass
        assert glass is not None
        row_h = popup.sizeHintForRow(0)
        if row_h <= 0:
            row_h = 28
        # Size the list to fit every row (+2px item margin) so no scrollbar
        # ever appears, then grow the glass by its frosted margin.
        m = GlassPopup.MARGIN
        popup.setFixedSize(190, popup.count() * (row_h + 2) + 4)
        glass.setFixedSize(popup.width() + 2 * m, popup.height() + 2 * m)
        below = at.y() + 4
        strip = self._math_source
        if strip is not None and strip.is_visible():
            # Under the latex, not over it.
            below = max(below, strip.glass.y() + strip.glass.height() + 2)
        if below + glass.height() > view.viewport().height():
            # No room under it inside the canvas: open above the line, if it
            # fits there; never over the formula.
            above = view.mapFromScene(self.mapToScene(QPointF(x, top))).y() - glass.height() - 4
            if above >= 0:
                below = above
        self._seat_glass(view, glass, QPoint(at.x() - m, below))

        self._refresh_glass_backdrop(view, glass)
        if not glass.isVisible():
            glass.show()

    def _math_caret_x(self, doc: QTextDocument, pos: int) -> float | None:
        """The open formula's caret, in item x.

        Laid out afresh: the geometry the last paint recorded is a keystroke
        behind when the popup moves.
        """
        editor = self._math_editor
        where = placement(doc, pos)
        if editor is None or where is None:
            return None
        box = self._open_formula_box(doc, pos)
        geo = slot_map(box).get(id(editor.cursor_row)) if box is not None else None
        if geo is None or not geo.cursor_xs:
            return None
        return where[0] + geo.cursor_xs[min(editor.cursor_index, len(geo.cursor_xs) - 1)]

    def _open_formula_box(self, doc: QTextDocument, pos: int) -> LBox | None:
        cursor = QTextCursor(doc)
        cursor.setPosition(pos + 1)
        return self.equation_box(
            self._math_editor.equation_id, equation_font(cursor.charFormat())
        )

    def _refresh_glass_backdrop(self, view, glass: GlassPopup) -> None:
        """Snapshot the canvas region behind the glass, blur it, hand it over."""
        if is_plain():
            glass.set_backdrop(None)
            return
        viewport = view.viewport()
        rect = glass.geometry()
        # Without children: the glass is one now, and would frost itself.
        snapshot = blank_pixmap(rect.width(), rect.height())
        viewport.render(
            snapshot, QPoint(), QRegion(rect), QWidget.RenderFlag.DrawWindowBackground
        )
        glass.set_backdrop(blur_pixmap(snapshot, radius=22.0))

    def reanchor_math_suggestions(self) -> None:
        """The canvas moved under the formula's glass (the latex strip, the
        \\command list): hide it, and bring it back where the formula is
        once the canvas is still. The list of pages just closes."""
        self._hide_completer()
        strip = self._math_source is not None and self._math_source.is_visible()
        glass = self._math_suggest_glass
        suggest = glass is not None and glass.isVisible()
        if not (strip or suggest or self._math_glass_settle.isActive()):
            return
        if strip or suggest:
            self._math_glass_was = (strip, suggest)
        self._hide_math_source()
        self._hide_math_suggestions()
        self._math_glass_settle.start()

    def _show_math_glass_again(self) -> None:
        strip, suggest = self._math_glass_was
        self._math_glass_was = (False, False)
        if self._math_editor is None:
            return
        if strip:
            self._update_math_source()
        if suggest:
            self._update_math_suggestions()

    def _hide_math_suggestions(self) -> None:
        if self._math_suggest_glass is not None:
            self._math_suggest_glass.hide()

    def _accept_math_suggestion(self) -> None:
        editor = self._math_editor
        popup = self._math_suggest_popup
        if editor is None or popup is None:
            return
        item = popup.currentItem()
        if item is None:
            return
        name = item.data(Qt.ItemDataRole.UserRole)
        self._hide_math_suggestions()
        if editor.commit_command(name):
            self._on_math_changed()

    # ── Equation insertion palette ───────────────────────────────────
    def _insert_equation_node(self, node: MathNode) -> None:
        """Insert a construct/symbol: into the live equation if one is being
        edited, otherwise wrap it in a new inline equation and start editing."""
        if self._math_editor is not None:
            self._math_editor.insert_node(node)
        else:
            self.insert_math(Row([node]))

    def build_equation_menu(self, parent: QMenu) -> QMenu:
        menu = add_glass_submenu(parent, "Insert equation")
        items = [
            ("Fraction   a⁄b", new_fraction),
            ("Square root   √", new_root),
            ("Nth root   ⁿ√", lambda: new_root(nth=True)),
            ("Superscript   xⁿ", lambda: new_script(sup=True)),
            ("Subscript   xₙ", lambda: new_script(sup=False)),
        ]
        for label, factory in items:
            menu.addAction(label).triggered.connect(
                lambda _checked=False, f=factory: self._insert_equation_node(f())
            )
        menu.addSeparator()
        for label, op in (("Sum   Σ", r"\sum"), ("Integral   ∫", r"\int"), ("Product   ∏", r"\prod")):
            menu.addAction(label).triggered.connect(
                lambda _checked=False, o=op: self._insert_equation_node(new_bigop(o))
            )
        menu.addAction("Limit   lim").triggered.connect(
            lambda _checked=False: self._insert_equation_node(new_limit())
        )
        menu.addSeparator()
        accents = add_glass_submenu(menu, "Accent")
        for label, kind in (
            ("Hat   x̂", "hat"),
            ("Bar   x̄", "bar"),
            ("Vector   x⃗", "vec"),
            ("Dot   ẋ", "dot"),
            ("Double dot   ẍ", "ddot"),
            ("Tilde   x̃", "tilde"),
            ("Overline   x̅", "overline"),
        ):
            accents.addAction(label).triggered.connect(
                lambda _checked=False, k=kind: self._insert_equation_node(new_accent(k))
            )
        for label, cols, delim in (
            ("Matrix   (▦)", 2, "pmatrix"),
            ("Column vector   (⁝)", 1, "pmatrix"),
            ("Piecewise   {▦", 2, "cases"),
        ):
            menu.addAction(label).triggered.connect(
                lambda _checked=False, c=cols, d=delim: self._insert_equation_node(
                    new_matrix(2, c, d)
                )
            )
        for title, entries in (
            (
                "Over && under",
                (
                    ("Mark over   ẋ", new_stack),
                    ("Mark under   x̣", lambda: new_stack(over=False)),
                    ("Brace over   ⏞", new_brace),
                    ("Brace under   ⏟", lambda: new_brace(over=False)),
                    ("Labelled arrow   ⟶", ExtArrow),
                ),
            ),
            (
                "Box && strike",
                (
                    ("Box   ▭", lambda: new_wrap("boxed")),
                    ("Cancel   x̸", lambda: new_wrap("cancel")),
                    ("Cross out   ✗", lambda: new_wrap("xcancel")),
                    ("Modulo   (mod n)", lambda: new_wrap("pmod")),
                ),
            ),
            (
                "Letters",
                (
                    ("Calligraphic   𝒜", lambda: new_wrap("mathcal")),
                    ("Fraktur   𝔄", lambda: new_wrap("mathfrak")),
                    ("Blackboard   𝔸", lambda: new_wrap("mathbb")),
                    ("Bold   𝐀", lambda: new_wrap("mathbf")),
                ),
            ),
        ):
            sub = add_glass_submenu(menu, title)
            for label, factory in entries:
                sub.addAction(label).triggered.connect(
                    lambda _checked=False, f=factory: self._insert_equation_node(f())
                )
        menu.addSeparator()
        # Symbol categories sit directly on this menu (no extra "Symbols" hop) so
        # the cascade is one level shallower and less likely to run off-screen.
        for category, commands in PALETTE.items():
            sub = add_glass_submenu(menu, category)
            for command in commands:
                glyph = SYMBOL_GLYPHS.get(command, command)
                sub.addAction(f"{glyph}    {command}").triggered.connect(
                    lambda _checked=False, c=command: self._insert_equation_node(
                        symbol_atom(c)
                    )
                )
        return menu

    def _edit_matrix(
        self, change: Callable[[MathEditController], object], label: str
    ) -> None:
        """Run *change* on the open formula, as an undo step named *label*."""
        editor = self._math_editor
        if editor is None:
            return
        if editor.command_active and not editor.commit_command():
            editor.cancel_command()
        self._hide_math_suggestions()
        self.close_typing_run()
        change(editor)
        canvas = canvas_of(self)
        if canvas is not None:
            canvas.checkpoint_text_edit(self, label=label)
        feature_use.mark("matrices")

    def _add_matrix_actions(self, menu: QMenu) -> None:
        """The brackets and the removals, for the matrix the caret is in."""
        ctx = self._math_editor.matrix_context() if self._math_editor else None
        if ctx is None:
            return
        matrix = ctx[0]
        for env, (left, right) in MATRIX_DELIMS.items():
            action = menu.addAction(f"{left}  {right}" if left else "No Brackets")
            action.setCheckable(True)
            action.setChecked(env == matrix.delim)
            action.triggered.connect(
                lambda _checked=False, env=env: self._edit_matrix(
                    lambda editor: editor.set_matrix_brackets(env), "Change brackets"
                )
            )
        menu.addSeparator()
        for text, change, enabled in (
            ("Delete Row", MathEditController.remove_matrix_row, matrix.n_rows > 1),
            ("Delete Column", MathEditController.remove_matrix_column, matrix.n_cols > 1),
        ):
            action = menu.addAction(text)
            action.setEnabled(enabled)
            action.triggered.connect(
                lambda _checked=False, c=change, t=text: self._edit_matrix(c, t.capitalize())
            )

    def _add_matrix_edit_menu(self, parent: QMenu) -> None:
        """Row/column controls, only while the caret is inside a matrix cell."""
        editor = self._math_editor
        if editor is None or not editor.in_matrix:
            return
        sub = add_glass_submenu(parent, "Edit matrix")
        for text, change in (
            ("Insert Row Above", lambda e: e.add_matrix_row(below=False)),
            ("Insert Row Below", lambda e: e.add_matrix_row(below=True)),
            ("Insert Column Left", lambda e: e.add_matrix_column(after=False)),
            ("Insert Column Right", lambda e: e.add_matrix_column(after=True)),
        ):
            sub.addAction(text).triggered.connect(
                lambda _checked=False, c=change, t=text: self._edit_matrix(c, t.capitalize())
            )
        sub.addSeparator()
        self._add_matrix_actions(sub)

    # ── Context menus ────────────────────────────────────────────────
    def _make_menu(self) -> QMenu:
        """A glass menu; it themes itself, so parentless menus are fine."""
        return GlassMenu()

    def _exec_menu(self, menu: QMenu, global_pos) -> None:
        """Show *menu* with focus-out finalize suppressed for its lifetime."""
        try:
            with self.keep_editing():
                menu.exec(global_pos)
        finally:
            # Nothing owns a parentless menu, and every action here hands its
            # handler a closure over the menu, so the menu and its actions hold
            # each other up. shiboken6 will not take that cycle apart the way
            # sip did, so without this each right-click strands a menu — and the
            # glass backdrop pixmap it cached — for the life of the process.
            menu.deleteLater()

    def sceneEvent(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ShortcutOverride and history_key(
            cast(QKeyEvent, event)
        ):
            # Qt's text control would claim Ctrl+Z for the box's own history.
            # Left unclaimed, the window's shortcut runs the one history the
            # box and the page share.
            event.ignore()
            return True
        if event.type() == QEvent.Type.KeyPress:
            key_event = cast(QKeyEvent, event)
            # QGraphicsItem.sceneEvent spends Tab and Backtab on focus chaining
            # and never delivers them, so Shift+Tab has to be passed on too.
            if self._is_indent_event(key_event):
                self.keyPressEvent(key_event)
                if key_event.isAccepted():
                    return True
        return super().sceneEvent(event)

    def reopen_math_at(self, local_pos: QPointF) -> bool:
        """Re-enter the equation under *local_pos*; False if there is none.

        The canvas hands double-clicks to the active tool rather than to the
        item, so the tool is what has to offer this way back in.
        """
        eqid = self._equation_id_at_point(local_pos)
        if eqid is None:
            return False
        if not self.is_editing():
            self.begin_editing()
        self._begin_math_edit(eqid, at_point=local_pos)
        return True

    def mouseDoubleClickEvent(self, event) -> None:
        if self.reopen_math_at(event.pos()):
            # Double-clicking in a formula selects the box it landed in, the way
            # double-clicking text selects a word.
            self._math_dragging = False
            if self._math_editor is not None:
                self._math_editor.select_all()
            event.accept()
            return
        # Re-opening a session that is already open would re-baseline the undo
        # bookend, turning one visit to the box into two history steps.
        if not self.is_editing():
            self.begin_editing()
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event: QKeyEvent | None) -> None:
        if event is None:
            return
        if (
            self._calc_ghost is not None
            and event.key() == Qt.Key.Key_Tab
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
        ):
            self._accept_calc_ghost()
            event.accept()
        elif (
            self._fill_ghost is not None
            and event.key() == Qt.Key.Key_Tab
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
        ):
            self._accept_fill_ghost()
            event.accept()
        else:
            self._key_press(event)
        self._refresh_ghosts()

    def _key_press(self, event: QKeyEvent) -> None:  # noqa: C901
        # Normally the window's shortcut takes these (see sceneEvent); this is
        # for a canvas without one.
        history = history_key(event)
        if history is not None:
            canvas = canvas_of(self)
            if canvas is not None:
                getattr(canvas, history)()
            event.accept()
            return

        if self._math_editor is not None and self._handle_math_key(event):
            event.accept()
            return

        if self._completer_key(event):
            event.accept()
            return

        if event.key() == Qt.Key.Key_Escape:
            canvas = canvas_of(self)
            if canvas is not None:
                canvas.finalize_text_item(self, clear_selection=True)
            else:
                self.clearFocus()
                self.end_editing()
                self.sync_to_model()
            event.accept()
            return
        if not self.is_editing():
            super().keyPressEvent(event)
            return
        kind = _typing_kind(event)
        if kind is not None:
            self._break_typing_run(kind, event.text())
        self._keyed_edit = kind not in (None, "other")
        if self._math_editor is None:
            text_links.keep_caret_out(self)  # however it was put there
        caret = self.textCursor().position()
        try:
            self._edit_with_key(event)
        finally:
            self._keyed_edit = False
        if self._math_editor is None:
            text_links.keep_caret_out(self, caret)
        if kind not in (None, "other"):
            # A new line opens the next run rather than closing this one.
            self._run_kind = "type" if kind == "newline" else kind
            self._run_caret = self.textCursor().position()
            self._run_at = time.monotonic()

    def _edit_with_key(self, event: QKeyEvent) -> None:
        # Copy/cut/paste must carry inline-equation models, which the document
        # itself doesn't hold (only their ``eqn:<id>`` markers). Left to Qt's
        # default, an equation pastes as an empty glyph anywhere its model isn't
        # already registered. Not while a \command capture / math edit is live.
        if self._math_editor is None:
            if event.matches(QKeySequence.StandardKey.Copy) or event.matches(
                QKeySequence.StandardKey.Cut
            ):
                self._copy_selection_with_equations(event)
                event.accept()
                return
            if event.matches(QKeySequence.StandardKey.Paste):
                self._paste_with_equations(event)
                event.accept()
                return
        if self.is_inline_equation_shortcut(event):
            self._start_inline_equation()
            event.accept()
            return
        if (
            event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}
            and event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
            == Qt.KeyboardModifier.NoModifier
        ) and (
            text_markdown.handle_return_markdown(self)
            or text_markdown.handle_list_return(self)
            or text_markdown.break_paragraph(self)
        ):
            event.accept()
            return
        shortcut_action = self.shortcut_action_for_event(event)
        if shortcut_action is not None and self._apply_list_or_table_action(
            shortcut_action
        ):
            event.accept()
            return

        if event.modifiers() == Qt.KeyboardModifier.ControlModifier:
            fmt = self._shown_char_format()
            toggles = {
                Qt.Key.Key_B: ("bold", fmt.fontWeight() == 700),
                Qt.Key.Key_I: ("italic", fmt.fontItalic()),
                Qt.Key.Key_U: ("underline", fmt.fontUnderline()),
            }
            if event.key() in toggles:
                style, on = toggles[event.key()]
                text_commands.set_char_style(self, **{style: not on})
                self._notify_format_change()
                event.accept()
                return

        if (
            event.key() == Qt.Key.Key_Space
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
        ):
            if text_markdown.handle_auto_list_trigger_space(self):
                event.accept()
                return
            if text_markdown.handle_block_markdown_space(self):
                event.accept()
                return
        if self._is_indent_event(event):
            shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            forward = event.key() == Qt.Key.Key_Tab and not shift
            if not self._handle_tab_indent(forward=forward):
                super().keyPressEvent(event)
            # Always accept Tab to prevent focus switching in CanvasView
            event.accept()
            return
        if (
            event.key() == Qt.Key.Key_Backspace
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
        ):
            if text_markdown.handle_list_backspace(self):
                event.accept()
                return
            text_markdown.select_checkbox_before_caret(self)
        if event.key() in {Qt.Key.Key_Backspace, Qt.Key.Key_Delete}:
            text_links.select_link_beside_caret(
                self,
                back=event.key() == Qt.Key.Key_Backspace,
                word=bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier),
            )
        if self.is_backslash_input_event(event):
            # Typing `\` starts a structured inline equation already in command
            # capture, so `\frac`/`\alpha`/`\bmatrix` + space build directly.
            self._start_inline_equation()
            event.accept()
            return
        text = event.text()
        if text and text.isprintable() and not self.textCursor().hasSelection():
            cursor = self.textCursor()
            fmt = cursor.charFormat()
            text_fmt = typing_format(fmt)
            if text_fmt is not fmt:
                cursor.setCharFormat(text_fmt)
                self.setTextCursor(cursor)
        super().keyPressEvent(event)
        text_markdown.apply_inline_markdown(self, text)
        self._check_for_completer()

    def inputMethodEvent(self, event) -> None:
        super().inputMethodEvent(event)
        if event.commitString():
            self._check_for_completer()

    def _check_for_completer(self) -> None:
        """Offer pages while an @ (or a [[) before the caret asks for one."""
        canvas = canvas_of(self)
        if canvas is not None and self.is_editing():
            closed = text_links.just_closed(self)
            uid = canvas.page_named(closed[1]) if closed is not None else ""
            if uid:
                self.close_typing_run()
                text_links.write_link(self, closed[0], uid, closed[1].strip(), space=False)
                feature_use.mark("links_tags")
        asked = text_links.asked_for(self) if self.is_editing() else None
        if canvas is None or asked is None:
            self._picker_dismissed = -1
            self._hide_completer()
            return
        start, query = asked
        if start == self._picker_dismissed:
            return
        pages = canvas.link_choices(query)
        choices: list[tuple[object, str, str]] = [
            (("page", page.value, page.label), page.label, page.note) for page in pages
        ]
        wanted = query.strip()
        if (
            wanted
            and canvas.can_make_linked_page()
            and not any(page.label.lower() == wanted.lower() for page in pages)
        ):
            choices.append((("new", "", wanted), f"New page “{wanted}”", ""))
        if not choices:
            self._hide_completer()
            return
        self._show_completer(choices, pick_first=bool(pages))

    def _show_completer(
        self, choices: list[tuple[object, str, str]], *, pick_first: bool
    ) -> None:
        view = self._canvas_view()
        if view is None:
            return
        if self._link_picker is None:
            self._link_picker = LinkPicker(
                self._take_completion, self._glass_guard(self._link_picker_ok)
            )
        picker = self._link_picker
        theme = theme_of(view)
        picker.set_theme(theme if theme.dark == self._dark else build_theme(self._dark))
        picker.fill(choices, pick_first=pick_first)

        doc = cast(QTextDocument, self.document())
        cursor = self.textCursor()
        block = cursor.block()
        rect = doc.documentLayout().blockBoundingRect(block)
        x, top, foot = rect.left(), rect.top(), rect.bottom()
        at = cursor.positionInBlock()
        line = block.layout().lineForTextPosition(at) if block.layout() else None
        if line is not None and line.isValid():
            x = rect.left() + line.cursorToX(at)[0]
            top = rect.top() + line.y()
            foot = top + line.height()

        def seen(point: QPointF) -> QPoint:
            return view.mapFromScene(self.mapToScene(point))

        picker.seat(view.viewport(), seen(QPointF(x, foot)), seen(QPointF(x, top)))
        self._refresh_glass_backdrop(view, picker.glass)
        if not picker.is_open():
            picker.glass.show()

    def _hide_completer(self) -> None:
        if self._link_picker is not None:
            self._link_picker.hide()

    def _take_completion(self) -> None:
        """Write the picked page's link in place of the @ and what followed it."""
        picker, asked, canvas = self._link_picker, text_links.asked_for(self), canvas_of(self)
        picked = picker.current() if picker is not None else None
        self._hide_completer()
        if picked is None or asked is None or canvas is None:
            return
        kind, uid, title = cast(tuple[str, str, str], picked)
        if kind == "new":
            uid = canvas.make_linked_page(title)
        if uid:
            self.close_typing_run()
            text_links.write_link(self, asked[0], uid, title)
            feature_use.mark("links_tags")
            self.close_typing_run()
        self.setFocus()

    def _completer_key(self, event: QKeyEvent) -> bool:
        """The keys the open list of pages takes for itself."""
        picker = self._link_picker
        if picker is None or not picker.is_open():
            return False
        key = event.key()
        if key in {Qt.Key.Key_Up, Qt.Key.Key_Down}:
            picker.step(-1 if key == Qt.Key.Key_Up else 1)
            return True
        if key in {Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab}:
            if picker.current() is None:
                self._hide_completer()
                return False
            self._take_completion()
            return True
        if key == Qt.Key.Key_Escape:
            asked = text_links.asked_for(self)
            self._picker_dismissed = asked[0] if asked is not None else -1
            self._hide_completer()
            return True
        return False

    # ── Table row handle ─────────────────────────────────────────────
    #
    # A grip in the gutter left of the box, level with the caret's row, that
    # opens the table menu. It sits outside the text so it never covers any.
    _TABLE_HANDLE_W = 12.0
    _TABLE_HANDLE_H = 18.0
    _TABLE_HANDLE_GAP = 5.0  # between the handle and the text's left edge

    def _table_handle_for_caret(self) -> QRectF | None:
        if not self.is_editing() or self._math_editor is not None:
            return None
        cursor = self.textCursor()
        table = cursor.currentTable()
        cell = None if table is None else table.cellAt(cursor)
        if cell is None or not cell.isValid():
            return None
        block = cell.firstCursorPosition().block()
        top = self.document().documentLayout().blockBoundingRect(block).top()
        line = block.layout().lineAt(0) if block.layout() else None
        middle = top + (line.height() / 2 if line and line.isValid() else 0.0)
        return QRectF(
            -self._TABLE_HANDLE_GAP - self._TABLE_HANDLE_W,
            middle - self._TABLE_HANDLE_H / 2,
            self._TABLE_HANDLE_W,
            self._TABLE_HANDLE_H,
        )

    def _sync_table_handle(self) -> None:
        """Put the handle beside the caret's row, or take it away.

        boundingRect grows a gutter for the handle, so the change has to be
        announced first: a rect that changes unannounced leaves the item in the
        scene index where it no longer is (see FrameItem).
        """
        self._sync_table_cell()
        rect = self._table_handle_for_caret()
        bars_at, bars = self._table_bars_for(self._active_table())
        if self._math_editor is not None:
            bars = self._matrix_bars()
        tail = self._table_tail_for_caret()
        old = self._table_handle
        if bars != self._grid_bars or tail != self._table_tail:
            # Named, or an edited box's repaint ledger only redraws the edges
            # the bounds moved, and a bar inside them stays on screen.
            for gone in self._grid_chrome_rects():
                self.update(gone)
            self.prepareGeometryChange()
            self._grid_bars, self._table_bars_at, self._table_tail = bars, bars_at, tail
            if bars is None:
                self._grid_bar_hovered = -1
            self._place_table_tail()
            for shown in self._grid_chrome_rects():
                self.update(shown)
        if rect == old:
            return
        if rect is None or old is None:
            self.prepareGeometryChange()
        else:
            self.update(old)
        self._table_handle = rect
        if rect is None:
            self._table_btn_hovered = self._table_btn_pressed = False
        else:
            self.update(rect)

    # ── Add-row and add-column bars ──────────────────────────────────
    #
    # A slim + bar under the table and another right of it, shown while the
    # caret is in the table or the pointer is over it.
    _TABLE_BAR = GRID_BAR
    _TABLE_BAR_GAP = GRID_BAR_GAP

    def _table_starting_at(self, first: int) -> QTextTable | None:
        if first < 0:
            return None
        cursor = QTextCursor(cast(QTextDocument, self.document()))
        cursor.setPosition(min(first, cursor.document().characterCount() - 1))
        table = cursor.currentTable()
        return table if table is not None and table.firstPosition() == first else None

    def _active_table(self) -> QTextTable | None:
        if not self.is_editing() or self._math_editor is not None:
            return None
        return self.textCursor().currentTable() or self._table_starting_at(
            self._table_hover_at
        )

    def _table_bars_for(
        self, table: QTextTable | None
    ) -> tuple[int, tuple[QRectF, QRectF] | None]:
        if table is None:
            return -1, None
        box = text_commands.table_outline(table)
        bar, gap = self._TABLE_BAR, self._TABLE_BAR_GAP
        row = QRectF(box.left(), box.bottom() + gap, box.width(), bar)
        column = QRectF(box.right() + gap, box.top(), bar, box.height())
        return table.firstPosition(), self._clear_of_outline(row, column)

    def _clear_of_outline(self, row: QRectF, column: QRectF) -> tuple[QRectF, QRectF]:
        """The two bars, moved past the box's outline rather than across it."""
        gap = self._TABLE_BAR_GAP
        outline = QGraphicsTextItem.boundingRect(self).adjusted(-2.0, -2.0, 2.0, 2.0)
        if row.top() - gap < outline.bottom() < row.bottom() + gap:
            row.moveTop(outline.bottom() + gap)
        if column.left() - gap < outline.right() < column.right() + gap:
            column.moveLeft(outline.right() + gap)
        return row, column

    def _matrix_bars(self) -> tuple[QRectF, ...] | None:
        """The bars and brackets of the matrix the caret is in."""
        editor, pos = self._math_editor, self._math_edit_pos
        # While the LaTeX is typed in, the caret they work at isn't in the matrix.
        if editor is None or pos is None or self._source is not None:
            return None
        ctx = editor.matrix_context()
        doc = cast(QTextDocument, self.document())
        where = placement(doc, pos) if ctx is not None else None
        box = self._open_formula_box(doc, pos) if where is not None else None
        rects = grid_controls(box, ctx[0]) if box is not None else None
        if rects is None:
            return None
        row, column, *brackets = (rect.translated(*where) for rect in rects)
        return *self._clear_of_outline(row, column), *brackets

    def _grid_bar_at(self, pos: QPointF) -> int:
        bars = self._grid_bars
        if bars is None:
            return -1
        return next((i for i, bar in enumerate(bars) if bar.contains(pos)), -1)

    def _sync_table_hover(self, pos: QPointF | None) -> None:
        """Show the bars of the table under *pos*, or of none when it is None."""
        at = -1
        bars = self._grid_bars
        if pos is not None and self.is_editing():
            # The table and its bars together, so the gap between them keeps
            # the bars up on the way over.
            if bars is not None and bars[0].united(bars[1]).contains(pos):
                at = self._table_bars_at
            else:
                doc = cast(QTextDocument, self.document())
                hit = doc.documentLayout().hitTest(pos, Qt.HitTestAccuracy.FuzzyHit)
                if hit >= 0:
                    cursor = QTextCursor(doc)
                    cursor.setPosition(hit)
                    table = cursor.currentTable()
                    if table is not None and text_commands.table_outline(table).contains(pos):
                        at = table.firstPosition()
        bar = self._grid_bar_at(pos) if pos is not None else -1
        if at != self._table_hover_at:
            self._table_hover_at = at
            self._sync_table_handle()
            bar = self._grid_bar_at(pos) if pos is not None else -1
        if bar != self._grid_bar_hovered:
            self._grid_bar_hovered = bar
            if self._grid_bars is not None:
                for each in self._grid_bars:
                    self.update(each)

    def _append_to_table(self, column: bool) -> None:
        table = self._table_starting_at(self._table_bars_at)
        if table is None:
            return
        if self.textCursor().currentTable() is not table:
            self.setTextCursor(table.cellAt(0, 0).firstCursorPosition())
        if column:
            self._change_table(text_commands.append_table_column, "Add column")
        else:
            self._change_table(text_commands.append_table_row, "Add row")

    _TABLE_HANDLE_AT = 4  # after the bars and brackets

    def chrome_at(self, pos: QPointF) -> int:
        """Which control of the open table or matrix is under *pos*, or -1."""
        if self._table_handle is not None and self._table_handle.contains(pos):
            return self._TABLE_HANDLE_AT
        return self._grid_bar_at(pos)

    def press_chrome(self, pos: QPointF, global_pos: QPoint) -> bool:
        """Press the control under *pos*; False when there is none."""
        at = self.chrome_at(pos)
        if at < 0:
            return False
        if at == self._TABLE_HANDLE_AT:
            self._table_btn_pressed = True
            self.update(self._table_handle)
            menu = self._make_menu()
            self._add_table_actions(menu)
            menu.aboutToHide.connect(self._on_table_menu_hidden)
            self._exec_menu(menu, global_pos)
        elif at >= 2:
            menu = self._make_menu()
            self._add_matrix_actions(menu)
            self._exec_menu(menu, global_pos)
        elif self._math_editor is None:
            self._append_to_table(column=at == 1)
        elif at == 1:
            self._edit_matrix(MathEditController.add_matrix_column, "Add column")
        else:
            self._edit_matrix(MathEditController.add_matrix_row, "Add row")
        # It has moved from under the pointer, or gone.
        self._sync_table_hover(pos)
        return True

    def _paint_grid_bars(self, painter: QPainter) -> None:
        bars = self._grid_bars
        if bars is None:
            return
        ink = QColor("#e8e5dc") if self._dark else QColor("#3d3929")
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for i, bar in enumerate(bars):
            hovered = i == self._grid_bar_hovered
            if i >= 2 and not hovered:
                continue  # a bracket is there already; only the hover is ours
            if i == 0 and self._math_editor is not None:
                # It can lie over the line below, which would show through.
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#2f2e2a") if self._dark else QColor("#f5f3ec"))
                painter.drawRoundedRect(bar, 3.0, 3.0)
            wash = QColor(ink)
            wash.setAlphaF(0.16 if hovered else 0.06)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(wash)
            painter.drawRoundedRect(bar, 3.0, 3.0)
            if i >= 2:
                continue
            plus = QColor(ink)
            plus.setAlphaF(0.8 if hovered else 0.4)
            pen = QPen(plus, 1.3)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            c, arm = bar.center(), 2.8
            painter.drawLine(QPointF(c.x() - arm, c.y()), QPointF(c.x() + arm, c.y()))
            painter.drawLine(QPointF(c.x(), c.y() - arm), QPointF(c.x(), c.y() + arm))
        painter.restore()

    # ── The line after a closing table ───────────────────────────────
    #
    # Qt tucks an empty last block that follows a table into the table's
    # bottom-right corner, so the caret on it blinks there. While the caret is
    # on it, it is laid out as a line under the table instead.

    def _table_tail_for_caret(self) -> QRectF | None:
        if not self.is_editing() or self._math_editor is not None:
            return None
        doc = cast(QTextDocument, self.document())
        block = self.textCursor().block()
        if block.length() != 1 or block.next().isValid() or block.position() == 0:
            return None
        before = QTextCursor(doc)
        before.setPosition(block.position() - 1)
        if before.currentTable() is None or block.layout() is None:
            return None
        margin = doc.documentMargin()
        height = (
            block.layout().boundingRect().height()
            or QFontMetricsF(doc.defaultFont()).height()
        )
        top = doc.size().height() - margin
        return QRectF(margin, top, max(1.0, doc.textWidth() - 2 * margin), height)

    def _place_table_tail(self) -> None:
        """Lay the caret's empty line out under the table; see _table_tail_for_caret."""
        tail = self._table_tail
        block = cast(QTextDocument, self.document()).lastBlock()
        if tail is not None and block.length() == 1:
            layout = block.layout()
            if layout is not None and layout.position() != tail.topLeft():
                layout.setPosition(tail.topLeft())

    _CELL_GLOW = 4.0  # how far the halo reaches past the cell's lines
    _CELL_GLOW_HOLD_MS = 500
    _CELL_GLOW_FADE_MS = 500

    def _sync_table_cell(self) -> None:
        key = rect = None
        if self.is_editing() and self._math_editor is None:
            cursor = self.textCursor()
            table = cursor.currentTable()
            cell = None if table is None else table.cellAt(cursor)
            if cell is not None and cell.isValid():
                key = (table.firstPosition(), cell.row(), cell.column())
                rect = text_commands.table_cell_rect(table, cell)
        if key != self._table_cell_key:
            self._table_cell_key = key
            if key is None or not get_pref("table_cell_glow"):
                self._set_table_cell(None)
                return
            self._cell_glow = 1.0
            self._start_cell_glow_hold()
        if self._cell_glow > 0.0:
            # Same cell, but it may have grown under the typing.
            self._set_table_cell(rect)

    def _set_table_cell(self, rect: QRectF | None) -> None:
        old = self._table_cell
        if rect == old:
            return
        if rect is None:
            self._cell_glow = 0.0
            if self._cell_glow_hold is not None:
                self._cell_glow_hold.stop()
            if self._cell_glow_fade is not None:
                self._cell_glow_fade.stop()
        if (rect is None) != (old is None):
            self.prepareGeometryChange()  # boundingRect makes room for the halo
        self._table_cell = rect
        for r in (old, rect):
            if r is not None:
                self._update_table_cell(r)

    def _update_table_cell(self, rect: QRectF | None = None) -> None:
        rect = rect or self._table_cell
        if rect is not None:
            g = self._CELL_GLOW + 1.0
            self.update(rect.adjusted(-g, -g, g, g))

    def _start_cell_glow_hold(self) -> None:
        if self._cell_glow_fade is not None:
            self._cell_glow_fade.stop()
        if self._cell_glow_hold is None:
            self._cell_glow_hold = QTimer(self)
            self._cell_glow_hold.setSingleShot(True)
            self._cell_glow_hold.timeout.connect(self._fade_cell_glow)
        self._cell_glow_hold.start(self._CELL_GLOW_HOLD_MS)
        self._update_table_cell()

    def _fade_cell_glow(self) -> None:
        if self._cell_glow_fade is None:
            anim = QVariantAnimation(self)
            anim.setStartValue(1.0)
            anim.setEndValue(0.0)
            anim.setEasingCurve(QEasingCurve.Type.InOutCubic)
            motion.timed(anim, self._CELL_GLOW_FADE_MS)
            anim.valueChanged.connect(self._on_cell_glow_value)
            anim.finished.connect(self._end_cell_glow)
            self._cell_glow_fade = anim
        self._cell_glow_fade.start()

    def _end_cell_glow(self) -> None:
        self._set_table_cell(None)

    def setTextCursor(self, cursor: QTextCursor) -> None:
        super().setTextCursor(cursor)
        # Tab between cells moves the caret here, with no key release after.
        self._sync_table_cell()

    def _on_cell_glow_value(self, value) -> None:
        self._cell_glow = float(value)
        self._update_table_cell()

    def _paint_table_cell(self, painter: QPainter, *, under_text: bool) -> None:
        rect = self._table_cell
        glow = self._cell_glow
        if rect is None or glow <= 0.0:
            return
        accent = QColor(accent_color("border"))
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if under_text:
            accent.setAlphaF(0.07 * glow)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(accent)
            painter.drawRect(rect)
        else:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            # Widest and faintest first: the strokes stack into a soft falloff.
            for width, alpha in ((self._CELL_GLOW * 2, 0.07), (self._CELL_GLOW, 0.12)):
                accent.setAlphaF(alpha * glow)
                painter.setPen(QPen(accent, width))
                painter.drawRoundedRect(rect, 2.0, 2.0)
            accent.setAlphaF(0.8 * glow)
            line = QPen(accent, 1.4)
            line.setCosmetic(True)
            painter.setPen(line)
            painter.drawRoundedRect(rect, 2.0, 2.0)
        painter.restore()

    def _add_table_actions(self, menu: QMenu) -> None:
        """The row, column and table commands for the caret's table."""
        found = text_commands.table_at_caret(self)
        if found is None:
            return
        table = found[1]
        entries = (
            ("Insert Row Above", text_commands.add_table_row_above, True),
            ("Insert Row Below", text_commands.add_table_row, True),
            None,
            ("Insert Column Left", text_commands.add_table_column_left, True),
            ("Insert Column Right", text_commands.add_table_column, True),
            None,
            ("Delete Row", text_commands.remove_table_row, table.rows() > 1),
            ("Delete Column", text_commands.remove_table_column, table.columns() > 1),
            ("Delete Table", text_commands.delete_table, True),
        )
        data = table_series.plot_data(
            [[_cell_text(table.cellAt(r, c)) for c in range(table.columns())]
             for r in range(table.rows())]
        )
        canvas = canvas_of(self)
        if data is not None and canvas is not None:
            menu.addAction("Plot Table").triggered.connect(
                lambda _checked=False: canvas.plot_table_requested.emit(data)
            )
            menu.addSeparator()
        for entry in entries:
            if entry is None:
                menu.addSeparator()
                continue
            text, change, enabled = entry
            action = menu.addAction(text)
            action.setEnabled(enabled)
            action.triggered.connect(
                lambda checked=False, c=change, t=text: self._change_table(c, t)
            )

    def _change_table(self, change: Callable, label: str) -> None:
        canvas = canvas_of(self)
        if canvas is not None and canvas.edit_table(
            change, label=label.capitalize(), item=self
        ):
            self._sync_table_handle()

    # ── Column resizing ──────────────────────────────────────────────
    _COLUMN_GRAB_PX = 4.0  # either side of a line, on screen
    _MIN_COLUMN = 24.0

    def _view_scale(self) -> float:
        scene = self.scene()
        views = scene.views() if scene is not None else []
        if not views:
            return 1.0
        t = views[0].transform()
        return max(1e-6, (t.m11() ** 2 + t.m12() ** 2) ** 0.5)

    def _column_line_at(self, pos: QPointF) -> tuple[QTextTable, int] | None:
        """The table, and which of its inner column lines, is under *pos*."""
        if not self.is_editing() or self._math_editor is not None:
            return None
        doc = cast(QTextDocument, self.document())
        layout = doc.documentLayout()
        hit = layout.hitTest(pos, Qt.HitTestAccuracy.FuzzyHit)
        if hit < 0:
            return None
        cursor = QTextCursor(doc)
        cursor.setPosition(hit)
        table = cursor.currentTable()
        if table is None or table.columns() < 2:
            return None
        frame = layout.frameBoundingRect(table)
        if not frame.top() <= pos.y() <= frame.bottom():
            return None
        reach = self._COLUMN_GRAB_PX / self._view_scale()
        edges = text_commands.table_column_edges(table)
        for line in range(1, len(edges) - 1):
            if abs(pos.x() - edges[line]) <= reach:
                return table, line
        return None

    def _drag_column_line(self, x: float) -> None:
        assert self._column_drag is not None
        table, line, edges = self._column_drag
        edges = list(edges)
        low = edges[line - 1] + self._MIN_COLUMN
        high = edges[line + 1] - self._MIN_COLUMN
        edges[line] = min(max(x, low), high)
        text_commands.set_table_column_edges(table, edges)

    def chrome_cursor(self, pos: QPointF) -> Qt.CursorShape | None:
        """The cursor the table controls want at *pos*, if they want one."""
        if self._column_drag is not None or self._column_line_at(pos) is not None:
            return Qt.CursorShape.SplitHCursor
        if self.chrome_at(pos) >= 0:
            return Qt.CursorShape.PointingHandCursor
        return None

    def _paint_table_handle(self, painter: QPainter) -> None:
        rect = self._table_handle
        if rect is None:
            return
        ink = QColor("#e8e5dc") if self._dark else QColor("#3d3929")
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        if self._table_btn_pressed or self._table_btn_hovered:
            wash = QColor(ink)
            wash.setAlphaF(0.18 if self._table_btn_pressed else 0.10)
            painter.setBrush(wash)
            painter.drawRoundedRect(rect, 3.0, 3.0)
        dot = QColor(ink)
        dot.setAlphaF(0.75 if self._table_btn_hovered else 0.5)
        painter.setBrush(dot)
        center = rect.center()
        for dx in (-2.0, 2.0):
            for dy in (-4.0, 0.0, 4.0):
                painter.drawEllipse(QPointF(center.x() + dx, center.y() + dy), 1.1, 1.1)
        painter.restore()

    def _checkbox_block_at(self, pos: QPointF) -> QTextBlock | None:
        """The checklist block whose leading ☐/☑ glyph sits under *pos*."""
        doc = cast(QTextDocument, self.document())
        layout = doc.documentLayout()
        if layout is None:
            return None
        hit = layout.hitTest(pos, Qt.HitTestAccuracy.ExactHit)
        if hit < 0:
            return None
        block = doc.findBlock(hit)
        if not block.isValid() or block.text()[:1] not in _CHECKBOX_TOGGLE:
            return None
        block_layout = block.layout()
        if block_layout is None:
            return None
        line = block_layout.lineForTextPosition(0)
        if not line.isValid():
            return None
        origin = layout.blockBoundingRect(block).topLeft()
        left, _ = line.cursorToX(0)
        right, _ = line.cursorToX(1)
        glyph = QRectF(
            origin.x() + left,
            origin.y() + line.y(),
            right - left,
            line.height(),
        ).adjusted(-_CHECKBOX_HIT_PAD, 0.0, _CHECKBOX_HIT_PAD, 0.0)
        return block if glyph.contains(pos) else None

    def _toggle_checkbox_block(self, block: QTextBlock) -> None:
        editing = self.is_editing()
        if editing:
            self.close_typing_run()
        else:
            self.sync_to_model()
        html_before = self.text_box.html

        cursor = QTextCursor(cast(QTextDocument, self.document()))
        cursor.setPosition(block.position())
        cursor.setPosition(
            block.position() + 1, QTextCursor.MoveMode.KeepAnchor
        )
        cursor.insertText(_CHECKBOX_TOGGLE[block.text()[0]])
        self.sync_to_model()

        if editing:
            self.close_typing_run()
            return
        canvas = canvas_of(self)
        if canvas is not None:
            canvas.push_text_html_change(self, html_before, text="Toggle checkbox")

    def _hover_link(self, link: text_links.Link | None) -> None:
        """Light the chip under the pointer, and say which page it is."""
        if link == self._hovered_link:
            return
        self._hovered_link = link
        repaint_cached(self)
        canvas = canvas_of(self)
        if canvas is None:
            return
        doc = cast(QTextDocument, self.document())
        chips = text_decor.link_rects(doc, link) if link is not None else []
        if link is None or not chips:
            canvas.link_hovered.emit("", QRectF())
        else:
            canvas.link_hovered.emit(link.uid, self.mapRectToScene(chips[0]))

    def hoverMoveEvent(self, event) -> None:
        super().hoverMoveEvent(event)
        self._hover_link(text_links.link_under(self, event.pos()))
        self._sync_table_hover(event.pos())
        rect = self._table_handle
        chrome = self.chrome_cursor(event.pos())
        if chrome == Qt.CursorShape.SplitHCursor:
            self.setCursor(chrome)
        elif self._grid_bar_hovered >= 0:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        elif rect is not None and rect.contains(event.pos()):
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            if not self._table_btn_hovered:
                self._table_btn_hovered = True
                self.update(rect)
        else:
            is_hovering_link = self._checkbox_block_at(event.pos()) is not None
            if not is_hovering_link and not self.is_editing():
                hit_pos = self.document().documentLayout().hitTest(event.pos(), Qt.HitTestAccuracy.ExactHit)
                if self._get_link_or_tag_at_pos(hit_pos) is not None:
                    is_hovering_link = True

            if is_hovering_link:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self.unsetCursor()
                
            if self._table_btn_hovered:
                self._table_btn_hovered = False
                if rect is not None:
                    self.update(rect)

    def hoverLeaveEvent(self, event) -> None:
        super().hoverLeaveEvent(event)
        self.unsetCursor()
        self._hover_link(None)
        self._sync_table_hover(None)
        if self._table_btn_hovered:
            self._table_btn_hovered = False
            if self._table_handle is not None:
                self.update(self._table_handle)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            ghost = self._calc_ghost
            if ghost is not None and ghost.rect.contains(event.pos()):
                self._accept_calc_ghost()
                self._refresh_ghosts()
                event.accept()
                return
            if self._fill_ghost is not None and self._fill_ghost.hit(event.pos()):
                self._accept_fill_ghost()
                self._refresh_ghosts()
                event.accept()
                return
            grab = self._column_line_at(event.pos())
            if grab is not None:
                self.close_typing_run()
                table, line = grab
                self._column_drag = (
                    table, line, text_commands.table_column_edges(table)
                )
                event.accept()
                return

            block = self._checkbox_block_at(event.pos())
            if block is not None:
                self._toggle_checkbox_block(block)
                event.accept()
                return

            if self._begin_math_drag(event.pos()):
                event.accept()
                return

            if not self.is_editing():
                hit_pos = self.document().documentLayout().hitTest(event.pos(), Qt.HitTestAccuracy.ExactHit)
                target = self._get_link_or_tag_at_pos(hit_pos)
                if target is not None:
                    nav_type, name = target
                    canvas = canvas_of(self)
                    if canvas is not None:
                        canvas.request_navigation(nav_type, name)
                    event.accept()
                    return

        super().mousePressEvent(event)

    def _on_table_menu_hidden(self) -> None:
        self._table_btn_pressed = False
        if self._table_handle is not None:
            self.update(self._table_handle)

    def mouseMoveEvent(self, event) -> None:
        if self._column_drag is not None:
            self._drag_column_line(event.pos().x())
            event.accept()
            return
        if self._math_dragging:
            target = self._math_local_point(event.pos())
            editor = self._math_editor
            if editor is not None and target is not None:
                box, x, y = target
                editor.extend_to_point(box, x, y)
                event.accept()
                return
            self._math_dragging = False
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._column_drag is not None:
            self._drag_column_line(event.pos().x())
            self._column_drag = None
            self.sync_to_model()
            canvas = canvas_of(self)
            if canvas is not None:
                canvas.checkpoint_text_edit(self, label="Resize column")
            event.accept()
            return
        self._math_dragging = False
        if self._table_btn_pressed:
            self._table_btn_pressed = False
            if self._table_handle is not None:
                self.update(self._table_handle)
        super().mouseReleaseEvent(event)
        if self.is_editing() and self._math_editor is None:
            text_links.keep_caret_out(self)
        self._notify_format_change()
        self.sync_to_model()
        self._refresh_ghosts()

    def keyReleaseEvent(self, event) -> None:
        super().keyReleaseEvent(event)
        self._notify_format_change()

    def _shown_char_format(self) -> QTextCharFormat:
        """The style the toolbar shows, and so the one a shortcut toggles."""
        cursor = self.textCursor()
        if not cursor.hasSelection():
            return cursor.charFormat()
        # charFormat() reports the char *before* position(), which for a
        # backwards selection sits outside it — probe the first selected char.
        probe = QTextCursor(cursor)
        probe.setPosition(cursor.selectionStart() + 1)
        return probe.charFormat()

    def _notify_format_change(self) -> None:
        # Every caret move ends up here (key and mouse release), so the table
        # handle follows the caret from here too.
        self._sync_table_handle()
        if not self.is_editing():
            return
        fmt = self._shown_char_format()
        bold = fmt.fontWeight() == 700
        italic = fmt.fontItalic()
        underline = fmt.fontUnderline()
        if fmt.hasProperty(QTextFormat.Property.ForegroundBrush):
            color = fmt.foreground().color().name()
        else:
            color = text_commands.THEME_INK
        canvas = canvas_of(self)
        if canvas is not None:
            canvas.notify_text_format(bold, italic, underline)
            canvas.notify_text_color(color)

    def setTextWidth(self, width: float) -> None:  # type: ignore[override]
        super().setTextWidth(width)
        if self._grid_bars is not None:
            self._sync_table_handle()  # the table or matrix has moved
        # A width someone set is an edit; an auto-width box re-measuring itself
        # (on every load) is not. sync_to_model leaves width out of its compare.
        if width != self.text_box.width and not self.text_box.auto_width:
            self.text_box.modified_at = time.time()
        self.text_box.width = width
        if self._transform_preview:
            # A resize drag calls this every frame; syncing there costs a
            # toHtml() and an equation rescan per frame, and the page clamp
            # inside it would shove the box out from under the pointer. The
            # release path (clamp_selection_items_to_page_bounds) syncs once.
            return
        self.sync_to_model()

    def begin_transform_preview(self) -> None:
        """Enter a selection resize/rotate drag, as StrokeItem does.

        DeviceCoordinateCache keys its pixmap on the device transform, so a drag
        that changes the transform every frame re-renders the whole box every
        frame — glyph rasterisation included — which is what makes a rotating or
        resizing box flicker.
        """
        self._transform_preview = True
        self.setCacheMode(QGraphicsItem.CacheMode.NoCache)

    def end_transform_preview(self) -> None:
        self._transform_preview = False
        if not self.is_editing():
            self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)

    def set_overlay_outlined(self, outlined: bool) -> None:
        """Tell the box the selection overlay is drawing an outline around it.

        Both were drawing one — the overlay's dashed rect on the text edge and
        ours two pixels outside it, which reads as a doubled border rather than
        as one selection. Ours stands down while the overlay is up, and comes
        back if it goes away with the box still selected (switching to the text
        tool leaves exactly that state).
        """
        if self._overlay_outlined == outlined:
            return
        self._overlay_outlined = outlined
        self.update()

    def content_rect(self) -> QRectF:
        """The text's own rect, without the indicator padding boundingRect adds.

        A resize has to be measured against this: the padding is a fixed number
        of units that the text width doesn't scale with, so anchoring a drag to
        the padded edge slides the opposite edge by the pad as the box grows.
        """
        return QGraphicsTextItem.boundingRect(self)

    # ── Auto-width ───────────────────────────────────────────────────
    #
    # A fresh box widens to fit what is typed rather than wrapping at a fixed
    # width, up to _AUTO_MAX_WIDTH (or the page edge, whichever comes first);
    # past that it wraps and grows downwards as before. Dragging a side handle
    # clears text_box.auto_width, so a width the user picked is never touched.
    _AUTO_MIN_WIDTH = 60.0
    _AUTO_MAX_WIDTH = 520.0
    # Measuring an unwrapped layout is only cheap on a short document.
    _AUTO_MAX_BLOCKS = 40

    def _auto_width_cap(self) -> float:
        """How wide this box may grow: the cap, or the page edge if nearer."""
        cap = self._AUTO_MAX_WIDTH
        # An offset box measures its own edge against the page along a rotated
        # axis, which this simple subtraction can't express; leave it to the cap.
        if abs(self.rotation()) > 0.01 or parent_item(self) is not None:
            return cap
        canvas = canvas_of(self)
        bounds = canvas.page_bounds_rect() if canvas is not None else None
        if bounds is not None:
            # Less the pad, or growing to the edge would leave the page
            # clamp with a nudge to make.
            cap = min(cap, bounds.right() - self.scenePos().x() - self._INDICATOR_PAD)
        return max(self._AUTO_MIN_WIDTH, cap)

    def _auto_fit_width(self) -> None:
        if not self.text_box.auto_width or self._transform_preview:
            return
        if self._auto_fitting:
            return
        self._auto_fitting = True
        try:
            self._auto_fit_width_inner()
        finally:
            self._auto_fitting = False

    def _auto_fit_width_inner(self) -> None:
        doc = cast(QTextDocument, self.document())
        # Only a table: Qt's html import gives every <img> an empty frame too.
        if any(isinstance(f, QTextTable) for f in doc.rootFrame().childFrames()):
            # A table fills whatever width it is given, so the width the text
            # before it needed would crush it to a letter a line: it gets the
            # cap, and keeps it.
            self.text_box.auto_width = False
            self.setTextWidth(max(doc.textWidth(), self._auto_width_cap()))
            return
        if doc.blockCount() > self._AUTO_MAX_BLOCKS:
            # Long text: stop auto-fitting.
            self.text_box.auto_width = False
            return

        cap = self._auto_width_cap()
        current = doc.textWidth()

        # The unwrapped measurement below costs a whole extra layout, which is
        # worth skipping once the box is pinned at its cap and the text is only
        # getting longer: the natural width can only be growing, so the answer
        # is the cap either way. Anything that isn't pure growth — a deletion, a
        # replacement, a format change, a cap that moved — re-measures.
        chars = doc.characterCount()
        grew = chars > self._auto_last_chars or self._auto_widened
        self._auto_last_chars = chars
        self._auto_widened = False
        if self._auto_at_cap and grew and abs(current - cap) < 0.5:
            return

        # idealWidth() reports the widest laid-out line, which under a set
        # textWidth is the wrapped width; drop the wrap to read the real one.
        # Quietly: the box would otherwise hear of a width it never takes, and
        # repaint itself whole for it, on every keystroke.
        layout = doc.documentLayout()
        was_blocked = layout.blockSignals(True)
        try:
            doc.setTextWidth(-1)
            # A checklist's progress bar goes after its title, which is often
            # the shortest line: leave it the room.
            natural = max(
                doc.idealWidth(), text_decor.progress_reach(doc), text_decor.lone_link_reach(doc)
            )
            doc.setTextWidth(current)
        finally:
            layout.blockSignals(was_blocked)
        target = max(self._AUTO_MIN_WIDTH, min(natural + 1.0, cap))
        self._auto_at_cap = natural + 1.0 >= cap
        if abs(target - current) < 0.5:
            return
        before = self._block_marks(doc)
        # Deliberately not self.setTextWidth(): that syncs the model, and a
        # toHtml() per keystroke is exactly what _sync_timer exists to avoid.
        # The same contentsChanged that got us here already armed that timer.
        self._reflowing = True
        try:
            QGraphicsTextItem.setTextWidth(self, target)
        finally:
            self._reflowing = False
        self.text_box.width = target
        self._note_reflow(doc, before, max(current, target))

    @staticmethod
    def _block_marks(doc: QTextDocument) -> list[tuple]:
        layout = doc.documentLayout()
        marks = []
        block = doc.begin()
        while block.isValid():
            rect = layout.blockBoundingRect(block)
            lines = block.layout().lineCount() if block.layout() else 0
            align = block.blockFormat().alignment() & Qt.AlignmentFlag.AlignHorizontal_Mask
            still = lines <= 1 and align in (
                Qt.AlignmentFlag(0), Qt.AlignmentFlag.AlignLeft, Qt.AlignmentFlag.AlignLeading
            )
            marks.append((rect.top(), rect.height(), still))
            block = block.next()
        return marks

    def _note_reflow(self, doc: QTextDocument, before: list[tuple], width: float) -> None:
        """Repaint only the lines a width change moved.

        Qt relays out and repaints the whole document for a new width, but a
        left-aligned line that fits either way lands exactly where it was —
        and that is every line of a box auto-fitting around its longest one.
        """
        after = self._block_marks(doc)
        if len(after) != len(before):
            self.update()
            return
        moved = QRectF()
        for (top, height, still), now in zip(before, after):
            if not (still and now[2] and (top, height) == now[:2]):
                bottom = max(top + height, now[0] + now[1])
                moved |= QRectF(0.0, min(top, now[0]), width, bottom - min(top, now[0]))
        if not moved.isNull():
            self.update(moved)

    # Padding reserved around the text so the active-state indicator (drawn in
    # paint) has room without ever painting outside boundingRect. Kept constant
    # so the geometry doesn't change on selection (no prepareGeometryChange).
    _INDICATOR_PAD = 3.0

    def text_bounds(self) -> QRectF:
        """boundingRect without the table handle: the text and its outline pad."""
        pad = self._INDICATOR_PAD
        return super().boundingRect().adjusted(-pad, -pad, pad, pad)

    def boundingRect(self) -> QRectF:
        rect = self.text_bounds()
        if self._table_handle is not None:
            reach = self._TABLE_HANDLE_GAP + self._TABLE_HANDLE_W
            rect.setLeft(min(rect.left(), -reach))
        if self._table_cell is not None:
            g = self._CELL_GLOW + 1.0
            rect.adjust(-g, -g, g, g)
        for extra in self._grid_chrome_rects():
            rect = rect.united(extra.adjusted(-1.0, -1.0, 1.0, 1.0))
        for ghost in self._ghost_rects():
            rect = rect.united(ghost)
        return rect

    def _grid_chrome_rects(self) -> list[QRectF]:
        rects = [] if self._grid_bars is None else list(self._grid_bars)
        if self._table_tail is not None:
            pad = self._INDICATOR_PAD + cast(QTextDocument, self.document()).documentMargin()
            rects.append(self._table_tail.adjusted(0.0, 0.0, 0.0, pad))
        return rects

    def _ghost_rects(self) -> list[QRectF]:
        rects = [] if self._calc_ghost is None else [self._calc_ghost.rect]
        if self._fill_ghost is not None:
            rects.extend(self._fill_ghost.rects)
        return rects

    # QGraphicsTextItem hit-tests against its own text rect, not boundingRect,
    # so without these the handle is painted but no click or hover finds it.
    def shape(self) -> QPainterPath:
        path = super().shape()
        for extra in (self._table_handle, *self._grid_chrome_rects(), *self._ghost_rects()):
            if extra is not None:
                path.addRect(extra)
        return path

    def contains(self, point: QPointF) -> bool:
        return super().contains(point) or any(
            extra is not None and extra.contains(point)
            for extra in (self._table_handle, *self._grid_chrome_rects(), *self._ghost_rects())
        )

    def placement_rect(self) -> QRectF:
        """The scene rect kept on the page: the box, not the table handle."""
        return self.mapRectToScene(self.text_bounds())

    def draws_own_outline(self) -> bool:
        """Whether this box marks its own bounds, rather than the overlay doing it.

        Editing always does — there is no overlay then, and the caret needs the
        edit region shown. Selection only does when no overlay has claimed it.
        """
        return self.is_editing() or (
            self.isSelected() and not self._overlay_outlined
        )

    def _paint_active_indicator(self, painter: QPainter) -> None:
        """Draw a subtle rounded outline around the box so its bounds are
        visible while it's being edited or is selected."""
        inner = QGraphicsTextItem.boundingRect(self)
        if self._table_tail is not None:
            margin = cast(QTextDocument, self.document()).documentMargin()
            inner.setBottom(max(inner.bottom(), self._table_tail.bottom() + margin))
        rect = inner.adjusted(-2.0, -2.0, 2.0, 2.0)

        color = QColor(150, 145, 134, 120) if self._dark else QColor(150, 140, 122, 130)
        pen = QPen(color, 1.0)
        pen.setCosmetic(True)  # stays a hairline at any zoom level
        if not self.is_editing():
            pen.setStyle(Qt.PenStyle.DashLine)

        painter.save()
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect, 4.0, 4.0)
        painter.restore()

    # ── Calculation answers ──────────────────────────────────────────
    def _calc_line(self) -> tuple[str, int] | None:
        """The calculation at the caret, and the position its answer follows.

        In text that is the caret's line up to the caret, equations written
        out as LaTeX; inside an equation, the whole formula. Only at the very
        end of a line, so an answer never sits on top of what follows it.
        """
        doc = cast(QTextDocument, self.document())
        editor = self._math_editor
        if editor is not None:
            pos = self._math_edit_pos
            if (
                pos is None
                or editor.command_active
                or editor.has_selection
                or editor.cursor_row is not editor.root
                or editor.cursor_index != len(editor.root.children)
            ):
                return None
            block = doc.findBlock(pos)
            if block.text()[pos + 1 - block.position() :].strip():
                return None
            return editor.root.to_latex(), pos + 1
        cursor = self.textCursor()
        if cursor.hasSelection():
            return None
        block = cursor.block()
        rel = cursor.positionInBlock()
        text = block.text()
        if text[rel:].strip() or not text[:rel].rstrip().endswith("="):
            return None
        chars = list(text[:rel])
        if "\ufffc" in text[:rel]:
            start = block.position()
            for eqid, pos, _fmt in iter_equations(doc):
                model = self._equations.get(eqid)
                if model is not None and start <= pos < start + rel:
                    chars[pos - start] = "{" + model.to_latex() + "}"
        return "".join(chars), cursor.position()

    def _ghost_at(
        self, text: str, pos: int, *, gap: bool = False, aligned: bool = False
    ) -> tuple[QPointF, QRectF, QFont] | None:
        """Where *text* drawn faint at document position *pos* would sit.

        *gap* leaves half a space first (after an equation); *aligned* follows
        the block's alignment, for text standing in for a cell's content.
        """
        doc = cast(QTextDocument, self.document())
        block = doc.findBlock(pos)
        layout = block.layout()
        rel = pos - block.position()
        line = layout.lineForTextPosition(rel) if layout is not None else None
        if line is None or not line.isValid():
            return None
        x = line.cursorToX(rel)
        x = float(x[0] if isinstance(x, (tuple, list)) else x)
        top = doc.documentLayout().blockBoundingRect(block).topLeft()
        cursor = QTextCursor(doc)
        cursor.setPosition(pos)
        font = typing_format(cursor.charFormat()).font().resolve(doc.defaultFont())
        metrics = text_dpi.metrics(font)
        width = metrics.horizontalAdvance(text)
        if gap:
            x += metrics.horizontalAdvance(" ") * 0.5
        if aligned:
            align = block.blockFormat().alignment()
            if align & Qt.AlignmentFlag.AlignHCenter:
                x -= width / 2
            elif align & Qt.AlignmentFlag.AlignRight:
                x -= width
        origin = QPointF(top.x() + x, top.y() + line.y() + line.ascent())
        rect = QRectF(
            origin.x(), origin.y() - metrics.ascent(), width, metrics.height()
        ).adjusted(-1.0, -1.0, 1.0, 1.0)
        return origin, rect, font

    def _ghost_for(self, answer: calc.Answer, pos: int) -> _Ghost | None:
        placed = self._ghost_at(answer.text, pos, gap=self._math_editor is not None)
        return None if placed is None else _Ghost(answer, *placed)

    def _refresh_ghosts(self) -> None:
        self._refresh_calc_ghost()
        self._refresh_fill_ghost()

    def _set_ghost(self, attr: str, ghost, rects) -> None:
        """Swap in *ghost*, announcing the geometry if either spills out."""
        old = getattr(self, attr)
        if ghost == old:
            return
        old_rects = [] if old is None else rects(old)
        new_rects = [] if ghost is None else rects(ghost)
        bounds = self.text_bounds()
        if any(not bounds.contains(r) for r in (*old_rects, *new_rects)):
            self.prepareGeometryChange()
        setattr(self, attr, ghost)
        for rect in (*old_rects, *new_rects):
            self.update(rect)

    def _refresh_calc_ghost(self) -> None:
        """Show the answer to a calculation the caret has just ended with "="."""
        ghost = None
        found = self._calc_line() if self.is_editing() else None
        if found is not None:
            answer = calc.answer(found[0])
            if answer is not None:
                ghost = self._ghost_for(answer, found[1])
        self._set_ghost("_calc_ghost", ghost, lambda g: [g.rect])

    def _accept_calc_ghost(self) -> None:
        ghost = self._calc_ghost
        if ghost is None:
            return
        feature_use.mark("calculations")
        editor = self._math_editor
        if editor is not None:
            editor.insert_nodes(from_latex(ghost.answer.latex).children)
            return
        self.close_typing_run()
        cursor = self.textCursor()
        cursor.insertText(ghost.answer.text, typing_format(cursor.charFormat()))
        self.setTextCursor(cursor)

    # ── Table runs ───────────────────────────────────────────────────
    def _fill_line(self) -> tuple[list[tuple[int, int]], list[str]] | None:
        """The empty cells after the caret's run, and what would go in them.

        Only with the caret at the end of a filled cell and nothing but empty
        cells after it, along its row or else its column: a run that stops
        short of the edge is someone's data, not a sequence left unfinished.
        """
        if not self.is_editing() or self._math_editor is not None:
            return None
        cursor = self.textCursor()
        table = cursor.currentTable()
        if table is None or cursor.hasSelection():
            return None
        cell = table.cellAt(cursor)
        if not cell.isValid() or cursor.position() != cell.lastCursorPosition().position():
            return None
        row, column = cell.row(), cell.column()
        lines = (
            [(row, c) for c in range(table.columns())],
            [(r, column) for r in range(table.rows())],
        )
        for line in lines:
            texts = []
            for r, c in line:
                each = table.cellAt(r, c)
                if (each.row(), each.column()) != (r, c) or each.rowSpan() * each.columnSpan() > 1:
                    break
                texts.append(_cell_text(each))
            else:
                at = line.index((row, column))
                after = texts[at + 1 :]
                if after and not any(text.strip() for text in after):
                    filled = table_series.continue_run(texts[: at + 1], len(after))
                    if filled:
                        return line[at + 1 : at + 1 + len(filled)], filled
        return None

    def _refresh_fill_ghost(self) -> None:
        ghost = None
        found = self._fill_line()
        if found is not None:
            table = self.textCursor().currentTable()
            placed = [
                self._ghost_at(
                    text, table.cellAt(r, c).firstCursorPosition().position(), aligned=True
                )
                for (r, c), text in zip(*found)
            ]
            if all(placed):
                ghost = _FillGhost(
                    tuple(found[0]),
                    tuple(found[1]),
                    tuple(p[0] for p in placed),
                    tuple(p[1] for p in placed),
                    placed[0][2],
                )
        self._set_ghost("_fill_ghost", ghost, lambda g: list(g.rects))

    def _accept_fill_ghost(self) -> None:
        ghost = self._fill_ghost
        if ghost is None:
            return
        feature_use.mark("table_numbers")

        def fill(item: TextBoxItem, found: text_commands.TableAtCaret) -> bool:
            cursor, table = found
            fmt = typing_format(cursor.charFormat())
            cursor.beginEditBlock()
            for (r, c), text in zip(ghost.cells, ghost.texts):
                cursor.setPosition(table.cellAt(r, c).firstCursorPosition().position())
                cursor.insertText(text, fmt)
            cursor.endEditBlock()
            item.setTextCursor(table.cellAt(*ghost.cells[-1]).lastCursorPosition())
            return True

        canvas = canvas_of(self)
        if canvas is not None:
            canvas.edit_table(fill, label="Fill cells", item=self)
            return
        found = text_commands.table_at_caret(self)
        if found is not None:
            fill(self, found)

    def _paint_ghost_text(
        self, painter: QPainter, text: str, origin: QPointF, font: QFont
    ) -> None:
        color = QColor(self.defaultTextColor())
        color.setAlphaF(_CALC_GHOST_ALPHA)
        # Laid out like the document's own text: drawText would size the
        # points for the device painted on, and the render buffer's isn't the
        # screen the document measured against.
        layout = QTextLayout(text, font, text_dpi.layout_device())
        layout.beginLayout()
        line = layout.createLine()
        layout.endLayout()
        painter.save()
        painter.setPen(color)
        layout.draw(painter, QPointF(origin.x(), origin.y() - line.ascent()))
        painter.restore()

    def _paint_ghosts(self, painter: QPainter) -> None:
        ghost = self._calc_ghost
        if ghost is not None:
            self._paint_ghost_text(painter, ghost.answer.text, ghost.origin, ghost.font)
        fill = self._fill_ghost
        if fill is not None:
            for text, origin in zip(fill.texts, fill.origins):
                self._paint_ghost_text(painter, text, origin, fill.font)

    # ── Search match highlight ───────────────────────────────────────
    def search_match_rect(self, start: int, length: int) -> QRectF | None:
        """Item-space rect for the text run [start, start+length), or None.

        Single-line only (search terms are short); a wrapped match is clamped
        to the end of its first line.
        """
        doc = cast(QTextDocument, self.document())
        if start < 0 or length <= 0 or start >= doc.characterCount():
            return None
        block = doc.findBlock(start)
        layout = block.layout()
        if layout is None:
            return None
        rel = start - block.position()
        line = layout.lineForTextPosition(rel)
        if not line.isValid():
            return None
        end_rel = min(rel + length, line.textStart() + line.textLength())
        block_rect = doc.documentLayout().blockBoundingRect(block)
        x0 = block_rect.left() + line.cursorToX(rel)[0]
        x1 = block_rect.left() + line.cursorToX(end_rel)[0]
        top = block_rect.top() + line.y()
        return QRectF(x0, top, max(2.0, x1 - x0), line.height())

    def text_span_bounds(self, start: int, end: int) -> tuple[float, float] | None:
        """Item-space top and bottom of the lines holding [start, end).

        Vertical only. What marks a run of text out in the margin is which
        lines it occupies; a bar stopping partway down because that is where
        the last word ends would read as a ragged edge rather than a span.
        """
        doc = cast(QTextDocument, self.document())
        last = doc.characterCount() - 1
        if last <= 0 or start < 0 or start > last or end <= start:
            return None
        first = self._line_band(start)
        # end is exclusive: the line *at* it belongs to the block after a run
        # that finishes with a paragraph break.
        final = self._line_band(min(end - 1, last))
        if first is None or final is None:
            return None
        return min(first[0], final[0]), max(first[1], final[1])

    def _line_band(self, pos: int) -> tuple[float, float] | None:
        """(top, bottom) of the laid-out line document position *pos* sits on."""
        doc = cast(QTextDocument, self.document())
        block = doc.findBlock(pos)
        if not block.isValid():
            return None
        layout = block.layout()
        if layout is None:
            return None
        line = layout.lineForTextPosition(pos - block.position())
        if not line.isValid():
            return None
        top = doc.documentLayout().blockBoundingRect(block).top() + line.y()
        return top, top + line.height()

    def flash_search_match(self, start: int, length: int) -> None:
        """Briefly highlight a match so the eye can find it after navigation."""
        if self._search_flash_anim is not None:
            self._search_flash_anim.stop()
        # The flash repaints every animation tick; suspend the device cache so
        # each tick doesn't re-render the whole box pixmap.
        self.setCacheMode(QGraphicsItem.CacheMode.NoCache)
        self._search_flash_range = (start, length)
        anim = QVariantAnimation(self)
        anim.setStartValue(1.0)
        anim.setEndValue(0.0)
        anim.setDuration(1600)
        anim.valueChanged.connect(self._on_flash_value)
        anim.finished.connect(self._on_flash_done)
        self._search_flash_anim = anim
        anim.start()
        self.update()

    def _on_flash_value(self, value) -> None:
        self._search_flash_alpha = float(value)
        self.update()

    def _on_flash_done(self) -> None:
        self._search_flash_range = None
        self._search_flash_alpha = 0.0
        self._search_flash_anim = None
        if not self.is_editing():
            self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
        self.update()

    def _paint_search_flash(self, painter: QPainter) -> None:
        if self._search_flash_range is None or self._search_flash_alpha <= 0.0:
            return
        rect = self.search_match_rect(*self._search_flash_range)
        if rect is None:
            return
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(224, 135, 95, int(150 * self._search_flash_alpha)))
        painter.drawRoundedRect(rect.adjusted(-1.5, -1.0, 1.5, 1.0), 3.0, 3.0)
        painter.restore()

    def paint(
        self, painter: QPainter | None, option, widget: QWidget | None = None
    ) -> None:
        if painter is None:
            return
        if paint_stats.ENABLED:
            paint_stats.count("text_paints")
        if self.text_box.hint and self._is_template_hint():
            painter.setOpacity(painter.opacity() * 0.55)  # grey, as it will be shown
        # Suppress Qt's default selection/focus indicators so we only draw our own
        if option is not None:
            from PySide6.QtWidgets import QStyle

            option.state &= ~QStyle.StateFlag.State_Selected
            option.state &= ~QStyle.StateFlag.State_HasFocus
            # scene.render (the render buffer) reports the whole box exposed
            # whatever it was asked to draw; its clip is the truth.
            if painter.hasClipping():
                option.exposedRect &= painter.clipBoundingRect()
        if self._math_editor is not None:
            # An inline equation being edited draws its own caret; letting
            # QGraphicsTextItem also draw the document caret shows two at once.
            self._paint_chips(painter, option)
            self._draw_document_without_caret(painter, option)
        else:
            self._place_table_tail()
            self._paint_table_cell(painter, under_text=True)
            self._paint_chips(painter, option)
            super().paint(painter, option, widget)
            self._paint_table_cell(painter, under_text=False)
        self._paint_equations(painter, option)
        exposed = (
            option.exposedRect if option is not None and not option.exposedRect.isNull() else None
        )
        doc = cast(QTextDocument, self.document())
        text_decor.paint(painter, text_decor.build(doc, self._dark, exposed), self._dark, exposed)
        self._paint_ghosts(painter)
        self._paint_hint(painter)

        self._paint_search_flash(painter)

        if self.draws_own_outline():
            self._paint_active_indicator(painter)

        self._paint_table_handle(painter)
        self._paint_grid_bars(painter)

    def _is_template_hint(self) -> bool:
        canvas = canvas_of(self)
        return (
            canvas is not None
            and canvas.template_page is not None
            and canvas.current_page is canvas.template_page
        )

    def shown_hint(self) -> str:
        """The words an empty box shows, from the template its page was made of."""
        # A table is there to be filled, though it holds no words yet.
        if not self.text_box.hint or self.toPlainText().strip() or self.document().rootFrame().childFrames():
            return ""
        return "" if self._is_template_hint() else self.text_box.hint

    def _paint_hint(self, painter: QPainter) -> None:
        hint = self.shown_hint()
        canvas = canvas_of(self)
        if not hint or (canvas is not None and canvas.is_export_target()):
            return
        doc = cast(QTextDocument, self.document())
        painter.save()
        font = text_decor.font_at(doc, 0)
        # The painter would size points by the screen's dpi, not the text's.
        font.setPixelSize(max(1, round(font.pointSizeF() * text_dpi.DPI / 72)))
        painter.setFont(font)
        painter.setPen(text_decor.muted_ink(self._dark))
        margin = doc.documentMargin()
        painter.drawText(
            self.content_rect().adjusted(margin, margin, -margin, 0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
            hint,
        )
        painter.restore()

    def _paint_chips(self, painter: QPainter, option) -> None:
        exposed = option.exposedRect if option is not None else None
        text_decor.paint_chips(
            painter,
            cast(QTextDocument, self.document()),
            self._dark,
            exposed if exposed is not None and not exposed.isNull() else None,
            self._hovered_link.start if self._hovered_link is not None else -1,
        )

    def _paint_equations(self, painter: QPainter, option) -> None:
        """Draw the inline formulae over the text Qt has just laid out.

        They ride on top rather than inside the document draw because Qt only
        lets a handler paint an object character, and PySide6 cannot give it one
        (see :mod:`math_object`). Drawn from the finished layout they land in
        the same place, keep their vectors, and pick up a selection highlight
        underneath them exactly as the glyphs beside them do.
        """
        if not self._equations:
            return
        exposed = None
        painter.save()
        if option is not None and not option.exposedRect.isNull():
            exposed = option.exposedRect
            painter.setClipRect(exposed, Qt.ClipOperation.IntersectClip)
        self._math_painter.draw(painter, cast(QTextDocument, self.document()), exposed)
        painter.restore()

    def _draw_document_without_caret(self, painter: QPainter, option) -> None:
        """Draw the text document without Qt's own text caret.

        Mirrors QGraphicsTextItem's content painting but forces
        ``cursorPosition = -1`` so no document caret is drawn while an inline
        equation renders its own.
        """
        from PySide6.QtGui import QAbstractTextDocumentLayout, QPalette

        doc = cast(QTextDocument, self.document())
        layout = doc.documentLayout() if doc is not None else None
        if layout is None:
            return
        ctx = QAbstractTextDocumentLayout.PaintContext()
        ctx.palette.setColor(QPalette.ColorRole.Text, self.defaultTextColor())
        ctx.cursorPosition = -1
        painter.save()
        if option is not None and not option.exposedRect.isNull():
            ctx.clip = option.exposedRect
            painter.setClipRect(option.exposedRect, Qt.ClipOperation.IntersectClip)
        layout.draw(painter, ctx)
        painter.restore()

    def _schedule_sync(self) -> None:
        """Debounce model sync while typing; structural edits flush directly."""
        if self._sync_in_progress:
            return
        self._sync_timer.start()

    def reload_html_from_model(self) -> None:
        """Take up html the model gained from outside this item.

        The sync back afterwards is what re-measures the box around its new
        text.
        """
        self.show_model_html()
        self.sync_to_model()

    def show_model_html(self) -> None:
        """Replace the document with the model's html, leaving the model be.

        A box open for editing keeps a caret, put where the text changed: an
        undo while typing lands where the undone words were.
        """
        before = self.toPlainText() if self.is_editing() else None
        # The formulas travel beside the html, and a document holding markers
        # for models this item never had draws them as nothing.
        self._hydrate_equations(self.text_box.equations)
        self.setHtml(self.text_box.html)
        if before is None:
            return
        _start, _old_end, new_end = changed_span(before, self.toPlainText())
        cursor = self.textCursor()
        doc = cast(QTextDocument, self.document())
        cursor.setPosition(max(0, min(new_end, doc.characterCount() - 1)))
        self.setTextCursor(cursor)

    def sync_to_model(self) -> None:
        if self._sync_in_progress:
            return
        # A direct/structural sync supersedes any pending debounced one.
        self._sync_timer.stop()
        self._sync_in_progress = True
        try:
            canvas = canvas_of(self)
            if canvas is not None:
                canvas.clamp_item_to_page_bounds(self)

            before = (
                self.text_box.x,
                self.text_box.y,
                self.text_box.rotation,
                self.text_box.equations,
            )
            old_html = self.text_box.html
            self.text_box.x = self.pos().x()
            self.text_box.y = self.pos().y()
            self.text_box.rotation = self.rotation()
            self.text_box.html = self.toHtml()
            # Persist equation models, dropping any whose marker was deleted.
            html = self.text_box.html
            self._equations = {
                eqid: model
                for eqid, model in self._equations.items()
                if equation_name(eqid) in html
            }
            self.text_box.equations = {
                eqid: model.to_dict() for eqid, model in self._equations.items()
            }
            doc = cast(QTextDocument, self.document())
            layout = doc.documentLayout()
            if layout is not None:
                size = layout.documentSize()
                self.text_box.height = max(float(size.height()), 24.0)
            # Only an edit stamps the box: this runs on every autosave tick and
            # on opening, and a stamp from merely looking makes the page read
            # as edited. The height is left out — it is re-measured, not typed.
            after = (
                self.text_box.x,
                self.text_box.y,
                self.text_box.rotation,
                self.text_box.equations,
            )
            # The html can differ without an edit only on the first sync after
            # a load, while the model still holds the file's dialect.
            retyped = html != old_html and (
                old_html == getattr(self, "_synced_html", None)
                or canonical_html(html) != canonical_html(old_html)
            )
            self._synced_html = html
            if after != before or retyped:
                self.text_box.modified_at = time.time()
        finally:
            self._sync_in_progress = False

    def enable_spell_check(self) -> None:
        """Enable spell-checking for this text box."""
        if self._spell_highlighter is not None:
            self._spell_highlighter.enable()

    def disable_spell_check(self) -> None:
        """Disable spell-checking for this text box."""
        if self._spell_highlighter is not None:
            self._spell_highlighter.disable()

    def set_spell_language(self, lang: str) -> None:
        """Change the spell-check language.

        Args:
            lang: Language code ('en', 'de', or 'fr').

        Raises:
            ValueError: If the language is not supported.
        """
        if self._spell_highlighter is not None:
            self._spell_highlighter.set_language(lang)

    def is_spell_check_enabled(self) -> bool:
        """Check if spell-checking is currently enabled.

        Returns:
            True if spell-checking is enabled, False otherwise.
        """
        if self._spell_highlighter is not None:
            return self._spell_highlighter.is_enabled()
        return False

    def get_spell_suggestions(self, word: str) -> list[str]:
        """Get spelling suggestions for a word.

        Args:
            word: The word to get suggestions for.

        Returns:
            List of suggested corrections, empty if no suggestions available.
        """
        if self._spell_highlighter is not None:
            return self._spell_highlighter.get_suggestions(word)
        return []

    def _add_word_to_dictionary(self, word: str) -> None:
        """Accept *word* everywhere and remember it across restarts."""
        if self._spell_highlighter is None:
            return
        normalized = self._spell_highlighter.mark_known(word)
        if normalized:
            from .preferences import add_to_pref_set

            add_to_pref_set("custom_dictionary", normalized)

    def _ignore_word(self, word: str) -> None:
        """Accept *word* for this session only (not persisted)."""
        if self._spell_highlighter is not None:
            self._spell_highlighter.mark_known(word)

    def _is_word_misspelled(self, word: str) -> bool:
        """Check if a word is misspelled.

        Args:
            word: The word to check.

        Returns:
            True if word is misspelled and spell-check is enabled, False otherwise.
        """
        if not word or self._spell_highlighter is None:
            return False

        spell_checker = self._spell_highlighter._spell_checkers.get(
            self._spell_highlighter._language
        )
        if spell_checker is None:
            return False

        return bool(spell_checker.unknown([word]))

    def _is_misspelled_at(self, scene_pos: QPointF) -> bool:
        if not self.is_spell_check_enabled():
            return False
        at = self.document().documentLayout().hitTest(
            self.mapFromScene(scene_pos), Qt.HitTestAccuracy.ExactHit
        )
        if at < 0:
            return False
        cursor = QTextCursor(self.document())
        cursor.setPosition(at)
        cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        return self._is_word_misspelled(cursor.selectedText().strip())

    def _replace_word_at_cursor(self, cursor: QTextCursor, new_word: str) -> None:
        """Replace the selected word with the new word.

        Args:
            cursor: QTextCursor with the word selected.
            new_word: The replacement word.
        """
        feature_use.mark("spellcheck")
        cursor.insertText(new_word)
        self.sync_to_model()

    def _replace_word_in_range(self, start: int, end: int, new_word: str) -> None:
        doc = cast(QTextDocument, self.document())
        max_pos = doc.characterCount() - 1
        if start < 0 or end < start or end > max_pos:
            return

        cursor = self.textCursor()
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        self._replace_word_at_cursor(cursor, new_word)

    def _add_link_actions(self, menu: QMenu, link: text_links.Link) -> None:
        def follow() -> None:
            canvas = canvas_of(self)
            if canvas is not None:
                canvas.request_navigation("page_uid", link.uid)

        def remove() -> None:
            html_before = self.toHtml()
            text_links.remove_link(self, link)
            self.sync_to_model()
            canvas = canvas_of(self)
            if canvas is not None and not self.is_editing():
                canvas.push_text_html_change(self, html_before, text="Remove link")

        menu.addAction("Open page").triggered.connect(follow)
        menu.addAction("Remove link").triggered.connect(remove)

    def contextMenuEvent(self, event: QContextMenuEvent | None) -> None:
        """Handle right-click context menu with spell-check suggestions.

        Args:
            event: The context menu event.
        """
        if event is None:
            return

        link = text_links.link_under(self, self.mapFromScene(event.scenePos()))
        if not self.is_editing():
            if link is not None:
                menu = self._make_menu()
                self._add_link_actions(menu, link)
                menu.addAction("Edit text").triggered.connect(lambda: self.begin_editing())
                self._exec_menu(menu, event.screenPos())
                return
            if not self._is_misspelled_at(event.scenePos()):
                super().contextMenuEvent(event)
                return
            self.begin_editing()  # the underline shows on text at rest too

        menu = self._make_menu()
        if link is not None:
            self._add_link_actions(menu, link)
            menu.addSeparator()

        # Get cursor at click position
        pos_in_item = self.mapFromScene(event.scenePos())
        hit_pos = (
            self.document()
            .documentLayout()
            .hitTest(
                pos_in_item,
                Qt.HitTestAccuracy.ExactHit,
            )
        )
        cursor = self.textCursor()
        # A right-click inside a selection leaves it alone: moving the caret to
        # the click would drop the very text Cut and Copy are there to act on.
        # (Bailing out to Qt's own menu, which is what this used to do, is where
        # the stray platform-styled popup over selected text came from.)
        in_selection = (
            cursor.hasSelection()
            and hit_pos >= 0
            and cursor.selectionStart() <= hit_pos <= cursor.selectionEnd()
        )
        if hit_pos >= 0 and not in_selection:
            clicked_cursor = QTextCursor(cursor)
            clicked_cursor.setPosition(hit_pos)
            self.setTextCursor(clicked_cursor)
        else:
            clicked_cursor = cursor

        # The word to offer spelling for is the one under the pointer, which
        # inside a selection is not where the cursor's own position sits.
        cursor_at_pos = QTextCursor(clicked_cursor)
        if in_selection:
            cursor_at_pos.setPosition(hit_pos)

        # Select word under cursor
        cursor_at_pos.select(QTextCursor.SelectionType.WordUnderCursor)
        word = cursor_at_pos.selectedText().strip()

        # Show spell-check suggestions if applicable
        if word and self.is_spell_check_enabled() and self._is_word_misspelled(word):
            suggestions = self.get_spell_suggestions(word)
            if suggestions:
                word_start = cursor_at_pos.selectionStart()
                word_end = cursor_at_pos.selectionEnd()
                # Show top 5 suggestions
                for suggestion in suggestions[:5]:
                    action = menu.addAction(suggestion)
                    action.triggered.connect(
                        lambda checked=False, start=word_start, end=word_end, w=suggestion: (
                            self._replace_word_in_range(start, end, w)
                        )
                    )

            canvas = canvas_of(self)
            if canvas is None or canvas.saves_words:
                add_to_dict = menu.addAction("Add to Dictionary")
                add_to_dict.triggered.connect(
                    lambda checked=False, w=word: self._add_word_to_dictionary(w)
                )
            ignore_word = menu.addAction("Ignore")
            ignore_word.triggered.connect(
                lambda checked=False, w=word: self._ignore_word(w)
            )
            menu.addSeparator()

        # Add standard edit actions. With an equation open they act on the
        # formula's own selection — the caret is in there, not in the text.
        math_editor = self._math_editor
        cut_action = menu.addAction("Cut")
        copy_action = menu.addAction("Copy")
        paste_action = menu.addAction("Paste")
        if math_editor is not None:
            has_math_selection = math_editor.has_selection
            cut_action.setEnabled(has_math_selection)
            copy_action.setEnabled(has_math_selection)
            cut_action.triggered.connect(
                lambda: self._copy_math_selection(cut=True)
            )
            copy_action.triggered.connect(
                lambda: self._copy_math_selection(cut=False)
            )
            paste_action.triggered.connect(lambda: self._paste_into_math())
        else:
            cut_action.setEnabled(clicked_cursor.hasSelection())
            copy_action.setEnabled(clicked_cursor.hasSelection())
            cut_action.triggered.connect(lambda: self.cut())
            copy_action.triggered.connect(lambda: self.copy())
            paste_action.triggered.connect(lambda: self.paste())

        menu.addSeparator()
        if clicked_cursor.currentTable() is not None:
            self._add_table_actions(add_glass_submenu(menu, "Table"))
        else:
            for columns in (2, 3):
                menu.addAction(f"Insert Table ({columns} columns)").triggered.connect(
                    lambda checked=False, action=f"table_{columns}": (
                        self._apply_list_or_table_action(action)
                    )
                )

        self.build_equation_menu(menu)
        self._add_matrix_edit_menu(menu)

        # Show the menu at the event position
        self._exec_menu(menu, event.screenPos())


# ─── Deciding which box a click meant ─────────────────────────────────


def _rect_gap(rect: QRectF, point: QPointF) -> float:
    """Distance from *point* to *rect*; 0 inside it."""
    dx = max(rect.left() - point.x(), 0.0, point.x() - rect.right())
    dy = max(rect.top() - point.y(), 0.0, point.y() - rect.bottom())
    return (dx * dx + dy * dy) ** 0.5


def text_box_at(scene: Any, pos: QPointF, tolerance: float = 0.0) -> TextBoxItem | None:
    """The text box a click at *pos* (scene coords) meant, or None.

    ``itemAt`` answers "what is on top", which is the wrong question for text:
    a stroke drawn across the words, or a wide box added after a narrow one,
    both hide the box the click was aimed at. So containment beats stacking,
    and among boxes that all contain the point the *smallest* wins — a box laid
    over another is the one being pointed at. Only when nothing contains the
    point does *tolerance* (scene units) let a near miss count, nearest first.
    """
    reach = max(float(tolerance), 0.0)
    # A zero-size rect selects nothing, so the search area always has extent.
    search = QRectF(
        pos.x() - reach, pos.y() - reach, reach * 2.0 + 1e-3, reach * 2.0 + 1e-3
    )
    best: TextBoxItem | None = None
    best_key: tuple[float, float] | None = None
    # Descending order puts the topmost box first, which breaks exact ties.
    for item in scene.items(
        search,
        Qt.ItemSelectionMode.IntersectsItemBoundingRect,
        Qt.SortOrder.DescendingOrder,
    ):
        if not isinstance(item, TextBoxItem) or not item.isVisible():
            continue
        rect = item.boundingRect()
        gap = _rect_gap(rect, item.mapFromScene(pos))
        if gap > reach:
            continue
        key = (gap, rect.width() * rect.height())
        if best_key is None or key < best_key:
            best, best_key = item, key
    return best
