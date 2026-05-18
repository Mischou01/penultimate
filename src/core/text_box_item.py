"""Graphics item that binds editable text to a TextBox model."""

from __future__ import annotations

import html
import re
import time

from typing import Any, cast

from PyQt6.QtCore import Qt, QRectF, QEvent, QLineF
from PyQt6.QtGui import (
    QColor,
    QKeyEvent,
    QPainter,
    QPen,
    QTextOption,
    QTextCursor,
    QTextCharFormat,
)
from PyQt6.QtGui import QTextDocument, QContextMenuEvent
from PyQt6.QtWidgets import QGraphicsItem, QGraphicsTextItem, QWidget, QMenu

from ..model.text_box import TextBox
from .spell_checker import MultiLanguageSpellChecker


class TextBoxItem(QGraphicsTextItem):
    @staticmethod
    def _list_trigger_prefix_length(text: str) -> tuple[str, int] | None:
        if text in {"-", "*"}:
            return ("bullet", 1)
        if text in {"[]", "[ ]"}:
            return ("checklist", len(text))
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
        self.text_box = text_box
        self._sync_in_progress = False
        self._last_tab_keypress_monotonic = 0.0
        self._spell_highlighter: MultiLanguageSpellChecker | None = None
        cleaned_html = re.sub(
            r"color\s*:\s*(?:#[0-9a-fA-F]{3,8}|rgba?\([^)]+\))\s*;?", "", text_box.html
        )
        self._auto_text_color = "color:" not in cleaned_html.lower()
        self._latex_capture_start_pos: int | None = None
        self.setHtml(cleaned_html)
        self.setPos(text_box.x, text_box.y)
        self.setRotation(text_box.rotation)
        self.setTextWidth(text_box.width)
        self.setTabChangesFocus(False)
        doc = cast(QTextDocument, self.document())
        doc.setDefaultTextOption(
            QTextOption(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        )
        doc.contentsChanged.connect(self.sync_to_model)

        # Initialize spell checker (disabled by default)
        self._spell_highlighter = MultiLanguageSpellChecker(doc, language="en")
        self._spell_highlighter.disable()

        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsFocusable, True)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)

    def apply_theme_text_color(
        self, color: str, *, update_existing_if_auto: bool = True
    ) -> None:
        qcolor = QColor(color)
        if not qcolor.isValid():
            return
        self.setDefaultTextColor(qcolor)

    def mark_text_color_custom(self) -> None:
        self._auto_text_color = False

    def begin_editing(self) -> None:
        self.prepareGeometryChange()
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextEditorInteraction)
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self._last_tab_keypress_monotonic = 0.0

    def end_editing(self) -> None:
        self.prepareGeometryChange()
        cursor = self.textCursor()
        if cursor.hasSelection():
            cursor.clearSelection()
            self.setTextCursor(cursor)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, True)
        self._last_tab_keypress_monotonic = 0.0

    def is_editing(self) -> bool:
        return bool(
            self.textInteractionFlags() & Qt.TextInteractionFlag.TextEditorInteraction
        )

    def focusOutEvent(self, event) -> None:
        if event.reason() == Qt.FocusReason.ActiveWindowFocusReason:
            super().focusOutEvent(event)
            return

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
        if action == "checklist":
            method = getattr(scene_obj, "insert_checklist", None)
            return bool(method()) if callable(method) else False
        if action == "table_2":
            method = getattr(scene_obj, "insert_text_table", None)
            return bool(method(columns=2)) if callable(method) else False
        if action == "table_3":
            method = getattr(scene_obj, "insert_text_table", None)
            return bool(method(columns=3)) if callable(method) else False
        return False

    def _handle_auto_list_trigger_space(self) -> bool:
        cursor = self.textCursor()
        if cursor.hasSelection():
            return False
        block_text = cursor.block().text()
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

    def mouseDoubleClickEvent(self, event) -> None:
        self.begin_editing()
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event: QKeyEvent | None) -> None:
        if event is None:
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
        if self.is_latex_capture_shortcut(event):
            cursor = self.textCursor()
            start = cursor.position()
            cursor.insertText("\\")
            self.setTextCursor(cursor)
            self._start_latex_capture_at(start)
            event.accept()
            return
        if (
            event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}
            and self._active_latex_capture_range() is not None
        ):
            if self._commit_active_latex_capture():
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
        if (
            event.key() == Qt.Key.Key_Tab
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
        ):
            cursor = self.textCursor()
            in_table = cursor.currentTable() is not None
            now = time.monotonic()
            quick_repeat = (now - self._last_tab_keypress_monotonic) <= 0.45
            self._last_tab_keypress_monotonic = now
            if quick_repeat and not in_table:
                handled = False
                scene_obj: Any = self.scene()
                if scene_obj is not None:
                    cursor.deletePreviousChar()
                    self.setTextCursor(cursor)
                    insert_table = getattr(scene_obj, "insert_text_table", None)
                    if callable(insert_table):
                        handled = bool(insert_table(columns=2))
                if handled:
                    event.accept()
                    return
            # Always accept Tab to prevent focus switching in CanvasView
            super().keyPressEvent(event)
            event.accept()
            return
        if self.is_backslash_input_event(event):
            if (
                event.text() == "\\"
                and event.modifiers() != Qt.KeyboardModifier.NoModifier
            ):
                cursor = self.textCursor()
                start = cursor.position()
                cursor.insertText("\\")
                self.setTextCursor(cursor)
                self._start_latex_capture_at(start)
                event.accept()
                return
            super().keyPressEvent(event)
            cursor = self.textCursor()
            start = cursor.position() - 1
            if start >= 0 and self.toPlainText()[start : start + 1] == "\\":
                self._start_latex_capture_at(start)
            return
        super().keyPressEvent(event)
        self._active_latex_capture_range()

    def mousePressEvent(self, event) -> None:
        if self.is_editing():
            cursor = self.textCursor()
            table = cursor.currentTable()
            if table is not None:
                doc_layout = self.document().documentLayout()
                table_rect = doc_layout.frameBoundingRect(table)
                # Dropdown icon rect: top-left corner above the table or inside
                icon_rect = QRectF(table_rect.left(), table_rect.top() - 16, 16, 16)
                if icon_rect.contains(event.pos()):
                    # Show menu
                    scene_obj: Any = self.scene()
                    if scene_obj is not None:
                        menu = QMenu()
                        add_row_action = menu.addAction("+ Row below")
                        add_row_action.triggered.connect(
                            lambda checked=False: getattr(
                                scene_obj, "add_table_row_after_cursor", lambda: False
                            )()
                        )

                        remove_row_action = menu.addAction("- Row")
                        remove_row_action.triggered.connect(
                            lambda checked=False: getattr(
                                scene_obj, "remove_table_row_at_cursor", lambda: False
                            )()
                        )

                        add_col_action = menu.addAction("+ Col right")
                        add_col_action.triggered.connect(
                            lambda checked=False: getattr(
                                scene_obj,
                                "add_table_column_after_cursor",
                                lambda: False,
                            )()
                        )

                        remove_col_action = menu.addAction("- Col")
                        remove_col_action.triggered.connect(
                            lambda checked=False: getattr(
                                scene_obj,
                                "remove_table_column_at_cursor",
                                lambda: False,
                            )()
                        )
                        menu.exec(event.screenPos())
                        event.accept()
                        return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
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
        bold = fmt.fontWeight() == 700
        italic = fmt.fontItalic()
        underline = fmt.fontUnderline()
        scene_obj: Any = self.scene()
        if scene_obj is not None:
            notify = getattr(scene_obj, "notify_text_format", None)
            if callable(notify):
                notify(bold, italic, underline)

    def setTextWidth(self, width: float) -> None:  # type: ignore[override]
        super().setTextWidth(width)
        self.text_box.width = width
        self.sync_to_model()

    def boundingRect(self) -> QRectF:
        rect = super().boundingRect()
        if self.is_editing():
            cursor = self.textCursor()
            if cursor.currentTable() is not None:
                # Expand top to include the dropdown icon
                return rect.adjusted(0, -20, 0, 0)
        return rect

    def paint(
        self, painter: QPainter | None, option, widget: QWidget | None = None
    ) -> None:
        if painter is None:
            return
        # Suppress Qt's default selection/focus indicators so we only draw our own
        if option is not None:
            from PyQt6.QtWidgets import QStyle

            option.state &= ~QStyle.StateFlag.State_Selected
            option.state &= ~QStyle.StateFlag.State_HasFocus
        super().paint(painter, option, widget)
        if self.isSelected():
            scene = self.scene()
            sel_color = QColor(0, 120, 215, 220)
            if scene is not None:
                scene_obj: Any = scene
                sel_color = QColor(
                    getattr(scene_obj, "selection_outline_color", sel_color)
                )
            pen = QPen(sel_color, 1.4, Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            rect = self.boundingRect()
            inset = min(1.0, rect.width() * 0.5, rect.height() * 0.5)
            painter.drawRect(rect.adjusted(inset, inset, -inset, -inset))

        if self.is_editing():
            cursor = self.textCursor()
            table = cursor.currentTable()
            if table is not None:
                doc_layout = self.document().documentLayout()
                table_rect = doc_layout.frameBoundingRect(table)
                icon_rect = QRectF(table_rect.left(), table_rect.top() - 16, 16, 16)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(100, 100, 100, 200))
                painter.drawRoundedRect(icon_rect, 3, 3)
                painter.setPen(QColor(255, 255, 255))
                # Draw a small down arrow
                center = icon_rect.center()
                painter.drawLine(
                    QLineF(center.x() - 3, center.y() - 2, center.x(), center.y() + 2)
                )
                painter.drawLine(
                    QLineF(center.x(), center.y() + 2, center.x() + 3, center.y() - 2)
                )

    def sync_to_model(self) -> None:
        if self._sync_in_progress:
            return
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

        if self.textCursor().hasSelection():
            super().contextMenuEvent(event)
            return

        menu = QMenu()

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
        if hit_pos >= 0:
            clicked_cursor = self.textCursor()
            clicked_cursor.setPosition(hit_pos)
            self.setTextCursor(clicked_cursor)
        else:
            clicked_cursor = self.textCursor()

        cursor_at_pos = QTextCursor(clicked_cursor)

        # Select word under cursor
        cursor_at_pos.select(QTextCursor.SelectionType.WordUnderCursor)
        word = cursor_at_pos.selectedText().strip()

        # Show spell-check suggestions if applicable
        suggestions_added = False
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
                    suggestions_added = True

                if suggestions_added:
                    menu.addSeparator()

        # Add standard edit actions
        cut_action = menu.addAction("Cut")
        cut_action.setEnabled(clicked_cursor.hasSelection())
        cut_action.triggered.connect(lambda: self.cut())

        copy_action = menu.addAction("Copy")
        copy_action.setEnabled(clicked_cursor.hasSelection())
        copy_action.triggered.connect(lambda: self.copy())

        paste_action = menu.addAction("Paste")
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

        scene_obj: Any = self.scene()
        table = clicked_cursor.currentTable()
        if table is not None and scene_obj is not None:
            table_menu = menu.addMenu("Table")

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
        menu.exec(event.screenPos())
