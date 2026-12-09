"""Central, rebindable keyboard-shortcut registry.

Every global shortcut is declared once in ``SHORTCUT_DEFS`` with a stable id,
human label, and category. ``ShortcutManager`` builds a ``QAction`` per id,
applies the user's saved overrides (QSettings), and lets the settings UI rebind
them live — no restart required.
"""

from __future__ import annotations

from typing import Callable, NamedTuple

from PySide6.QtCore import QObject, QSettings, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QWidget


class ShortcutDef(NamedTuple):
    id: str
    label: str
    category: str
    default: str
    # The feature this shortcut belongs to, when it is one that can be switched
    # off. Named so the editor can say *why* a row is greyed out rather than
    # just refusing to work.
    requires: str = ""


# Order here is the order shown in the editor (grouped by category).
SHORTCUT_DEFS: list[ShortcutDef] = [
    ShortcutDef("undo", "Undo", "Editing", "Ctrl+Z"),
    ShortcutDef("redo", "Redo", "Editing", "Ctrl+Shift+Z"),
    ShortcutDef("redo_alt", "Redo (alternate)", "Editing", "Ctrl+Y"),
    ShortcutDef("bullet_list", "Bullet list", "Editing", "Ctrl+Shift+8"),
    ShortcutDef("numbered_list", "Numbered list", "Editing", "Ctrl+Shift+7"),
    ShortcutDef("checklist", "Checklist", "Editing", "Ctrl+Shift+9"),
    ShortcutDef("highlight_text", "Highlight text", "Editing", "Ctrl+H"),
    ShortcutDef("new", "New notebook", "File", "Ctrl+N"),
    # Shift/Alt rather than a bare Ctrl+letter: shortcuts are dispatched before
    # the focused widget sees the key, so a plain combo would be taken away from
    # every text box in the app.
    ShortcutDef("new_page", "New page", "File", "Ctrl+Shift+N"),
    ShortcutDef("new_section", "New section", "File", "Ctrl+Alt+N"),
    ShortcutDef("open", "Open notebook", "File", "Ctrl+O"),
    ShortcutDef("save", "Save", "File", "Ctrl+S"),
    ShortcutDef("save_as", "Save as", "File", "Ctrl+Shift+S"),
    ShortcutDef("export_pdf", "Export (PDF, PNG, SVG, web)", "File", "Ctrl+E"),
    # The conventional Ctrl+P is the graph plotter and Ctrl+Shift+P edits
    # presentation frames — both predate this. Rebindable in Settings.
    ShortcutDef("print", "Print", "File", "Ctrl+P"),
    ShortcutDef("zoom_in", "Zoom in", "View & Zoom", "Ctrl++"),
    ShortcutDef("zoom_out", "Zoom out", "View & Zoom", "Ctrl+Alt+-"),
    ShortcutDef("zoom_reset", "Reset zoom", "View & Zoom", "Ctrl+0"),
    ShortcutDef("graph_view", "Open graph view", "View & Zoom", "Ctrl+G"),
    ShortcutDef("graph_plotter", "Open graph plotter", "View & Zoom", "Ctrl+Alt+P"),
    ShortcutDef("toggle_fullscreen", "Toggle fullscreen", "View & Zoom", "F11"),
    ShortcutDef("find", "Find in notebook", "Navigation", "Ctrl+F"),
    # The one shortcut worth learning if you learn none of the others: it can
    # fire every other entry in this list by name.
    ShortcutDef("command_palette", "Command palette", "Navigation", "Ctrl+K"),
    # A bare F-key so it still works in fullscreen, where the notebook sidebar
    # is the only way to another page or section.
    ShortcutDef("toggle_sidebar", "Show/hide the notebook sidebar", "Navigation", "F9"),
    ShortcutDef("next_page", "Next page", "Navigation", "Ctrl+Tab"),
    ShortcutDef("prev_page", "Previous page", "Navigation", "Shift+Tab"),
    ShortcutDef("close_tab", "Close tab", "Navigation", "Ctrl+W"),
    ShortcutDef("split_view", "Split the canvas in two", "Navigation", "Ctrl+\\"),
    ShortcutDef("start_page", "Start page", "Navigation", "Ctrl+D"),
    ShortcutDef("guide", "Open the Guide", "Navigation", "F1"),
    ShortcutDef("tool_pen", "Pen tool", "Tools", "Ctrl+Shift+1"),
    ShortcutDef("tool_highlighter", "Highlighter tool", "Tools", "Ctrl+Shift+2"),
    ShortcutDef("tool_eraser", "Eraser tool", "Tools", "Ctrl+Shift+3"),
    ShortcutDef("tool_select", "Select tool", "Tools", "Ctrl+Shift+4"),
    ShortcutDef("tool_text", "Text tool", "Tools", "Ctrl+Shift+5"),
    ShortcutDef("tool_laser", "Laser pointer tool", "Tools", "Ctrl+Shift+6"),
    # Not the mnemonic Ctrl+A: shortcuts are dispatched before the focused
    # widget sees the key, so it would shadow select-all in every text box and
    # the equation editor's own (MathEditor.select_all).
    ShortcutDef(
        "voice_orb",
        "Voice assistant",
        "Tools",
        "Ctrl+Shift+A",
        requires="Voice assistant",
    ),
    # No canvas menu carries this: strokes have never had a context menu, and
    # the shortcuts panel is where a canvas action gets discovered here.
    ShortcutDef(
        "copy_ink_as_text",
        "Copy selected handwriting as text",
        "Editing",
        "Ctrl+Shift+C",
        requires="Handwriting search",
    ),
    ShortcutDef(
        "presentation_panel", "Edit presentation frames", "Presentation", "Ctrl+Shift+P"
    ),
    # The AI Studio. Only the panel, its full-window view and review carry a
    # key; the actions are for the palette, where they are found by name
    # ("explain", "flashcards").
    ShortcutDef("studio_toggle", "AI Studio", "Studio", "Ctrl+J", requires="AI Studio"),
    ShortcutDef(
        "studio_fullscreen", "AI Studio fills the window", "Studio", "Ctrl+Shift+J", requires="AI Studio"
    ),
    ShortcutDef(
        "studio_review", "Review due flashcards", "Studio", "Ctrl+Shift+R", requires="AI Studio"
    ),
    ShortcutDef("studio_explain", "Explain the selection", "Studio", "", requires="AI Studio"),
    ShortcutDef(
        "studio_flashcards", "Make flashcards from the selection", "Studio", "", requires="AI Studio"
    ),
    ShortcutDef("studio_summarize", "Summarize this page", "Studio", "", requires="AI Studio"),
    ShortcutDef("present_start", "Present from the start", "Presentation", "F5"),
    ShortcutDef("present_here", "Present from this frame", "Presentation", "Shift+F5"),
    ShortcutDef("present_rehearse", "Rehearse the timing", "Presentation", "Ctrl+F5"),
]

_SETTINGS_GROUP = "shortcuts"


def _normalize(key: str) -> str:
    """Round-trip a key string through QKeySequence for a canonical form."""
    return QKeySequence(key).toString(QKeySequence.SequenceFormat.PortableText)


class ShortcutManager(QObject):
    availability_changed = Signal(str, bool)  # action id, available

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self._host = host
        self._defs = {d.id: d for d in SHORTCUT_DEFS}
        self._actions: dict[str, QAction] = {}
        self._unavailable: set[str] = set()
        self._overrides: dict[str, str] = self._load_overrides()

    # ── registration ────────────────────────────────────────────────
    def register(self, action_id: str, callback: Callable[[], None]) -> None:
        action = QAction(self._host)
        action.setShortcut(QKeySequence(self.binding(action_id)))
        action.setEnabled(action_id not in self._unavailable)
        action.triggered.connect(callback)
        self._host.addAction(action)
        self._actions[action_id] = action

    def set_available(self, action_id: str, available: bool) -> None:
        """Stand a shortcut down, for a feature that has been switched off.

        A disabled QAction's key never fires and neither does :meth:`trigger`,
        so an opt-out is honoured on every road into the feature rather than
        only on the one the caller happened to think of. The binding and any
        rebinding of it survive, so switching the feature back on restores what
        the user chose.

        Recorded whether or not the id is registered yet, and announced, so the
        shortcut editor can grey the row out the moment the feature is switched
        off rather than showing a key that does nothing.
        """
        if available == self.is_available(action_id):
            return
        if available:
            self._unavailable.discard(action_id)
        else:
            self._unavailable.add(action_id)
        action = self._actions.get(action_id)
        if action is not None:
            action.setEnabled(available)
        self.availability_changed.emit(action_id, available)

    def is_available(self, action_id: str) -> bool:
        return action_id not in self._unavailable

    def trigger(self, action_id: str) -> bool:
        """Fire a shortcut without the key being pressed. False if unregistered.

        What the voice assistant speaks through, so a spoken command and its
        key take the same road and there is only ever one of them to maintain.
        """
        action = self._actions.get(action_id)
        if action is None or not action.isEnabled():
            return False
        action.trigger()
        return True

    # ── queries ─────────────────────────────────────────────────────
    def definitions(self) -> list[ShortcutDef]:
        return list(SHORTCUT_DEFS)

    def label(self, action_id: str) -> str:
        d = self._defs.get(action_id)
        return d.label if d else action_id

    def default_binding(self, action_id: str) -> str:
        d = self._defs.get(action_id)
        return d.default if d else ""

    def binding(self, action_id: str) -> str:
        return self._overrides.get(action_id, self.default_binding(action_id))

    def find_conflict(self, action_id: str, key: str) -> str | None:
        """Return the id of another shortcut already bound to ``key``."""
        if not key:
            return None
        target = _normalize(key)
        for d in SHORTCUT_DEFS:
            if d.id == action_id:
                continue
            if _normalize(self.binding(d.id)) == target:
                return d.id
        return None

    # ── mutation ────────────────────────────────────────────────────
    def set_binding(self, action_id: str, key: str) -> None:
        key = _normalize(key.strip()) if key else ""
        if key == self.default_binding(action_id):
            self._overrides.pop(action_id, None)
        else:
            self._overrides[action_id] = key
        action = self._actions.get(action_id)
        if action is not None:
            action.setShortcut(QKeySequence(key))
        self._save_overrides()

    def reset(self, action_id: str) -> None:
        self.set_binding(action_id, self.default_binding(action_id))

    def reset_all(self) -> None:
        for action_id in list(self._defs):
            self.reset(action_id)

    # ── persistence ─────────────────────────────────────────────────
    def _load_overrides(self) -> dict[str, str]:
        settings = QSettings("Penultimate", "NoteTaking")
        settings.beginGroup(_SETTINGS_GROUP)
        overrides: dict[str, str] = {}
        for action_id in self._defs:
            value = settings.value(action_id, "", type=str)
            if value:
                overrides[action_id] = value
        settings.endGroup()
        return overrides

    def _save_overrides(self) -> None:
        settings = QSettings("Penultimate", "NoteTaking")
        settings.beginGroup(_SETTINGS_GROUP)
        settings.remove("")  # clear stale keys, then rewrite current overrides
        for action_id, key in self._overrides.items():
            settings.setValue(action_id, key)
        settings.endGroup()
