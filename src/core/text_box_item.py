"""Graphics item that binds editable text to a TextBox model."""

from __future__ import annotations

import html
import json
import re
import time

from typing import Any, cast

import uuid

from PySide6.QtCore import (
    Qt,
    QMimeData,
    QRectF,
    QEvent,
    QLineF,
    QPoint,
    QPointF,
    QRect,
    QSettings,
    QSize,
    QTimer,
    QVariantAnimation,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QKeyEvent,
    QPainter,
    QPen,
    QTextBlock,
    QTextBlockFormat,
    QTextFormat,
    QTextImageFormat,
    QTextOption,
    QTextCursor,
    QTextCharFormat,
    QSyntaxHighlighter,
)
from PySide6.QtGui import QTextDocument, QContextMenuEvent, QKeySequence
from PySide6.QtWidgets import QApplication, QGraphicsItem, QGraphicsTextItem, QWidget, QMenu, QListWidget, QListWidgetItem, QFrame

from .accent import accent as accent_color
from ..model.text_box import TextBox
from .markdown_autoformat import (
    HEADING_SCALE,
    detect_block_trigger,
    detect_inline_emphasis,
    is_horizontal_rule,
)
from .math_edit import MathEditController, iter_slots
from .math_model import (
    Atom,
    MathNode,
    PALETTE,
    Row,
    SYMBOL_GLYPHS,
    from_latex,
    new_accent,
    new_bigop,
    new_fraction,
    new_matrix,
    new_root,
    new_script,
    symbol_atom,
)
from .glass_popup import GlassPopup, blur_pixmap, css_radius, is_plain
from .math_layout import layout_formula
from .math_object import (
    MathPainter,
    alignment_for,
    equation_id_of,
    equation_name,
    iter_equations,
)
from .glass_menu import GlassMenu, add_glass_submenu
from .qt_compat import hand_clipboard_back
from .spell_checker import MultiLanguageSpellChecker, iter_url_spans, normalize_url
from . import paint_stats

# Tab stop for the text document, in px. Half of Qt's 80px default.
_TAB_STOP_PX = 40.0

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
    return doc.toHtml()


class TextBoxItem(QGraphicsTextItem):
    # Marks a block formatted as a markdown blockquote so Enter can exit it.
    _QUOTE_PROPERTY = QTextFormat.Property.UserProperty + 7

    @staticmethod
    def _list_trigger_prefix_length(text: str) -> tuple[str, int] | None:
        if text in {"-", "*"}:
            return ("bullet", 1)
        if text in {"[]", "[ ]"}:
            return ("checklist", len(text))
        if text in {"[x]", "[X]"}:
            return ("checklist_done", len(text))
        if text.endswith(".") and text[:-1].isdigit() and text[:-1]:
            return ("numbered", len(text))
        return None

    @classmethod
    def detect_auto_list_trigger(
        cls, block_text: str, typed_text: str
    ) -> tuple[str, int] | None:
        if typed_text != " ":
            return None
        if block_text.endswith(" "):
            return None
        return cls._list_trigger_prefix_length(block_text)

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
    def is_latex_capture_shortcut(event: QKeyEvent | None) -> bool:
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
        self.setAcceptHoverEvents(True)
        self._table_btn_hovered = False
        self._table_btn_pressed = False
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
        self._auto_text_color = "color:" not in text_box.html.lower()
        self._latex_capture_start_pos: int | None = None
        self._dark = False
        # True while one of our QMenus is open: suppresses the focus-out
        # finalize so an empty box isn't removed before the chosen action runs.
        self._menu_active = False

        # Transient highlight painted over a match when search jumps here.
        self._search_flash_range: tuple[int, int] | None = None
        self._search_flash_alpha = 0.0
        self._search_flash_anim: Any = None

        # Interactive equations: the renderer and the stored models have to
        # exist *before* setHtml, so the <img src="eqn:id"> markers in the saved
        # html are given their room and drawn on the very first paint.
        self._equations: dict[str, Row] = {}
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
        # True while Qt's own Ctrl+Z / Ctrl+Y runs (see keyPressEvent).
        self._replaying_history = False
        self._hydrate_equations(text_box.equations)

        self.setHtml(text_box.html)
        self.setPos(text_box.x, text_box.y)
        self.setRotation(text_box.rotation)
        self.setTextWidth(text_box.width)
        self.setTabChangesFocus(False)
        doc = cast(QTextDocument, self.document())
        # Drop the default 4px margin so the caret/text render at the item's
        # top-left (i.e. exactly where the user clicked), not inset from it.
        doc.setDocumentMargin(0)
        text_option = QTextOption(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        # Tighter tab stop: Qt's 80px default felt oversized, so halve it.
        text_option.setTabStopDistance(_TAB_STOP_PX)
        # Qt's default WordWrap needs a break opportunity, and a long run of
        # letters offers none, so it draws past the box instead: once auto-width
        # hit its cap (or the page edge capped it), such a word kept marching
        # sideways off the page rather than wrapping onto the next line.
        text_option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        doc.setDefaultTextOption(text_option)
        doc.contentsChanged.connect(self._reserve_equation_space)
        doc.contentsChanged.connect(self._schedule_sync)
        doc.contentsChanged.connect(self._auto_fit_width)
        self._auto_fit_width()

        # Initialize spell checker (disabled by default)
        self._spell_highlighter = MultiLanguageSpellChecker(doc, language="en")
        self._spell_highlighter.disable()
        
        self._completer_popup: QListWidget | None = None
        # Frosted-glass \command suggestion popup for the inline equation
        # editor: a GlassPopup container hosting the list below.
        self._math_suggest_popup: QListWidget | None = None
        self._math_suggest_glass: GlassPopup | None = None
        self._math_suggest_enabled = True

        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsFocusable, True)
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
        for match in re.finditer(r'\[\[(.*?)\]\]', plain_text):
            if match.start() <= pos < match.end():
                if not match.group(1).strip():
                    continue
                return ("page", match.group(1))
        for match in re.finditer(r'#(\w+)', plain_text):
            if match.start() <= pos < match.end():
                return ("tag", match.group(1))
        return None

    def apply_theme_text_color(
        self, color: str, *, update_existing_if_auto: bool = True
    ) -> None:
        qcolor = QColor(color)
        if not qcolor.isValid():
            return
        self.setDefaultTextColor(qcolor)

    def set_theme_mode(self, dark: bool) -> None:
        """Update highlighter and completer colors for the current theme."""
        self._dark = dark
        if self._spell_highlighter is not None:
            self._spell_highlighter.set_theme_mode(dark)
        
        r = css_radius
        if self._completer_popup is not None:
            bg = "#262624" if dark else "#fdfcf8"
            border = "#3e3e38" if dark else "#dad9d4"
            text = "#e8e5dc" if dark else "#3d3929"
            hover = "#383836" if dark else "#f1ede2"
            
            self._completer_popup.setStyleSheet(f"""
                QListWidget {{
                    background-color: {bg};
                    border: 1px solid {border};
                    border-radius: {r(8)}px;
                    color: {text};
                    outline: none;
                }}
                QListWidget::item {{
                    padding: 8px 12px;
                    border-radius: {r(6)}px;
                    margin: 2px 4px;
                }}
                QListWidget::item:hover {{
                    background-color: {hover};
                }}
                QListWidget::item:selected {{
                    background-color: {accent_color("border")};
                    color: #fffaf6;
                }}
            """)

    def mark_text_color_custom(self) -> None:
        self._auto_text_color = False

    def set_base_point_size(self, point_size: float) -> None:
        """Set the document's default font size so text typed into an empty box
        uses *point_size* (without needing an explicit per-character format)."""
        doc = cast(QTextDocument, self.document())
        font = doc.defaultFont()
        font.setPointSizeF(float(point_size))
        doc.setDefaultFont(font)

    def setHtml(self, text: str) -> None:  # noqa: N802 (Qt override)
        super().setHtml(text)
        self._keep_written_sizes()
        # New document, so no resources: without this every equation would lay
        # out against a missing image and draw as a broken-image icon.
        self._reserve_equation_space(force=True)
        # Both passes above may rewrite formats; a freshly loaded document has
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
        scene_obj: Any = self.scene()
        if scene_obj is not None:
            note = getattr(scene_obj, "note_text_edit_start", None)
            if callable(note):
                note(self)
        self.prepareGeometryChange()
        self.setCacheMode(QGraphicsItem.CacheMode.NoCache)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextEditorInteraction)
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self._last_tab_keypress_monotonic = 0.0
        # Deferred: the caller places the caret right after begin_editing, and
        # the toolbar should reflect the format at that caret, not the old one.
        QTimer.singleShot(0, self._notify_format_change)

    def end_editing(self) -> None:
        if self._math_editor is not None:
            self._end_math_edit()
        self.prepareGeometryChange()
        cursor = self.textCursor()
        if cursor.hasSelection():
            cursor.clearSelection()
            self.setTextCursor(cursor)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, True)
        self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
        self._last_tab_keypress_monotonic = 0.0

    def is_editing(self) -> bool:
        return bool(
            self.textInteractionFlags() & Qt.TextInteractionFlag.TextEditorInteraction
        )

    def focusOutEvent(self, event) -> None:
        self._hide_completer()
        self._hide_math_suggestions()
        if self._menu_active or event.reason() in (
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

        scene_obj: Any = self.scene()
        finalize = None
        if scene_obj is not None:
            candidate = getattr(scene_obj, "finalize_text_item", None)
            if callable(candidate):
                finalize = candidate
        super().focusOutEvent(event)
        if finalize is not None:
            finalize(self, clear_selection=False)
        else:
            self.sync_to_model()
            self.end_editing()

    def _apply_list_or_table_action(self, action: str) -> bool:
        scene_obj: Any = self.scene()
        if scene_obj is None:
            return False
        if action == "bullet":
            method = getattr(scene_obj, "insert_bullet_list", None)
            return bool(method()) if callable(method) else False
        if action == "numbered":
            method = getattr(scene_obj, "insert_numbered_list", None)
            return bool(method()) if callable(method) else False
        if action in {"checklist", "checklist_done"}:
            method = getattr(scene_obj, "insert_checklist", None)
            if not callable(method):
                return False
            return bool(method(checked=action == "checklist_done"))
        if action == "table_2":
            method = getattr(scene_obj, "insert_text_table", None)
            return bool(method(columns=2)) if callable(method) else False
        if action == "table_3":
            method = getattr(scene_obj, "insert_text_table", None)
            return bool(method(columns=3)) if callable(method) else False
        return False

    def _block_text_before_cursor(self, cursor: QTextCursor) -> str:
        """The current block's text up to the caret.

        The markdown triggers are defined on what has been typed so far, so
        feeding them the whole block stops `- ` from bulleting a line that
        already has words on it.
        """
        block = cursor.block()
        return block.text()[: cursor.position() - block.position()]

    def _handle_auto_list_trigger_space(self) -> bool:
        cursor = self.textCursor()
        if cursor.hasSelection():
            return False
        block_text = self._block_text_before_cursor(cursor)
        trigger = self.detect_auto_list_trigger(block_text, " ")
        if trigger is None:
            return False
        action, prefix_len = trigger
        cursor.beginEditBlock()
        cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
        cursor.movePosition(
            QTextCursor.MoveOperation.NextCharacter,
            QTextCursor.MoveMode.KeepAnchor,
            prefix_len,
        )
        cursor.removeSelectedText()
        self.setTextCursor(cursor)
        changed = self._apply_list_or_table_action(action)
        cursor.endEditBlock()
        if changed:
            self.sync_to_model()
        return changed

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
        ``_caret_tab_stop``.
        """
        cursor = self.textCursor()
        scene_obj: Any = self.scene()
        if scene_obj is None:
            return False
        if cursor.currentTable() is not None:
            move_cell = getattr(scene_obj, "move_text_table_cell", None)
            return bool(move_cell(forward)) if callable(move_cell) else False
        if self._caret_tab_stop(cursor, forward=forward):
            self._last_tab_keypress_monotonic = 0.0
            return True

        now = time.monotonic()
        quick_repeat = (now - self._last_tab_keypress_monotonic) <= 0.45
        self._last_tab_keypress_monotonic = now if forward else 0.0
        if forward and quick_repeat and self._tab_table_gesture(scene_obj, cursor):
            self._last_tab_keypress_monotonic = 0.0
            return True

        action = "indent_text_blocks" if forward else "outdent_text_blocks"
        method = getattr(scene_obj, action, None)
        if not callable(method):
            return False
        return bool(method())

    def _caret_tab_stop(self, cursor: QTextCursor, *, forward: bool) -> bool:
        """Tab from inside a paragraph moves only the text after the caret.

        Indenting the block would shove the whole line along, words already
        typed before the caret included. List items are exempt: nesting is the
        whole point of Tab there, and a literal tab in a bullet indents nothing.
        """
        block = cursor.block()
        if cursor.hasSelection() or block.textList() is not None:
            return False
        offset = cursor.position() - block.position()
        if offset <= 0:
            return False
        if forward:
            cursor.insertText("\t")
            self.setTextCursor(cursor)
            return True
        # Shift+Tab takes back a tab stop; with none behind the caret it falls
        # through to outdenting the block.
        if block.text()[offset - 1] != "\t":
            return False
        cursor.deletePreviousChar()
        self.setTextCursor(cursor)
        return True

    def _tab_table_gesture(self, scene_obj: Any, cursor: QTextCursor) -> bool:
        """Tab-Tab on a blank plain line drops in a 2-column table.

        Confined to blank non-list lines so it can't hijack Tab-Tab meaning
        "nest two levels"; the indent the first Tab applied is rolled back.
        """
        block = cursor.block()
        if block.text() or block.textList() is not None:
            return False
        insert_table = getattr(scene_obj, "insert_text_table", None)
        if not callable(insert_table):
            return False
        outdent = getattr(scene_obj, "outdent_text_blocks", None)
        if callable(outdent):
            outdent()
        return bool(insert_table(columns=2))

    def _handle_list_backspace(self) -> bool:
        """Backspace at the head of a list item outdents it one level.

        Qt's own handling drops the block out of the list however deep it was
        nested, and folds the list indent into the block format — leaving a
        plain line stranded at an indent nothing in the UI can clear.
        """
        cursor = self.textCursor()
        if cursor.hasSelection() or not cursor.atBlockStart():
            return False
        if cursor.block().textList() is None:
            return False
        scene_obj: Any = self.scene()
        outdent = getattr(scene_obj, "outdent_text_blocks", None) if scene_obj else None
        return bool(outdent()) if callable(outdent) else False

    def _handle_list_return(self) -> bool:
        """Return on an empty list item leaves the list, caret format intact.

        Qt's own exit resets the caret to the document's default character
        format, so a list written at 20pt bold is followed by a paragraph typed
        at body size in plain black — the size change is the one you notice.
        """
        cursor = self.textCursor()
        if cursor.hasSelection():
            return False
        block = cursor.block()
        text_list = block.textList()
        if text_list is None or block.text():
            return False
        char_fmt = QTextCharFormat(cursor.charFormat())
        cursor.beginEditBlock()
        text_list.remove(block)
        # QTextList.remove() folds the list indent back into the block, leaving
        # a plain line hanging at an indent nothing in the UI can clear.
        block_fmt = cursor.blockFormat()
        block_fmt.setIndent(0)
        cursor.setBlockFormat(block_fmt)
        cursor.setBlockCharFormat(char_fmt)
        cursor.setCharFormat(char_fmt)
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self.sync_to_model()
        return True

    # ── Markdown autoformat ──────────────────────────────────────────
    def _base_point_size(self, cursor: QTextCursor) -> float:
        size = cursor.charFormat().fontPointSize()
        if size <= 0:
            size = cast(QTextDocument, self.document()).defaultFont().pointSizeF()
        return size if size > 0 else 12.0

    @staticmethod
    def _inline_formats(kind: str, body_family: str) -> tuple[QTextCharFormat, QTextCharFormat]:
        """Return (apply, off) char formats for an inline emphasis *kind*.

        ``off`` is merged at the cursor afterwards so continued typing is plain.
        """
        apply_fmt = QTextCharFormat()
        off_fmt = QTextCharFormat()
        if kind == "bold":
            apply_fmt.setFontWeight(700)
            off_fmt.setFontWeight(400)
        elif kind == "italic":
            apply_fmt.setFontItalic(True)
            off_fmt.setFontItalic(False)
        elif kind == "strikethrough":
            apply_fmt.setFontStrikeOut(True)
            off_fmt.setFontStrikeOut(False)
        elif kind == "code":
            apply_fmt.setFontFamilies(["monospace"])
            apply_fmt.setFontFixedPitch(True)
            apply_fmt.setBackground(QColor(135, 131, 120, 40))
            off_fmt.setFontFamilies([body_family])
            off_fmt.setFontFixedPitch(False)
            off_fmt.setBackground(QBrush(Qt.BrushStyle.NoBrush))
        return apply_fmt, off_fmt

    def _apply_inline_markdown(self, typed_text: str) -> bool:
        if self._latex_capture_start_pos is not None:
            return False
        if typed_text not in ("*", "_", "`", "~"):
            return False
        cursor = self.textCursor()
        if cursor.hasSelection():
            return False
        block = cursor.block()
        base_pos = block.position()
        text = block.text()[: cursor.position() - base_pos]
        match = detect_inline_emphasis(text)
        if match is None:
            return False

        open_doc = base_pos + match.start
        inner_start_doc = base_pos + match.inner_start
        inner_end_doc = base_pos + match.inner_end
        close_end_doc = inner_end_doc + match.marker_len
        inner_len = match.inner_end - match.inner_start
        body_family = cast(QTextDocument, self.document()).defaultFont().family()
        apply_fmt, off_fmt = self._inline_formats(match.kind, body_family)

        cursor.beginEditBlock()
        # Delete trailing markers first so the leading offsets stay valid.
        cursor.setPosition(inner_end_doc)
        cursor.setPosition(close_end_doc, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        cursor.setPosition(open_doc)
        cursor.setPosition(inner_start_doc, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        cursor.setPosition(open_doc)
        cursor.setPosition(open_doc + inner_len, QTextCursor.MoveMode.KeepAnchor)
        cursor.mergeCharFormat(apply_fmt)
        cursor.setPosition(open_doc + inner_len)
        cursor.mergeCharFormat(off_fmt)
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self.sync_to_model()
        return True

    def _handle_block_markdown_space(self) -> bool:
        cursor = self.textCursor()
        if cursor.hasSelection():
            return False
        prefix = self._block_text_before_cursor(cursor)
        kind = detect_block_trigger(prefix)
        if kind is None:
            return False
        if kind == "quote":
            self._apply_quote_block(len(prefix))
        else:
            self._apply_heading_block({"h1": 1, "h2": 2, "h3": 3}[kind], len(prefix))
        return True

    def _strip_block_prefix(
        self, cursor: QTextCursor, length: int | None = None
    ) -> None:
        """Drop the first *length* characters of the block (all of it by default)."""
        cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
        if length is None:
            cursor.movePosition(
                QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor
            )
        else:
            cursor.movePosition(
                QTextCursor.MoveOperation.NextCharacter,
                QTextCursor.MoveMode.KeepAnchor,
                length,
            )
        cursor.removeSelectedText()

    @staticmethod
    def _restyle_block_body(cursor: QTextCursor, fmt: QTextCharFormat) -> None:
        """Apply *fmt* to text already on the line, not just to what comes next.

        A prefix typed in front of existing words has to restyle them too, or the
        line ends up a heading whose body is still body-sized.
        """
        body = QTextCursor(cursor)
        body.movePosition(QTextCursor.MoveOperation.StartOfBlock)
        body.movePosition(
            QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor
        )
        if body.hasSelection():
            body.mergeCharFormat(fmt)

    def _apply_heading_block(self, level: int, prefix_len: int | None = None) -> None:
        cursor = self.textCursor()
        base = self._base_point_size(cursor)
        cursor.beginEditBlock()
        self._strip_block_prefix(cursor, prefix_len)
        bfmt = QTextBlockFormat(cursor.blockFormat())
        bfmt.setHeadingLevel(level)
        cursor.setBlockFormat(bfmt)
        cfmt = QTextCharFormat()
        cfmt.setFontWeight(700)
        cfmt.setFontPointSize(base * HEADING_SCALE[level])
        cursor.mergeBlockCharFormat(cfmt)
        self._restyle_block_body(cursor, cfmt)
        cursor.mergeCharFormat(cfmt)
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self.sync_to_model()

    def _apply_quote_block(self, prefix_len: int | None = None) -> None:
        cursor = self.textCursor()
        cursor.beginEditBlock()
        self._strip_block_prefix(cursor, prefix_len)
        bfmt = QTextBlockFormat(cursor.blockFormat())
        bfmt.setLeftMargin(18.0)
        bfmt.setProperty(self._QUOTE_PROPERTY, True)
        cursor.setBlockFormat(bfmt)
        cfmt = QTextCharFormat()
        cfmt.setFontItalic(True)
        cursor.mergeBlockCharFormat(cfmt)
        self._restyle_block_body(cursor, cfmt)
        cursor.mergeCharFormat(cfmt)
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self.sync_to_model()

    def _handle_return_markdown(self) -> bool:
        cursor = self.textCursor()
        if cursor.hasSelection():
            return False
        block = cursor.block()
        block_text = block.text()
        at_end = cursor.position() == block.position() + len(block_text)
        if is_horizontal_rule(block_text) and at_end:
            self._insert_horizontal_rule()
            return True
        bfmt = block.blockFormat()
        is_heading = bfmt.headingLevel() != 0
        # The custom quote property is not preserved by toHtml()/setHtml(), but
        # the left margin is, so fall back to it for reloaded documents. Nothing
        # else in the app sets a block left margin (indentation uses indent()).
        is_quote = bool(bfmt.property(self._QUOTE_PROPERTY)) or bfmt.leftMargin() > 0
        if (is_heading or is_quote) and at_end:
            self._exit_block_format()
            return True
        return False

    def _exit_block_format(self) -> None:
        cursor = self.textCursor()
        cursor.beginEditBlock()
        cursor.insertBlock(QTextBlockFormat(), QTextCharFormat())
        cursor.setCharFormat(QTextCharFormat())
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self.sync_to_model()

    def _insert_horizontal_rule(self) -> None:
        cursor = self.textCursor()
        cursor.beginEditBlock()
        self._strip_block_prefix(cursor)
        cursor.setBlockFormat(QTextBlockFormat())
        cursor.setBlockCharFormat(QTextCharFormat())
        cursor.insertHtml("<hr/>")
        cursor.insertBlock(QTextBlockFormat(), QTextCharFormat())
        cursor.setCharFormat(QTextCharFormat())
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self.sync_to_model()

    def _start_latex_capture_at(self, start_pos: int) -> None:
        self._latex_capture_start_pos = max(0, start_pos)

    def _cancel_latex_capture(self) -> bool:
        if self._latex_capture_start_pos is None:
            return False
        self._latex_capture_start_pos = None
        return True

    def _active_latex_capture_range(self) -> tuple[int, int] | None:
        start = self._latex_capture_start_pos
        if start is None:
            return None
        cursor = self.textCursor()
        if cursor.hasSelection():
            self._latex_capture_start_pos = None
            return None
        end = cursor.position()
        if end <= start:
            self._latex_capture_start_pos = None
            return None
        plain = self.toPlainText()
        if start >= len(plain) or plain[start] != "\\":
            self._latex_capture_start_pos = None
            return None
        return start, end

    def _commit_active_latex_capture(self) -> bool:
        capture = self._active_latex_capture_range()
        if capture is None:
            return False
        start, end = capture
        plain = self.toPlainText()
        expression = plain[start:end]
        latex_expression = expression.rstrip()
        trailing_whitespace = expression[len(latex_expression) :]
        if not latex_expression:
            self._latex_capture_start_pos = None
            return False
        scene_obj: Any = self.scene()
        html_converter = getattr(scene_obj, "convert_latex_to_html", None)
        text_converter = getattr(scene_obj, "convert_latex_to_text", None)
        if not callable(html_converter) and not callable(text_converter):
            self._latex_capture_start_pos = None
            return False

        converted_html: str | None = None
        converted_text: str | None = None
        if callable(html_converter):
            html_result = html_converter(latex_expression)
            if html_result and html_result != html.escape(latex_expression):
                converted_html = html_result
            elif callable(text_converter):
                text_result = text_converter(latex_expression)
                if text_result == latex_expression:
                    self._latex_capture_start_pos = None
                    return False
                converted_text = text_result
            else:
                self._latex_capture_start_pos = None
                return False
        elif callable(text_converter):
            converted_text = text_converter(latex_expression)
        else:
            self._latex_capture_start_pos = None
            return False

        cursor = self.textCursor()
        typing_format = QTextCharFormat(cursor.charFormat())
        typing_format.setVerticalAlignment(
            QTextCharFormat.VerticalAlignment.AlignNormal
        )
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        if converted_html is not None:
            cursor.insertHtml(converted_html)
            cursor.setCharFormat(typing_format)
            if trailing_whitespace:
                cursor.insertText(trailing_whitespace)
        else:
            cursor.insertText((converted_text or "") + trailing_whitespace)
        self.setTextCursor(cursor)
        self._latex_capture_start_pos = None
        self.sync_to_model()
        return True

    # ── Interactive equations ────────────────────────────────────────
    def _hydrate_equations(self, data: dict | None) -> None:
        self._equations = {}
        for eqid, payload in (data or {}).items():
            try:
                node = MathNode.from_dict(payload)
            except Exception:
                continue
            self._equations[eqid] = node if isinstance(node, Row) else Row([node])

    # MathHost protocol used by the inline object renderer.
    def resolve_equation(self, eqid: str) -> Row | None:
        return self._equations.get(eqid)

    def record_equation_geometry(self, eqid, box, ox, baseline_y) -> None:
        self._equation_geometry[eqid] = (box, ox, baseline_y)

    def active_math_editor(self) -> MathEditController | None:
        return self._math_editor

    def math_ink_color(self) -> QColor:
        return self.defaultTextColor()

    def insert_math(self, model: Row | None = None, start_editing: bool = True) -> str:
        """Insert an interactive equation at the cursor and start editing it.

        ``start_editing=False`` drops it in as finished content — what a paste
        wants, so the caret carries on in the text after the formula."""
        if not self.is_editing():
            self.begin_editing()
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
        self._hide_math_suggestions()
        eqid = editor.equation_id
        pos = self._math_edit_pos
        editor.detach()
        self._math_editor = None
        self._math_edit_pos = None
        self._equations.pop(eqid, None)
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

    def _iter_equation_positions(self):
        doc = cast(QTextDocument, self.document())
        for eqid, pos, _fmt in iter_equations(doc):
            yield eqid, pos

    def _reserve_equation_space(self, force: bool = False) -> None:
        """Resize the blank each equation stands in, and relayout if it moved.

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
            moved, misaligned = self._math_painter.reserve(doc)
            # Not while Qt replays its history: an undo that took a retag back
            # would otherwise be answered by a fresh edit, wiping the redo.
            if misaligned and not self._replaying_history:
                self._retag_equations(doc, misaligned)
                moved, _ = self._math_painter.reserve(doc)
            for pos in moved:
                doc.markContentsDirty(pos, 1)
        finally:
            self._reserving_math = False
        if moved:
            # markContentsDirty does not emit contentsChanged, so nothing else
            # re-measures the box: a formula outgrowing it used to wrap onto the
            # next line mid-expression rather than widen the box around itself.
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
        if not editor.move_to_point(box, x, y):
            return False
        self._math_dragging = True
        return True

    def _begin_math_edit(self, eqid: str, at_point: QPointF | None = None) -> None:
        self._end_math_edit()
        model = self._equations.get(eqid)
        if model is None:
            return
        self._math_suggest_enabled = bool(
            QSettings("Penultimate", "NoteTaking").value(
                "math_suggestions", True, type=bool
            )
        )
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
        editor.attach_blink(self._on_math_blink)
        self.update()

    def _end_math_edit(self) -> None:
        self._hide_math_suggestions()
        self._math_dragging = False
        editor = self._math_editor
        if editor is not None:
            # Finalize any half-typed \command so its literal run isn't left
            # tinted green/red after the editor closes.
            if editor.command_active:
                if not editor.commit_command():
                    editor.cancel_command()
            if not editor.root.children:
                # Nothing was ever written into it — a bare `\` that opened an
                # equation and went nowhere. Take the empty box with us.
                self._discard_active_equation()
                return
            editor.detach()
            self._math_editor = None
        if self._math_edit_pos is not None:
            self._math_edit_pos = None
            self.update()
            self.sync_to_model()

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
        self._reserve_equation_space()
        if self._math_edit_pos is not None:
            cast(QTextDocument, self.document()).markContentsDirty(
                self._math_edit_pos, 1
            )
        self.update()
        self.sync_to_model()

    def _on_math_blink(self) -> None:
        self.update()

    def _handle_math_key(self, event: QKeyEvent) -> bool:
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
        if shift and key in {Qt.Key.Key_Left, Qt.Key.Key_Right}:
            editor.extend_horizontal(right=key == Qt.Key.Key_Right)
            return True
        if key == Qt.Key.Key_Delete:
            if editor.delete_selection():
                self._discard_if_emptied()
            return True
        if key == Qt.Key.Key_Escape:
            self._end_math_edit()
            return True
        if key in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            # Inside a matrix, Enter grows the grid (new row below) — like a
            # table. Shift+Enter still exits to the document.
            if not shift and editor.add_matrix_row(below=True):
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

        # Anchor just below the equation glyph, mapped to the view's screen.
        doc = cast(QTextDocument, self.document())
        cursor = QTextCursor(doc)
        cursor.setPosition(pos)
        block = cursor.block()
        block_rect = doc.documentLayout().blockBoundingRect(block)
        x, y = block_rect.left(), block_rect.bottom()
        layout = block.layout()
        if layout is not None:
            pos_in_block = pos - block.position()
            line = layout.lineForTextPosition(pos_in_block)
            if line.isValid():
                x = layout.position().x() + line.cursorToX(pos_in_block)[0]
                y = block_rect.top() + line.y() + line.height()
        view = scene_obj.views()[0]
        screen_pos = view.mapToGlobal(view.mapFromScene(self.mapToScene(QPointF(x, y))))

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
        glass.move(screen_pos.x() - m, screen_pos.y() + 4)

        self._refresh_glass_backdrop(view, glass)
        if not glass.isVisible():
            glass.show()

    def _refresh_glass_backdrop(self, view, glass: GlassPopup) -> None:
        """Snapshot the canvas region behind the glass, blur it, hand it over."""
        if is_plain():
            glass.set_backdrop(None)
            return
        viewport = view.viewport()
        top_left = viewport.mapFromGlobal(QPoint(glass.x(), glass.y()))
        snapshot = viewport.grab(QRect(top_left, glass.size()))
        glass.set_backdrop(blur_pixmap(snapshot, radius=22.0))

    def reanchor_math_suggestions(self) -> None:
        """Re-run the anchoring after the canvas moved under the popup.

        The glass is a top-level window placed in *global* coordinates, so a
        pan or zoom leaves it parked over empty canvas until it is recomputed.
        """
        glass = self._math_suggest_glass
        if glass is not None and glass.isVisible():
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
        menu.addSeparator()
        accents = add_glass_submenu(menu, "Accent")
        for label, kind in (
            ("Hat   x̂", "hat"),
            ("Bar   x̄", "bar"),
            ("Vector   x⃗", "vec"),
            ("Dot   ẋ", "dot"),
            ("Tilde   x̃", "tilde"),
            ("Overline   x̅", "overline"),
        ):
            accents.addAction(label).triggered.connect(
                lambda _checked=False, k=kind: self._insert_equation_node(new_accent(k))
            )
        matrices = add_glass_submenu(menu, "Matrix")
        for label, r, c, delim in (
            ("2×2  ( )", 2, 2, "pmatrix"),
            ("3×3  ( )", 3, 3, "pmatrix"),
            ("2×2  [ ]", 2, 2, "bmatrix"),
            ("Column vector  ( )", 2, 1, "pmatrix"),
            ("Determinant  | |", 2, 2, "vmatrix"),
            ("Piecewise  {", 2, 2, "cases"),
        ):
            matrices.addAction(label).triggered.connect(
                lambda _checked=False, r=r, c=c, d=delim: self._insert_equation_node(
                    new_matrix(r, c, d)
                )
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

    def _add_matrix_edit_menu(self, parent: QMenu) -> None:
        """Row/column controls, only while the caret is inside a matrix cell."""
        editor = self._math_editor
        if editor is None or not editor.in_matrix:
            return
        sub = add_glass_submenu(parent, "Edit matrix")

        def run(fn):
            return lambda _checked=False: (fn(), self._on_math_changed())

        for label, fn in (
            ("+ Row above", lambda: editor.add_matrix_row(below=False)),
            ("+ Row below", lambda: editor.add_matrix_row(below=True)),
        ):
            sub.addAction(label).triggered.connect(run(fn))
        sub.addSeparator()
        for label, fn in (
            ("+ Column left", lambda: editor.add_matrix_column(after=False)),
            ("+ Column right", lambda: editor.add_matrix_column(after=True)),
        ):
            sub.addAction(label).triggered.connect(run(fn))
        sub.addSeparator()
        sub.addAction("− Row").triggered.connect(run(editor.remove_matrix_row))
        sub.addAction("− Column").triggered.connect(run(editor.remove_matrix_column))

    # ── Context menus ────────────────────────────────────────────────
    def _make_menu(self) -> QMenu:
        """A glass menu; it themes itself, so parentless menus are fine."""
        return GlassMenu()

    def _exec_menu(self, menu: QMenu, global_pos) -> None:
        """Show *menu* with focus-out finalize suppressed for its lifetime."""
        self._menu_active = True
        try:
            menu.exec(global_pos)
        finally:
            self._menu_active = False
            # Nothing owns a parentless menu, and every action here hands its
            # handler a closure over the menu, so the menu and its actions hold
            # each other up. shiboken6 will not take that cycle apart the way
            # sip did, so without this each right-click strands a menu — and the
            # glass backdrop pixmap it cached — for the life of the process.
            menu.deleteLater()

    def sceneEvent(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.KeyPress:
            key_event = cast(QKeyEvent, event)
            if (
                key_event.key() == Qt.Key.Key_Tab
                and key_event.modifiers() == Qt.KeyboardModifier.NoModifier
            ):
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

        if self._math_editor is not None:
            if self._handle_math_key(event):
                event.accept()
                return

        if self._completer_popup and self._completer_popup.isVisible():
            if event.key() == Qt.Key.Key_Up:
                row = self._completer_popup.currentRow()
                self._completer_popup.setCurrentRow(max(0, row - 1))
                event.accept()
                return
            if event.key() == Qt.Key.Key_Down:
                row = self._completer_popup.currentRow()
                self._completer_popup.setCurrentRow(min(self._completer_popup.count() - 1, row + 1))
                event.accept()
                return
            if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
                current = self._completer_popup.currentItem()
                if current:
                    self._on_completer_item_clicked(current)
                event.accept()
                return
            if event.key() == Qt.Key.Key_Escape:
                self._hide_completer()
                event.accept()
                return

        if event.key() == Qt.Key.Key_Escape:
            if self._cancel_latex_capture():
                event.accept()
                return
            handled = False
            scene_obj: Any = self.scene()
            if scene_obj is not None:
                finalize = getattr(scene_obj, "finalize_text_item", None)
                if callable(finalize):
                    finalize(self, clear_selection=True)
                    handled = True
                else:
                    finalize_active = getattr(
                        scene_obj, "finalize_active_text_item", None
                    )
                    if callable(finalize_active):
                        finalize_active(clear_selection=True)
                        handled = True
            if not handled:
                self.clearFocus()
                self.end_editing()
                self.sync_to_model()
            event.accept()
            return
        if not self.is_editing():
            super().keyPressEvent(event)
            return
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
        if self.is_latex_capture_shortcut(event):
            self._start_inline_equation()
            event.accept()
            return
        if (
            event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}
            and self._active_latex_capture_range() is not None
        ):
            if self._commit_active_latex_capture():
                event.accept()
                return
        if (
            event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
            and self._active_latex_capture_range() is None
        ):
            if self._handle_return_markdown() or self._handle_list_return():
                event.accept()
                return
        shortcut_action = self.shortcut_action_for_event(event)
        if shortcut_action is not None and self._apply_list_or_table_action(
            shortcut_action
        ):
            event.accept()
            return

        if event.modifiers() == Qt.KeyboardModifier.ControlModifier:
            if event.key() == Qt.Key.Key_B:
                fmt = self.textCursor().charFormat()
                bold = fmt.fontWeight() != 700
                scene_obj = self.scene()
                if scene_obj and hasattr(scene_obj, "apply_text_style"):
                    scene_obj.apply_text_style(bold=bold)
                self._notify_format_change()
                event.accept()
                return
            elif event.key() == Qt.Key.Key_I:
                fmt = self.textCursor().charFormat()
                italic = not fmt.fontItalic()
                scene_obj = self.scene()
                if scene_obj and hasattr(scene_obj, "apply_text_style"):
                    scene_obj.apply_text_style(italic=italic)
                self._notify_format_change()
                event.accept()
                return
            elif event.key() == Qt.Key.Key_U:
                fmt = self.textCursor().charFormat()
                underline = not fmt.fontUnderline()
                scene_obj = self.scene()
                if scene_obj and hasattr(scene_obj, "apply_text_style"):
                    scene_obj.apply_text_style(underline=underline)
                self._notify_format_change()
                event.accept()
                return

        if (
            event.key() == Qt.Key.Key_Space
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
        ):
            if self._handle_auto_list_trigger_space():
                event.accept()
                return
            if self._handle_block_markdown_space():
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
            and self._handle_list_backspace()
        ):
            event.accept()
            return
        if self.is_backslash_input_event(event):
            # Typing `\` starts a structured inline equation already in command
            # capture, so `\frac`/`\alpha`/`\bmatrix` + space build directly.
            self._start_inline_equation()
            event.accept()
            return
        self._replaying_history = event.matches(
            QKeySequence.StandardKey.Undo
        ) or event.matches(QKeySequence.StandardKey.Redo)
        try:
            super().keyPressEvent(event)
        finally:
            self._replaying_history = False
        self._active_latex_capture_range()
        self._apply_inline_markdown(event.text())
        self._check_for_completer()

    def _check_for_completer(self) -> None:
        if not self.is_editing():
            return
        
        cursor = self.textCursor()
        pos = cursor.position()
        text = self.toPlainText()
        
        # Look for [[ part
        prefix = text[:pos]
        match = re.search(r'\[\[([^\]]*)$', prefix)
        if match:
            search_term = match.group(1)
            self._show_completer(search_term)
        else:
            self._hide_completer()

    def _show_completer(self, search_term: str) -> None:
        scene_obj: Any = self.scene()
        if not scene_obj:
            return
         
        titles = []
        if hasattr(scene_obj, "get_page_title_suggestions"):
            titles = scene_obj.get_page_title_suggestions(search_term)
         
        if not titles:
            self._hide_completer()
            return
             
        if self._completer_popup is None:
            self._completer_popup = QListWidget()
            self._completer_popup.setWindowFlags(Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)
            self._completer_popup.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            self._completer_popup.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self._completer_popup.setFrameShape(QFrame.Shape.StyledPanel)
            self._completer_popup.itemClicked.connect(self._on_completer_item_clicked)
        
        # The theme this box was told about, not the dark one this list was
        # written in: it is a list of page titles shown over the page, and a
        # dark card on white paper reads as something gone wrong.
        if self._dark:
            bg_color = "#262624"
            border_color = "#3e3e38"
            text_color = "#e8e5dc"
            hover_color = "#383836"
        else:
            bg_color = "#fdfcf8"
            border_color = "#cbc9bf"
            text_color = "#3d3929"
            hover_color = "#efece2"
        selected_bg = accent_color("border")
        selected_text = "#fffaf6"
        
        r = css_radius
        self._completer_popup.setStyleSheet(f"""
            QListWidget {{
                background-color: {bg_color};
                border: 1px solid {border_color};
                border-radius: {r(8)}px;
                color: {text_color};
                outline: none;
            }}
            QListWidget::item {{
                padding: 8px 12px;
                border-radius: {r(6)}px;
                margin: 2px 4px;
            }}
            QListWidget::item:hover {{
                background-color: {hover_color};
            }}
            QListWidget::item:selected {{
                background-color: {selected_bg};
                color: {selected_text};
            }}
        """)

        self._completer_popup.clear()
        self._completer_popup.addItems(titles)
        self._completer_popup.setCurrentRow(0)
         
        # Position the popup below the cursor using text layout geometry
        cursor = self.textCursor()
        block = cursor.block()
        text_layout = block.layout()
        pos_in_block = cursor.position() - block.position()

        block_rect = self.document().documentLayout().blockBoundingRect(block)

        x = 0.0
        y = block_rect.bottom()
        if text_layout:
            line = text_layout.lineForTextPosition(pos_in_block)
            if line.isValid():
                x = text_layout.position().x() + line.cursorToX(pos_in_block)[0]
                y = block_rect.top() + line.y() + line.height()

        doc_point = QPointF(x, y)
        scene_point = self.mapToScene(doc_point)
        views = self.scene().views()
        if views:
            view = views[0]
            screen_pos = view.mapToGlobal(view.mapFromScene(scene_point))

            self._completer_popup.setFixedWidth(200)
            popup_height = min(200, self._completer_popup.count() * 28 + 10)
            self._completer_popup.setFixedHeight(popup_height)
            self._completer_popup.move(screen_pos.x(), screen_pos.y() + 2)
            self._completer_popup.show()

    def _hide_completer(self) -> None:
        if self._completer_popup:
            self._completer_popup.hide()

    def _on_completer_item_clicked(self, item) -> None:
        title = item.text()
        cursor = self.textCursor()
        pos = cursor.position()
        text = self.toPlainText()
        
        prefix = text[:pos]
        match = re.search(r'\[\[([^\]]*)$', prefix)
        if match:
            start = match.start() + 2
            cursor.setPosition(start)
            cursor.setPosition(pos, QTextCursor.MoveMode.KeepAnchor)
            cursor.insertText(title + "]]")
            self.setTextCursor(cursor)
        
        self._hide_completer()
        self.setFocus()

    def _get_table_dropdown_rect(self) -> QRectF | None:
        if not self.is_editing():
            return None
        cursor = self.textCursor()
        table = cursor.currentTable()
        if table is None:
            return None
        doc_layout = self.document().documentLayout()
        table_rect = doc_layout.frameBoundingRect(table)
        return QRectF(table_rect.left(), table_rect.top() - 16, 16, 16)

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
        if not editing:
            self.sync_to_model()
        html_before = self.text_box.html

        cursor = QTextCursor(cast(QTextDocument, self.document()))
        cursor.setPosition(block.position())
        cursor.setPosition(
            block.position() + 1, QTextCursor.MoveMode.KeepAnchor
        )
        cursor.insertText(_CHECKBOX_TOGGLE[block.text()[0]])
        self.sync_to_model()

        # An editing session pushes its own undo step when it ends; a tick made
        # outside one would otherwise be unundoable.
        if not editing:
            scene_obj: Any = self.scene()
            push = getattr(scene_obj, "push_text_html_change", None)
            if callable(push):
                push(self, html_before, text="Toggle checkbox")

    def hoverMoveEvent(self, event) -> None:
        super().hoverMoveEvent(event)
        rect = self._get_table_dropdown_rect()
        if rect is not None and rect.contains(event.pos()):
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
        if self._table_btn_hovered:
            self._table_btn_hovered = False
            rect = self._get_table_dropdown_rect()
            if rect is not None:
                self.update(rect)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            rect = self._get_table_dropdown_rect()
            if rect is not None and rect.contains(event.pos()):
                self._table_btn_pressed = True
                self.update(rect)
                
                # Show menu
                scene_obj: Any = self.scene()
                if scene_obj is not None:
                    menu = self._make_menu()
                    add_row_action = menu.addAction("+ Row below")
                    add_row_action.triggered.connect(
                        lambda checked=False: getattr(
                            scene_obj, "add_table_row_after_cursor", lambda item=None: False
                        )(item=self)
                    )

                    remove_row_action = menu.addAction("- Row")
                    remove_row_action.triggered.connect(
                        lambda checked=False: getattr(
                            scene_obj, "remove_table_row_at_cursor", lambda item=None: False
                        )(item=self)
                    )

                    add_col_action = menu.addAction("+ Col right")
                    add_col_action.triggered.connect(
                        lambda checked=False: getattr(
                            scene_obj,
                            "add_table_column_after_cursor",
                            lambda item=None: False,
                        )(item=self)
                    )

                    remove_col_action = menu.addAction("- Col")
                    remove_col_action.triggered.connect(
                        lambda checked=False: getattr(
                            scene_obj,
                            "remove_table_column_at_cursor",
                            lambda item=None: False,
                        )(item=self)
                    )
                    
                    menu.aboutToHide.connect(self._on_table_menu_hidden)
                    self._exec_menu(menu, event.screenPos())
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
                    scene_obj: Any = self.scene()
                    if scene_obj is not None and hasattr(scene_obj, "request_navigation"):
                        scene_obj.request_navigation(nav_type, name)
                    event.accept()
                    return

        super().mousePressEvent(event)

    def _on_table_menu_hidden(self) -> None:
        self._table_btn_pressed = False
        rect = self._get_table_dropdown_rect()
        if rect is not None:
            self.update(rect)

    def mouseMoveEvent(self, event) -> None:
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
        self._math_dragging = False
        if self._table_btn_pressed:
            self._table_btn_pressed = False
            rect = self._get_table_dropdown_rect()
            if rect is not None:
                self.update(rect)
        super().mouseReleaseEvent(event)
        self._active_latex_capture_range()
        self._notify_format_change()
        self.sync_to_model()

    def keyReleaseEvent(self, event) -> None:
        super().keyReleaseEvent(event)
        self._notify_format_change()

    def _notify_format_change(self) -> None:
        if not self.is_editing():
            return
        cursor = self.textCursor()
        fmt = cursor.charFormat()
        if cursor.hasSelection():
            # charFormat() reports the char *before* position(), which for a
            # backwards selection sits outside it — probe the first selected
            # char instead so the reported style matches what's highlighted.
            probe = QTextCursor(cursor)
            probe.setPosition(cursor.selectionStart() + 1)
            fmt = probe.charFormat()
        bold = fmt.fontWeight() == 700
        italic = fmt.fontItalic()
        underline = fmt.fontUnderline()
        if fmt.hasProperty(QTextFormat.Property.ForegroundBrush):
            color = fmt.foreground().color().name()
        else:
            color = self.defaultTextColor().name()
        scene_obj: Any = self.scene()
        if scene_obj is not None:
            notify = getattr(scene_obj, "notify_text_format", None)
            if callable(notify):
                notify(bold, italic, underline)
            notify_color = getattr(scene_obj, "notify_text_color", None)
            if callable(notify_color):
                notify_color(color)

    def setTextWidth(self, width: float) -> None:  # type: ignore[override]
        super().setTextWidth(width)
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
        if abs(self.rotation()) > 0.01 or self.parentItem() is not None:
            return cap
        scene_obj: Any = self.scene()
        bounds_fn = getattr(scene_obj, "page_bounds_rect", None) if scene_obj else None
        if callable(bounds_fn):
            bounds = bounds_fn()
            if bounds is not None:
                # Less the pad, or growing to the edge would leave the page
                # clamp with a nudge to make.
                cap = min(
                    cap, bounds.right() - self.scenePos().x() - self._INDICATOR_PAD
                )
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
        if doc.blockCount() > self._AUTO_MAX_BLOCKS or doc.rootFrame().childFrames():
            # Long text, or a table that sizes itself: stop auto-fitting.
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
        grew = chars > self._auto_last_chars
        self._auto_last_chars = chars
        if self._auto_at_cap and grew and abs(current - cap) < 0.5:
            return

        # idealWidth() reports the widest laid-out line, which under a set
        # textWidth is the wrapped width; drop the wrap to read the real one.
        doc.setTextWidth(-1)
        natural = doc.idealWidth()
        target = max(self._AUTO_MIN_WIDTH, min(natural + 1.0, cap))
        self._auto_at_cap = natural + 1.0 >= cap
        if abs(target - current) < 0.5:
            doc.setTextWidth(current)
            return
        # Deliberately not self.setTextWidth(): that syncs the model, and a
        # toHtml() per keystroke is exactly what _sync_timer exists to avoid.
        # The same contentsChanged that got us here already armed that timer.
        QGraphicsTextItem.setTextWidth(self, target)
        self.text_box.width = target

    # Padding reserved around the text so the active-state indicator (drawn in
    # paint) has room without ever painting outside boundingRect. Kept constant
    # so the geometry doesn't change on selection (no prepareGeometryChange).
    _INDICATOR_PAD = 3.0

    def boundingRect(self) -> QRectF:
        rect = super().boundingRect()
        if self.is_editing():
            cursor = self.textCursor()
            if cursor.currentTable() is not None:
                # Expand top to include the dropdown icon
                rect = rect.adjusted(0, -20, 0, 0)
        return rect.adjusted(
            -self._INDICATOR_PAD,
            -self._INDICATOR_PAD,
            self._INDICATOR_PAD,
            self._INDICATOR_PAD,
        )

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
        if self.is_editing() and self.textCursor().currentTable() is not None:
            inner = inner.adjusted(0, -20, 0, 0)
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
        x0 = layout.position().x() + line.cursorToX(rel)[0]
        x1 = layout.position().x() + line.cursorToX(end_rel)[0]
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
        # Suppress Qt's default selection/focus indicators so we only draw our own
        if option is not None:
            from PySide6.QtWidgets import QStyle

            option.state &= ~QStyle.StateFlag.State_Selected
            option.state &= ~QStyle.StateFlag.State_HasFocus
        if self._math_editor is not None:
            # An inline equation being edited draws its own caret; letting
            # QGraphicsTextItem also draw the document caret shows two at once.
            self._draw_document_without_caret(painter, option)
        else:
            super().paint(painter, option, widget)
        self._paint_equations(painter, option)

        self._paint_search_flash(painter)

        if self.draws_own_outline():
            self._paint_active_indicator(painter)

        rect = self._get_table_dropdown_rect()
        if rect is not None:
            painter.setPen(Qt.PenStyle.NoPen)
            
            if self._table_btn_pressed:
                painter.setBrush(QColor(60, 60, 60, 220))
            elif self._table_btn_hovered:
                painter.setBrush(QColor(120, 120, 120, 220))
            else:
                painter.setBrush(QColor(100, 100, 100, 200))
                
            painter.drawRoundedRect(rect, 3, 3)
            painter.setPen(QColor(255, 255, 255))
            # Draw a small down arrow
            center = rect.center()
            painter.drawLine(
                QLineF(center.x() - 3, center.y() - 2, center.x(), center.y() + 2)
            )
            painter.drawLine(
                QLineF(center.x(), center.y() + 2, center.x() + 3, center.y() - 2)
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
        painter.save()
        if option is not None and not option.exposedRect.isNull():
            painter.setClipRect(option.exposedRect, Qt.ClipOperation.IntersectClip)
        self._math_painter.draw(painter, cast(QTextDocument, self.document()))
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

        The document is replaced wholesale, so the caret and selection do not
        survive — callers leave a box alone while it is being edited. The sync
        back afterwards is what re-measures the box around its new text.
        """
        self.setHtml(self.text_box.html)
        self.sync_to_model()

    def sync_to_model(self) -> None:
        if self._sync_in_progress:
            return
        # A direct/structural sync supersedes any pending debounced one.
        self._sync_timer.stop()
        self._sync_in_progress = True
        try:
            scene_obj: Any = self.scene()
            if scene_obj is not None:
                clamp = getattr(scene_obj, "clamp_text_item_to_page_bounds", None)
                if callable(clamp):
                    clamp(self)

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

    def _replace_word_at_cursor(self, cursor: QTextCursor, new_word: str) -> None:
        """Replace the selected word with the new word.

        Args:
            cursor: QTextCursor with the word selected.
            new_word: The replacement word.
        """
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

    def contextMenuEvent(self, event: QContextMenuEvent | None) -> None:
        """Handle right-click context menu with spell-check suggestions.

        Args:
            event: The context menu event.
        """
        if event is None:
            return

        # Only show context menu in editing mode
        if not self.is_editing():
            super().contextMenuEvent(event)
            return

        menu = self._make_menu()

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
        insert_table_2_action = menu.addAction("Insert Table (2 columns)")
        insert_table_2_action.triggered.connect(
            lambda checked=False: self._apply_list_or_table_action("table_2")
        )
        insert_table_3_action = menu.addAction("Insert Table (3 columns)")
        insert_table_3_action.triggered.connect(
            lambda checked=False: self._apply_list_or_table_action("table_3")
        )

        self.build_equation_menu(menu)
        self._add_matrix_edit_menu(menu)

        scene_obj: Any = self.scene()
        table = clicked_cursor.currentTable()
        if table is not None and scene_obj is not None:
            table_menu = add_glass_submenu(menu, "Table")

            add_row_action = table_menu.addAction("+ Row below")
            add_row_action.triggered.connect(
                lambda checked=False: getattr(
                    scene_obj, "add_table_row_after_cursor", lambda: False
                )()
            )

            remove_row_action = table_menu.addAction("- Row")
            remove_row_action.triggered.connect(
                lambda checked=False: getattr(
                    scene_obj, "remove_table_row_at_cursor", lambda: False
                )()
            )

            add_col_action = table_menu.addAction("+ Col right")
            add_col_action.triggered.connect(
                lambda checked=False: getattr(
                    scene_obj, "add_table_column_after_cursor", lambda: False
                )()
            )

            remove_col_action = table_menu.addAction("- Col")
            remove_col_action.triggered.connect(
                lambda checked=False: getattr(
                    scene_obj, "remove_table_column_at_cursor", lambda: False
                )()
            )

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
