"""Dialog for viewing and rebinding keyboard shortcuts."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeySequence
from PyQt6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..core.shortcuts import ShortcutManager


class ShortcutsDialog(QDialog):
    def __init__(
        self,
        manager: ShortcutManager,
        palette: dict[str, str] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._manager = manager
        self._palette = palette or {}
        self._edits: dict[str, QKeySequenceEdit] = {}

        self.setWindowTitle("Keyboard Shortcuts")
        self.setMinimumSize(440, 540)
        self._build_ui()
        self._apply_theme()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        intro = QLabel(
            "Click a shortcut and press the new key combination. "
            "Press Backspace to clear."
        )
        intro.setObjectName("scIntro")
        intro.setWordWrap(True)
        root.addWidget(intro)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        scroll.setWidget(content)
        root.addWidget(scroll, stretch=1)

        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(6)

        current_category: str | None = None
        grid: QGridLayout | None = None
        for d in self._manager.definitions():
            if d.category != current_category:
                current_category = d.category
                header = QLabel(d.category)
                header.setProperty("scSection", "true")
                body.addWidget(header)
                grid = QGridLayout()
                grid.setHorizontalSpacing(8)
                grid.setVerticalSpacing(6)
                grid.setColumnStretch(0, 1)
                body.addLayout(grid)

            assert grid is not None
            row = grid.rowCount()

            label = QLabel(d.label)
            grid.addWidget(label, row, 0)

            edit = QKeySequenceEdit()
            edit.setMaximumSequenceLength(1)
            edit.setKeySequence(QKeySequence(self._manager.binding(d.id)))
            edit.editingFinished.connect(
                lambda action_id=d.id: self._on_edited(action_id)
            )
            self._edits[d.id] = edit
            grid.addWidget(edit, row, 1)

            reset_btn = QPushButton("Default")
            reset_btn.setObjectName("scResetBtn")
            reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            reset_btn.clicked.connect(
                lambda _checked, action_id=d.id: self._reset_one(action_id)
            )
            grid.addWidget(reset_btn, row, 2)

        body.addStretch()

        footer = QHBoxLayout()
        reset_all = QPushButton("Reset all to defaults")
        reset_all.setObjectName("scResetAll")
        reset_all.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_all.clicked.connect(self._reset_all)
        footer.addWidget(reset_all)
        footer.addStretch()
        close_btn = QPushButton("Close")
        close_btn.setObjectName("scClose")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        root.addLayout(footer)

    # ── handlers ─────────────────────────────────────────────────────
    def _on_edited(self, action_id: str) -> None:
        edit = self._edits[action_id]
        seq = edit.keySequence()
        key = seq.toString(QKeySequence.SequenceFormat.PortableText)

        if key:
            conflict = self._manager.find_conflict(action_id, key)
            if conflict is not None:
                # Reclaim the combo: clear it from the other shortcut.
                self._manager.set_binding(conflict, "")
                other = self._edits.get(conflict)
                if other is not None:
                    other.blockSignals(True)
                    other.clear()
                    other.blockSignals(False)

        self._manager.set_binding(action_id, key)
        # Reflect the canonical stored value back into the field.
        edit.blockSignals(True)
        edit.setKeySequence(QKeySequence(self._manager.binding(action_id)))
        edit.blockSignals(False)

    def _reset_one(self, action_id: str) -> None:
        self._manager.reset(action_id)
        edit = self._edits[action_id]
        edit.blockSignals(True)
        edit.setKeySequence(QKeySequence(self._manager.binding(action_id)))
        edit.blockSignals(False)

    def _reset_all(self) -> None:
        self._manager.reset_all()
        for action_id, edit in self._edits.items():
            edit.blockSignals(True)
            edit.setKeySequence(QKeySequence(self._manager.binding(action_id)))
            edit.blockSignals(False)

    # ── theming ──────────────────────────────────────────────────────
    def _apply_theme(self) -> None:
        p = self._palette
        if not p:
            return
        self.setStyleSheet(f"""
            QDialog {{
                background: {p["settings_bg"]};
            }}
            QLabel {{
                color: {p["text"]};
                font-family: 'Segoe UI', 'Inter', sans-serif;
                font-size: 13px;
            }}
            QLabel#scIntro {{
                color: {p["muted_text"]};
            }}
            QLabel[scSection="true"] {{
                font-weight: 700;
                font-size: 12px;
                color: {p["checked_border"]};
                text-transform: uppercase;
                letter-spacing: 0.5px;
                margin-top: 8px;
            }}
            QKeySequenceEdit QLineEdit, QKeySequenceEdit {{
                background: {p["control"]};
                border: 1px solid {p["control_border"]};
                border-radius: 6px;
                color: {p["text"]};
                padding: 4px 8px;
                min-width: 120px;
            }}
            QPushButton {{
                background: {p["chip"]};
                border: 1px solid {p["control_border"]};
                border-radius: 6px;
                color: {p["text"]};
                padding: 6px 12px;
                font-size: 12px;
            }}
            QPushButton:hover {{
                background: {p["hover"]};
                border-color: {p["checked_border"]};
            }}
            QScrollArea {{ border: none; background: transparent; }}
            QScrollBar:vertical {{
                border: none; background: transparent; width: 8px; margin: 0px;
            }}
            QScrollBar::handle:vertical {{
                background: {p["control_border"]};
                min-height: 20px; border-radius: 4px;
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0px;
            }}
        """)
