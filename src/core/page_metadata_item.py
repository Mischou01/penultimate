"""Graphics item for page metadata (tags and links) shown under the title."""

from __future__ import annotations

import re
from typing import Any

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QTextCharFormat, QSyntaxHighlighter
from PyQt6.QtWidgets import QGraphicsItem, QGraphicsTextItem, QListWidget, QFrame


class MetadataHighlighter(QSyntaxHighlighter):
    def __init__(self, document):
        super().__init__(document)
        self.link_format = QTextCharFormat()

        self.tag_format = QTextCharFormat()
        
        self.set_dark_mode(True)

    def set_dark_mode(self, dark: bool) -> None:
        if dark:
            self.link_format.setForeground(QColor("#e0875f"))
            self.tag_format.setForeground(QColor("#d6a444"))   # warm amber
        else:
            self.link_format.setForeground(QColor("#c15f3c"))
            self.tag_format.setForeground(QColor("#a9772a"))   # deep amber
        self.rehighlight()

    def highlightBlock(self, text: str) -> None:
        for match in re.finditer(r'\[\[(.*?)\]\]', text):
            if not match.group(1).strip():
                continue
            self.setFormat(match.start(), match.end() - match.start(), self.link_format)
        for match in re.finditer(r'#\w+', text):
            self.setFormat(match.start(), match.end() - match.start(), self.tag_format)


class PageMetadataItem(QGraphicsTextItem):
    """Editable area for tags (#tag) and links ([[Page Title]]) below the header."""

    def __init__(self, tags: list[str], parent: QGraphicsItem | None = None):
        super().__init__(parent)
        self._editing = False
        self._before_edit_text = " ".join(tags)
        
        font = QFont(self.font())
        font.setPointSizeF(11.0)
        self.setFont(font)
        
        self.setPlainText(self._before_edit_text)
        self.setToolTip("How it works:\n"
                        "- #tag: Groups this page under a central tag node\n"
                        "- [[Page Title]]: Creates a clickable link to another page\n"
                        "Connections appear in the Graph View (Ctrl+G)")
        
        self.setZValue(8_000)
        self.setTabChangesFocus(False)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, False)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsFocusable, True)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        
        self._highlighter = MetadataHighlighter(self.document())
        self._completer_popup: QListWidget | None = None
        self.document().contentsChanged.connect(self._on_contents_changed)

    def _on_contents_changed(self) -> None:
        if self._editing:
            # Re-position while typing to keep it centered
            scene_obj: Any = self.scene()
            if scene_obj and hasattr(scene_obj, "_position_page_header_item"):
                scene_obj._position_page_header_item()

    def apply_theme_text_color(self, color: str) -> None:
        qcolor = QColor(color)
        if qcolor.isValid():
            self.setDefaultTextColor(qcolor)

    def set_theme_mode(self, dark: bool) -> None:
        """Update highlighter and completer colors for the current theme."""
        if hasattr(self, "_highlighter"):
            self._highlighter.set_dark_mode(dark)
        
        if self._completer_popup is not None:
            bg = "#262624" if dark else "#fdfcf8"
            border = "#3e3e38" if dark else "#dad9d4"
            text = "#e8e5dc" if dark else "#3d3929"
            hover = "#383836" if dark else "#f1ede2"
            
            self._completer_popup.setStyleSheet(f"""
                QListWidget {{
                    background-color: {bg};
                    border: 1px solid {border};
                    border-radius: 8px;
                    color: {text};
                    outline: none;
                }}
                QListWidget::item {{
                    padding: 8px 12px;
                    border-radius: 6px;
                    margin: 2px 4px;
                }}
                QListWidget::item:hover {{
                    background-color: {hover};
                }}
                QListWidget::item:selected {{
                    background-color: #c96442;
                    color: #fffaf6;
                }}
            """)

    def begin_editing(self) -> None:
        if self._editing:
            return
        self._editing = True
        self._before_edit_text = self.toPlainText()
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextEditorInteraction)
        self.setFocus(Qt.FocusReason.MouseFocusReason)

    def _commit_editing(self) -> None:
        text = self.toPlainText().strip()
        self._editing = False
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        
        # Parse tags
        tags = re.findall(r'#(\w+)', text)
        
        scene_obj: Any = self.scene()
        if scene_obj and hasattr(scene_obj, "update_page_tags"):
            scene_obj.update_page_tags(tags)
        
        # We keep the raw text (including links) in the plaintext for display
        # The links are handled by the same logic that parses all text boxes for links

    def _get_link_or_tag_at_pos(self, pos: int) -> tuple[str, str] | None:
        if pos < 0:
            return None
        plain_text = self.toPlainText()
        for match in re.finditer(r'\[\[(.*?)\]\]', plain_text):
            if match.start() <= pos < match.end():
                if not match.group(1).strip():
                    continue
                return ("page", match.group(1))
        for match in re.finditer(r'#(\w+)', plain_text):
            if match.start() <= pos < match.end():
                return ("tag", match.group(1))
        return None

    def _revert_editing(self) -> None:
        self.setPlainText(self._before_edit_text)
        self._editing = False
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)

    def mouseDoubleClickEvent(self, event) -> None:
        self.begin_editing()
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event) -> None:
        if event is not None and event.button() == Qt.MouseButton.LeftButton:
            if not self._editing:
                hit_pos = self.document().documentLayout().hitTest(event.pos(), Qt.HitTestAccuracy.ExactHit)
                target = self._get_link_or_tag_at_pos(hit_pos)
                if target is not None:
                    nav_type, name = target
                    scene_obj: Any = self.scene()
                    if scene_obj and hasattr(scene_obj, "request_navigation"):
                        scene_obj.request_navigation(nav_type, name)
                    event.accept()
                    return
            event.accept()
        super().mousePressEvent(event)

    def hoverMoveEvent(self, event) -> None:
        if not self._editing:
            hit_pos = self.document().documentLayout().hitTest(event.pos(), Qt.HitTestAccuracy.ExactHit)
            if self._get_link_or_tag_at_pos(hit_pos) is not None:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self.unsetCursor()
        super().hoverMoveEvent(event)

    def hoverLeaveEvent(self, event) -> None:
        self.unsetCursor()
        super().hoverLeaveEvent(event)

    def focusOutEvent(self, event) -> None:
        self._hide_completer()
        super().focusOutEvent(event)
        if self._editing:
            self._commit_editing()

    def keyPressEvent(self, event: QKeyEvent | None) -> None:
        if event is None:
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

        if self._editing and event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            # Allow newlines? Maybe not for metadata.
            self._commit_editing()
            event.accept()
            return
        if self._editing and event is not None and event.key() == Qt.Key.Key_Escape:
            self._revert_editing()
            event.accept()
            return
        super().keyPressEvent(event)
        self._check_for_completer()

    def _check_for_completer(self) -> None:
        if not self._editing:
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
            self._completer_popup.setStyleSheet("""
                QListWidget {
                    background-color: #262624;
                    border: 1px solid #3e3e38;
                    border-radius: 6px;
                    color: #e8e5dc;
                    outline: none;
                }
                QListWidget::item {
                    padding: 6px 10px;
                    border-radius: 4px;
                    margin: 2px;
                }
                QListWidget::item:hover {
                    background-color: #383836;
                }
                QListWidget::item:selected {
                    background-color: #c96442;
                    color: #fffaf6;
                }
            """)

        self._completer_popup.clear()
        self._completer_popup.addItems(titles)
        self._completer_popup.setCurrentRow(0)
        
        views = self.scene().views()
        if not views:
            return
        view = views[0]
        
        rect = self.boundingRect()
        bottom_left = rect.bottomLeft()
        screen_pos = view.mapToGlobal(view.mapFromScene(self.mapToScene(bottom_left)))
        
        self._completer_popup.setFixedWidth(200)
        self._completer_popup.setFixedHeight(min(200, self._completer_popup.count() * 28 + 10))
        self._completer_popup.move(screen_pos)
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
