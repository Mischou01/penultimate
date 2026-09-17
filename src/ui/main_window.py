"""Main application window — wires canvas, toolbar, sidebar, and file I/O."""

from __future__ import annotations

from dataclasses import fields as dataclass_fields
from datetime import date, datetime, timedelta
from pathlib import Path
from math import ceil
from typing import TYPE_CHECKING, Any, Callable, cast
import hashlib
import importlib.util
import json
import shlex
import shutil
import sys
import tempfile
import subprocess
import time
import uuid

from PySide6.QtCore import QEvent as QtEvent
from PySide6.QtCore import (
    QBuffer,
    QByteArray,
    QFile,
    QIODevice,
    QMarginsF,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSettings,
    QSize,
    QSizeF,
    QTimer,
)
from PySide6.QtGui import (
    QColor,
    QImage,
    QImageReader,
    QPageLayout,
    QPageSize,
    QPainter,
    QPdfWriter,
    QPixmap,
)
from PySide6.QtPrintSupport import QPrinter
from PySide6.QtSvg import QSvgGenerator
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QDialog,
    QDialogButtonBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..core.accent import accent, set_accent
from ..core.canvas_scene import CanvasScene
from ..core.canvas_view import CanvasView
from ..core.glass_menu import set_glass_theme
from ..core.glass_tooltip import set_theme as set_tooltip_theme
from ..core.glass_popup import (
    blur_pixmap,
    close_active_popups,
    css_radius,
    is_plain,
    set_ui_style,
)
from ..core import crash_guard, recent_notebooks
from ..core.island import paint_island
from ..core.preferences import flush as flush_prefs, get_pref, set_pref
from ..core.qt_compat import is_deleted
from ..core.text_box_item import canonical_html
from ..core.undo import TEXT
from ..core.publish_task import Publisher
from ..core.update_check import UpdateChecker
from ..core.sliding_pill import hover_colors
from ..core.shortcuts import ShortcutManager
from ..core.text_search import search_notebook
from ..core.workspace_watcher import WorkspaceWatcher, read_metadata
from .page_html import render_page
from ..core.tools import (
    EraserTool,
    HighlighterTool,
    PenTool,
    SelectTool,
    TextTool,
    ToolType,
)
from ..io import sync
from ..io.publish import (
    DEFAULT_BRANCH,
    PublishError,
    Target,
    gh_account,
    has_gh,
    repo_name_for,
    unpublish,
)
from ..io.site import RenderedSection, build_site
from ..io.file_io import (
    save_workspace,
    save_workspace_metadata_checkpoint,
    refresh_workspace_metadata,
    load_workspace,
    save_page,
    rename_section,
    rename_page,
    move_page_file,
    delete_page_file,
    delete_section_dir,
    section_dir_name,
)
from ..io.history import (
    history_dir,
    list_snapshots,
    page_versions as history_page_versions,
    prune as prune_history,
    read_object as read_history_object,
    restore_page as history_restore_page,
    snapshot as take_snapshot,
    usage_bytes as history_usage_bytes,
)
from ..io.trash import (
    discard_entry as discard_trash_entry,
    empty_trash,
    list_entries as list_trash_entries,
    purge_expired,
    read_entry as read_trash_entry,
)
from ..model.media_item import MediaItem
from ..model.notebook import Notebook
from ..model.page import (
    BackgroundStyle,
    MM_TO_PX,
    PAGE_SIZES_MM,
    Page,
    PageLayout,
    RulerStyle,
)
from ..model.section import Section
from ..model.text_box import TextBox
from ..core import page_deck
from ..core.presentation import PresentationController
from ..io.import_sources import (
    SOURCES,
    ImportResult,
    ImportSource,
    common_root,
    find_files,
    merge_into,
    read_files,
    source_for,
)
from ..ui.empty_state import EmptyStateView
from ..core.glass_dialog import (
    glass_choose,
    glass_confirm,
    glass_gauntlet,
    glass_info,
    glass_number,
    glass_text,
    glass_warn,
)
from ..ui.presentation_minimap import PresentationMinimap
from ..ui.canvas_panes import CanvasPane, make_pane
from ..ui.command_palette import Command, CommandPalette, key_note
from ..ui.connections_popup import Candidate, ConnectionsPopup
from ..ui.presentation_pacing import PacingBar
from ..ui.presentation_panel import PresentationPanel
from ..ui.presentation_rehearsal import RehearsalPanel, RehearsalReadout
from ..ui.presentation_save_panel import PresentationSavePanel
from ..ui.presentation_toolbar import PresentationToolbar
from ..ui.search_panel import NotebookSearchPanel
from ..ui.sidebar import Sidebar
from ..ui.toolbar import ToolBar

if TYPE_CHECKING:
    from ..ui.graph_plotter import GraphPlotterWindow
    from ..ui.history_panel import HistoryPanel
    from ..ui.history_settings_panel import HistorySettingsPanel
    from ..ui.graph_view import GraphWindow
    from ..ui.settings_popup import SettingsPopup
    from ..ui.settings_window import SettingsWindow
    from ..ui.shortcuts_dialog import ShortcutsPanel
    from ..ui.tour import TourController
    from ..ui.trash_panel import TrashPanel
    from ..ui.voice_orb import VoiceOrb
    from ..ui.voice_setup_card import VoiceSetupCard


#: How long after a workspace opens its history snapshot is taken. Long enough
#: that the window is up and drawn first — the snapshot compresses the whole
#: notebook, which is the single biggest thing between launch and a usable
#: window.
_HISTORY_ON_OPEN_DELAY_MS = 1_200

# Open tabs are a "what am I working on right now" list, not history: a gap this
# long (app closed, or machine asleep) means the next launch starts fresh.
_SESSION_MAX_IDLE = timedelta(hours=6)
_SESSION_TICK_MS = 60_000

# History rows are addressed by version hash; a conflict copy is a row in the
# same list and is addressed by its path behind this prefix.
_CONFLICT_KEY = "conflict:"

# Daily-note template text box: left edge sits under the centred page heading.
_DAILY_TEXTBOX_X = -65.0
_DAILY_TEXTBOX_Y = 90.0
_QPDF_DOCUMENT_CLASS_UNSET = object()


def _format_bytes(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.0f} KB"
    return f"{size / (1024 * 1024):.1f} MB"

# The toolbar width slider is shared: stroke tools set a nib width, the eraser
# sets a radius, so the slider is retargeted per tool.
_STROKE_WIDTH_RANGE = (0.5, 15.0)
_ERASER_RADIUS_RANGE = (4.0, 40.0)
_QPDF_DOCUMENT_CLASS = _QPDF_DOCUMENT_CLASS_UNSET


def _fit_image_size(width: float, height: float) -> tuple[float, float]:
    """A new image card's size: its own, shrunk to fit a comfortable box."""
    scale = min(520.0 / width, 380.0 / height, 1.0)
    return max(64.0, width * scale), max(64.0, height * scale)


def _get_qpdf_document_class():
    global _QPDF_DOCUMENT_CLASS
    if _QPDF_DOCUMENT_CLASS is _QPDF_DOCUMENT_CLASS_UNSET:
        try:
            from PySide6.QtPdf import QPdfDocument
        except Exception:  # pragma: no cover - platform/packaging dependent
            _QPDF_DOCUMENT_CLASS = None
        else:
            _QPDF_DOCUMENT_CLASS = QPdfDocument
    return _QPDF_DOCUMENT_CLASS


from PySide6.QtGui import QPainter, QPainterPath, QPen, QColor
from PySide6.QtCore import Signal, Qt


class SidebarHoverStrip(QWidget):
    toggled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedWidth(16)
        from PySide6.QtWidgets import QSizePolicy

        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._is_hovered = False
        self._is_sidebar_visible = True
        self._on_right = False
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)

    def set_sidebar_visible(self, visible: bool) -> None:
        self._is_sidebar_visible = visible
        self.update()

    def set_on_right(self, on_right: bool) -> None:
        self._on_right = on_right
        self.update()

    def enterEvent(self, event) -> None:
        self._is_hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._is_hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.toggled.emit()
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        center_y = self.height() / 2
        center_x = self.width() / 2

        if not self._is_hovered:
            # Draw a subtle indicator line when not hovered so it's discoverable
            painter.setPen(
                QPen(
                    QColor(150, 150, 150, 80),
                    2.0,
                    Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap,
                )
            )
            painter.drawLine(
                int(center_x), int(center_y - 15), int(center_x), int(center_y + 15)
            )
            return

        color = QColor(120, 120, 120, 40)
        painter.fillRect(self.rect(), color)

        painter.setPen(
            QPen(
                QColor(120, 120, 120, 200),
                2.0,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
        )

        # The chevron always points the way the sidebar would travel: outward
        # to collapse it, back toward the canvas to bring it in.
        tip = 2 if self._is_sidebar_visible == self._on_right else -2
        path = QPainterPath()
        path.moveTo(center_x - tip, center_y - 5)
        path.lineTo(center_x + tip, center_y)
        path.lineTo(center_x - tip, center_y + 5)
        painter.drawPath(path)


class ToolHeader(QWidget):
    """The 'back to notes' strip above an embedded tool (graph, plotter).

    Drawn as one floating island hugging its own contents, the way the toolbar
    and the sidebar are: a full-width bar with a hairline under it reads as
    another program's chrome dropped into the window, and the tools already
    open into the same window background the island floats on.
    """

    PAD = 8  # room around the island for the shadow it sheds
    RADIUS = 15.0

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.setObjectName("embeddedToolHeader")
        self._island_tint = QColor(250, 249, 245)
        self._island_dark = False

        outer = QHBoxLayout(self)
        outer.setContentsMargins(2, 0, 2, 0)
        outer.setSpacing(0)

        chrome = QWidget(self)
        chrome.setObjectName("embeddedToolChrome")
        self._chrome = chrome
        row = QHBoxLayout(chrome)
        row.setContentsMargins(self.PAD + 4, self.PAD + 4, self.PAD + 12, self.PAD + 4)
        row.setSpacing(10)

        self.back = QPushButton("←  Notes", chrome)
        self.back.setObjectName("embeddedToolBack")
        self.back.setCursor(Qt.CursorShape.PointingHandCursor)
        row.addWidget(self.back)

        separator = QFrame(chrome)
        separator.setObjectName("embeddedToolSep")
        separator.setFixedSize(1, 16)
        row.addWidget(separator)

        label = QLabel(title, chrome)
        label.setObjectName("embeddedToolTitle")
        row.addWidget(label)

        outer.addWidget(chrome)
        outer.addStretch(1)

    def set_island_theme(self, tint: QColor, dark: bool) -> None:
        self._island_tint = QColor(tint)
        self._island_dark = dark
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        rect = QRectF(self._chrome.geometry()).adjusted(
            self.PAD + 0.5, self.PAD + 0.5, -self.PAD - 0.5, -self.PAD - 0.5
        )
        paint_island(p, rect, self._island_tint, self._island_dark, self.RADIUS)
        p.end()


def _same_text(one: str, other: str) -> bool:
    """Whether two spellings of a box's html mean the same text."""
    return one == other or canonical_html(one) == canonical_html(other)


def _page_without_text(page: Page) -> dict:
    """*page* as it would be written, minus its text boxes.

    Everything an assistant cannot touch. Comparing this across two versions
    of a page answers "is text the only thing that differs", which is the
    whole question behind adopting one into the other.
    """
    return {k: v for k, v in page.to_dict().items() if k != "text_boxes"}


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("penultimate")
        self._restore_window_geometry()

        # ── Data ─────────────────────────────────────────────────────
        self.current_workspace_path: str | None = None
        self._notebook = None  # Will be initialized in _init_workspace
        self._dirty = False  # Unsaved-changes flag driving the save indicator
        # Set while a write to the workspace is failing, cleared by the next
        # one that works. Read on the way out: it is the difference between
        # quitting and quitting without the last hour.
        self._autosave_failure: str | None = None
        self._session_ending = False  # a logout close, which cannot be argued with
        self._closing = False
        # Preview sites built this session. Kept until quit rather than
        # deleted on the next preview: the browser tab showing one is still
        # open, and pulling the files out from under it is worse than the
        # few MB they cost in a temporary folder.
        self._preview_dirs: list[Path] = []
        self._publisher = Publisher(self)
        self._publisher.step.connect(self._on_publish_step)
        self._publisher.finished.connect(self._on_publish_finished)
        self._publisher.site_checked.connect(self._on_site_checked)
        self._publisher.account_found.connect(self._on_gh_account)
        # Who is signed in to the GitHub CLI, as last measured off the GUI
        # thread. `gh api user` is a third of a second of network, and it used
        # to be paid on every pane switch and every page click.
        self._gh_account: str | None = None
        self._gh_account_known = False
        # What the last autosave actually put on disk, so a tick that would
        # rewrite the same bytes can skip the work entirely (see _autosave).
        # The page half of it lives on each pane; this is the notebook's.
        self._saved_checkpoint_token: tuple | None = None
        self._init_workspace()

        # ── Core ─────────────────────────────────────────────────────
        # One canvas per pane, and the active one *is* self._scene /
        # self._view (see the properties below). Split view adds a second;
        # everything else in the window goes on addressing one canvas.
        self._panes: list[CanvasPane] = [make_pane()]
        self._active_pane = 0
        # Opening or closing the split builds and destroys canvases, and can
        # stop to ask a question on the way. Held while that runs so a second
        # press of the shortcut waits for the first to land rather than
        # re-entering it half-way through.
        self._split_transition = False

        # ── UI pieces ────────────────────────────────────────────────
        self._toolbar = ToolBar()
        self._toolbar.scene = (
            self._scene
        )  # Connect toolbar to scene for text box access
        self._sidebar = Sidebar()
        self._settings_popup: SettingsPopup | None = None
        self._settings_window: SettingsWindow | None = None
        self._connections_popup: ConnectionsPopup | None = None
        self._split_popup: ConnectionsPopup | None = None
        self._command_palette: CommandPalette | None = None
        self._shortcuts_panel: ShortcutsPanel | None = None
        self._voice_orb: VoiceOrb | None = None
        self._voice_setup: VoiceSetupCard | None = None
        self._voice_needs_install = False
        self._trash_panel: TrashPanel | None = None
        self._history_panel: HistoryPanel | None = None
        self._history_settings_panel: HistorySettingsPanel | None = None
        self._history_page: tuple[str, str] | None = None  # section_uid, page_uid
        self._history_thumb_queue: list[str] = []
        self._thumb_scene: CanvasScene | None = None
        self._last_snapshot_at = 0.0  # monotonic; the interval floor, not a timer
        self._tour: TourController | None = None
        # Your year in ink — the overlay, its pool-thread scan, the January offer.
        self._recap = None
        self._recap_scanner = None
        self._recap_offer = None
        self._recap_year = 0
        self._recap_offer_year = 0
        self._graph_window: GraphWindow | None = None
        self._graph_plotter: GraphPlotterWindow | None = None
        self._tool_headers: list[ToolHeader] = []

        # ── Layout ───────────────────────────────────────────────────
        central = QWidget()
        self._central = central
        root_layout = QVBoxLayout(central)
        self._root_layout = root_layout
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        root_layout.addWidget(self._toolbar)

        # Fullscreen state — in fullscreen the toolbar detaches into a
        # floating dock overlaid on the canvas (see _enter_fullscreen).
        self._is_fullscreen = False
        self._pre_fullscreen_sidebar_visible = True
        # Linux WMs don't reliably restore the pre-fullscreen rect on showNormal()
        # (they tend to hand back a screen-wide, short window, then remember it
        # for next launch). Capture the geometry ourselves and put it back.
        self._pre_fullscreen_geometry = None
        self._pre_fullscreen_maximized = False

        self._hover_strip = SidebarHoverStrip()
        self._hover_strip.toggled.connect(self._on_sidebar_toggled)

        # Canvas and embedded tool views (plotter, graph) share this slot so
        # tools open inside the app instead of as separate windows.
        self._center_stack = QStackedWidget()
        # One pane fills it; a second joins it beside the first. A splitter
        # even at one pane keeps the widget the stack shows the same either
        # way, so nothing has to be swapped in and out to open a split.
        self._canvas_split = QSplitter(Qt.Orientation.Horizontal)
        self._canvas_split.setObjectName("canvasSplit")
        self._canvas_split.setChildrenCollapsible(False)
        self._canvas_split.setHandleWidth(2)
        self._canvas_split.addWidget(self._panes[0].frame)
        self._center_stack.addWidget(self._canvas_split)
        # Stands in for the canvas while no page is open, so an empty section
        # never shows a stale or half-painted canvas.
        self._empty_state = EmptyStateView()
        self._center_stack.addWidget(self._empty_state)
        self._plotter_page: QWidget | None = None
        self._graph_view_page: QWidget | None = None

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self._body = body
        self._sidebar_side = get_pref("sidebar_side")
        self._apply_sidebar_side()
        self._set_sidebar_visible(not get_pref("sidebar_collapsed"), persist=False)
        root_layout.addLayout(body)

        self.setCentralWidget(central)

        # ── Notebook search (Ctrl+F) ─────────────────────────────────
        # Floating panel overlaid on the canvas; the window does the searching.
        self._search_panel = NotebookSearchPanel(self._view.viewport())
        self._search_panel.hide()
        self._search_panel.query_changed.connect(self._on_search_query)
        self._search_panel.activated.connect(self._on_search_activated)
        # Emitted once the exit animation has finished, not when it starts.
        self._search_panel.closed.connect(self._on_search_closed)

        # ── Presentation (Ctrl+Shift+P / F5) ─────────────────────────
        self._presentation = PresentationController(self._view, self._scene, self)
        self._presentation_panel: PresentationPanel | None = None
        self._presentation.frames_changed.connect(self._on_frames_changed)
        self._presentation.selection_changed.connect(self._on_frame_selected)
        self._presentation.started.connect(self._on_presentation_started)
        self._presentation.stopped.connect(self._on_presentation_stopped)
        self._pre_presentation_fullscreen = False
        # The presentation picks its own tool, independent of the docked
        # toolbar's: you present with the laser and reach for the pen, then
        # come back out to whatever you were drawing with before.
        self._presentation_tool_type = ToolType.LASER
        self._text_point_size = get_pref("text_point_size")  # mirrors the toolbar menu
        self._presentation_toolbar: PresentationToolbar | None = None
        self._presentation_minimap: PresentationMinimap | None = None
        self._save_panel: PresentationSavePanel | None = None
        self._pacing_bar: PacingBar | None = None
        self._rehearsal_readout: RehearsalReadout | None = None
        self._rehearsal_panel: RehearsalPanel | None = None
        self._pending_annotations: dict | None = None
        self._presentation.index_changed.connect(self._on_presentation_index)
        self._presentation.minimap_toggled.connect(self._toggle_minimap)
        self._presentation.annotations_made.connect(self._on_annotations_made)
        self._presentation.rehearsal_finished.connect(self._on_rehearsal_finished)

        # ── Signal wiring ────────────────────────────────────────────
        self._toolbar.tool_changed.connect(self._on_tool_changed)
        self._toolbar.color_changed.connect(self._on_color_changed)
        self._toolbar.color_auto_requested.connect(self._on_pen_color_auto)
        self._toolbar.width_changed.connect(self._on_width_changed)
        self._toolbar.pen_style_changed.connect(self._on_pen_style_changed)
        self._toolbar.select_style_changed.connect(self._on_select_style_changed)
        self._toolbar.ruler_style_changed.connect(self._on_ruler_style_changed)
        # Through the property, not bound to one scene: undo belongs to
        # whichever pane you are writing in.
        self._toolbar.undo_requested.connect(lambda: self._scene.undo())
        self._toolbar.redo_requested.connect(lambda: self._scene.redo())
        self._toolbar.text_style_changed.connect(self._on_text_style_changed)
        self._toolbar.text_color_changed.connect(self._on_text_color_changed)
        self._toolbar.text_size_changed.connect(self._on_text_size_changed)
        self._toolbar.text_size_custom_requested.connect(self._on_custom_text_size)
        self._toolbar.page_layout_changed.connect(self._on_page_layout_changed)
        self._toolbar.background_style_changed.connect(
            self._on_background_style_changed
        )
        self._toolbar.custom_background_requested.connect(
            self._on_custom_background_requested
        )
        self._toolbar.image_insert_requested.connect(self._on_insert_image_requested)
        self._toolbar.pdf_insert_requested.connect(self._on_insert_pdf_requested)
        self._toolbar.settings_requested.connect(self._open_settings_popup)
        self._toolbar.fullscreen_toggle_requested.connect(self._toggle_fullscreen)
        # self._toolbar.sidebar_toggled removed
        # Stylus side-button hold → temporary tool; release restores the
        # previous one. "eraser" is the pen's dedicated eraser button/end.
        self._stylus_hold_tools = {
            "eraser": ToolType.ERASER,
            "barrel": ToolType.SELECT,
            "middle": ToolType.SELECT,
            "right": ToolType.SELECT,
        }
        self._stylus_hold_prev_tool: ToolType | None = None
        # Where to go home to once a selection a hold caught is put back down.
        self._stylus_kept_selection_from: ToolType | None = None
        self._wire_pane(self._panes[0])
        self._sidebar.page_selected.connect(self._on_page_selected)
        self._sidebar.no_page_selected.connect(self._on_no_page_selected)
        self._sidebar.new_page_requested.connect(self._on_new_page)
        self._sidebar.new_section_requested.connect(self._on_new_section)
        self._sidebar.new_subsection_requested.connect(self._on_new_subsection)
        self._sidebar.move_section_requested.connect(self._on_move_section_requested)
        self._sidebar.delete_page_requested.connect(self._on_delete_page_requested)
        self._sidebar.delete_section_requested.connect(
            self._on_delete_section_requested
        )
        self._sidebar.duplicate_page_requested.connect(
            self._on_duplicate_page_requested
        )
        self._sidebar.move_page_requested.connect(self._on_move_page_requested)
        self._sidebar.export_page_requested.connect(self._on_export_page_requested)
        self._sidebar.export_section_requested.connect(
            self._on_export_section_requested
        )
        self._sidebar.print_page_requested.connect(self._on_print_page_requested)
        self._sidebar.print_section_requested.connect(
            self._on_print_section_requested
        )
        self._sidebar.page_renamed.connect(self._on_page_renamed)
        self._sidebar.section_renamed.connect(self._on_section_renamed)
        self._sidebar.delete_empty_sections_requested.connect(
            self._on_delete_empty_sections_requested
        )
        self._sidebar.open_pages_changed.connect(self._persist_session)
        self._sidebar.open_trash_requested.connect(self._open_trash_panel)
        self._sidebar.open_conflicts_requested.connect(self._open_oldest_conflict)
        self._sidebar.page_history_requested.connect(self._open_history_panel)
        self._sidebar.open_beside_requested.connect(self._open_page_beside)
        self._sidebar.switch_notebook_requested.connect(self._switch_to_notebook)
        self._sidebar.forget_notebook_requested.connect(self._on_forget_notebook)
        self._sidebar.delete_notebook_requested.connect(self._on_delete_notebook)
        self._sidebar.rename_notebook_requested.connect(self._on_rename_notebook)

        # ── Keyboard shortcuts (rebindable; see core/shortcuts.py) ───
        self._shortcuts = ShortcutManager(self)
        self._register_shortcuts()

        # ── Pen state ────────────────────────────────────────────────
        # An auto colour is a function of the theme, not a saved choice —
        # restoring one would resurrect last session's white ink in light mode.
        self._pen_color_auto = get_pref("pen_color_auto")
        self._pen_color = (
            self._default_pen_color(False)
            if self._pen_color_auto
            else get_pref("pen_color")
        )
        self._pen_width = get_pref("pen_width")
        self._highlighter_color = get_pref("highlighter_color")
        self._highlighter_width = get_pref("highlighter_width")
        self._pen_style = get_pref("pen_style")
        self._stroke_recognition_mode = get_pref("stroke_recognition_mode")
        self._pen_stabilization_strength = get_pref("pen_stabilization")
        self._pressure_smoothing_strength = get_pref("pressure_smoothing")
        self._ignore_touch_while_pen_active = get_pref(
            "ignore_touch_while_pen_active"
        )
        self._select_style = get_pref("select_style")
        self._eraser_radius = get_pref("eraser_radius")
        self._current_tool_type = ToolType.PEN

        # ── Rendering state ──────────────────────────────────────────
        self._antialiasing_enabled = get_pref("antialiasing")
        self._smooth_images_enabled = get_pref("smooth_images")
        self._render_mode = get_pref("render_mode")
        if self._render_mode not in ("buffered", "compatibility"):
            # Carried over from the three-way partial-update ladder the render
            # buffer replaced. Everyone lands on "buffered", including whoever
            # had escalated to "full": it makes the same promise to the display
            # stack (whole viewport every frame, never a scroll-blit) and only
            # differs in how the frame is composed in our own memory.
            self._render_mode = "buffered"
        self._theme_mode = get_pref("theme_mode")
        self._accent = get_pref("accent")
        self._ui_style = get_pref("ui_style")
        # Before anything paints: the material is module state, and a panel
        # built during __init__ would otherwise get one frame of the wrong one.
        set_ui_style(self._ui_style == "plain")
        self._theme_is_dark = False
        self._palette: dict = {}
        self._applying_style = False
        # Fires once the restyle has actually reached the pixels — see the tail
        # of _apply_style. Owned by the window so teardown cancels it.
        self._restyle_settled = QTimer(self)
        self._restyle_settled.setSingleShot(True)
        self._restyle_settled.timeout.connect(self._on_restyle_settled)

        # ── Daily notes ──────────────────────────────────────────────
        self._daily_pages_enabled = get_pref("daily_pages_enabled")
        self._daily_schedule_start = get_pref("daily_schedule_start")
        self._daily_schedule_end = get_pref("daily_schedule_end")
        self._math_suggestions_enabled = get_pref("math_suggestions")

        # ── Experimental opt-ins ─────────────────────────────────────
        self._voice_enabled = get_pref("experimental_voice")
        self._plots_3d_enabled = get_pref("experimental_3d_plots")
        self._shortcuts.set_available("voice_orb", self._voice_enabled)
        self._handwriting_enabled = get_pref("experimental_handwriting_search")
        self._shortcuts.set_available("copy_ink_as_text", self._handwriting_enabled)
        # Both stay None until the feature is switched on: importing the
        # recogniser drags in onnxruntime, and "off" here has to mean absent
        # rather than merely idle.
        self._ink_indexer = None
        self._ink_reader = None
        self._handwriting_setup = None

        # ── Autosave timer ───────────────────────────────────────────
        self._autosave_timer = QTimer(self)
        self._autosave_timer.timeout.connect(self._autosave)
        self._autosave_interval_ms = get_pref("autosave_interval_ms")
        if self._autosave_interval_ms > 0:
            self._autosave_timer.start(self._autosave_interval_ms)

        # ── Other devices writing into the same folder ────────────────
        self._watcher = WorkspaceWatcher(self._held_page_stamp, self)
        self._watcher.pages_changed.connect(self._on_pages_changed_externally)
        self._watcher.structure_changed.connect(self._on_workspace_structure_changed)
        self._watcher.conflicts_changed.connect(self._on_conflicts_changed)
        self._watcher.assets_arrived.connect(self._on_assets_arrived)

        # ── Session watchdog (catches suspend/resume, not just relaunch) ──
        self._session_seen_at = datetime.now()
        self._session_timer = QTimer(self)
        self._session_timer.timeout.connect(self._session_tick)
        self._session_timer.start(_SESSION_TICK_MS)

        # ── Initial state ────────────────────────────────────────────
        self._sidebar.load_notebook(self._notebook)
        self._load_initial_selection()
        self._on_workspace_ready()

        self._apply_tool()

        self._sync_settings_window_from_state()

        self._toolbar.set_pen_style(self._pen_style)
        self._toolbar.set_select_style(self._select_style)
        self._toolbar.set_text_size(self._text_point_size)
        self._toolbar.set_current_color(self._pen_color)
        self._toolbar.set_color_is_auto(self._pen_color_auto)
        self._toolbar.set_current_width(self._pen_width)
        # Restored prefs have to be pushed at the canvas, which builds itself
        # with its own defaults.
        self._refresh_canvas_settings()

        self._apply_style()

        # Start clean: attach the dirty callback only after startup mutations
        # (daily-note creation, etc.) have already been saved to disk.
        self._attach_dirty_callback()
        self._mark_clean()

        set_pref("sessions_started", int(get_pref("sessions_started")) + 1)

        # Updates: the dot comes back from the preferences immediately, so a
        # waiting update is on screen with the first frame rather than whenever
        # the network answers. The check itself is deferred well clear of
        # startup — nothing about it is urgent.
        self._update_checker = UpdateChecker(self)
        self._update_checker.status_changed.connect(self._on_update_status)
        self._update_checker.busy_changed.connect(self._on_update_busy_changed)
        self._toolbar.set_update_available(
            bool(self._update_checker.pending_version())
        )
        QTimer.singleShot(4000, self._update_checker.check)
        # Deferred: the tour spotlights widgets, and their geometry is only
        # real once the window has been shown and laid out.
        QTimer.singleShot(0, self._maybe_start_tour)

        # Registered last, so a failure never finds a half-built window: from
        # here on an unhandled exception saves the page and says so instead of
        # aborting the process (see core/crash_guard).
        crash_guard.on_crash(self._on_unexpected_failure)

    # ── Helpers ──────────────────────────────────────────────────────

    # ── The active canvas ────────────────────────────────────────────
    # Read 236 times across this file, from before there was more than one of
    # them. Resolving them through the pane list rather than renaming every
    # call site is what makes split view a change to where the canvas comes
    # from instead of a change to everything that uses it.

    @property
    def _scene(self) -> CanvasScene:
        return self._panes[self._active_pane].scene

    @property
    def _view(self) -> CanvasView:
        return self._panes[self._active_pane].view

    @property
    def _pane(self) -> CanvasPane:
        return self._panes[self._active_pane]

    def _pane_of(self, scene: CanvasScene) -> CanvasPane | None:
        return next((pane for pane in self._panes if pane.scene is scene), None)

    def _pane_for_page(self, page: Page) -> CanvasPane | None:
        """The pane showing *page*, or None — the "is anyone looking at it?"."""
        return next(
            (pane for pane in self._panes if pane.scene.current_page is page), None
        )

    def _wire_pane(self, pane: CanvasPane) -> None:
        """Everything a canvas needs said to it, for one pane.

        Called once per pane, so a second one arrives fully connected rather
        than as a canvas the window half knows about. Wiring only: what a pane
        is *set to* — the theme, the render preferences — comes from
        ``_apply_canvas_settings``, which runs after the prefs are read.
        Handlers that act on
        "the current page" need no pane of their own: a signal only leaves a
        canvas because someone was pressing on it, and the press made it the
        active pane before the signal was emitted (see ``eventFilter``).
        """
        scene, view = pane.scene, pane.view

        view.viewport().installEventFilter(self)
        view.installEventFilter(self)
        # Overlays are children of the viewport, and scrolling it physically
        # drags them along (resizes too, via AnchorViewCenter) — pin them back.
        for bar in (view.horizontalScrollBar(), view.verticalScrollBar()):
            bar.valueChanged.connect(lambda _v, p=pane: self._on_pane_scrolled(p))
        # An open card holds the wheel wherever the pointer is, not just over
        # itself — the same cards an outside click dismisses.
        view.set_wheel_guard(lambda: bool(self._open_overlays()))
        view.flight_finished.connect(self._on_flight_finished)
        view.zoom_changed.connect(lambda z, p=pane: self._on_pane_zoomed(p, z))
        view.stylus_hold_changed.connect(self._on_stylus_hold_changed)
        view.files_dropped.connect(
            lambda paths, pos, p=pane: self._on_files_dropped(p, paths, pos)
        )
        view.image_pasted.connect(
            lambda image, pos, p=pane: self._on_image_pasted(p, image, pos)
        )
        view.set_selection_handoff(
            self._take_dragged_selection, self._hover_dragged_selection
        )

        scene.page_loaded.connect(lambda p=pane: self._on_page_loaded(p))
        scene.undo_availability_changed.connect(self._sync_history_buttons)
        scene.tool_change_requested.connect(self._switch_tool)
        scene.selection_emptied.connect(self._on_selection_emptied)
        scene.ruler_center_changed.connect(self._on_ruler_center_changed)
        scene.ruler_angle_changed.connect(self._on_ruler_angle_changed)
        scene.pdf_text_requested.connect(self._open_pdf_text_selector)
        scene.page_title_changed.connect(self._on_scene_page_title_changed)
        scene.add_page_below_requested.connect(self._on_add_page_below_requested)
        scene.remove_last_sheet_requested.connect(
            self._on_remove_last_sheet_requested
        )
        scene.delete_current_page_requested.connect(
            self._on_delete_current_page_from_canvas
        )
        scene.text_format_changed.connect(self._toolbar.set_text_style)
        scene.text_color_state_changed.connect(self._toolbar.set_current_text_color)
        scene.navigation_requested.connect(self._on_navigation_requested)
        scene.set_title_suggestion_provider(self._get_title_suggestions)
        scene.set_connection_resolver(self._resolve_connection_title)
        scene.connection_add_requested.connect(self._open_connections_picker)
        # Save-status: any stroke, media or text edit flags unsaved changes —
        # on the pane it happened in, which is the pane autosave will write.
        for signal in (scene.stroke_added, scene.media_changed, scene.content_changed):
            signal.connect(lambda p=pane: self._mark_dirty_for(p))
            # …and the same three tell the handwriting walker to stand back.
            # Not _mark_dirty, which only fires on the *first* change since a
            # save.
            signal.connect(self._note_ink_activity)

    def _apply_canvas_settings(self, pane: CanvasPane) -> None:
        """Every window-level setting one canvas needs, as one list.

        A pane builds itself with the library's defaults — light theme, its own
        render hints — while the theme, the render preferences and the default
        text size all live on the window. Pushing them per pane rather than at
        "the canvas" is what stops a second one opening in the wrong palette,
        and this is the list to add to when a new canvas-wide setting arrives.
        """
        scene, view = pane.scene, pane.view
        scene.set_default_text_point_size(self._text_point_size)
        view.setRenderHint(
            QPainter.RenderHint.Antialiasing, self._antialiasing_enabled
        )
        view.setRenderHint(
            QPainter.RenderHint.SmoothPixmapTransform, self._smooth_images_enabled
        )
        # Both modes repaint the whole viewport every frame; the buffer only
        # decides whether that costs a blit or a live render — see CanvasView.
        view.set_render_buffer_enabled(self._render_mode != "compatibility")
        view.set_ignore_touch_while_pen_active(self._ignore_touch_while_pen_active)
        view.setFrameShape(QFrame.Shape.NoFrame)  # styled directly, never QSS
        if not self._palette:
            return  # the first pane exists before the first restyle
        scene.set_theme_mode(dark=self._theme_is_dark)
        scene.set_selection_theme_colors(
            outline=QColor(self._palette["checked_border"]),
            handle_fill=QColor(self._palette["control"]),
            handle_border=QColor(self._palette["checked_border"]),
            guide=QColor(self._palette["checked"]),
        )
        pane.frame.set_accent(QColor(accent("border")))

    def _refresh_canvas_settings(self) -> None:
        for pane in self._panes:
            self._apply_canvas_settings(pane)

    def _on_pane_scrolled(self, pane: CanvasPane) -> None:
        """The overlays hang off one viewport; the other half moving is not news."""
        if pane is self._pane:
            self._on_canvas_scrolled()

    def _on_pane_zoomed(self, pane: CanvasPane, zoom: float) -> None:
        # The readout says one number, so it has to be the number for the
        # canvas the toolbar is driving — a page framing itself in the other
        # half must not overwrite it.
        if pane is self._pane:
            self._toolbar.set_zoom_text(zoom)
            self._on_canvas_scrolled()

    # ── Split view ───────────────────────────────────────────────────
    def _is_split(self) -> bool:
        return len(self._panes) > 1

    def _toggle_split_view(self) -> None:
        """Ctrl+\\: fold an open split away, or ask what to open beside.

        Opening asks rather than guesses. Which page you want next to this one
        is the whole reason to split, and no rule about open tabs or page
        order can know it — so the shortcut leads to a picker, and the choice
        is made once instead of corrected afterwards.
        """
        if self._is_split():
            self._set_split(False)
        else:
            self._open_split_picker()

    def _set_split(self, on: bool, target: tuple[str, str] | None = None) -> None:
        if on == self._is_split() or self._split_transition:
            return
        if on and target is None:
            return  # the other half is a page you chose, never a guess
        self._split_transition = True
        try:
            self._dismiss_settings()
            self._show_canvas()
            if on:
                self._open_split(target)
            else:
                self._close_split()
        finally:
            self._split_transition = False

    def _split_candidates(self) -> list[Candidate]:
        """Every page the other half could open on.

        Never one already on a canvas: two live scenes over one Page model
        would both be editing the same lists, and whichever saved last would
        win.
        """
        on_screen = {
            pane.scene.current_page.uid
            for pane in self._panes
            if pane.scene.current_page is not None
        }
        return [
            Candidate("page", f"{section.uid}|{page.uid}", page.title, section.title)
            for section in self._notebook.sections
            if not getattr(section, "hidden", False)
            for page in section.pages
            if page.uid not in on_screen
        ]

    def _open_split_picker(self) -> None:
        """The list Ctrl+\\ opens: which page goes in the other half."""
        if self._scene.current_page is None:
            glass_info(
                self,
                "Split view",
                "Open a page first — the split puts a second one beside it.",
            )
            return
        candidates = self._split_candidates()
        if not candidates:
            glass_info(
                self,
                "Split view",
                "There is only one page to show. Add another and the second "
                "half has something to open.",
            )
            return
        if self._scene.is_text_editing_active():
            self._scene.finalize_active_text_item()
        self._dismiss_settings()
        popup = self._split_popup
        if popup is None:
            popup = ConnectionsPopup(self)
            popup.chosen.connect(self._on_split_page_chosen)
            self._split_popup = popup
        popup.set_theme(self._theme_is_dark, self._palette)
        top_left = self.mapToGlobal(self.rect().topLeft())
        anchor = QPoint(
            top_left.x() + (self.width() - popup.CARD_W) // 2,
            top_left.y() + max(48, int(self.height() * 0.13)),
        )
        popup.open_at(
            anchor,
            candidates,
            set(),
            placeholder="Open a page in the other half",
            coin_tags=False,
        )

    def _on_split_page_chosen(self, _kind: str, token: str) -> None:
        section_uid, _sep, page_uid = token.partition("|")
        # Next tick: the popup still holds the mouse and keyboard grab, and
        # anything this opens would come up frozen behind it.
        QTimer.singleShot(0, lambda: self._open_page_beside(section_uid, page_uid))

    def _open_page_beside(self, section_uid: str, page_uid: str) -> None:
        """Show a page in the other half, keeping the one you are on.

        The sidebar's "Open Beside", and the reason the split is worth having:
        you pick both halves rather than taking whatever the split opened on.
        """
        page = self._notebook.find_page(section_uid, page_uid)
        if page is None:
            return
        self._dismiss_settings()
        if self._scene.current_page is None:
            # Nothing to put it beside — just open it.
            self._sidebar.select_page(section_uid, page_uid)
            return
        self._show_canvas()
        if not self._is_split():
            self._set_split(True, (section_uid, page_uid))
            return
        other = self._panes[1 - self._active_pane]  # only ever two halves
        if other.scene.current_page is not page:
            if self._scene.current_page is page:
                return  # it is already the half you are writing in
            self._load_page_into_pane(other, page)
        self._set_active_pane(self._panes.index(other))

    def _frame_page(self, pane: CanvasPane) -> None:
        """Where a page sits when it arrives on a canvas.

        Half the width is not half a page: at 1.0 a sheet that filled the
        window is cropped down the middle, which is what a split that "zooms
        wrong" looks like. Split, a fixed sheet is fitted to the half it landed
        in; on one canvas the old 1.0 stands, because there it already fits.
        """
        page = pane.scene.current_page
        if page is None or page.size_px is None:
            pane.view.zoom_to(1.0)
        elif self._is_split():
            pane.view.fit_to_page()
        else:
            pane.view.center_on_page()

    def _refit_pane(self, pane: CanvasPane) -> None:
        """The pane's width changed under a page already on it.

        Only a fixed sheet is re-framed: an infinite canvas has no width to
        fit, so opening or closing the split beside it must leave the zoom
        somebody chose exactly where they left it.
        """
        page = pane.scene.current_page
        if page is not None and page.size_px is not None:
            self._frame_page(pane)

    def _load_page_into_pane(self, pane: CanvasPane, page: Page) -> None:
        """Put *page* on *pane*'s canvas, having written what it held first."""
        self._autosave_pane(pane)
        if not page.is_loaded and self.current_workspace_path:
            page.load_content(self.current_workspace_path)
        pane.scene.load_page(page)
        self._frame_page(pane)
        # Opened, not edited: without this the next autosave tick would find no
        # record of the page and rewrite a file nothing has changed.
        pane.dirty = pane.edited = False
        pane.saved_page_token = (
            self.current_workspace_path,
            page.save_state_token(),
        )

    def _open_split(self, target: tuple[str, str]) -> None:
        current = self._scene.current_page
        if current is None:
            return
        page = self._notebook.find_page(*target)
        if page is None or page is current:
            return
        self._autosave()  # the first pane's page, before anything else moves

        pane = make_pane()
        self._panes.append(pane)
        self._wire_pane(pane)
        # A canvas arrives with the library's defaults and no tool. Both are
        # settled before it is on screen, so the second half is never a frame
        # of the wrong theme or a press with nothing to draw with.
        self._apply_canvas_settings(pane)
        self._apply_tool()
        self._canvas_split.addWidget(pane.frame)
        width = max(self._canvas_split.width(), 2)
        self._canvas_split.setSizes([width // 2, width - width // 2])
        self._load_page_into_pane(pane, page)
        self._refit_pane(self._panes[0])  # it just lost half its width as well
        self._set_active_pane(len(self._panes) - 1)
        self._sync_pane_frames()

    def _close_split(self) -> None:
        """Fold back to one canvas, keeping the page you were last writing on.

        Pane 0 is the one that survives, always: the presentation controller,
        the search panel and the fullscreen dock were all handed its view when
        the window was built, and re-seating them is a far worse trade than
        moving one page across.
        """
        self._autosave()
        keep = self._panes[self._active_pane]
        primary = self._panes[0]
        page = keep.scene.current_page
        # An infinite canvas has no width to fit, so the magnification the page
        # was being read at travels across with it. A fixed sheet is re-framed
        # to the whole window instead — that is what it lost when the split
        # opened.
        carried = (
            keep.view.zoom_level
            if page is not None and page.size_px is None
            else None
        )
        # The panels are children of *a* viewport, and the one they are
        # sitting on may be the one about to be deleted — a child dies with
        # its parent, and the next _reseat_overlays would then be asking a
        # freed C++ object who its parent is. Move them home first.
        self._active_pane = 0
        self._reseat_overlays(closed=True)
        for pane in self._panes[1:]:
            pane.scene.clear_active_page()
            pane.frame.setParent(None)
            pane.frame.deleteLater()
        del self._panes[1:]
        if keep is not primary and page is not None:
            self._load_page_into_pane(primary, page)
            if carried is not None:
                primary.view.zoom_to(carried)
        else:
            self._refit_pane(primary)  # a whole window to fill again
        # …and _adopt_active_pane puts the sidebar highlight on whatever
        # survived, along with everything else that follows the canvas.
        self._adopt_active_pane()
        self._sync_pane_frames()

    def _drop_orphaned_pane(self) -> None:
        """Fold the split when the half you are not in shows a page that is gone.

        Deleting, moving or losing a page to another device leaves the pane
        holding it pointing at something the notebook no longer has. The active
        half is reselected by whoever did the deleting; the other half has
        nothing to fall back to that would not be a guess, so it closes.
        """
        if not self._is_split():
            return
        for index, pane in enumerate(self._panes):
            page = pane.scene.current_page
            if index == self._active_pane or page is None:
                continue
            if self._find_page_location(page.uid) is None:
                self._set_split(False)
                return

    # ── Dragging a selection across the seam ─────────────────────────

    def _pane_under_global(self, global_pos: QPoint) -> CanvasPane | None:
        for pane in self._panes:
            viewport = pane.view.viewport()
            if not viewport.isVisible():
                continue
            if viewport.rect().contains(viewport.mapFromGlobal(global_pos)):
                return pane
        return None

    def _hover_dragged_selection(
        self, view: CanvasView, global_pos: QPoint | None
    ) -> None:
        """Light the half a selection would land in if it were let go now."""
        target = None if global_pos is None else self._pane_under_global(global_pos)
        for pane in self._panes:
            pane.frame.set_drop_target(
                pane is target and pane.view is not view
            )

    def _take_dragged_selection(self, view: CanvasView, global_pos: QPoint) -> bool:
        """Move a selection let go over the other half onto that half's page.

        Two panes are two scenes with two undo stacks, so this is a lift and a
        landing rather than one move: undo in the half it arrived in takes it
        back off, undo in the half it left puts it back. The drag itself is
        abandoned first — the page it is leaving must not record a move of
        something that is no longer on it.
        """
        for pane in self._panes:
            pane.frame.set_drop_target(False)
        target = self._pane_under_global(global_pos)
        source = next((pane for pane in self._panes if pane.view is view), None)
        if source is None or target is None or target is source:
            return False
        if target.scene.current_page is None:
            return False

        view.abandon_selection_drag()
        payload, bounds = source.scene.selection_payload()
        if not payload:
            view.refresh_selection_overlay()
            return False
        source.scene.delete_selected_items()
        view.refresh_selection_overlay()

        viewport = target.view.viewport()
        at = target.view.mapToScene(viewport.mapFromGlobal(global_pos))
        target.scene.drop_payload(payload, bounds, at)
        self._mark_dirty_for(source)
        self._mark_dirty_for(target)
        # The landing decides where you are working next — you dragged it here
        # to carry on with it — and the handles have to be the arriving canvas'.
        self._set_active_pane(self._panes.index(target))
        target.view.refresh_selection_overlay()
        return True

    def _sync_pane_frames(self) -> None:
        split = self._is_split()
        for index, pane in enumerate(self._panes):
            pane.frame.set_split(split)
            pane.frame.set_active(index == self._active_pane)

    def _set_active_pane(self, index: int) -> None:
        if not 0 <= index < len(self._panes) or index == self._active_pane:
            return
        # Nothing is written here on purpose. Both pages stay open, so nothing
        # is being left with no one to save it, and a disk write per click into
        # the other half is most of what made switching feel slow.
        self._active_pane = index
        self._sync_pane_frames()
        self._adopt_active_pane()

    def _adopt_active_pane(self) -> None:
        """Point everything that follows "the canvas" at the pane now active."""
        self._toolbar.scene = self._scene
        self._reseat_overlays()
        # No _apply_tool: every pane already holds the current tool, so that a
        # press can become a stroke without waiting for one to be built.
        self._sync_history_buttons()
        self._sync_background_controls_from_current_page()
        page = self._scene.current_page
        if page is not None:
            self._toolbar.set_ruler_style(page.ruler_style)
            location = self._find_page_location(page.uid)
            if location is not None:
                self._sidebar.select_page(*location)
        self._toolbar.set_zoom_text(self._view.zoom_level)
        self._sync_settings_window_from_state()
        self._position_overlays()
        self._view.setFocus()

    def _reseat_overlays(self, closed: bool = False) -> None:
        """Move the floating panels onto the pane now active.

        They are children of a viewport, and there is a different one now —
        left where they were, the next Ctrl+F would open over the half you are
        not writing in. Hidden on the way across: a panel's contents belong to
        the page it was opened over, and re-pinning it mid-animation to a
        widget of another size is not worth the code to get right.

        A pane switch only moves what is on screen (*closed* False). Reparenting
        a translucent panel costs its platform window, and paying for six of
        them every time you click into the other half is most of a switch;
        a closed panel is moved instead by the ``_show_canvas`` every opener
        goes through.
        """
        viewport = self._view.viewport()
        for panel in (
            self._search_panel,
            self._shortcuts_panel,
            self._trash_panel,
            self._history_panel,
            self._history_settings_panel,
            self._settings_window,
        ):
            # A panel outlives its viewport only if something deleted the pane
            # it was sitting on without moving it off first — a bug, but one
            # that must not be an abort: asking a freed wrapper anything at all
            # takes the app down.
            if panel is None or is_deleted(panel):
                continue
            if panel.parent() is viewport:
                continue
            if panel.isVisible():
                panel.hide()
                if panel is self._search_panel:
                    self._on_search_closed()
            elif not closed:
                continue
            panel.setParent(viewport)
            panel.hide()

    def _mark_dirty_for(self, pane: CanvasPane, *, edited: bool = True) -> None:
        """An edit landed in one pane. Only that pane's page has to be written."""
        pane.dirty = True
        pane.edited = pane.edited or edited
        self._note_unsaved()

    def _attach_dirty_callback(self) -> None:
        self._notebook.set_dirty_callback(self._mark_dirty)
        # A different notebook is in play, so what autosave last wrote says
        # nothing about what is on disk now.
        for pane in self._panes:
            pane.saved_page_token = None
        self._saved_checkpoint_token = None
        # …and a different notebook is a different index. Cheap: rescan only
        # reads the index files and the page stubs already in memory.
        self._ink_reader = None
        self._start_ink_indexing()

    def _note_ink_activity(self, *_args) -> None:
        if self._ink_indexer is not None:
            self._ink_indexer.note_activity()

    def _mark_dirty(self) -> None:
        # Anything that reaches here without naming a pane changed the page
        # being looked at — notebook metadata, a menu, a paste. None of that
        # edits the page by itself: a paste also arrives through the scene.
        self._mark_dirty_for(self._pane, edited=False)

    def _note_unsaved(self) -> None:
        """Light the save indicator. Says nothing about which page moved."""
        if not self._dirty:
            self._dirty = True
            self._toolbar.set_unsaved(True)

    def _mark_clean(self) -> None:
        self._dirty = False
        for pane in self._panes:
            pane.dirty = False
            pane.edited = False
        self._toolbar.set_unsaved(False)

    def _init_workspace(self) -> None:
        settings = QSettings("Penultimate", "NoteTaking")
        last = str(settings.value("last_workspace_path", "") or "")
        # A stale last path must not cost the notebooks on the switcher list:
        # the dialog below, cancelled, overwrites it with an empty default.
        candidates = [last] + [entry["path"] for entry in recent_notebooks.entries()]
        for path in dict.fromkeys(candidates):
            if not path or not recent_notebooks.is_notebook(path):
                continue
            try:
                self._notebook = load_workspace(Path(path))
            except Exception as e:
                glass_warn(self, "Error", f"Failed to load workspace:\n{e}")
                continue
            self.current_workspace_path = path
            settings.setValue("last_workspace_path", path)
            recent_notebooks.remember(path, name=self._notebook.title)
            return

        if last:
            glass_info(
                self,
                "Notebook Not Found",
                f"The last notebook was at {last}, and it is not there any more. "
                "Please choose where your notebooks are.",
            )

        selected_path = QFileDialog.getExistingDirectory(
            None, "Where would you like to store your notebooks?"
        )
        if not selected_path:
            selected_path = str(Path.home() / "Documents" / "penultimate_workspace")

        selected_dir = Path(selected_path)
        selected_dir.mkdir(parents=True, exist_ok=True)

        if not self._load_or_init_workspace(selected_dir):
            # Selected folder wasn't usable (not a workspace, not empty) —
            # fall back to a guaranteed-safe default rather than leaving
            # the app without a notebook.
            selected_dir = Path.home() / "Documents" / "penultimate_workspace"
            selected_dir.mkdir(parents=True, exist_ok=True)
            if not self._load_or_init_workspace(selected_dir):
                self._notebook = self._create_default_notebook("My Notebook")

        settings.setValue("last_workspace_path", str(selected_dir))
        self.current_workspace_path = str(selected_dir)
        recent_notebooks.remember(selected_dir, name=self._notebook.title)

    def _register_shortcuts(self) -> None:
        reg = self._shortcuts.register
        reg("undo", self._scene.undo)
        reg("redo", self._scene.redo)
        reg("redo_alt", self._scene.redo)
        reg("bullet_list", self._scene.insert_bullet_list)
        reg("numbered_list", self._scene.insert_numbered_list)
        reg("checklist", self._scene.insert_checklist)
        reg("new", self._new_notebook)
        reg("new_page", self._sidebar.request_new_page)
        reg("new_section", self._on_new_section)
        reg("open", self._on_open_notebook)
        reg("save", self._save)
        reg("save_as", self._save_as)
        reg("export_pdf", self._export_pdf)
        reg("print", self._print_notebook)
        reg("zoom_in", lambda: self._view.zoom_to(self._view.zoom_level * 1.2))
        reg("zoom_out", lambda: self._view.zoom_to(self._view.zoom_level / 1.2))
        reg("zoom_reset", lambda: self._view.zoom_to(1.0))
        reg("graph_view", self._open_graph_view)
        reg("graph_plotter", self._open_graph_plotter)
        reg("find", self._open_search)
        reg("command_palette", self._open_command_palette)
        reg("split_view", self._toggle_split_view)
        reg("toggle_fullscreen", self._toggle_fullscreen)
        reg("toggle_sidebar", self._on_sidebar_toggled)
        reg("next_page", lambda: self._cycle_page(True))
        reg("prev_page", lambda: self._cycle_page(False))
        reg("close_tab", self._close_active_tab)
        reg("daily_page", self._open_today_daily_page)
        reg("tool_pen", lambda: self._switch_tool(ToolType.PEN))
        reg("tool_highlighter", lambda: self._switch_tool(ToolType.HIGHLIGHTER))
        reg("tool_eraser", lambda: self._switch_tool(ToolType.ERASER))
        reg("tool_select", lambda: self._switch_tool(ToolType.SELECT))
        reg("tool_text", lambda: self._switch_tool(ToolType.TEXT))
        reg("tool_laser", lambda: self._switch_tool(ToolType.LASER))
        reg("voice_orb", self._toggle_voice_orb)
        reg("copy_ink_as_text", self._copy_ink_as_text)
        reg("presentation_panel", self._toggle_presentation_panel)
        reg("present_start", lambda: self._start_presentation(from_here=False))
        reg("present_here", lambda: self._start_presentation(from_here=True))
        reg(
            "present_rehearse",
            lambda: self._start_presentation(from_here=False, rehearse=True),
        )

    # ── Guided tour ──────────────────────────────────────────────────

    def _tour_targets(self) -> dict:
        """Spotlight targets as resolvers, not widgets: the tour asks at the
        moment it paints, so a hidden panel yields nothing rather than a stale
        rectangle."""

        def resolvers(source: dict) -> dict:
            return {key: (lambda w=widget: w) for key, widget in source.items()}

        return {
            "canvas": lambda: self._view,
            "window": lambda: self,
            **resolvers(self._toolbar.tour_targets()),
            **resolvers(self._sidebar.tour_targets()),
        }

    def _ensure_tour(self) -> TourController:
        if self._tour is None:
            from ..ui.tour import TourController

            self._tour = TourController(self, self._tour_targets())
            self._tour.set_theme(self._theme_is_dark, self._palette)
            self._tour.finished.connect(self._view.setFocus)
        return self._tour

    def _maybe_start_tour(self) -> None:
        """First launch walks the core chapter; after that it is opt-in."""
        from ..ui.tour import tour_is_seen

        if not tour_is_seen():
            self.start_tour_chapter("core")
            return
        if self._maybe_offer_year_in_ink():
            return  # one nudge a launch, and in January this is it
        self._maybe_show_tip()

    def _maybe_show_tip(self) -> None:
        """Offer at most one nudge, and only at a pause.

        Called on a page switch and at launch rather than while typing: a tip
        that interrupts a sentence has cost more than it gave.
        """
        from ..ui.tour import tour_is_seen

        # _on_page_selected fires during __init__, before the first-run tour is
        # scheduled — without this a tip could land under the scrim.
        if not tour_is_seen():
            return
        if self._tour is not None and self._tour.is_running():
            return
        from ..ui.tour_triggers import next_tip

        tip = next_tip(self._notebook, int(get_pref("sessions_started")))
        if tip is None:
            return
        self._ensure_tour().show_tip(tip.uid, tip.title, tip.body, tip.target)

    def start_tour_chapter(self, uid: str) -> None:
        from ..ui.tour_content import chapter_by_uid

        chapter = chapter_by_uid(uid)
        if chapter is None or not chapter.steps:
            return
        self._dismiss_settings()
        self._show_canvas()
        # Steps spotlight the sidebar, so it has to be on screen — but only for
        # the tour; the collapsed default is still what the next launch gets.
        if not self._sidebar.isVisible():
            self._set_sidebar_visible(True, persist=False)
        self._ensure_tour().start(chapter)

    # ── Your year in ink ─────────────────────────────────────────────
    def _recap_sources(self) -> list:
        """Every notebook on the recent list — a year is a year, not a folder."""
        from ..core import recent_notebooks
        from ..core.recap import Source

        entries = recent_notebooks.entries(self.current_workspace_path)
        sources = [Source(entry["path"], entry["name"]) for entry in entries]
        if self.current_workspace_path and not any(e["current"] for e in entries):
            sources.insert(
                0, Source(str(Path(self.current_workspace_path)), self._notebook.title)
            )
        return sources

    def _ensure_recap_scanner(self):
        if self._recap_scanner is None:
            from ..core.recap_task import RecapScanner

            self._recap_scanner = RecapScanner(self)
            self._recap_scanner.progress.connect(self._on_recap_progress)
            self._recap_scanner.finished.connect(self._on_recap_scanned)
        return self._recap_scanner

    def _ensure_recap(self):
        if self._recap is None:
            from ..ui.recap_view import RecapOverlay

            self._recap = RecapOverlay(self)
            self._recap.set_theme(self._theme_is_dark, self._palette)
            self._recap.closed.connect(self._view.setFocus)
            self._recap.save_requested.connect(self._save_recap_image)
            self._recap.year_requested.connect(self._show_recap_year)
        return self._recap

    def _open_year_in_ink(self, year: int = 0) -> None:
        """Show the recap, reading the notebooks again if anything changed."""
        self._dismiss_settings()
        self._show_canvas()
        self._dismiss_recap_offer()
        self._recap_offer_year = 0
        if self._tour is not None:
            if self._tour.is_running():
                self._tour.stop()
            self._tour.stop_tip()
        # What is on screen but not yet on disk belongs in the year too.
        self._autosave()
        self._recap_year = int(year or 0)
        overlay = self._ensure_recap()
        overlay.show_loading()
        overlay.open()
        # False means a scan is already running; its answer lands here anyway.
        self._ensure_recap_scanner().start(self._recap_sources())

    def _recap_is_loading(self) -> bool:
        return (
            self._recap is not None
            and self._recap.is_open()
            and self._recap.card.current_uid() == "loading"
        )

    def _on_recap_progress(self, done: int, total: int) -> None:
        if self._recap_is_loading():
            self._recap.show_loading(done, total)

    def _on_recap_scanned(self, result) -> None:
        from ..core.recap import Recap

        if not isinstance(result, Recap):
            if self._recap_is_loading():
                import html

                self._recap.show_message(
                    "The year could not be read",
                    html.escape(f"{type(result).__name__}: {result}"),
                )
            return
        if self._recap_is_loading():
            self._recap.show_recap(result, self._recap_year or result.default_year())
            return
        self._maybe_show_recap_offer(result)

    def _show_recap_year(self, year: int) -> None:
        scanner = self._recap_scanner
        if self._recap is not None and scanner is not None and scanner.last is not None:
            self._recap.show_recap(scanner.last, year)

    def _save_recap_image(self) -> None:
        overlay = self._recap
        if overlay is None or not overlay.is_open():
            return
        pixmap = overlay.capture()  # before the dialog covers anything
        name = f"year-in-ink-{overlay.year}-{overlay.card.current_uid()}.png"
        path, _ = QFileDialog.getSaveFileName(
            self, "Save as Image", str(Path.home() / name), "PNG images (*.png)"
        )
        overlay.card.setFocus()
        if not path:
            return
        if not path.lower().endswith(".png"):
            path += ".png"
        if not pixmap.save(path, "PNG"):
            glass_warn(self, "Save as Image", f"Could not write {path}.")

    def _maybe_offer_year_in_ink(self) -> bool:
        """In January, read last year in the background and offer it once."""
        from datetime import date

        from ..core.recap import offer_year_due

        year = offer_year_due(date.today(), int(get_pref("recap_offered_year")))
        if year is None:
            return False
        self._recap_offer_year = year
        self._ensure_recap_scanner().start(self._recap_sources())
        return True

    def _maybe_show_recap_offer(self, recap) -> None:
        year, self._recap_offer_year = self._recap_offer_year, 0
        if not year:
            return
        if (self._tour is not None and self._tour.is_running()) or (
            self._recap is not None and self._recap.is_open()
        ):
            return  # busy with something else; January has other launches
        set_pref("recap_offered_year", year)
        if year not in recap.years_with_ink():
            return  # nothing to look back on, and nothing to ask again
        from ..ui.recap_view import RecapOffer

        offer = RecapOffer(self, year)
        offer.set_theme(self._theme_is_dark, self._palette)
        offer.accepted.connect(lambda: self._open_year_in_ink(year))
        offer.declined.connect(self._dismiss_recap_offer)
        self._recap_offer = offer
        offer.place(self.rect())
        offer.show()
        offer.raise_()
        offer.play_in()

    def _dismiss_recap_offer(self) -> None:
        if self._recap_offer is not None:
            self._recap_offer.hide()
            self._recap_offer.deleteLater()
            self._recap_offer = None

    def keyPressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if a0 is not None and self._recap is not None and self._recap.handle_key(a0.key()):
            a0.accept()
            return
        if a0 is not None and self._tour is not None and self._tour.is_running():
            if self._tour.handle_key(a0.key()):
                a0.accept()
                return
        super().keyPressEvent(a0)

    def _open_shortcuts_dialog(self) -> None:
        self._dismiss_settings()
        self._show_canvas()
        if self._shortcuts_panel is None:
            from ..ui.shortcuts_dialog import ShortcutsPanel

            self._shortcuts_panel = ShortcutsPanel(
                self._shortcuts, self._view.viewport()
            )
            self._shortcuts_panel.hide()
            self._shortcuts_panel.closed.connect(self._on_shortcuts_closed)
        panel = self._shortcuts_panel
        already_open = panel.is_open()
        panel.set_theme(self._theme_is_dark, self._palette)
        panel.open_animated()
        self._position_shortcuts_panel()
        if not already_open:
            panel.play_open()
            # Watch every press in the app so a click anywhere else dismisses us.
            QApplication.instance().installEventFilter(self)

    def _position_shortcuts_panel(self) -> None:
        panel = self._shortcuts_panel
        if panel is None or not panel.isVisible():
            return
        viewport = self._view.viewport()
        card_h = min(620, max(240, viewport.height() - 56))
        panel.set_card_size(panel.CARD_W, card_h)
        x = max(12, (viewport.width() - panel.CARD_W) // 2)
        y = max(12, (viewport.height() - card_h) // 2)
        panel.move_card(x, y)
        self._refresh_overlay_backdrop(panel)

    def _on_shortcuts_closed(self) -> None:
        self._release_overlay_filter()
        self._return_focus_to_canvas()

    # ── Voice orb ────────────────────────────────────────────────────

    def _toggle_voice_orb(self) -> None:
        if not self._voice_enabled:
            # The key is stood down with the feature, so this only guards the
            # roads that do not go through the shortcut.
            return
        if self._voice_orb is not None and self._voice_orb.is_open():
            # Not a plain close: if it is listening, the shortcut means "I am
            # done" rather than "throw that away". The × is the discard.
            self._voice_orb.finish_and_close()
            return
        self._show_canvas()
        if self._voice_orb is None:
            from ..ui.voice_orb import VoiceOrb

            self._voice_orb = VoiceOrb(self)
            self._voice_orb.hide()
            self._voice_orb.transcript_ready.connect(self._insert_dictated_text)
            self._voice_orb.command_recognized.connect(self._run_voice_command)
            self._voice_orb.setup_requested.connect(self._show_voice_setup)
            # The card is anchored to the orb and explains it, so it leaves
            # with it. Any download under way carries on regardless.
            self._voice_orb.closed.connect(self._hide_voice_setup)
        orb = self._voice_orb
        orb.set_theme(self._theme_is_dark, self._palette)
        orb.open_animated()
        self._position_voice_orb()
        orb.play_open()
        # Whether the model is downloaded is a filesystem-and-network question,
        # so it is asked on the worker and answered a moment later. Until then
        # the orb behaves normally; the card arrives if it turns out it cannot.
        from ..core import speech

        speech.check_ready(self._on_voice_ready)

    def _on_voice_ready(self, payload: object) -> None:
        from ..core import speech

        if not isinstance(payload, speech.Readiness):
            return
        orb = self._voice_orb
        if orb is None:
            return
        # Whichever is missing, the orb is a dead end until it is dealt with —
        # so both roads lead to the card rather than to a status line.
        self._voice_needs_install = not payload.installed
        orb.set_setup_required(not payload.ready)
        if not payload.ready and orb.is_open():
            self._show_voice_setup(int(payload.download_bytes or 0))

    def _show_voice_setup(self, size: int = 0) -> None:
        card = self._voice_setup
        if card is None:
            from ..ui.voice_setup_card import VoiceSetupCard

            card = VoiceSetupCard(size, self)
            card.dismissed.connect(self._hide_voice_setup)
            card.ready.connect(self._on_voice_model_ready)
            self._voice_setup = card
        else:
            card.set_size(size)
        card.set_needs_install(self._voice_needs_install)
        card.set_theme(self._theme_is_dark, self._palette)
        card.show()
        card.raise_()
        self._position_voice_setup()
        card.play_in()

    def _hide_voice_setup(self) -> None:
        # Only the card goes away. A download already running is on the worker
        # and keeps going — "Hide" is not "cancel", and stopping a 670 MB fetch
        # halfway through because the explanation was in the way would be rude.
        if self._voice_setup is not None:
            self._voice_setup.hide()

    def _on_voice_model_ready(self) -> None:
        self._hide_voice_setup()
        if self._voice_orb is not None:
            self._voice_orb.set_setup_required(False)

    def _position_voice_setup(self) -> None:
        """Sit the card above the orb, which is what it is talking about."""
        card = self._voice_setup
        orb = self._voice_orb
        if card is None or not card.isVisible() or orb is None:
            return
        card.adjustSize()
        size = card.card_geometry().size()
        card.move_card(
            orb.x() + (orb.width() - size.width()) // 2,
            max(12, orb.y() - size.height() - 12),
        )

    def _position_voice_orb(self) -> None:
        """Sit the orb at the bottom centre of the canvas.

        It is a child of the window rather than of the viewport — an animation
        running inside the viewport would drag the canvas into its repaints —
        so where the canvas ends has to be mapped over by hand.
        """
        orb = self._voice_orb
        if orb is None or not orb.isVisible():
            return
        home = orb.parentWidget()
        viewport = self._view.viewport()
        if home is None or viewport is None:
            return
        orb.move_to(
            viewport.mapTo(
                home,
                QPoint(
                    (viewport.width() - orb.width()) // 2,
                    viewport.height() - orb.height() - 8,
                ),
            )
        )

    def _insert_dictated_text(self, text: str) -> None:
        """Dictation lands at the caret, or in a new text box if there is none."""
        if not text:
            return
        from ..core.text_box_item import TextBoxItem

        item = self._scene.focusItem()
        if not isinstance(item, TextBoxItem):
            centre = self._view.mapToScene(self._view.viewport().rect().center())
            self._scene.add_text_box(centre)
            item = self._scene.focusItem()
            if not isinstance(item, TextBoxItem):
                return
        cursor = item.textCursor()
        cursor.insertText(text)
        item.setTextCursor(cursor)

    def _run_voice_command(self, action_id: str) -> None:
        """Run a spoken command through the shortcut it shares its id with.

        Deliberately no dispatch table of its own: the phrase list in
        ``voice_commands`` names shortcut ids, so anything the keyboard can do
        the voice does by the same code path, rebinding and all.
        """
        self._shortcuts.trigger(action_id)

    # ── Trash ────────────────────────────────────────────────────────
    def _trash_retention_days(self) -> int:
        return int(get_pref("trash_retention_days"))

    def _trash_window_note(self) -> str:
        """How long a delete stays undoable, in the words of the setting."""
        days = self._trash_retention_days()
        if days <= 0:
            return "It moves to this notebook's trash, and is kept there."
        window = "a day" if days == 1 else f"{days} days"
        return (
            f"It moves to this notebook's trash, where it can be restored for "
            f"{window}. After that it is gone."
        )

    def _purge_expired_trash(self) -> None:
        """Age out old entries, then refresh the sidebar's count."""
        if self.current_workspace_path:
            purge_expired(self.current_workspace_path, self._trash_retention_days())
        self._refresh_trash_count()

    def _refresh_trash_count(self) -> None:
        entries = (
            list_trash_entries(self.current_workspace_path)
            if self.current_workspace_path
            else []
        )
        self._sidebar.set_trash_count(len(entries))
        if self._trash_panel is not None and self._trash_panel.isVisible():
            self._trash_panel.set_entries(
                entries, retention_days=self._trash_retention_days()
            )
            self._position_trash_panel()

    def _refresh_conflicts(self) -> list[dict]:
        """Re-read the waiting copies and label the sidebar's way in.

        Only the ones the user can actually decide are counted. A copy whose
        page was deleted here has nowhere to be compared against — offering a
        way in that leads nowhere is worse than staying quiet, and the file is
        still sitting in the folder for whoever wants it.
        """
        conflicts = (
            sync.list_conflicts(self.current_workspace_path)
            if self.current_workspace_path
            else []
        )
        actionable = [
            entry
            for entry in conflicts
            if self._find_page_location(entry["page_uid"]) is not None
        ]
        self._sidebar.set_conflict_count(len(actionable))
        return actionable

    def _on_conflicts_changed(self, _count: int) -> None:
        """A copy landed in the folder, or one stopped being there.

        If the panel for that very page is open, the row has to appear under
        the user rather than the next time they go looking.
        """
        self._refresh_conflicts()
        self._refresh_history_panel()

    def _open_oldest_conflict(self) -> None:
        """Take the user to the page one of the waiting copies belongs to.

        There is no list of its own: a conflict is only ever decided against
        the page it is a copy of, and that comparison already has a home. The
        longest-waiting one goes first, so repeated clicks work down the pile.
        """
        for entry in reversed(self._refresh_conflicts()):
            location = self._find_page_location(entry["page_uid"])
            if location is not None:
                self._sidebar.select_page(*location)
                self._open_history_panel(*location)
                return

    def _open_trash_panel(self) -> None:
        self._dismiss_settings()
        self._show_canvas()
        if self._trash_panel is None:
            from ..ui.trash_panel import TrashPanel

            self._trash_panel = TrashPanel(self._view.viewport())
            self._trash_panel.hide()
            self._trash_panel.closed.connect(self._on_trash_closed)
            self._trash_panel.restore_requested.connect(self._restore_trash_entry)
            self._trash_panel.purge_requested.connect(self._purge_trash_entry)
            self._trash_panel.empty_requested.connect(self._empty_trash)
        panel = self._trash_panel
        already_open = panel.is_open()
        panel.set_theme(self._theme_is_dark, self._palette)
        panel.set_entries(
            list_trash_entries(self.current_workspace_path)
            if self.current_workspace_path
            else [],
            retention_days=self._trash_retention_days(),
        )
        panel.open_animated()
        self._position_trash_panel()
        if not already_open:
            panel.play_open()
            QApplication.instance().installEventFilter(self)

    def _position_trash_panel(self) -> None:
        panel = self._trash_panel
        if panel is None or not panel.isVisible():
            return
        viewport = self._view.viewport()
        wanted = panel.preferred_card_height()
        card_h = min(max(wanted, 220), max(220, viewport.height() - 56))
        panel.set_card_size(panel.CARD_W, card_h)
        x = max(12, (viewport.width() - panel.CARD_W) // 2)
        y = max(12, (viewport.height() - card_h) // 2)
        panel.move_card(x, y)
        self._refresh_overlay_backdrop(panel)

    def _on_trash_closed(self) -> None:
        self._release_overlay_filter()
        self._return_focus_to_canvas()

    def _restore_trash_entry(self, uid: str) -> None:
        if not self.current_workspace_path:
            return
        entry = read_trash_entry(self.current_workspace_path, uid)
        if entry is None:
            glass_warn(self, "Restore", "That item is no longer in the trash.")
            self._refresh_trash_count()
            return

        restored = (
            self._restore_trashed_section(entry)
            if entry.get("kind") == "section"
            else self._restore_trashed_page(entry)
        )
        if restored is None:
            glass_warn(self, "Restore", "That item could not be restored.")
            return

        discard_trash_entry(self.current_workspace_path, uid)
        save_workspace_metadata_checkpoint(self.current_workspace_path, self._notebook)
        self._sidebar.refresh()
        self._refresh_trash_count()
        section_uid, page_uid = restored
        if page_uid is not None:
            self._sidebar.select_page(section_uid, page_uid)

    def _restore_trashed_page(self, entry: dict) -> tuple[str, str | None] | None:
        page_dict = entry.get("page")
        if not isinstance(page_dict, dict):
            return None
        try:
            page = Page.from_dict(page_dict)
        except (KeyError, TypeError, ValueError):
            return None

        section = None
        origin_uid = entry.get("section_uid")
        if origin_uid:
            section = self._notebook.find_section(origin_uid)
        if section is None:
            # The section went too. Rather than guess, put the page somewhere
            # named after where it came from, which the loader already models.
            title = entry.get("section_title") or "Recovered"
            section = next(
                (s for s in self._notebook.sections if s.title == title), None
            ) or self._notebook.add_section(Section(title=title))

        # A page uid already present means this was restored twice, or never
        # really left; either way the live copy wins.
        if not any(p.uid == page.uid for p in section.pages):
            index = entry.get("page_index")
            if isinstance(index, int) and 0 <= index <= len(section.pages):
                section.pages.insert(index, page)
                section.touch()
            else:
                section.add_page(page)
        self._notebook.touch()
        save_page(self.current_workspace_path, section.title, page, section.uid)
        return section.uid, page.uid

    def _restore_trashed_section(self, entry: dict) -> tuple[str, str | None] | None:
        section_dict = entry.get("section")
        if not isinstance(section_dict, dict):
            return None
        try:
            section = Section.from_dict({**section_dict, "pages": []})
        except (KeyError, TypeError, ValueError):
            return None

        pages_by_uid: dict[str, Page] = {}
        for page_dict in entry.get("pages", []):
            try:
                page = Page.from_dict(page_dict)
            except (KeyError, TypeError, ValueError):
                continue
            pages_by_uid[page.uid] = page
        section.pages = [
            pages_by_uid[uid]
            for uid in section_dict.get("page_order", [])
            if uid in pages_by_uid
        ]

        if self._notebook.find_section(section.uid) is not None:
            return None
        self._notebook.add_section(section)
        # A subsection can outlive the section it hung off — deleting a branch
        # trashes every part of it separately, and only this one was asked back.
        # It comes back to the top level rather than to a parent that is gone.
        self._notebook.normalize_section_parents()
        for page in section.pages:
            save_page(self.current_workspace_path, section.title, page, section.uid)
        first = section.pages[0].uid if section.pages else None
        return section.uid, first

    def _purge_trash_entry(self, uid: str) -> None:
        if not self.current_workspace_path:
            return
        entry = read_trash_entry(self.current_workspace_path, uid)
        name = (entry or {}).get("title", "this item")
        if not glass_confirm(
            self,
            "Delete Permanently",
            f'Permanently delete "{name}"? This cannot be undone.',
        ):
            return
        discard_trash_entry(self.current_workspace_path, uid)
        self._refresh_trash_count()

    def _empty_trash(self) -> None:
        if not self.current_workspace_path:
            return
        count = len(list_trash_entries(self.current_workspace_path))
        if count == 0:
            return
        label = "item" if count == 1 else "items"
        if not glass_confirm(
            self,
            "Empty Trash",
            f"Permanently delete {count} {label}? This cannot be undone.",
        ):
            return
        empty_trash(self.current_workspace_path)
        self._refresh_trash_count()

    # ── Version history ──────────────────────────────────────────────
    def _history_external(self) -> bool:
        return bool(get_pref("history_external"))

    def _history_interval_min(self) -> int:
        return int(get_pref("history_interval_min"))

    def _snapshot_history(self, label: str, *, force: bool = False) -> str | None:
        """Capture the workspace as it sits on disk. Never fatal.

        History is derived data — the live pages are untouched either way — so a
        failure here must not interrupt whatever the user was actually doing.
        """
        if not self.current_workspace_path:
            return None
        if not force and self._history_interval_min() <= 0:
            return None
        self._last_snapshot_at = time.monotonic()
        try:
            return take_snapshot(
                self.current_workspace_path,
                label=label,
                external=self._history_external(),
            )
        except Exception as exc:
            print(f"Snapshot failed: {exc}")
            return None

    def _maybe_snapshot_history(self) -> None:
        """Snapshot from the autosave tick, at most once per interval."""
        interval = self._history_interval_min()
        if interval <= 0:
            return
        if time.monotonic() - self._last_snapshot_at < interval * 60:
            return
        self._snapshot_history("autosave")

    def _snapshot_before(self, label: str) -> None:
        """Capture the state a destructive bulk op is about to overwrite.

        Snapshots read the *disk*, so the current page has to be flushed first
        or the version that survives is the one from the last autosave.
        """
        if not self.current_workspace_path:
            return
        self._autosave()
        self._snapshot_history(label)

    def _prune_history(self) -> None:
        if not self.current_workspace_path or self._history_interval_min() <= 0:
            return
        try:
            prune_history(
                self.current_workspace_path,
                retention_days=int(get_pref("history_retention_days")),
                max_bytes=int(get_pref("history_max_mb")) * 1024 * 1024,
                external=self._history_external(),
            )
        except Exception as exc:
            print(f"History prune failed: {exc}")

    def _on_workspace_ready(self) -> None:
        """Housekeeping for a workspace that has just been opened or created."""
        # The one place every arrival passes through — launch, switch and open
        # alike — so the switcher never marks the wrong notebook as current.
        self._sidebar.set_workspace_path(self.current_workspace_path)
        self._purge_expired_trash()
        self._watcher.set_workspace(self.current_workspace_path or None)
        self._refresh_conflicts()
        workspace = self.current_workspace_path
        QTimer.singleShot(
            _HISTORY_ON_OPEN_DELAY_MS, lambda: self._snapshot_opened(workspace)
        )

    def _snapshot_opened(self, workspace: Path | str | None) -> None:
        """Record and tidy the history of a workspace that has just opened.

        Deferred rather than done in _on_workspace_ready: compressing a large
        notebook is a good fraction of a second, and paying it before the first
        frame makes launch feel slow for a file nobody has looked at yet.
        Skipped when the workspace moved on while we waited.

        Snapshot *then* prune: the other order expires the whole history of a
        notebook left alone for a fortnight before it records what it looks
        like now.
        """
        if workspace is None or workspace != self.current_workspace_path:
            return
        self._snapshot_history("open")
        self._prune_history()

    # ── The folder changing under us ─────────────────────────────────
    # The workspace is a directory of small files precisely so it can be put
    # in Syncthing, Dropbox or Nextcloud without a sync service of our own.
    # What that costs is this section: another device's writes arrive as file
    # changes, and the app has to take them rather than carry on from a copy
    # of the folder that is no longer true.

    def _page_for_file(self, path: Path) -> Page | None:
        target = str(path.resolve())
        for section in self._notebook.sections:
            for page in section.pages:
                if page.file_path == target:
                    return page
        return None

    def _held_page_stamp(self, path: Path):
        """What we hold for a page file — the watcher's "is this ours?"."""
        page = self._page_for_file(path)
        if page is None:
            return None
        return (page.disk_stamp, page.disk_digest)

    def _has_unsaved_edits(self, page: Page) -> bool:
        """Whether this page holds anything the last save did not write.

        Deliberately the same rule autosave uses, dirty flag and save-state
        token both: metadata is assigned with no signal behind it.
        """
        pane = self._pane_for_page(page)
        if pane is None:
            return False  # nobody is holding it, so nobody has edited it
        token = (self.current_workspace_path, page.save_state_token())
        return pane.dirty or token != pane.saved_page_token

    def _on_pages_changed_externally(self, paths: list) -> None:
        """Pages we hold were rewritten by another device. Take what is safe."""
        if not self.current_workspace_path:
            return
        refreshed = False
        for raw in paths:
            page = self._page_for_file(Path(raw))
            if page is None:
                continue
            pane = self._pane_for_page(page)
            if pane is not None:
                # A page somebody is looking at cannot be swapped out from
                # under them — in either half of a split.
                before = pane.scene.text_snapshot()
                if self._has_unsaved_edits(page):
                    # Unless all it did was add text, which collides with
                    # nothing of theirs and can simply be taken.
                    if not self._adopt_external_text(pane, page, Path(raw)):
                        continue
                else:
                    self._reload_open_page(pane, page)
                # Words appearing with nobody typing are worth pointing at.
                pane.scene.mark_text_arrivals(before)
            else:
                self._restub_page(page, Path(raw))
            refreshed = True
        if refreshed:
            self._sidebar.refresh()

    def _on_assets_arrived(self) -> None:
        """A PDF or picture landed after the page that shows it. Draw it now."""
        if not self.current_workspace_path or self._notebook is None:
            return
        for section in self._notebook.sections:
            for page in section.pages:
                arrived = page.resolve_missing_assets(self.current_workspace_path)
                pane = self._pane_for_page(page) if arrived else None
                if pane is not None:
                    pane.scene.show_arrived_media(arrived)

    def _adopt_external_text(self, pane: CanvasPane, page: Page, path: Path) -> bool:
        """Take an external edit that only *added* text into the open page.

        The write guard would otherwise park it as a conflict copy at our next
        save — precisely when someone is working alongside an assistant, which
        is the one time the two edits are certain not to collide. An assistant
        only ever appends, so there is nothing to reconcile: what it wrote is
        text nobody here was touching.

        Only additions are taken. Anything else on the page differing — a
        stroke drawn on the other device, a box removed, a title changed — is
        a real conflict and stays the guard's business, so someone who was
        drawing rather than typing still gets the copy parked for them.

        Returns whether the page now holds what the file does.
        """
        # What the user has typed may still be sitting in the items; the
        # comparison below is against the models.
        pane.scene.sync_text_items_to_model()
        try:
            disk = Page.from_dict(json.loads(path.read_bytes()))
        except (OSError, ValueError, TypeError):
            return False

        additions = self._mergeable_text(pane, page, disk)
        if additions is None:
            return False

        for held, incoming in additions:
            if held is None:
                pane.scene.adopt_text_box(incoming)
            else:
                held.html = incoming.html
                held.equations = incoming.equations
                pane.scene.refresh_text_box(held)
        # Their edit is the newer one; our next write must not carry an older stamp over it.
        page.modified_at = max(page.modified_at, disk.modified_at)

        # The guard compares these against the file; without them our next
        # save would still park the version we just took as a conflict. The
        # baseline follows the file too, not us — the boxes we kept are still
        # ahead of what is written there.
        page.disk_stamp = sync.file_stamp(path)
        page.disk_digest = sync.file_digest(path)
        page.note_disk_text(disk.text_boxes)
        return True

    def _mergeable_text(
        self, pane: CanvasPane, page: Page, disk: Page
    ) -> list[tuple[Any, Any]] | None:
        """The file's text we can take, or None if taking any of it would lose
        something.

        Three-way, against what the file held when we last agreed with it
        (``Page.disk_text``). Per box: if the file's html is the one we started
        from, the writer left that box alone and ours — typed since, unsaved —
        is the newer of the two. If ours is the one we started from, we are the
        ones who left it alone, and the file's version is simply taken. If
        neither is, both sides wrote in the same box and no rule here can say
        whose words come first.

        Compared through :func:`canonical_html`, never raw: a box's html is
        rewritten by Qt the moment an item is built from it, so the same text
        is spelled one way in the file and another in memory.

        A baseline is required. Without one there is no way to tell an edit of
        ours from an edit of theirs, and guessing would defeat the guard this
        stands in front of.
        """
        if _page_without_text(page) != _page_without_text(disk):
            return None
        base = page.disk_text()
        if not base and page.text_boxes:
            return None

        held = {box.uid: box for box in page.text_boxes}
        mergeable: list[tuple[Any, Any]] = []
        for incoming in disk.text_boxes:
            mine = held.pop(incoming.uid, None)
            if mine is None:
                mergeable.append((None, incoming))
                continue
            if mine.html == incoming.html:
                continue
            origin = base.get(mine.uid)
            if origin is None:
                return None
            if _same_text(incoming.html, origin):
                continue  # untouched there; ours is the newer
            if not _same_text(mine.html, origin):
                return None  # both of us wrote in this box
            item = pane.scene.item_for(TEXT, mine)
            if item is not None and item.is_editing():
                return None  # replacing the document would eat the caret
            mergeable.append((mine, incoming))
        if held:
            # A box we hold that the file does not: either one the user has
            # just made, or one deleted on another device. Nothing here can
            # tell those apart, and guessing wrong loses somebody's work.
            return None
        return mergeable

    def _reload_open_page(self, pane: CanvasPane, page: Page) -> None:
        """Re-read an open page off disk and put it back on its canvas."""
        data = read_metadata(Path(page.file_path)) if page.file_path else None
        if data is None:
            return
        page.apply_stub_fields(data)
        page.is_loaded = False
        page.load_content(self.current_workspace_path)
        pane.scene.load_page(page)
        pane.saved_page_token = (
            self.current_workspace_path,
            page.save_state_token(),
        )
        pane.dirty = pane.edited = False
        if pane is self._pane:
            self._mark_clean()
            self._sync_background_controls_from_current_page()
            self._toolbar.set_ruler_style(page.ruler_style)

    def _restub_page(self, page: Page, path: Path) -> None:
        """Put a page nobody is looking at back to a lazy stub of the new file.

        Cheaper than reloading it, and it is what keeps the stale copy in
        memory from being written back over the new one: a stub has nothing to
        write, and the next open reads the file as it now stands.
        """
        data = read_metadata(path)
        if data is None:
            return
        page.apply_stub_fields(data)
        page.strokes = []
        page.text_boxes = []
        page.media_items = []
        page.frames = []
        page.is_loaded = False
        page.disk_stamp = sync.file_stamp(path)
        page.disk_digest = sync.file_digest(path)

    def _on_workspace_structure_changed(self) -> None:
        """Pages or sections came or went in the folder — or were renamed or
        reordered there, which is the same signal and the same answer.

        A diff against what we hold rather than a fresh load_workspace(): the
        ordinary case is that *we* were the writer, and a page we just created
        is already both on disk and in the notebook, so comparing the two makes
        our own work a no-op — no muting the watcher around every operation.
        """
        if not self.current_workspace_path:
            return
        root = Path(self.current_workspace_path)
        if not root.is_dir():
            return

        changed = False
        by_uid = {section.uid: section for section in self._notebook.sections}
        seen_sections: set[str] = set()

        for child in sync.section_dirs(root):
            meta = read_metadata(child / "section.json")
            if meta is None:
                continue
            uid = meta.get("uid") or child.name
            seen_sections.add(uid)
            section = by_uid.get(uid)
            if section is None:
                section = Section(
                    uid=uid,
                    title=meta.get("title", "Untitled Section"),
                    created_at=meta.get("created_at", 0.0),
                    modified_at=meta.get("modified_at", 0.0),
                    hidden=bool(meta.get("hidden", False)),
                )
                self._notebook.sections.append(section)
                by_uid[uid] = section
                changed = True
            if self._reconcile_section_pages(section, child, meta):
                changed = True

        for section in list(self._notebook.sections):
            if section.uid in seen_sections:
                continue
            if any(self._pane_for_page(page) is not None for page in section.pages):
                continue  # a page on either canvas is not a page that has gone
            # A page with no file was made here and not written yet — it is not
            # missing from disk, it has never been there.
            if all(page.file_path for page in section.pages):
                self._notebook.sections.remove(section)
                changed = True

        # Last, so a section that only just arrived can still be placed by the
        # order the file it came with names.
        if refresh_workspace_metadata(root, self._notebook):
            changed = True

        if changed:
            self._sidebar.refresh()
            self._drop_orphaned_pane()

    def _reconcile_section_pages(
        self, section: Section, section_dir: Path, meta: dict
    ) -> bool:
        """Add pages that arrived in *section_dir*, drop ones that left."""
        on_disk: dict[str, tuple[Path, dict]] = {}
        for path in sync.page_files(section_dir):
            data = read_metadata(path)
            uid = (data or {}).get("uid")
            if uid:
                on_disk[uid] = (path, data)

        # Where the section.json that came with them says they go. Appending
        # instead would read, to the next merge of that file, as a place
        # somebody here chose for them — see sync.merge_metadata.
        order = meta.get("page_order") or []
        rank = {uid: index for index, uid in enumerate(order)}
        here = {page.uid for page in section.pages}
        arrived = sorted(
            (uid for uid in on_disk if uid not in here),
            key=lambda uid: rank.get(uid, len(rank)),
        )

        changed = bool(arrived)
        for uid in arrived:
            path, data = on_disk[uid]
            page = Page(uid=uid)
            page.apply_stub_fields(data)
            page.file_path = str(path.resolve())
            page.is_loaded = False
            page.disk_stamp = sync.file_stamp(path)
            page.disk_digest = sync.file_digest(path)
            place = rank.get(uid, len(rank))
            at = next(
                (
                    index
                    for index, held in enumerate(section.pages)
                    if rank.get(held.uid, -1) > place
                ),
                len(section.pages),
            )
            section.pages.insert(at, page)

        for page in list(section.pages):
            if page.uid in on_disk or not page.file_path:
                continue
            if self._pane_for_page(page) is not None:
                continue  # somebody is looking at it, in either half
            section.pages.remove(page)
            changed = True
        return changed

    # ── Page history panel ───────────────────────────────────────────
    def _page_versions(self, page_uid: str) -> list[dict]:
        if not self.current_workspace_path:
            return []
        try:
            return history_page_versions(
                self.current_workspace_path, page_uid, external=self._history_external()
            )
        except Exception as exc:
            print(f"Reading history failed: {exc}")
            return []

    def _page_conflicts(self, page_uid: str) -> list[dict]:
        """Copies of one page that arrived from another device, newest first.

        They belong in the history panel because that is where one version of a
        page is compared against another, thumbnail and all — which is the
        whole question a conflict asks.
        """
        if not self.current_workspace_path:
            return []
        found = []
        for entry in sync.list_conflicts(self.current_workspace_path):
            if entry["page_uid"] != page_uid:
                continue
            found.append({**entry, "key": _CONFLICT_KEY + entry["path"]})
        return found

    def _find_page(self, section_uid: str, page_uid: str) -> Page | None:
        section = self._notebook.find_section(section_uid)
        if section is None:
            return None
        return next((p for p in section.pages if p.uid == page_uid), None)

    def _open_history_panel(self, section_uid: str, page_uid: str) -> None:
        if not self.current_workspace_path:
            return
        page = self._find_page(section_uid, page_uid)
        if page is None:
            return
        self._dismiss_settings()
        self._show_canvas()
        self._history_page = (section_uid, page_uid)

        if self._history_panel is None:
            from ..ui.history_panel import HistoryPanel

            self._history_panel = HistoryPanel(self._view.viewport())
            self._history_panel.hide()
            self._history_panel.closed.connect(self._on_history_closed)
            self._history_panel.restore_requested.connect(self._restore_page_version)
            self._history_panel.discard_requested.connect(self._discard_page_conflict)
        panel = self._history_panel
        already_open = panel.is_open()
        panel.set_theme(self._theme_is_dark, self._palette)
        panel.open_animated()
        self._refresh_history_panel()
        if not already_open:
            panel.play_open()
            QApplication.instance().installEventFilter(self)

    def _refresh_history_panel(self) -> None:
        """Rebuild the open panel's list where it stands.

        The counterpart of :meth:`_refresh_trash_count`, and used for the same
        reason: a list that changed under an open panel — a copy discarded, or
        one arriving from another device — is a new list, not a new panel.
        """
        panel = self._history_panel
        if panel is None or not panel.isVisible() or self._history_page is None:
            return
        section_uid, page_uid = self._history_page
        page = self._find_page(section_uid, page_uid)
        if page is None:
            return
        panel.set_versions(
            page.title or "Untitled",
            self._page_versions(page_uid),
            retention_days=int(get_pref("history_retention_days")),
            conflicts=self._page_conflicts(page_uid),
        )
        self._position_history_panel()

        # Thumbnails are rendered one per event-loop turn: the panel has to be
        # on screen immediately, and a week of versions is a lot of page renders
        # to do before showing anything.
        self._history_thumb_queue = panel.version_hashes()
        QTimer.singleShot(0, self._render_next_history_thumb)

    def _position_history_panel(self) -> None:
        panel = self._history_panel
        if panel is None or not panel.isVisible():
            return
        viewport = self._view.viewport()
        wanted = panel.preferred_card_height()
        card_h = min(max(wanted, 260), max(260, viewport.height() - 56))
        panel.set_card_size(panel.CARD_W, card_h)
        x = max(12, (viewport.width() - panel.CARD_W) // 2)
        y = max(12, (viewport.height() - card_h) // 2)
        panel.move_card(x, y)
        self._refresh_overlay_backdrop(panel)

    def _on_history_closed(self) -> None:
        self._history_thumb_queue = []
        self._release_thumbnail_scene()
        self._release_overlay_filter()
        self._return_focus_to_canvas()

    def _release_thumbnail_scene(self) -> None:
        if self._thumb_scene is not None:
            self._thumb_scene.clear_active_page()
            self._thumb_scene = None

    def _render_next_history_thumb(self) -> None:
        panel = self._history_panel
        if panel is None or not panel.isVisible() or not self._history_thumb_queue:
            self._release_thumbnail_scene()
            return
        digest = self._history_thumb_queue.pop(0)
        pixmap = self._render_history_thumb(digest)
        if pixmap is not None:
            panel.set_thumbnail(digest, pixmap)
        QTimer.singleShot(0, self._render_next_history_thumb)

    def _render_history_thumb(self, digest: str) -> QPixmap | None:
        """Draw one version — or, for the empty digest, the live page."""
        if not self.current_workspace_path or self._history_page is None:
            return None
        section_uid, page_uid = self._history_page
        try:
            if digest.startswith(_CONFLICT_KEY):
                body = sync.read_conflict(digest[len(_CONFLICT_KEY):])
                if body is None:
                    return None
                page = Page.from_dict(body)
                page.resolve_assets(self.current_workspace_path)
            elif digest:
                body = read_history_object(
                    self.current_workspace_path,
                    digest,
                    external=self._history_external(),
                )
                if body is None:
                    return None
                page = Page.from_dict(body)
                page.resolve_assets(self.current_workspace_path)
            else:
                page = self._find_page(section_uid, page_uid)
                if page is None:
                    return None
                if not page.is_loaded:
                    page.load_content(self.current_workspace_path)
            return self._render_page_thumbnail(page)
        except Exception as exc:
            print(f"History thumbnail failed: {exc}")
            return None

    def _render_page_thumbnail(self, page: Page) -> QPixmap:
        """Render *page* small, through the scene the PDF export already uses."""
        from ..ui.history_panel import THUMB_H, THUMB_W

        scene = self._thumb_scene
        if scene is None:
            scene = CanvasScene()
            scene.set_theme_mode(dark=self._theme_is_dark)
            scene._suppress_interactive_foreground = True
            scene._suppress_media_badges = True
            scene._suppress_ui_affordances = True
            self._thumb_scene = scene

        scene.load_page(page)
        scene.prepare_media_for_export()
        source = self._pdf_export_rect(scene, page)

        dpr = self.devicePixelRatioF()
        pixmap = QPixmap(round(THUMB_W * dpr), round(THUMB_H * dpr))
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        scene.render(
            painter,
            QRectF(0, 0, THUMB_W, THUMB_H),
            source,
            Qt.AspectRatioMode.KeepAspectRatio,
        )
        painter.end()
        return pixmap

    def _restore_page_version(self, digest: str) -> None:
        if not self.current_workspace_path or self._history_page is None:
            return
        section_uid, page_uid = self._history_page
        section = self._notebook.find_section(section_uid)
        page = self._find_page(section_uid, page_uid)
        if section is None or page is None:
            return

        conflict_path: Path | None = None
        if digest.startswith(_CONFLICT_KEY):
            conflict_path = Path(digest[len(_CONFLICT_KEY):])
            body = sync.read_conflict(conflict_path)
            prompt = (
                f'Replace "{page.title}" with the copy from another device? '
                "What is here now is saved to history first, so this can be "
                "undone."
            )
        else:
            body = history_restore_page(
                self.current_workspace_path,
                page_uid,
                digest,
                external=self._history_external(),
            )
            prompt = (
                f'Replace "{page.title}" with this earlier version? '
                "The current one is saved to history first, so this can be undone."
            )
        if body is None:
            glass_warn(self, "Restore", "That version is no longer available.")
            self._refresh_history_panel()
            return
        if not glass_confirm(self, "Restore Version", prompt):
            return

        self._snapshot_before("pre-restore")
        try:
            restored = Page.from_dict(body)
        except (KeyError, TypeError, ValueError):
            glass_warn(self, "Restore", "That version could not be read.")
            return

        self._apply_page_version(page, restored)
        save_page(self.current_workspace_path, section.title, page, section.uid)
        save_workspace_metadata_checkpoint(self.current_workspace_path, self._notebook)
        # The copy has become the page, so it is no longer a second opinion.
        if conflict_path is not None:
            sync.discard_conflict(conflict_path)
            self._refresh_conflicts()
        if (
            self._scene.current_page is not None
            and self._scene.current_page.uid == page.uid
        ):
            self._scene.load_page(page)
        self._sidebar.refresh()
        self._sidebar.select_page(section_uid, page_uid)
        self._mark_clean()
        if self._history_panel is not None:
            self._history_panel.close_animated()

    def _discard_page_conflict(self, key: str) -> None:
        """Throw away one copy from another device, with a confirmation.

        It is the only remaining record of what that device had, so this asks —
        and it is deliberately the small button, not the obvious one.
        """
        if not key.startswith(_CONFLICT_KEY) or self._history_page is None:
            return
        if not glass_confirm(
            self,
            "Discard Copy",
            "Throw away the copy that arrived from another device? "
            "What is on this page now is kept.",
            confirm="Discard",
        ):
            return
        sync.discard_conflict(key[len(_CONFLICT_KEY):])
        self._refresh_conflicts()
        self._refresh_history_panel()

    def _apply_page_version(self, page: Page, restored: Page) -> None:
        """Copy a stored version onto the live page object, identity intact.

        The scene, the sidebar and the open tabs all hold this exact object;
        swapping in a new one would leave them pointing at the old content. The
        skipped fields are the page's identity and where it lives, which a
        restore is not entitled to change.
        """
        for spec in dataclass_fields(restored):
            if spec.name in {"uid", "created_at", "file_path", "is_loaded"}:
                continue
            setattr(page, spec.name, getattr(restored, spec.name))
        page.modified_at = time.time()  # going back is itself an edit
        # A lazy stub that has just been handed a full body *is* loaded, and
        # save_page silently skips pages that claim otherwise — so restoring
        # onto a page the user has not opened this session would write nothing.
        page.is_loaded = True
        page.resolve_assets(self.current_workspace_path)
        # Commands address models by identity, and none of those models are on
        # the page any more.
        self._scene.discard_undo_history(page.uid)
        self._notebook.touch()

    def _on_canvas_scrolled(self) -> None:
        # Shutdown deletes the scene while the scrollbars are still emitting,
        # and an exception raised in a slot ends the process rather than
        # unwinding — so a dead scene has to return, not raise.
        if is_deleted(self._scene):
            return
        self._position_overlays()

    def _position_overlays(self) -> None:
        """Re-pin every viewport-child overlay.

        Overlays are children of the viewport, and scrolling it physically
        drags them along (resizes too, via AnchorViewCenter) — so both a scroll
        and a viewport resize have to run this. It is one list on purpose: the
        scroll and resize paths used to carry their own copies, which is three
        places to forget an overlay instead of one.
        """
        if self._search_panel.isVisible():
            self._position_search_panel()
        if self._shortcuts_panel is not None and self._shortcuts_panel.isVisible():
            self._position_shortcuts_panel()
        # The orb is the exception: it hangs off the window, so a scroll leaves
        # it alone — but its home is still measured from the viewport's edges.
        self._position_voice_orb()
        self._position_voice_setup()
        if self._trash_panel is not None and self._trash_panel.isVisible():
            self._position_trash_panel()
        if self._history_panel is not None and self._history_panel.isVisible():
            self._position_history_panel()
        if (
            self._history_settings_panel is not None
            and self._history_settings_panel.isVisible()
        ):
            self._position_history_settings_panel()
        if self._settings_window is not None and self._settings_window.isVisible():
            self._position_settings_window()
        if (
            self._presentation_panel is not None
            and self._presentation_panel.isVisible()
        ):
            self._position_presentation_panel()
        if self._pacing_bar is not None and self._pacing_bar.isVisible():
            self._position_pacing_bar()
        if (
            self._presentation_toolbar is not None
            and self._presentation_toolbar.isVisible()
        ):
            self._position_presentation_toolbar()
        if (
            self._presentation_minimap is not None
            and self._presentation_minimap.isVisible()
        ):
            self._position_presentation_minimap()
        self._position_prompts()
        if self._rehearsal_readout is not None and self._rehearsal_readout.isVisible():
            self._rehearsal_readout.pin()
        # Not a viewport child but anchored to one: the equation \command
        # popup is a top-level glass window pinned to a scene position.
        text_item = self._scene.active_text_item()
        if text_item is not None:
            text_item.reanchor_math_suggestions()

    def _make_tool_page(self, widget: QWidget, title: str) -> QWidget:
        """Wrap an embedded tool in a page with a floating 'back to notes' island."""
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        header = ToolHeader(title)
        header.back.clicked.connect(self._show_canvas)
        header.set_island_theme(
            QColor(self._palette.get("toolbar", "#262624")), self._theme_is_dark
        )
        self._tool_headers.append(header)
        lay.addWidget(header)
        lay.addWidget(widget, 1)
        return page

    def _show_canvas(self) -> None:
        page = self._scene.current_page
        self._center_stack.setCurrentWidget(
            self._canvas_split if page is not None else self._empty_state
        )
        # Every panel opens through here, which is where a panel left on the
        # other half's viewport catches up — see _reseat_overlays.
        self._reseat_overlays(closed=True)

    def _dismiss_settings(self) -> None:
        """Take the whole settings surface away — the menu and the window.

        Every caller is another surface opening (a panel, a tool page, a tour)
        or the app closing, and none of them wants a settings card left over
        behind it.
        """
        self._hide_settings_popup()
        if self._settings_window is not None and self._settings_window.is_open():
            self._settings_window.close_animated()

    def _hide_settings_popup(self) -> None:
        if self._settings_popup is not None:
            self._settings_popup.hide()

    def _open_graph_view(self) -> None:
        self._dismiss_settings()
        if self._graph_window is None:
            from ..ui.graph_view import GraphWindow

            self._graph_window = GraphWindow()
            self._graph_window.request_navigation.connect(
                self._on_graph_navigation_requested
            )
            self._graph_view_page = self._make_tool_page(
                self._graph_window, "Notebook Graph"
            )
            self._center_stack.addWidget(self._graph_view_page)

        self._graph_window.set_theme(self._theme_is_dark, self._palette)
        self._graph_window.build_graph(self._notebook)
        self._center_stack.setCurrentWidget(self._graph_view_page)

    def _on_graph_navigation_requested(self, section_uid: str, page_uid: str) -> None:
        self._sidebar.select_page(section_uid, page_uid)
        self._show_canvas()

    def _open_graph_plotter(self) -> None:
        self._dismiss_settings()
        if self._graph_plotter is None:
            from ..ui.graph_plotter import GraphPlotterWindow

            self._graph_plotter = GraphPlotterWindow()
            self._graph_plotter.setMinimumSize(0, 0)  # don't constrain the main window
            self._graph_plotter.insert_image_requested.connect(
                self._on_plot_insert_requested
            )
            self._plotter_page = self._make_tool_page(
                self._graph_plotter, "Graph Plotter"
            )
            self._center_stack.addWidget(self._plotter_page)

        self._graph_plotter.set_theme(self._theme_is_dark, self._palette)
        self._center_stack.setCurrentWidget(self._plotter_page)

    def _on_plot_insert_requested(self, path: str) -> None:
        import os

        target = self._pick_insert_target_page()
        if target is None:
            try:
                os.unlink(path)
            except OSError:
                pass
            return
        try:
            self._sidebar.select_page(*target)
            if self._scene.current_page is None:
                glass_info(self, "Insert Plot", "Could not open the selected page.")
                return
            self._insert_media_file("image", path)
            self._show_canvas()
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def _pick_insert_target_page(self) -> tuple[str, str] | None:
        """Ask which page to insert into. Graph/plotter windows aren't pages,
        so they never appear as targets."""
        entries: list[tuple[str, str, str]] = []  # label, section_uid, page_uid
        for section in self._notebook.sections:
            for page in section.pages:
                entries.append((f"{section.title} / {page.title}", section.uid, page.uid))

        if not entries:
            glass_info(
                self, "Insert Plot", "Create a page first to insert the plot into."
            )
            return None

        current = self._scene.current_page
        default_index = 0
        if current is not None:
            location = self._find_page_location(current.uid)
            if location is not None:
                for index, entry in enumerate(entries):
                    if (entry[1], entry[2]) == location:
                        default_index = index
                        break

        return glass_choose(
            self,
            "Insert Plot",
            "Insert into page:",
            [
                (label, (section_uid, page_uid))
                for label, section_uid, page_uid in entries
            ],
            default=default_index,
        )

    def _on_navigation_requested(self, nav_type: str, target: str) -> None:
        """Handle navigation requests from the canvas (links/tags/urls)."""
        if nav_type == "url":
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices

            QDesktopServices.openUrl(QUrl(target))
            return
        if nav_type == "page_uid":
            location = self._find_page_location(target)
            if location is not None:
                self._sidebar.select_page(*location)
            return
        if nav_type == "section_uid":
            section = self._find_section(target)
            if section is not None and section.pages:
                self._sidebar.select_page(section.uid, section.pages[0].uid)
            elif section is not None:
                self._sidebar.select_section(section.uid)
            return
        if nav_type == "page":
            # Find page by title
            for section in self._notebook.sections:
                for page in section.pages:
                    if page.title.strip() == target.strip():
                        self._sidebar.select_page(section.uid, page.uid)
                        return
            # If not found, maybe show a "Create Page?" message or just ignore
        elif nav_type == "tag":
            # For tags, we might eventually filter the sidebar or open the graph view
            # For now, let's just open the graph view (if not open) and highlight? 
            # Or just ignore for now as filtering isn't implemented.
            self._open_graph_view()

    # ── Connections row (tag/link chips under the page title) ────────
    def _resolve_connection_title(self, kind: str, uid: str) -> str:
        """Title for a linked page/section, or "" once the target is gone."""
        if kind == "section":
            section = self._find_section(uid)
            return section.title if section is not None else ""
        for section in self._notebook.sections:
            for page in section.pages:
                if page.uid == uid:
                    return page.title
        return ""

    def _connection_candidates(self) -> list[Candidate]:
        current = self._scene.current_page
        current_uid = current.uid if current is not None else None
        candidates: list[Candidate] = []
        tags: set[str] = set()
        for section in self._notebook.sections:
            if getattr(section, "hidden", False):
                continue  # daily notes aren't a place you link to on purpose
            count = len(section.pages)
            candidates.append(
                Candidate(
                    "section",
                    section.uid,
                    section.title,
                    f"{count} page{'s' if count != 1 else ''}",
                )
            )
            for page in section.pages:
                if page.uid != current_uid:  # a page linking to itself is noise
                    candidates.append(
                        Candidate("page", page.uid, page.title, section.title)
                    )
                tags.update(tag for tag in page.tags if tag)
        candidates.extend(
            Candidate("tag", tag, f"#{tag}", "tag") for tag in sorted(tags)
        )
        return candidates

    def _open_connections_picker(self, scene_pos) -> None:
        page = self._scene.current_page
        if page is None:
            return
        popup = self._connections_popup
        if popup is None:
            popup = ConnectionsPopup(self)
            popup.chosen.connect(self._scene.add_page_connection)
            self._connections_popup = popup
        popup.set_theme(self._theme_is_dark, self._palette)

        taken = {("tag", tag) for tag in page.tags}
        taken |= {(link.kind, link.uid) for link in page.links}
        anchor = self._view.viewport().mapToGlobal(self._view.mapFromScene(scene_pos))
        popup.open_at(anchor, self._connection_candidates(), taken)

    def _get_title_suggestions(self, prefix: str) -> list[str]:
        """Return list of page titles starting with or containing prefix."""
        prefix = prefix.lower()
        titles = []
        for section in self._notebook.sections:
            for page in section.pages:
                if prefix in page.title.lower():
                    titles.append(page.title)
        # Sort by relevance (starts with first, then contains)
        titles.sort(key=lambda t: (not t.lower().startswith(prefix), t))
        return titles[:10]

    # ── Command palette (Ctrl+K) ─────────────────────────────────────
    def _palette_extras(self) -> dict[str, tuple[str, str, Callable[[], None]]]:
        """The things worth reaching by name that have no shortcut of their own.

        Kept small on purpose: everything in the shortcut registry is already
        in the palette, so this is only for doors that are otherwise behind a
        menu — id → (label, the dim right-hand note, what it does).
        """
        return {
            "shortcuts": ("Keyboard shortcuts", "Settings", self._open_shortcuts_dialog),
            "trash": ("Trash", "Notebook", self._open_trash_panel),
            "history": ("Page history", "Notebook", self._open_current_page_history),
            "snapshot": ("Snapshot the notebook now", "Notebook", self._on_snapshot_now),
            "publish": ("Publish to the web", "Notebook", self._publish_to_web),
            "export_copy": ("Export a copy of the notebook", "Notebook", self._export_workspace_copy),
            "import": ("Import notes from another app", "Notebook", self._on_import_notes),
            "year_in_ink": ("Your year in ink", "Notebook", self._open_year_in_ink),
            "tour": ("Take the guided tour", "Help", lambda: self.start_tour_chapter("core")),
        }

    def _open_current_page_history(self) -> None:
        page = self._scene.current_page
        location = self._find_page_location(page.uid) if page is not None else None
        if location is not None:
            self._open_history_panel(*location)

    def _palette_commands(self) -> list[Command]:
        """Everything the palette can offer, in the order the registry spells it.

        That order is what an empty field shows, family by family — the palette
        groups them out of this list, so a row filed under a family it does not
        sit next to here still lands with its own kind.

        Things to do, and nothing else: no pages. The sidebar and Ctrl+F are
        both better at finding one, and in a notebook of any size the pages
        outnumber the commands badly enough to bury them.
        """
        from ..ui.settings_window import CATEGORIES

        commands: list[Command] = []
        for definition in self._shortcuts.definitions():
            if definition.id == "command_palette":
                continue  # you are looking at it
            if not self._shortcuts.is_available(definition.id):
                continue  # the feature it belongs to is switched off
            commands.append(
                Command(
                    "command",
                    definition.id,
                    definition.label,
                    key_note(self._shortcuts.binding(definition.id)),
                    (definition.category,),
                    definition.id,
                    definition.category,
                )
            )

        commands += [
            Command("action", uid, label, note, (), uid, note)
            for uid, (label, note, _run) in self._palette_extras().items()
        ]
        commands += [
            Command(
                "settings",
                uid,
                f"Settings: {label}",
                "settings",
                ("preferences",),
                uid,
                "settings",
            )
            for uid, label in CATEGORIES
        ]
        return commands

    def _open_command_palette(self) -> None:
        if self._scene.is_text_editing_active():
            self._scene.finalize_active_text_item()
        self._dismiss_settings()
        if self._command_palette is None:
            self._command_palette = CommandPalette(self)
            self._command_palette.chosen.connect(self._on_palette_chosen)
        self._command_palette.set_theme(self._theme_is_dark, self._palette)
        self._command_palette.open_over(self, self._palette_commands())

    def _on_palette_chosen(self, kind: str, value: str) -> None:
        if kind == "settings":
            self._open_settings_window(value)
            return
        if kind == "action":
            entry = self._palette_extras().get(value)
            if entry is not None:
                entry[2]()
            return
        if kind == "command":
            self._shortcuts.trigger(value)

    # ── Notebook search (Ctrl+F) ─────────────────────────────────────
    def _open_search(self) -> None:
        self._dismiss_settings()
        self._show_canvas()
        already_open = self._search_panel.is_open()
        self._search_panel.set_theme(self._theme_is_dark, self._palette)
        self._search_panel.open_animated()
        self._position_search_panel()
        if not already_open:
            self._search_panel.play_open()
            # Watch every press in the app so a click anywhere else dismisses us.
            QApplication.instance().installEventFilter(self)
        self._search_panel.focus_input()
        self._on_search_query(self._search_panel.query())

    def _position_search_panel(self) -> None:
        view_w = self._view.viewport().width()
        x = max(12, (view_w - self._search_panel.CARD_W) // 2)
        self._search_panel.move_card(x, 14)
        self._refresh_overlay_backdrop(self._search_panel)

    def _refresh_overlay_backdrop(self, panel) -> None:
        """Snapshot the canvas behind an overlay panel (find, shortcuts), blur
        it, hand it over so the panel reads as frosted glass."""
        if not panel.isVisible():
            return
        if is_plain():  # a flat panel never shows the canvas through itself
            panel.set_backdrop(None)
            return
        # The card, not the widget: the panel keeps slack around it for its shadow.
        geo = panel.card_geometry()  # viewport coords — the panel is a viewport child
        if geo.width() <= 0 or geo.height() <= 0:
            return
        dpr = panel.devicePixelRatioF()
        snap = QPixmap(round(geo.width() * dpr), round(geo.height() * dpr))
        snap.setDevicePixelRatio(dpr)
        snap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(snap)
        # render() draws the scene + grid only, never the panel widget itself.
        self._view.render(
            painter,
            QRectF(0, 0, geo.width(), geo.height()),
            geo,
            Qt.AspectRatioMode.IgnoreAspectRatio,
        )
        painter.end()
        panel.set_backdrop(blur_pixmap(snap, radius=22.0))

    def _on_restyle_settled(self) -> None:
        self._refresh_open_overlay_backdrops()
        # The tool cursor is drawn from theme-dependent ink, and nothing pushes
        # it while the pointer sits on the settings popup that triggered this.
        self._view.refresh_cursor()

    def _refresh_open_overlay_backdrops(self) -> None:
        """Re-blur the canvas under every open glass panel.

        Each one holds a snapshot of the canvas rather than reading it live, so
        after a theme change they keep showing the outgoing palette through
        their glass until something reopens them.
        """
        for panel in (
            self._search_panel,
            self._shortcuts_panel,
            self._trash_panel,
            self._history_panel,
            self._history_settings_panel,
            self._settings_window,
            self._presentation_panel,
            self._presentation_minimap,
            self._save_panel,
            self._rehearsal_panel,
        ):
            if panel is not None:
                self._refresh_overlay_backdrop(panel)

    def _on_search_query(self, query: str) -> None:
        if not self._search_panel.isVisible():
            return
        if not query or self._notebook is None:
            self._search_panel.set_results([])
            self._position_search_panel()
            return
        # Reflect live edits and pull in any lazily-stored pages before scanning.
        self._scene.sync_text_items_to_model()
        for section in self._notebook.sections:
            for page in section.pages:
                if not page.is_loaded and self.current_workspace_path:
                    page.load_content(self.current_workspace_path)
        self._search_panel.set_results(
            search_notebook(self._notebook.sections, query, ink=self._ink_lookup())
        )
        self._position_search_panel()

    def _on_search_activated(
        self, section_uid: str, page_uid: str, text_box_uid: str, ink_rect
    ) -> None:
        query = self._search_panel.query()
        self._close_search()
        self._sidebar.select_page(section_uid, page_uid)
        self._show_canvas()
        # Defer so the new page's items exist and are laid out.
        if text_box_uid and query:
            QTimer.singleShot(0, lambda: self._focus_search_match(text_box_uid, query))
        elif ink_rect:
            rect = QRectF(*(float(v) for v in ink_rect))
            QTimer.singleShot(0, lambda: self._focus_ink_match(rect))

    def _focus_ink_match(self, rect: QRectF) -> None:
        """Scroll to recognised handwriting and flash where it sits.

        There is no item to ask, the way a text box can be asked for the
        rectangle of a run: what the index holds is a rectangle in page
        coordinates and nothing else. So the flash is painted by the scene
        rather than by an item — which is also where every other transient
        overlay in this app is drawn.
        """
        self._view.ensureVisible(rect, 90, 90)
        self._scene.flash_region(rect)

    def _focus_search_match(self, text_box_uid: str, query: str) -> None:
        from ..core.text_box_item import TextBoxItem

        needle = query.lower()
        for item in self._scene.items():
            if isinstance(item, TextBoxItem) and item.text_box.uid == text_box_uid:
                start = item.toPlainText().lower().find(needle)
                rect = (
                    item.search_match_rect(start, len(needle)) if start != -1 else None
                )
                if rect is not None:
                    self._view.ensureVisible(item.mapRectToScene(rect), 90, 90)
                    item.flash_search_match(start, len(needle))
                else:
                    self._view.ensureVisible(item, 80, 80)
                return

    def _close_search(self) -> None:
        """Start the exit animation; `_on_search_closed` finishes the job."""
        if self._search_panel.is_open():
            self._search_panel.close_animated()

    def _on_search_closed(self) -> None:
        self._release_overlay_filter()
        self._return_focus_to_canvas()

    def _open_overlays(self) -> list:
        """The floating glass overlays currently open to an outside click.

        Deliberately excludes the presentation panel (clicking the canvas is
        how you draw a frame) and the in-run toolbar (clicking the canvas is
        how you annotate). The minimap and the save prompt belong here: for
        both, dismissing is the safe reading of a click elsewhere, and the
        press must be swallowed so it doesn't land on the page as a stroke.
        """
        return [
            panel
            for panel in (
                self._search_panel,
                self._shortcuts_panel,
                self._trash_panel,
                self._history_panel,
                self._history_settings_panel,
                self._settings_window,
                self._presentation_minimap,
                self._save_panel,
                self._rehearsal_panel,
            )
            if panel is not None and panel.is_open()
        ]

    def _release_overlay_filter(self) -> None:
        """Drop the app-wide press watcher once no overlay needs it."""
        if not self._open_overlays():
            QApplication.instance().removeEventFilter(self)

    def _return_focus_to_canvas(self) -> None:
        """Hand the keyboard back to the canvas — unless an overlay took it.

        A panel closing is very often another one opening over it, and the
        close animation lands a few hundred ms after the new panel is up. Doing
        this unconditionally took the keyboard straight back off the arrival,
        which is why Esc needed a click, or a wait for the fade, before it
        worked.

        The question has to be *which* widget holds it, not whether that widget
        is on screen: hiding the focused panel makes Qt park the keyboard on
        the next thing in the chain — a toolbar button — and that is visible
        too, so "leave anything visible alone" would never restore the canvas.
        """
        focused = QApplication.focusWidget()
        if focused is not None:
            for panel in self._open_overlays():
                if panel is focused or panel.isAncestorOf(focused):
                    return
        self._view.setFocus()

    def eventFilter(self, obj, event) -> bool:
        etype = event.type()
        if obj is self._view.viewport() and etype == QtEvent.Type.Resize:
            self._position_overlays()
        # Pressing in a pane is what makes it the one everything else means.
        # Here rather than on focus, and before the view sees the press, so the
        # tool, the undo stack and the page menus are already the right pane's
        # by the time the press becomes a stroke.
        if self._is_split() and etype in (
            QtEvent.Type.MouseButtonPress,
            QtEvent.Type.TabletPress,
            # A pinch never arrives as a press, and zooming a half you are not
            # in left the toolbar reading the other one's magnification.
            QtEvent.Type.TouchBegin,
        ):
            for index, pane in enumerate(self._panes):
                if obj is pane.view or obj is pane.view.viewport():
                    self._set_active_pane(index)
                    break
        # App-wide while an overlay is open: a press outside all of them
        # dismisses them. Swallow that press so it doesn't also land on the
        # canvas as a stroke.
        elif etype in (
            QtEvent.Type.MouseButtonPress,
            QtEvent.Type.TabletPress,
        ):
            app = QApplication.instance()
            if app is not None and (
                app.activePopupWidget() is not None
                or app.activeModalWidget() is not None
            ):
                # A press in a panel's own dropdown or colour picker lands
                # outside its card, which is not the user pointing elsewhere.
                return super().eventFilter(obj, event)
            open_panels = self._open_overlays()
            where = getattr(event, "globalPosition", None)
            if open_panels and where is not None:
                pos = where().toPoint()
                if not any(panel.contains_global(pos) for panel in open_panels):
                    for panel in open_panels:
                        panel.close_animated()
                    return True
        return super().eventFilter(obj, event)

    # ── Presentation ─────────────────────────────────────────────────
    def _on_page_loaded(self, pane: CanvasPane | None = None) -> None:
        """The scene cleared its items — rebuild anything we put there.

        Only for the primary pane: the presentation controller was handed that
        view and that scene when the window was built, and a page arriving in
        the split half is not its business.
        """
        if pane is not None and pane is not self._panes[0]:
            return
        self._presentation.reload()
        self._refresh_presentation_panel()
        # Don't yank the user out of an embedded tool page (plotter, graph).
        # The canvas is the *splitter*, not the view: reading `self._view` here
        # named a widget the stack has never held since the split landed, so a
        # page closing while the canvas was up never reached the empty state.
        if self._center_stack.currentWidget() in (
            self._canvas_split,
            self._empty_state,
        ):
            self._show_canvas()

    def _toggle_presentation_panel(self) -> None:
        if self._presentation.is_presenting():
            return
        if self._presentation_panel is not None and self._presentation_panel.is_open():
            self._presentation_panel.close_animated()
            return
        self._open_presentation_panel()

    def _open_presentation_panel(self) -> None:
        self._set_split(False)  # frames are drawn on the pane the run uses
        self._dismiss_settings()
        self._show_canvas()
        if self._presentation_panel is None:
            panel = PresentationPanel(self._view.viewport())
            panel.hide()
            panel.closed.connect(self._on_presentation_panel_closed)
            panel.present_requested.connect(
                lambda: self._start_presentation(from_here=False)
            )
            panel.rehearse_requested.connect(
                lambda: self._start_presentation(from_here=False, rehearse=True)
            )
            panel.frame_selected.connect(self._presentation.select_frame)
            panel.auto_frame_requested.connect(self._on_auto_frame_requested)
            panel.frame_activated.connect(self._on_frame_activated)
            panel.delete_requested.connect(self._presentation.delete_frame)
            panel.duplicate_requested.connect(self._on_duplicate_requested)
            panel.reorder_requested.connect(self._presentation.move_frame)
            panel.title_edited.connect(self._presentation.set_frame_title)
            panel.reveal_toggled.connect(self._presentation.set_frame_reveal)
            panel.total_minutes_edited.connect(self._on_total_minutes_edited)
            panel.duration_edited.connect(self._presentation.set_frame_duration)
            self._presentation_panel = panel

        panel = self._presentation_panel
        already_open = panel.is_open()
        panel.set_theme(self._theme_is_dark, self._palette)
        self._presentation.set_theme(
            self._theme_is_dark, self._palette["checked_border"]
        )
        self._presentation.begin_authoring()
        # Shown before it is filled: _refresh_presentation_panel skips a panel
        # that is not visible, so filling it first left the filmstrip — and the
        # frame-the-deck offer with it — empty until the next edit.
        panel.open_animated()
        self._refresh_presentation_panel()
        self._position_presentation_panel()
        if not already_open:
            panel.play_open()

    def _position_presentation_panel(self) -> None:
        panel = self._presentation_panel
        if panel is None or not panel.isVisible():
            return
        viewport = self._view.viewport()
        # Right edge: the canvas is the working surface here, so the panel stays
        # out of the middle where frames get drawn.
        x = max(12, viewport.width() - panel.CARD_W - 14)
        y = max(12, (viewport.height() - panel.height()) // 2)
        panel.move_card(x, y)
        self._refresh_overlay_backdrop(panel)

    def _refresh_presentation_panel(self) -> None:
        panel = self._presentation_panel
        if panel is None or not panel.isVisible():
            return
        selected = self._presentation.selected_frame()
        page = self._scene.current_page
        deck = self._presentation.deck_offer()
        panel.set_frames(
            self._presentation.frames(),
            selected.uid if selected is not None else None,
            page.presentation_minutes if page is not None else 0.0,
            f"Frame each {deck.noun}  ·  {len(deck.rects)}" if deck else "",
        )
        self._position_presentation_panel()

    def _on_total_minutes_edited(self, minutes: float) -> None:
        page = self._scene.current_page
        if page is None or page.presentation_minutes == minutes:
            return
        page.presentation_minutes = minutes
        self._mark_dirty()
        # Every frame's auto share just moved; the editor shows one of them.
        self._refresh_presentation_panel()

    def _on_frames_changed(self) -> None:
        self._mark_dirty()
        self._refresh_presentation_panel()

    def _on_auto_frame_requested(self) -> None:
        """Make the page's own repeat — its PDF cards or its sheets — the deck."""
        if self._presentation.frame_deck() == 0:
            return
        self._presentation.select_frame(self._presentation.frames()[0])

    def _on_duplicate_requested(self, uid: str) -> None:
        """Reuse a frame's exact size for the next slide, and go to it.

        Flying there is what makes repeated clicks a layout tool: the copy is
        the selection, so the next one lands beside *it*, and you watch the row
        being laid out rather than filling the filmstrip with frames you would
        then have to hunt down on the canvas.
        """
        copy = self._presentation.duplicate_frame(uid)
        if copy is not None:
            self._presentation.reveal_frame(copy)

    def _on_frame_selected(self, frame) -> None:
        if self._presentation_panel is not None:
            self._presentation_panel.select_frame(frame)

    def _on_frame_activated(self, uid: str) -> None:
        frame = next(
            (f for f in self._presentation.frames() if f.uid == uid), None
        )
        if frame is not None:
            self._presentation.reveal_frame(frame)

    def _on_presentation_panel_closed(self) -> None:
        self._presentation.end_authoring()
        self._apply_tool()  # back to whatever the toolbar says
        self._return_focus_to_canvas()

    def _start_presentation(self, *, from_here: bool, rehearse: bool = False) -> None:
        # Presenting takes the whole screen, and the controller was handed the
        # first pane's view and scene when the window was built. Fold back to
        # one canvas rather than teach it about two.
        self._set_split(False)
        if self._presentation.is_presenting():
            return
        if not self._presentation.can_present():
            self._open_presentation_panel()
            return
        if self._presentation_panel is not None and self._presentation_panel.is_open():
            self._presentation_panel.close_animated()
        self._show_canvas()
        if from_here:
            self._presentation.start_here()
        else:
            self._presentation.start(0, rehearse=rehearse)

    def _on_presentation_started(self) -> None:
        # The render buffer is no longer stood down for the whole talk: the
        # controller now holds that only while the spotlight dim or an ink
        # replay is actually animating (PresentationController._sync_render_
        # bypass), which is what a laser sweep over a still frame needed.
        # Strip the chrome down to bare canvas: fullscreen hides the sidebar,
        # and the toolbar's floating dock has no place in a presentation.
        self._pre_presentation_fullscreen = self._is_fullscreen
        if not self._is_fullscreen:
            self._enter_fullscreen()
        self._toolbar.hide()
        # Fullscreen keeps the sidebar's hover strip for navigation; a talk has
        # its own deck controls and wants nothing on the edge.
        self._set_sidebar_visible(False, persist=False)
        self._hover_strip.setVisible(False)
        # Open with the laser: a talk starts by pointing, not by writing, and
        # the pen is one flick at the bottom edge away.
        self._presentation_tool_type = ToolType.LASER
        self._apply_presentation_tool()

        # Autosave doesn't know a talk is running, and would happily write the
        # annotations to disk before the exit prompt asks whether to keep them.
        self._autosave_timer.stop()

        toolbar = self._ensure_presentation_toolbar()
        toolbar.set_active_tool(self._presentation_tool_type)
        toolbar.set_pen_width(self._pen_width)
        toolbar.set_pen_color(self._pen_color)
        toolbar.set_text_size(self._text_point_size)
        toolbar.begin()

        page = self._scene.current_page
        minutes = page.presentation_minutes if page is not None else 0.0
        clock = self._presentation.rehearsal()
        if clock is not None:
            if self._rehearsal_readout is None:
                self._rehearsal_readout = RehearsalReadout(self._view.viewport())
                self._apply_presentation_theme()
            self._rehearsal_readout.start(clock, self._presentation.frames(), minutes)
        elif minutes > 0:
            bar = self._ensure_pacing_bar()
            if bar.start(self._presentation.frames(), minutes):
                self._position_pacing_bar()
        self._view.setFocus()

    def _on_presentation_stopped(self) -> None:
        # Paired with nothing here any more, but a talk stopped mid-animation
        # leaves the controller's hold behind — this is where it is dropped.
        self._view.end_render_bypass("presentation")
        if self._presentation_toolbar is not None:
            self._presentation_toolbar.end()
        if self._pacing_bar is not None:
            self._pacing_bar.stop()
        if self._rehearsal_readout is not None:
            self._rehearsal_readout.stop()
        if self._presentation_minimap is not None:
            # hide(), not close_animated(): the run is already over, so there is
            # nothing to animate away from. Drop the app-wide press filter by
            # hand, since skipping the close animation skips `closed` too.
            self._presentation_minimap.hide()
            self._release_overlay_filter()
        if self._autosave_interval_ms > 0:
            self._autosave_timer.start(self._autosave_interval_ms)

        self._toolbar.show()
        if not self._pre_presentation_fullscreen:
            self._exit_fullscreen()
        else:
            self._hover_strip.setVisible(True)
            self._reposition_dock()
        # The in-run pen options write to the shared _pen_width/_pen_color, so
        # the docked slider and swatch have to be re-read from them or they
        # would show stale ones.
        self._sync_toolbar_for_tool(self._current_tool_type)
        self._apply_tool()
        self._view.setFocus()

    def _on_presentation_index(self, index: int) -> None:
        if self._pacing_bar is not None and self._pacing_bar.is_running():
            self._pacing_bar.set_index(index)
        if self._presentation_minimap is not None:
            self._presentation_minimap.set_current(index)

    def _on_flight_finished(self) -> None:
        # The deck can be walked with the arrows while the minimap is up, and
        # its glass is a snapshot of the canvas taken when it opened — so every
        # arrival leaves it showing the slide we just left. Re-shot here rather
        # than per frame: this is one render + blur of the card's area, and
        # sixty of them a second is not a thing to do behind a moving canvas.
        # (Walking the deck from here is a cut, so "arrival" is the keypress.)
        if self._presentation_minimap is not None and self._presentation_minimap.is_open():
            self._refresh_overlay_backdrop(self._presentation_minimap)

    # ── presentation toolbar ─────────────────────────────────────────
    def _ensure_presentation_toolbar(self) -> PresentationToolbar:
        if self._presentation_toolbar is None:
            bar = PresentationToolbar(self._view, self._view.viewport())
            bar.tool_changed.connect(self._on_presentation_tool_changed)
            bar.width_changed.connect(self._on_presentation_width_changed)
            bar.color_changed.connect(self._on_presentation_color_changed)
            bar.text_size_changed.connect(self._on_presentation_text_size_changed)
            bar.geometry_changed.connect(self._position_presentation_toolbar)
            self._presentation_toolbar = bar
            self._apply_presentation_theme()
        return self._presentation_toolbar

    def _position_presentation_toolbar(self) -> None:
        bar = self._presentation_toolbar
        if bar is None or not bar.isVisible():
            return
        viewport = self._view.viewport()
        card = bar.card_rect()
        x = max(0, (viewport.width() - card.width()) // 2)
        y = max(0, viewport.height() - card.height())
        bar.move_card(x, y)

    def _on_presentation_tool_changed(self, ttype: ToolType) -> None:
        self._presentation_tool_type = ttype
        self._apply_presentation_tool()

    def _on_presentation_width_changed(self, width: float) -> None:
        self._pen_width = width
        if self._presentation_tool_type == ToolType.PEN:
            self._apply_presentation_tool()

    def _on_presentation_color_changed(self, color: str) -> None:
        # Session-only, like the in-run width: the talk's ink carries back to
        # the docked toolbar on the way out, but a colour reached for because
        # one slide's diagram was red is not a preference worth persisting.
        self._pen_color = color
        self._pen_color_auto = False
        if self._presentation_tool_type == ToolType.PEN:
            self._apply_presentation_tool()

    def _on_presentation_text_size_changed(self, size: int) -> None:
        self._on_text_size_changed(int(size))

    # ── pacing bar ───────────────────────────────────────────────────
    def _ensure_pacing_bar(self) -> PacingBar:
        if self._pacing_bar is None:
            self._pacing_bar = PacingBar(self._view.viewport())
            self._apply_presentation_theme()
        return self._pacing_bar

    def _position_pacing_bar(self) -> None:
        bar = self._pacing_bar
        if bar is None or not bar.isVisible():
            return
        viewport = self._view.viewport()
        bar.setFixedWidth(viewport.width())
        bar.move(0, 0)

    # ── minimap ──────────────────────────────────────────────────────
    def _ensure_minimap(self) -> PresentationMinimap:
        if self._presentation_minimap is None:
            minimap = PresentationMinimap(
                self._view, self._scene, self._view.viewport()
            )
            minimap.frame_chosen.connect(self._on_minimap_chosen)
            minimap.closed.connect(self._on_minimap_closed)
            self._presentation_minimap = minimap
            self._apply_presentation_theme()
        return self._presentation_minimap

    def _toggle_minimap(self) -> None:
        if not self._presentation.is_presenting():
            return
        minimap = self._ensure_minimap()
        # isVisible(), not is_open(): a map still fading out is not "open", but
        # a second Escape during the fade must not be read as "open it again".
        if minimap.isVisible():
            minimap.close_animated()
            return
        # Land any replay first: a thumbnail is rendered from the live scene and
        # cached against a signature that a half-revealed frame doesn't change,
        # so one shot of it now would misrepresent that slide for the whole run.
        self._presentation.finish_replay()
        self._presentation.set_browsing(True)
        minimap.open_for(
            self._presentation.frames(), self._presentation.current_index()
        )
        self._position_presentation_minimap()
        self._refresh_overlay_backdrop(minimap)
        minimap.play_open()
        # Watch every press in the app so a click anywhere else dismisses us —
        # and, more to the point, doesn't land on the page as a stroke.
        QApplication.instance().installEventFilter(self)

    def _position_presentation_minimap(self) -> None:
        minimap = self._presentation_minimap
        if minimap is None or not minimap.isVisible():
            return
        viewport = self._view.viewport()
        x = max(0, (viewport.width() - minimap.card_rect().width()) // 2)
        y = max(0, (viewport.height() - minimap.card_rect().height()) // 2)
        minimap.move_card(x, y)

    def _on_minimap_closed(self) -> None:
        self._presentation.set_browsing(False)
        self._release_overlay_filter()
        self._return_focus_to_canvas()

    def _on_minimap_chosen(self, index: int) -> None:
        if self._presentation_minimap is not None:
            self._presentation_minimap.close_animated()
        # Before the goto, not on the `closed` that lands a fade later: this one
        # frame the room does see us fly to, so it gets the flight.
        self._presentation.set_browsing(False)
        self._presentation.goto(index)
        self._view.setFocus()

    # ── save-annotations prompt ──────────────────────────────────────
    def _on_annotations_made(self, by_frame: dict) -> None:
        # stop() emits this from inside an app-wide key filter and the window
        # is still tearing down fullscreen; defer so the card opens against the
        # chrome the user will actually be looking at.
        QTimer.singleShot(0, lambda: self._open_save_panel(by_frame))

    def _open_save_panel(self, by_frame: dict) -> None:
        if not by_frame:
            return
        if self._rehearsal_panel is not None and self._rehearsal_panel.isVisible():
            # One card at a time: the marks are asked about once the times are.
            self._pending_annotations = by_frame
            return
        if self._save_panel is None:
            panel = PresentationSavePanel(self._view.viewport())
            panel.discard_requested.connect(self._on_annotations_discarded)
            panel.keep_requested.connect(self._on_annotations_kept)
            panel.closed.connect(self._on_save_panel_closed)
            self._save_panel = panel
            self._apply_presentation_theme()
        self._save_panel.open_for(by_frame, self._presentation.frames())
        self._position_prompts()
        self._refresh_overlay_backdrop(self._save_panel)
        self._save_panel.play_open()
        # Dismissing by clicking away means "keep" — the marks are already in
        # the page. The filter also swallows that press, so answering the
        # prompt can't leave a stray stroke behind.
        QApplication.instance().installEventFilter(self)

    def _on_save_panel_closed(self) -> None:
        self._release_overlay_filter()
        self._return_focus_to_canvas()

    def _position_prompts(self) -> None:
        """The end-of-talk cards: the rehearsal's times and the kept marks."""
        viewport = self._view.viewport()
        for panel in (self._save_panel, self._rehearsal_panel):
            if panel is None or not panel.isVisible():
                continue
            x = max(0, (viewport.width() - panel.card_rect().width()) // 2)
            y = max(12, (viewport.height() - panel.card_rect().height()) // 3)
            panel.move_card(x, y)

    # ── rehearsal times ──────────────────────────────────────────────
    def _on_rehearsal_finished(self, seconds: list) -> None:
        # Deferred for the same reason as the annotations prompt, and queued
        # before it: stop() emits this first, so the times are asked first.
        QTimer.singleShot(0, lambda: self._open_rehearsal_panel(seconds))

    def _open_rehearsal_panel(self, seconds: list) -> None:
        if self._rehearsal_panel is None:
            panel = RehearsalPanel(self._view.viewport())
            panel.apply_requested.connect(self._on_rehearsal_applied)
            panel.closed.connect(self._on_rehearsal_panel_closed)
            self._rehearsal_panel = panel
            self._apply_presentation_theme()
        page = self._scene.current_page
        self._rehearsal_panel.open_for(
            seconds,
            self._presentation.frames(),
            page.presentation_minutes if page is not None else 0.0,
        )
        self._position_prompts()
        self._refresh_overlay_backdrop(self._rehearsal_panel)
        self._rehearsal_panel.play_open()
        # Clicking away is "Not now", and must not land on the page as ink.
        QApplication.instance().installEventFilter(self)

    def _on_rehearsal_panel_closed(self) -> None:
        self._release_overlay_filter()
        pending, self._pending_annotations = self._pending_annotations, None
        if pending:
            self._open_save_panel(pending)
        else:
            self._return_focus_to_canvas()

    def _on_rehearsal_applied(self, seconds: list) -> None:
        page = self._scene.current_page
        if page is None:
            return
        page.presentation_minutes = self._presentation.apply_rehearsal(seconds)
        self._mark_dirty()
        self._refresh_presentation_panel()

    def _on_annotations_kept(self) -> None:
        self._mark_dirty()
        self._view.setFocus()

    def _on_annotations_discarded(self, items: list) -> None:
        live = [item for item in items if item.scene() is self._scene]
        if live:
            self._scene.delete_selected_items(targets=live)
        self._mark_dirty()
        self._view.setFocus()

    def _apply_presentation_theme(self) -> None:
        dark = self._theme_is_dark
        palette = self._palette
        accent = palette.get("checked_border") or (
            "#d97757" if dark else "#c96442"
        )
        if self._presentation_toolbar is not None:
            self._presentation_toolbar.set_theme(dark, palette)
        if self._presentation_minimap is not None:
            self._presentation_minimap.set_theme(dark, palette)
        if self._save_panel is not None:
            self._save_panel.set_theme(dark, palette)
        if self._rehearsal_panel is not None:
            self._rehearsal_panel.set_theme(dark, palette)
        if self._rehearsal_readout is not None:
            self._rehearsal_readout.set_theme(dark, palette)
        if self._pacing_bar is not None:
            self._pacing_bar.set_theme(
                dark, accent, "#9a978d" if dark else "#8a8678"
            )

    def _on_sidebar_toggled(self) -> None:
        # A reveal in fullscreen is on loan for one errand, so it must not
        # become the arrangement the next windowed launch starts from.
        self._set_sidebar_visible(
            not self._sidebar.isVisible(), persist=not self._is_fullscreen
        )

    def _set_sidebar_visible(self, visible: bool, *, persist: bool = True) -> None:
        self._sidebar.setVisible(visible)
        self._hover_strip.set_sidebar_visible(visible)
        if persist:
            set_pref("sidebar_collapsed", not visible)
        if getattr(self, "_is_fullscreen", False):
            # The canvas just changed width under the floating dock; wait a tick
            # for the layout to settle before re-centring on it.
            QTimer.singleShot(0, self._reposition_dock)

    # ── Fullscreen / floating dock ───────────────────────────────────

    def _toggle_fullscreen(self) -> None:
        if self._is_fullscreen:
            self._exit_fullscreen()
        else:
            self._enter_fullscreen()

    def _enter_fullscreen(self) -> None:
        if self._is_fullscreen:
            return
        self._pre_fullscreen_sidebar_visible = self._sidebar.isVisible()
        # Remember where the window sat so exit can restore it exactly, and
        # bank it for the next launch too — quitting from fullscreen must not
        # cost the arrangement.
        self._save_window_geometry()
        self._is_fullscreen = True
        self._pre_fullscreen_maximized = self.isMaximized()
        if not self._pre_fullscreen_maximized:
            self._pre_fullscreen_geometry = self.geometry()

        # Hide the sidebar for the full canvas, but leave its hover strip on the
        # screen edge: it is the only way back to another page or section once
        # the chrome is gone, and 16px of edge costs nothing.
        self._sidebar.setVisible(False)
        self._hover_strip.set_sidebar_visible(False)

        # Lift the toolbar out of the top row so it floats over the canvas. It
        # already paints itself as an island, so nothing about its look changes
        # — only what sits behind it.
        self._root_layout.removeWidget(self._toolbar)
        self._toolbar.setParent(self._central)

        self.showFullScreen()
        self._toolbar.show()
        self._toolbar.raise_()
        self._toolbar.set_fullscreen_state(True)
        self._reposition_dock()

    def _exit_fullscreen(self) -> None:
        if not self._is_fullscreen:
            return
        self._is_fullscreen = False

        self._root_layout.insertWidget(0, self._toolbar)
        self._toolbar.set_fullscreen_state(False)

        self._sidebar.setVisible(self._pre_fullscreen_sidebar_visible)
        self._hover_strip.setVisible(True)
        self._hover_strip.set_sidebar_visible(self._pre_fullscreen_sidebar_visible)

        self._restore_windowed_geometry()

    def _restore_windowed_geometry(self) -> None:
        """Leave fullscreen back into the exact rect we came from.

        A plain showNormal() lets the window manager pick the restored size, and
        on Linux it routinely picks wrong. We drop the fullscreen state, then put
        our saved geometry back — synchronously, and once more on the next tick to
        override any late configure event the WM sends after the state change.
        """
        if self._pre_fullscreen_maximized:
            self.showMaximized()
            return

        self.showNormal()
        rect = self._pre_fullscreen_geometry
        if rect is None:
            return
        self.setGeometry(rect)
        QTimer.singleShot(0, lambda: self.setGeometry(rect))

    def _reposition_dock(self) -> None:
        if not getattr(self, "_is_fullscreen", False):
            return
        self._toolbar.adjustSize()
        hint = self._toolbar.sizeHint()
        # Centred over the canvas, not the window. With the sidebar summoned
        # the two are no longer the same, and a window-centred dock would lie
        # across the top of the very list that was opened to be used.
        area = self._center_stack.geometry()
        if area.width() <= 0:
            area = self._central.rect()
        # Never below the bar's own floor: past that the controls overlap
        # instead of collapsing, and overhanging the canvas is the lesser evil.
        width = max(
            min(hint.width(), area.width() - 32),
            self._toolbar.minimumSizeHint().width(),
        )
        x = area.x() + (area.width() - width) // 2
        # y=6 on top of the toolbar's own 10px shadow margin.
        self._toolbar.setGeometry(x, 6, width, hint.height())
        self._toolbar.raise_()

    def _cycle_page(self, forward: bool) -> None:
        if self._scene.is_text_editing_active():
            return
        self._sidebar.cycle_open_pages(forward)

    def _close_active_tab(self) -> None:
        if self._scene.is_text_editing_active():
            return
        self._sidebar.close_active_open_page()

    def _open_today_daily_page(self) -> None:
        if not self._daily_pages_enabled:
            self._daily_pages_enabled = True
        section = self._find_or_create_daily_section()
        today = date.today().isoformat()
        page = self._ensure_daily_page(section, today)
        self._sidebar.refresh()
        # The daily section is hidden from the sidebar, so load the page directly
        # rather than via the (absent) tree item.
        self._on_page_selected(section.uid, page.uid)

    # ── Session tabs / daily notes ───────────────────────────────────

    def _load_initial_selection(self) -> None:
        """Restore open tabs, then open the daily note or the last active page."""
        self._sidebar.restore_open_pages(self._load_persisted_open_pages())
        if self._daily_pages_enabled and self._maybe_open_daily_page():
            return
        if not self._select_session_or_first():
            self._scene.clear_active_page()
            self._sync_settings_window_from_state()

    def _select_session_or_first(self) -> bool:
        active = self._load_persisted_active_page()
        if active is not None:
            self._sidebar.select_page(*active)
            if self._scene.current_page is not None:
                return True
        open_pages = self._sidebar.open_pages_state()
        if open_pages:
            self._sidebar.select_page(*open_pages[0])
            if self._scene.current_page is not None:
                return True
        return self._sidebar.select_first_page()

    def _session_key(self, suffix: str) -> str | None:
        if not self.current_workspace_path:
            return None
        wp_hash = hashlib.md5(
            str(self.current_workspace_path).encode("utf-8")
        ).hexdigest()[:12]
        return f"session/{wp_hash}/{suffix}"

    def _persist_session(self) -> None:
        settings = QSettings("Penultimate", "NoteTaking")
        open_key = self._session_key("open_pages")
        if open_key is not None:
            tokens = [
                f"{section_uid}|{page_uid}"
                for section_uid, page_uid in self._sidebar.open_pages_state()
            ]
            settings.setValue(open_key, tokens)
        active_key = self._session_key("active_page")
        if active_key is not None:
            page = self._scene.current_page
            location = (
                self._find_page_location(page.uid) if page is not None else None
            )
            settings.setValue(
                active_key, f"{location[0]}|{location[1]}" if location else ""
            )
        seen_key = self._session_key("last_seen")
        if seen_key is not None:
            settings.setValue(seen_key, datetime.now().isoformat())

    def _session_is_fresh(self) -> bool:
        """True if this workspace was in use recently enough to keep its tabs."""
        seen_key = self._session_key("last_seen")
        if seen_key is None:
            return False
        raw = str(QSettings("Penultimate", "NoteTaking").value(seen_key, "") or "")
        try:
            last_seen = datetime.fromisoformat(raw)
        except ValueError:
            return False
        return datetime.now() - last_seen < _SESSION_MAX_IDLE

    def _session_tick(self) -> None:
        """A wall-clock jump means the machine slept — start the day fresh."""
        now = datetime.now()
        gap = now - self._session_seen_at
        self._session_seen_at = now
        if gap > _SESSION_MAX_IDLE:
            self._begin_new_session()

    def _begin_new_session(self) -> None:
        """Drop the previous session's tabs, keeping only where we are now."""
        page = self._scene.current_page
        location = (
            self._find_page_location(page.uid) if page is not None else None
        )
        self._sidebar.restore_open_pages([location] if location else [])
        self._persist_session()
        if self._daily_pages_enabled:
            self._maybe_open_daily_page()

    def _load_persisted_open_pages(self) -> list[tuple[str, str]]:
        open_key = self._session_key("open_pages")
        if open_key is None or not self._session_is_fresh():
            return []
        raw = QSettings("Penultimate", "NoteTaking").value(open_key, [])
        if isinstance(raw, str):
            raw = [raw] if raw else []
        result: list[tuple[str, str]] = []
        for token in raw or []:
            if "|" not in token:
                continue
            section_uid, page_uid = token.split("|", 1)
            if self._notebook.find_page(section_uid, page_uid) is not None:
                result.append((section_uid, page_uid))
        return result

    def _load_persisted_active_page(self) -> tuple[str, str] | None:
        active_key = self._session_key("active_page")
        if active_key is None:
            return None
        token = str(
            QSettings("Penultimate", "NoteTaking").value(active_key, "") or ""
        )
        if "|" not in token:
            return None
        section_uid, page_uid = token.split("|", 1)
        if self._notebook.find_page(section_uid, page_uid) is not None:
            return (section_uid, page_uid)
        return None

    def _maybe_open_daily_page(self) -> bool:
        """Open today's daily note on every startup. Returns True if shown."""
        today = date.today().isoformat()
        section = self._find_or_create_daily_section()
        page = self._ensure_daily_page(section, today)
        self._sidebar.refresh()
        self._on_page_selected(section.uid, page.uid)
        return self._scene.current_page is not None

    def _find_or_create_daily_section(self) -> Section:
        for section in self._notebook.sections:
            if section.title == "Daily":
                if not section.hidden:
                    # Migrate the legacy visible "Daily" section to storage-only.
                    section.hidden = True
                    if self.current_workspace_path:
                        save_workspace_metadata_checkpoint(
                            self.current_workspace_path, self._notebook
                        )
                return section
        section = Section(title="Daily", hidden=True)
        self._notebook.add_section(section)
        if self.current_workspace_path:
            save_workspace_metadata_checkpoint(
                self.current_workspace_path, self._notebook
            )
        return section

    def _ensure_daily_page(self, section: Section, today_iso: str) -> Page:
        for page in section.pages:
            if page.title == today_iso:
                if not page.is_loaded and self.current_workspace_path:
                    page.load_content(self.current_workspace_path)
                if self._migrate_daily_page(page, today_iso) and self.current_workspace_path:
                    save_page(self.current_workspace_path, section.title, page, section.uid)
                return page
        page = Page(title=today_iso, background=BackgroundStyle.DOT_GRID)
        page.text_boxes.append(self._daily_template_textbox(today_iso))
        self._notebook.add_page(page, section_uid=section.uid)
        if self.current_workspace_path:
            save_page(self.current_workspace_path, section.title, page, section.uid)
            save_workspace_metadata_checkpoint(
                self.current_workspace_path, self._notebook
            )
        return page

    def _migrate_daily_page(self, page: Page, today_iso: str) -> bool:
        """Bring an un-annotated daily page in line with the current template
        (blank-style background, heading-aligned text box). Returns True if the
        page changed and should be re-saved. Never touches annotated pages."""
        if page.strokes or page.media_items:
            return False
        changed = False
        old_html = page.text_boxes[0].html if page.text_boxes else ""
        if "Stundenplan" in (old_html or ""):
            page.text_boxes = [self._daily_template_textbox(today_iso)]
            changed = True
        if page.background == BackgroundStyle.LINED:
            page.background = BackgroundStyle.DOT_GRID
            changed = True
        # Re-align an unmoved template text box under the centred heading.
        if len(page.text_boxes) == 1:
            tb = page.text_boxes[0]
            at_old_origin = abs(tb.x - 60.0) < 6.0 and abs(tb.y - _DAILY_TEXTBOX_Y) < 6.0
            if at_old_origin and abs(tb.x - _DAILY_TEXTBOX_X) > 0.5:
                tb.x = _DAILY_TEXTBOX_X
                changed = True
        return changed

    def _daily_template_textbox(self, today_iso: str) -> TextBox:
        return TextBox(
            x=_DAILY_TEXTBOX_X, y=_DAILY_TEXTBOX_Y, width=660.0, height=720.0,
            auto_width=False,  # the template's width is deliberate
            html=self._daily_template_html(
                self._daily_schedule_start, self._daily_schedule_end
            ),
        )

    def _daily_template_html(self, start_hour: int = 8, end_hour: int = 18) -> str:
        slots = tuple(f"{h:02d}:00" for h in range(start_hour, end_hour + 1))
        schedule_rows = "".join(
            f"<tr>"
            f"<td style='color:#aaaaaa;padding:5px 18px 5px 0;"
            f"white-space:nowrap;font-size:90%'>{t}</td>"
            f"<td style='padding:5px 0;min-width:360px;"
            f"border-bottom:1px solid #e0ddd6'>&nbsp;</td>"
            f"</tr>"
            for t in slots
        )
        return (
            "<p style='margin:0 0 6px 0'><b>Priorities</b></p>"
            "<ol style='margin:0 0 20px 0;padding-left:20px'>"
            "<li>&nbsp;</li><li>&nbsp;</li><li>&nbsp;</li>"
            "</ol>"
            "<p style='margin:0 0 6px 0'><b>Schedule</b></p>"
            f"<table cellspacing='0' cellpadding='0'"
            f" style='border-collapse:collapse;margin-bottom:20px'>"
            f"{schedule_rows}</table>"
            "<p style='margin:0 0 6px 0'><b>To-do</b></p>"
            "<ul style='margin:0 0 20px 0;padding-left:20px'>"
            "<li>&nbsp;</li><li>&nbsp;</li>"
            "</ul>"
            "<p style='margin:0 0 6px 0'><b>Notes</b></p>"
            "<p style='margin:0'>&nbsp;</p>"
        )

    def _on_daily_pages_toggled(self, enabled: bool) -> None:
        self._daily_pages_enabled = bool(enabled)
        set_pref("daily_pages_enabled", self._daily_pages_enabled)
        if self._settings_window is not None:
            self._settings_window.set_daily_pages_enabled(self._daily_pages_enabled)

    def _on_voice_assistant_toggled(self, enabled: bool) -> None:
        """Switch the assistant on or off, now rather than at the next launch.

        Switching it off has to take away what is already on screen: an orb
        left open would still be holding the microphone, and its setup card
        would still be offering to download a model for a feature that is no
        longer there.
        """
        self._voice_enabled = bool(enabled)
        set_pref("experimental_voice", self._voice_enabled)
        self._shortcuts.set_available("voice_orb", self._voice_enabled)
        if self._voice_enabled:
            return
        self._hide_voice_setup()
        if self._voice_orb is not None and self._voice_orb.is_open():
            self._voice_orb.close_animated()  # abandons the capture with it

    # ── Handwriting search ───────────────────────────────────────────
    def _ensure_ink_indexer(self):
        """Build the background walker on first need, never before.

        Imported here rather than at the top of the module for the reason the
        voice orb is: it pulls in onnxruntime and numpy, and an install that
        never switches this on should not pay for either at launch.
        """
        if self._ink_indexer is None:
            from ..core.ink_indexer import InkIndexer

            indexer = InkIndexer(self)
            indexer.progress.connect(self._on_ink_progress)
            indexer.state_changed.connect(self._on_ink_state)
            indexer.page_indexed.connect(self._on_page_indexed)
            self._ink_indexer = indexer
        return self._ink_indexer

    def _ink_lookup(self):
        """The recognised-handwriting reader for the open workspace, if any."""
        if not (self._handwriting_enabled and self.current_workspace_path):
            return None
        path = str(self.current_workspace_path)
        if self._ink_reader is None or str(self._ink_reader.workspace_path) != path:
            from ..io import ink_index

            self._ink_reader = ink_index.reader(path)
        return self._ink_reader

    def _start_ink_indexing(self) -> None:
        if not self._handwriting_enabled or self._notebook is None:
            return
        indexer = self._ensure_ink_indexer()
        page = self._scene.current_page
        indexer.set_current_page(page.uid if page is not None else None)
        indexer.set_enabled(True)
        indexer.set_workspace(self._notebook, self.current_workspace_path)

    def _on_handwriting_search_toggled(self, enabled: bool) -> None:
        """Switch handwriting search on or off.

        Switching it off stops the pass and stands the copy shortcut down, but
        deliberately leaves ``.index/`` where it is: the work is expensive, the
        files are small, and somebody who switches it back on next week should
        not have to sit through the whole notebook again. "Read everything
        again" is the button that throws it away, and it says so.
        """
        self._handwriting_enabled = bool(enabled)
        set_pref("experimental_handwriting_search", self._handwriting_enabled)
        self._shortcuts.set_available("copy_ink_as_text", self._handwriting_enabled)
        if not self._handwriting_enabled:
            self._hide_handwriting_setup()
            if self._ink_indexer is not None:
                self._ink_indexer.set_enabled(False)
            self._ink_reader = None
            self._push_handwriting_state()
            return

        from ..core import handwriting

        handwriting.check_ready(self._on_handwriting_ready)
        self._start_ink_indexing()
        self._push_handwriting_state()

    def _on_handwriting_ready(self, payload) -> None:
        """The worker's answer about the packages and the model."""
        if not self._handwriting_enabled:
            return
        ready = bool(getattr(payload, "ready", False))
        installed = bool(getattr(payload, "installed", True))
        if ready:
            self._hide_handwriting_setup()
            self._start_ink_indexing()
            return
        self._show_handwriting_setup(
            int(getattr(payload, "download_bytes", 0) or 0), installed
        )

    def _show_handwriting_setup(self, size: int, installed: bool) -> None:
        card = self._handwriting_setup
        if card is None:
            from ..ui.handwriting_setup_card import HandwritingSetupCard

            card = HandwritingSetupCard(size, self)
            card.dismissed.connect(self._hide_handwriting_setup)
            card.ready.connect(self._on_handwriting_model_ready)
            self._handwriting_setup = card
        card.set_size(size)
        card.set_needs_install(not installed)
        card.set_theme(self._theme_is_dark, self._palette)
        card.show()
        card.raise_()
        self._position_handwriting_setup()
        card.play_in()

    def _position_handwriting_setup(self) -> None:
        card = self._handwriting_setup
        if card is None or not card.isVisible():
            return
        geometry = card.card_geometry()
        card.move_card(
            max(16, (self.width() - geometry.width()) // 2),
            max(16, self.height() - geometry.height() - 48),
        )

    def _hide_handwriting_setup(self) -> None:
        # Hiding is not cancelling: a download already running stays running on
        # the worker, exactly as the voice card's "Hide" behaves.
        if self._handwriting_setup is not None:
            self._handwriting_setup.hide()

    def _on_handwriting_model_ready(self) -> None:
        self._hide_handwriting_setup()
        self._start_ink_indexing()

    def _on_ink_progress(self, done: int, total: int) -> None:
        self._push_handwriting_state(done=done, total=total)

    def _on_ink_state(self, state: str) -> None:
        if state == "needs_model" and self._handwriting_enabled:
            from ..core import handwriting

            handwriting.check_ready(self._on_handwriting_ready)
        self._push_handwriting_state()

    def _on_page_indexed(self, page_uid: str) -> None:
        if self._ink_reader is not None:
            self._ink_reader.invalidate(page_uid)

    def _on_handwriting_reindex_requested(self) -> None:
        if not self.current_workspace_path:
            return
        from ..io import ink_index

        ink_index.clear(self.current_workspace_path)
        self._ink_reader = None
        if self._ink_indexer is not None:
            self._ink_indexer.rescan()

    def _push_handwriting_state(self, done: int = -1, total: int = -1) -> None:
        window = self._settings_window
        if window is None:
            return
        indexer = self._ink_indexer
        if done < 0 or total < 0:
            done, total = indexer.counts() if indexer is not None else (0, 0)
        state = indexer.state() if indexer is not None else "off"
        window.set_handwriting_state(
            enabled=self._handwriting_enabled,
            state=state,
            done=done,
            total=total,
        )

    def _copy_ink_as_text(self) -> None:
        """Put the recognised words for the selected ink on the clipboard.

        Answered from the index wherever it can be — a selection whose page has
        been read is instant, which is the common case and the reason each
        indexed line remembers which strokes it came from. A page not read yet
        says so rather than silently copying nothing.
        """
        if not self._handwriting_enabled:
            return
        from ..core.ink_indexer import lines_for_strokes
        from ..core.stroke_item import StrokeItem

        uids = {
            item.stroke.uid
            for item in self._scene.selectedItems()
            if isinstance(item, StrokeItem)
        }
        if not uids:
            glass_info(
                self,
                "Nothing selected",
                "Select some handwriting with the select tool first.",
            )
            return
        page = self._scene.current_page
        lookup = self._ink_lookup()
        lines = lookup(page.uid) if (lookup and page is not None) else []
        text = lines_for_strokes(lines, uids)
        if not text:
            glass_info(
                self,
                "Not read yet",
                "This page has not been read, or the recogniser could not make "
                "out the selected handwriting. Pages are read in the "
                "background; Settings \u203a Tools says how far along it is.",
            )
            return
        # Silent on success, like every other copy: the paste is the feedback.
        self._scene.copy_text_to_clipboard(text)

    def _on_plots_3d_toggled(self, enabled: bool) -> None:
        self._plots_3d_enabled = bool(enabled)
        set_pref("experimental_3d_plots", self._plots_3d_enabled)
        # The plotter reads the preference when it opens, but one already open
        # would go on offering a plot type that has just been switched off.
        if self._graph_plotter is not None:
            self._graph_plotter.set_experimental_3d(self._plots_3d_enabled)

    # ── Assistant access (MCP) ───────────────────────────────────────
    def _on_mcp_access_toggled(self, enabled: bool) -> None:
        # The server process reads the preference on every call, so there is
        # nothing here to start or stop — the switch *is* the door. It has to
        # be on disk before this returns, though: another process cannot see a
        # QSettings write that is still sitting in memory.
        set_pref("mcp_enabled", bool(enabled))
        flush_prefs()

    def _on_mcp_read_only_toggled(self, enabled: bool) -> None:
        set_pref("mcp_read_only", bool(enabled))
        flush_prefs()

    def _add_mcp_to_claude_code(self) -> None:
        """Register the server with the Claude Code CLI, at user scope.

        User scope rather than the default per-project one: a notebook is not
        one project's business, and someone who asks for this once should not
        have to ask again in the next folder they open.
        """
        window = self._settings_window
        if window is None:
            return
        from ..mcp_server import client_command

        try:
            done = subprocess.run(
                [
                    "claude",
                    "mcp",
                    "add",
                    "--scope",
                    "user",
                    "penultimate",
                    "--",
                    *client_command(),
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            window.set_mcp_message(f"Could not run the Claude Code CLI: {exc}")
            return
        if done.returncode == 0:
            window.set_mcp_message(
                "Added to Claude Code. Start a new session there and ask it "
                "about your notes."
            )
            return
        # The CLI says why far better than we could guess — already added,
        # not logged in, no config to write to.
        detail = (done.stderr or done.stdout or "").strip().splitlines()
        window.set_mcp_message(detail[-1] if detail else "The CLI refused.")

    def _push_mcp_state(self) -> None:
        """Tell the settings page what is true right now.

        Everything here is measured rather than remembered: whether the extras
        are installed, whether the Claude Code CLI exists, and which notebook a
        client would be handed — all of which can change between two openings
        of this window.
        """
        window = self._settings_window
        if window is None:
            return
        from ..mcp_server import client_command, client_config_json

        argv = client_command()
        window.set_mcp_state(
            enabled=bool(get_pref("mcp_enabled")),
            read_only=bool(get_pref("mcp_read_only")),
            command=shlex.join(argv),
            config=client_config_json(argv),
            workspace=str(self.current_workspace_path or ""),
            installed=importlib.util.find_spec("mcp") is not None,
            claude_cli=shutil.which("claude") is not None,
        )

    def _push_publish_state(self) -> None:
        """Tell the Publishing page what is true right now.

        The account is still *measured* rather than remembered — a token can be
        revoked between one publish and the next — but the measuring happens on
        a pool thread (see _refresh_gh_account) and lands here through
        _on_gh_account. This method only reads what came back, because it is
        reached from every pane switch and every page click.
        """
        window = self._settings_window
        if window is None:
            return
        window.set_publish_state(
            account=self._gh_account,
            gh_installed=has_gh(),
            text_mode=str(get_pref("publish_text_mode")),
            last_url=str(get_pref("publish_last_url")),
            busy=self._publisher.busy(),
            private=bool(get_pref("publish_private")),
            checking=not self._gh_account_known,
        )

    def _refresh_gh_account(self) -> None:
        """Re-measure the signed-in account in the background."""
        self._publisher.check_account()

    def _measure_gh_account(self) -> str | None:
        """Ask now, and wait for the answer.

        Only for the two moments the user has asked us to touch their GitHub
        account — publishing and unpublishing — where acting on a stale login
        would push to the wrong place. Everywhere else reads the cache.
        """
        account = gh_account()
        self._on_gh_account(account or "")
        return account

    def _on_gh_account(self, login: str) -> None:
        """Adopt the login the pool thread found, and redraw if it moved."""
        account = login or None
        changed = not self._gh_account_known or account != self._gh_account
        self._gh_account = account
        self._gh_account_known = True
        if changed:
            self._push_publish_state()

    def _check_published_site(self) -> None:
        """Ask GitHub whether the address we remember is still being served.

        A site can be taken down anywhere — the repository deleted from the
        web, Pages switched off — and nothing tells us. Without this the page
        offers a link that answers with a 404, so the address is re-measured
        whenever the page carrying it opens. Off the GUI thread: it is a
        network call, and the page is already on screen.
        """
        if not str(get_pref("publish_last_url")):
            return
        self._publisher.check_site(
            str(get_pref("publish_repo")),
            str(get_pref("publish_branch")) or DEFAULT_BRANCH,
        )

    def _on_site_checked(self, known: bool, url: str) -> None:
        """Adopt what GitHub actually serves — but only when it could say."""
        remembered = str(get_pref("publish_last_url"))
        if not known or not remembered or url == remembered:
            return
        set_pref("publish_last_url", url)
        flush_prefs()
        self._push_publish_state()
        if not url and self._settings_window is not None:
            self._settings_window.set_publish_message(
                "That site is not being served any more. Publishing puts it back."
            )

    def _on_publish_text_mode_changed(self, mode: str) -> None:
        set_pref("publish_text_mode", mode)
        flush_prefs()

    def _on_publish_private_toggled(self, private: bool) -> None:
        # Remembered, not applied: the repository is brought to this visibility
        # by the next publish, which is the only moment the user has agreed to
        # us touching their GitHub account.
        set_pref("publish_private", private)
        flush_prefs()

    def _unpublish_site(self) -> None:
        """Stop serving the site, leaving the files where they are."""
        account = self._measure_gh_account()
        repo = str(get_pref("publish_repo"))
        if account is None or not repo:
            return
        target = Target(
            owner=account,
            repo=repo,
            branch=str(get_pref("publish_branch")) or DEFAULT_BRANCH,
        )
        if not glass_confirm(
            self,
            "Take it down",
            "Stop serving this site?",
            detail=(
                f"{target.url} will stop answering, and the published copy of "
                "the pages is removed. Your notebook is untouched — publishing "
                "again puts the site back."
            ),
            confirm="Take it down",
        ):
            return
        try:
            unpublish(target)
        except PublishError as exc:
            glass_warn(self, "Take it down", "Could not take it down:", detail=str(exc))
            return
        set_pref("publish_last_url", "")
        flush_prefs()
        self._push_publish_state()
        glass_info(self, "Take it down", "The site is no longer being served.")

    def _on_math_suggestions_toggled(self, enabled: bool) -> None:
        # Read live from QSettings by each text box when an equation edit starts.
        self._math_suggestions_enabled = bool(enabled)
        set_pref("math_suggestions", self._math_suggestions_enabled)

    def _restore_window_geometry(self) -> None:
        """Open maximized, over the windowed rect the last session was left at.

        Launching maximized is the arrangement asked for; the saved geometry
        still matters because it is what a restore-down lands on. Without it the
        window would fall back to a fixed 1280x800 — bigger than a 1366x768
        laptop's usable area once decorations are counted, so it un-maximized
        partly off-screen with no way to shrink it (see ToolBar.minimumSizeHint).
        """
        saved = QSettings("Penultimate", "NoteTaking").value("window_geometry")
        if not (isinstance(saved, QByteArray) and self.restoreGeometry(saved)):
            screen = self.screen() or QApplication.primaryScreen()
            available = (
                screen.availableGeometry()
                if screen is not None
                else QRect(0, 0, 1280, 800)
            )
            self.resize(
                max(min(1280, available.width() - 80), 800),
                max(min(800, available.height() - 80), 520),
            )

        self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)

    def _save_window_geometry(self) -> None:
        # A fullscreen rect is the whole screen, and restoring one would put the
        # window back fullscreen without _enter_fullscreen ever running (docked
        # toolbar, hidden sidebar). Entering fullscreen saves the windowed rect
        # on the way in, so there is nothing worth recording here.
        if self._is_fullscreen:
            return
        QSettings("Penultimate", "NoteTaking").setValue(
            "window_geometry", self.saveGeometry()
        )

    def close_for_session(self) -> None:
        """Close because the session is ending, not because anyone clicked.

        Logout, reboot and Ctrl+C all arrive with a few seconds before the
        process is killed outright. The saving is exactly what a normal quit
        does; what is dropped is the question a normal quit asks about a write
        that failed, because there is nobody at the screen to answer it and an
        unanswered dialog is just the app refusing to exit.
        """
        self._session_ending = True
        self.close()

    def closeEvent(self, event) -> None:
        self._closing = True
        try:
            self._persist_session()
            self._save_window_geometry()
            # A clean quit is the one moment the on-disk state is definitively
            # "what they left it as" — worth an anchor, and worth flushing the
            # last edits first so the anchor is not the autosave from 20s ago.
            # Unconditional: _dirty only tracks ink, text and media, while a
            # page's title, layout, background, ruler, tags and links — and a
            # section rename or reorder — move no flag at all. Quitting inside
            # the autosave interval used to drop every one of them. _autosave
            # is itself gated on the save-state tokens, so a quit that really
            # has nothing to write still writes nothing.
            self._autosave()
        except Exception:
            pass
        self._closing = False

        # The last moment anything can be done about a write that never landed:
        # after this the window is gone, and with it whatever the disk never
        # took. Asked before the teardown below, so a cancelled quit leaves a
        # window that is still entirely usable — and not asked at all when the
        # session is ending, where nobody is there to answer it.
        if self._autosave_failure is not None and not self._session_ending:
            if not glass_confirm(
                self,
                "Could not save",
                "Quit anyway?",
                detail=(
                    f"The last changes could not be written to "
                    f"{self.current_workspace_path}.\n{self._autosave_failure}"
                ),
                confirm="Quit without saving",
            ):
                event.ignore()
                return

        try:
            self._snapshot_history("quit")
            self._discard_previews()
        except Exception:
            pass
        # The microphone has to be handed back explicitly. The orb is a child of
        # the window, so hiding the window sends it HideToParent rather than
        # Hide, and its own hideEvent never runs — the stream would otherwise
        # still be open when the interpreter tears down. Discarded rather than
        # transcribed, unlike every other way out of a capture: the page is
        # closing, so there is nowhere left for the text to land.
        if self._voice_orb is not None:
            self._voice_orb.abandon_capture()
        # Tearing the interpreter down with a Qt.Popup still open segfaults in
        # the binding's final collection — dismiss ours rather than gamble on
        # GC order.
        self._dismiss_settings()
        if self._connections_popup is not None:
            self._connections_popup.hide()
        super().closeEvent(event)

    # ── Slots ────────────────────────────────────────────────────────

    def _on_tool_changed(self, ttype: ToolType) -> None:
        # An explicit toolbar pick overrides any pending hold-restore.
        self._stylus_hold_prev_tool = None
        self._stylus_kept_selection_from = None
        self._current_tool_type = ttype
        self._toolbar.sync_active_tool(ttype)
        self._sync_toolbar_for_tool(ttype)
        self._apply_tool()
        self._reposition_dock()

    def _on_stylus_hold_changed(self, channel: str | None) -> None:
        mapped = self._stylus_hold_tools.get(channel) if channel else None
        if mapped is not None:
            if self._stylus_hold_prev_tool is None:
                # A hold begun while a kept selection is still up inherits its
                # way home: the pen is where this started, not the select tool
                # that is only on screen because it caught something.
                self._stylus_hold_prev_tool = (
                    self._stylus_kept_selection_from or self._current_tool_type
                )
                self._stylus_kept_selection_from = None
            self._switch_tool(mapped)
        elif self._stylus_hold_prev_tool is not None:
            prev, self._stylus_hold_prev_tool = self._stylus_hold_prev_tool, None
            # A hold that came away holding something is not a hold any more.
            # Springing back here would drop the handles in the same instant
            # they appeared — and the hold ends when the *tip lifts*, not when
            # the button does, so circling something and picking the pen up to
            # go and move it deselected it every time. Selecting nothing still
            # springs back, so a stray button press leaves the pen as it was.
            #
            # The trip home is deferred, not cancelled: putting the selection
            # back down finishes it in _on_selection_emptied.
            tool = self._view.current_tool()
            if isinstance(tool, SelectTool) and tool.has_selection():
                self._stylus_kept_selection_from = prev
                return
            self._switch_tool(prev)

    def _on_selection_emptied(self) -> None:
        """A kept selection has been put down — finish the trip home.

        Only once the hold itself is over. A miss *during* a hold empties the
        selection too, but the button is still down and the user is plainly
        still selecting, so there is nothing to go home from yet.
        """
        prev = self._stylus_kept_selection_from
        if prev is None or not isinstance(self._view.current_tool(), SelectTool):
            return
        self._stylus_kept_selection_from = None
        self._switch_tool(prev)

    def _switch_tool(self, ttype: ToolType) -> None:
        """Switch to a tool via keyboard shortcut."""
        if self._current_tool_type == ttype:
            return
        self._current_tool_type = ttype
        self._toolbar.sync_active_tool(ttype)
        self._sync_toolbar_for_tool(ttype)
        self._apply_tool()
        self._reposition_dock()

    def _sync_history_buttons(self) -> None:
        self._toolbar.set_history_state(self._scene.can_undo(), self._scene.can_redo())

    def _sync_toolbar_for_tool(self, ttype: ToolType) -> None:
        """Point the shared width slider and colour swatch at the active tool."""
        if ttype == ToolType.HIGHLIGHTER:
            self._toolbar.set_current_color(self._highlighter_color)
        else:
            self._toolbar.set_current_color(self._pen_color)
            self._toolbar.set_color_is_auto(self._pen_color_auto)

        if ttype == ToolType.ERASER:
            self._toolbar.set_width_range(*_ERASER_RADIUS_RANGE, label="Size")
            self._toolbar.set_current_width(self._eraser_radius)
            return
        self._toolbar.set_width_range(*_STROKE_WIDTH_RANGE)
        if ttype == ToolType.HIGHLIGHTER:
            self._toolbar.set_current_width(self._highlighter_width)
        elif ttype in {ToolType.PEN, ToolType.SELECT, ToolType.TEXT}:
            self._toolbar.set_current_width(self._pen_width)

    def _on_color_changed(self, color: str) -> None:
        if self._current_tool_type == ToolType.HIGHLIGHTER:
            self._highlighter_color = color
            set_pref("highlighter_color", color)
        else:
            self._pen_color = color
            self._pen_color_auto = False
            set_pref("pen_color", color)
            set_pref("pen_color_auto", False)

        from ..core.stroke_item import StrokeItem
        from ..core.undo import STROKE, ChangeItems, Patch

        patches = []
        for item in self._scene.selectedItems():
            if isinstance(item, StrokeItem) and item.stroke.color != color:
                patches.append(
                    Patch(
                        STROKE,
                        item.stroke,
                        {"color": item.stroke.color},
                        {"color": color},
                    )
                )
                item.set_color(color)

        if patches:
            count = "stroke" if len(patches) == 1 else f"{len(patches)} strokes"
            self._scene.push_command(ChangeItems(patches, text=f"Recolour {count}"))

        self._apply_tool()

    def _on_pen_color_auto(self) -> None:
        """Return the pen to theme-adaptive ink (black on light, white on dark)."""
        self._pen_color_auto = True
        self._pen_color = self._default_pen_color(self._theme_is_dark)
        set_pref("pen_color_auto", True)
        set_pref("pen_color", self._pen_color)
        self._toolbar.set_current_color(self._pen_color)
        self._toolbar.set_color_is_auto(True)
        self._apply_tool()

    def _on_width_changed(self, width: float) -> None:
        if self._current_tool_type == ToolType.ERASER:
            self._on_eraser_radius_changed(width)
            return
        if self._current_tool_type == ToolType.HIGHLIGHTER:
            self._highlighter_width = width
            set_pref("highlighter_width", width)
        else:
            self._pen_width = width
            set_pref("pen_width", width)
        self._apply_tool()

    def _on_pen_style_changed(self, style: str) -> None:
        self._pen_style = style
        set_pref("pen_style", style)
        self._toolbar.set_pen_style(style, ToolType.PEN)
        self._apply_tool()

    def _on_select_style_changed(self, style: str) -> None:
        self._select_style = style
        set_pref("select_style", style)
        self._toolbar.set_select_style(style)
        self._apply_tool()

    def _on_stroke_recognition_mode_changed(self, mode: str) -> None:
        if mode not in {"off", "shift", "auto"}:
            return
        self._stroke_recognition_mode = mode
        set_pref("stroke_recognition_mode", mode)
        if self._settings_window is not None:
            self._settings_window.set_stroke_recognition_mode(mode)
        if self._current_tool_type in {ToolType.PEN, ToolType.HIGHLIGHTER}:
            self._apply_tool()

    def _on_pen_stabilization_changed(self, strength: float) -> None:
        self._pen_stabilization_strength = max(0.0, min(float(strength), 0.85))
        set_pref("pen_stabilization", self._pen_stabilization_strength)
        if self._settings_window is not None:
            self._settings_window.set_pen_stabilization(self._pen_stabilization_strength)
        if self._current_tool_type in {ToolType.PEN, ToolType.HIGHLIGHTER}:
            self._apply_tool()

    def _on_pressure_smoothing_changed(self, strength: float) -> None:
        self._pressure_smoothing_strength = max(0.0, min(float(strength), 0.85))
        set_pref("pressure_smoothing", self._pressure_smoothing_strength)
        if self._settings_window is not None:
            self._settings_window.set_pressure_smoothing(
                self._pressure_smoothing_strength
            )
        if self._current_tool_type in {ToolType.PEN, ToolType.HIGHLIGHTER}:
            self._apply_tool()

    def _on_ignore_touch_while_pen_active_toggled(self, enabled: bool) -> None:
        self._ignore_touch_while_pen_active = bool(enabled)
        set_pref(
            "ignore_touch_while_pen_active", self._ignore_touch_while_pen_active
        )
        if self._settings_window is not None:
            self._settings_window.set_ignore_touch_while_pen_active(
                self._ignore_touch_while_pen_active
            )
        self._refresh_canvas_settings()

    def _on_ruler_style_changed(self, style: RulerStyle) -> None:
        page = self._scene.current_page
        if page is None:
            return

        previous_style = page.ruler_style
        if style == previous_style:
            return

        if previous_style == RulerStyle.OFF and style != RulerStyle.OFF:
            viewport_center = self._view.viewport().rect().center()
            scene_center = self._view.mapToScene(viewport_center)
            scene_center = self._scene.clamp_point_to_page_bounds(scene_center)
            self._scene.set_ruler_center(scene_center)

        page.ruler_style = style
        self._notebook.touch()
        self._toolbar.set_ruler_style(style)
        self._scene.update()

    def _on_ruler_angle_changed(self, angle_deg: float) -> None:
        page = self._scene.current_page
        if page is None:
            return
        if abs(page.ruler_angle_deg - angle_deg) <= 1e-6:
            return
        page.ruler_angle_deg = float(angle_deg)
        self._notebook.touch()
        self._scene.update()

    def _on_ruler_center_changed(self) -> None:
        if self._scene.current_page is None:
            return
        self._notebook.touch()

    def _make_tool(self, tt: ToolType, scene: CanvasScene | None = None):
        """Build a live tool from the window's settings, bound to *scene*.

        Tools take their colour and width at construction, so every change
        means a new one — and they take their *canvas* there too. That is why
        the caller must name it when building the other half's tool: a tool
        holds the scene it edits, so a pane handed one built for its neighbour
        goes on drawing into the neighbour until the tool is next rebuilt.
        """
        if scene is None:
            scene = self._scene
        if tt == ToolType.PEN:
            return PenTool(
                scene,
                self._pen_color,
                self._pen_width,
                line_style=self._pen_style,
                shape_recognition_mode=self._stroke_recognition_mode,
                stabilization_strength=self._pen_stabilization_strength,
                pressure_smoothing_strength=self._pressure_smoothing_strength,
            )
        if tt == ToolType.HIGHLIGHTER:
            return HighlighterTool(
                scene,
                self._highlighter_color,
                self._highlighter_width,
                line_style="solid",
                shape_recognition_mode=self._stroke_recognition_mode,
                stabilization_strength=self._pen_stabilization_strength,
                pressure_smoothing_strength=self._pressure_smoothing_strength,
            )
        if tt == ToolType.ERASER:
            return EraserTool(scene, radius=self._eraser_radius)
        if tt == ToolType.SELECT:
            return SelectTool(scene, select_style=self._select_style)
        if tt == ToolType.TEXT:
            return TextTool(scene)
        if tt == ToolType.LASER:
            from ..core.laser_pointer import LaserPointerTool

            return LaserPointerTool(scene)
        return None

    def _apply_tool(self) -> None:
        if self._presentation.is_authoring():
            # Frame editing owns the canvas tool. A colour or width change must
            # not quietly swap it back to the pen underneath; _current_tool_type
            # still updates, so the pick lands on the way out.
            return
        if self._presentation.is_presenting():
            # Presenting owns the tool too, but its own toolbar drives a
            # separate pick — honour that rather than the docked toolbar's.
            self._apply_presentation_tool()
            return
        tt = self._current_tool_type
        self._toolbar.sync_active_tool(tt)
        for pane in self._panes:
            pane.view.set_ignore_touch_while_pen_active(
                self._ignore_touch_while_pen_active
            )
            # One tool object per view: a tool holds the state of the drag it
            # is in the middle of, and two canvases sharing one would each be
            # halfway through the other's stroke.
            tool = self._make_tool(tt, pane.scene)
            if tool is not None:
                pane.view.set_tool(tool)

    def _apply_presentation_tool(self) -> None:
        tool = self._make_tool(self._presentation_tool_type)
        if tool is not None:
            self._view.set_tool(tool)

    def _on_theme_mode_changed(self, mode: str) -> None:
        if mode not in {"light", "dark", "auto"}:
            return
        self._theme_mode = mode
        set_pref("theme_mode", mode)
        if self._settings_window is not None:
            self._settings_window.set_theme_mode(mode)
        self._apply_style()

    def _on_accent_changed(self, value: str) -> None:
        self._accent = value
        set_pref("accent", value)
        if self._settings_window is not None:
            self._settings_window.set_accent(value)
        self._apply_style()

    def _on_ui_style_changed(self, style: str) -> None:
        if style not in {"glass", "plain"}:
            return
        self._ui_style = style
        set_pref("ui_style", style)
        if self._settings_window is not None:
            self._settings_window.set_ui_style(style)
        self._apply_style()
        # Islands paint outside their widget rect, so the shadow they shed at
        # the old spread is on the window, not on them — only the window can
        # clear it. _apply_style's own repaints would leave that halo behind.
        self.update()

    def _on_sidebar_side_changed(self, side: str) -> None:
        if side not in {"left", "right"}:
            return
        self._sidebar_side = side
        set_pref("sidebar_side", side)
        if self._settings_window is not None:
            self._settings_window.set_sidebar_side(side)
        self._apply_sidebar_side()

    def _apply_sidebar_side(self) -> None:
        on_right = self._sidebar_side == "right"
        order = [self._hover_strip, self._sidebar, self._center_stack]
        if on_right:
            order.reverse()
        for widget in order:
            self._body.removeWidget(widget)
            self._body.addWidget(widget, 1 if widget is self._center_stack else 0)
        self._hover_strip.set_on_right(on_right)

    def _on_text_style_changed(self, bold: bool, italic: bool, underline: bool) -> None:
        self._scene.apply_text_style(bold=bold, italic=italic, underline=underline)

    def _on_text_size_changed(self, size: int) -> None:
        # Resize the current selection (if any) and make the chosen size the
        # default for text typed into newly created boxes.
        self._text_point_size = int(size)
        set_pref("text_point_size", self._text_point_size)
        self._refresh_canvas_settings()
        self._scene.apply_text_size(size)  # the selection, on this canvas only

    def _on_custom_text_size(self) -> None:
        size = glass_number(
            self,
            "Text size",
            value=int(self._text_point_size),
            minimum=ToolBar.TEXT_SIZE_MIN,
            maximum=ToolBar.TEXT_SIZE_MAX,
            compact=True,
            confirm="Set",
        )
        if size is None:
            return
        self._toolbar.set_text_size(size)
        # Picking a size is a request to type, exactly as the preset rows are.
        if self._current_tool_type != ToolType.TEXT:
            self._switch_tool(ToolType.TEXT)
        self._on_text_size_changed(size)

    def _on_text_color_changed(self, color: str) -> None:
        self._scene.apply_text_color(color)

    def _on_background_style_changed(self, style: BackgroundStyle) -> None:
        page = self._scene.current_page
        if page is None:
            self._sync_background_controls_from_current_page()
            return
        if page.background == style and not (
            style != BackgroundStyle.CUSTOM and page.background_image_path is not None
        ):
            self._sync_background_controls_from_current_page()
            return
        page.background = style
        if style != BackgroundStyle.CUSTOM:
            page.background_image_path = None
        self._notebook.touch()
        self._sync_background_controls_from_current_page()
        self._scene.update()

    def _on_custom_background_requested(self) -> None:
        page = self._scene.current_page
        if page is None:
            self._sync_background_controls_from_current_page()
            return
        path = self._pick_media_file(
            "Choose Background Image", "Images (*.png *.jpg *.jpeg *.bmp *.webp)"
        )
        if not path:
            self._sync_background_controls_from_current_page()
            return
        if (
            page.background == BackgroundStyle.CUSTOM
            and page.background_image_path == path
        ):
            self._sync_background_controls_from_current_page()
            return
        page.background = BackgroundStyle.CUSTOM
        page.background_image_path = path
        self._notebook.touch()
        self._sync_background_controls_from_current_page()
        self._scene.update()

    def _pick_media_file(self, title: str, name_filter: str) -> str:
        """Ask for a file, starting in the folder the last one came from."""
        path, _ = QFileDialog.getOpenFileName(
            self, title, get_pref("media_dialog_dir"), name_filter
        )
        if path:
            set_pref("media_dialog_dir", str(Path(path).parent))
        return path

    def _on_insert_image_requested(self) -> None:
        if self._scene.current_page is None:
            glass_info(self, "Insert Image", "Select a page first.")
            return
        path = self._pick_media_file(
            "Insert Image", "Images (*.png *.jpg *.jpeg *.bmp *.gif *.webp *.svg)"
        )
        if not path:
            return
        self._insert_media_file("image", path, page_index=0)

    def _on_insert_pdf_requested(self) -> None:
        if self._scene.current_page is None:
            glass_info(self, "Insert PDF", "Select a page first.")
            return
        path = self._pick_media_file("Insert PDF", "PDF Files (*.pdf)")
        if not path:
            return
        # How much to bring in is only worth asking once the page count is
        # known — and only when there is more than one page to choose between.
        self._insert_pdf_file(path)

    # Extensions the canvas knows how to place. Kept next to the file-dialog
    # filters they mirror: a format droppable but not insertable (or the other
    # way round) is the kind of gap nobody notices until a user hits it.
    _DROP_IMAGE_SUFFIXES = frozenset(
        {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".svg"}
    )
    _DROP_PDF_SUFFIXES = frozenset({".pdf"})

    def _on_files_dropped(
        self, pane: CanvasPane, paths: list[str], scene_pos: QPointF
    ) -> None:
        """Files let go on a canvas land there, at the point they were dropped.

        The drop chooses the half as well as the spot: letting go over the
        other pane is a perfectly clear way of saying which page you meant, and
        insertion goes through "the current page" like every other path.
        """
        index = self._panes.index(pane) if pane in self._panes else -1
        if index >= 0:
            self._set_active_pane(index)
        if self._scene.current_page is None:
            glass_info(
                self, "Insert", "Open a page first — files need somewhere to land."
            )
            return

        images: list[str] = []
        pdfs: list[str] = []
        unsupported: list[str] = []
        for path in paths:
            suffix = Path(path).suffix.lower()
            if suffix in self._DROP_IMAGE_SUFFIXES:
                images.append(path)
            elif suffix in self._DROP_PDF_SUFFIXES:
                pdfs.append(path)
            else:
                unsupported.append(Path(path).name)

        # Everything lands where it was dropped; a second file would sit exactly
        # on the first, so step each one down and right by a card's corner.
        cascade = 0.0
        for path in images:
            self._insert_media_file(
                "image", path, page_index=0, at=scene_pos + QPointF(cascade, cascade)
            )
            cascade += 28.0
        for path in pdfs:
            # One PDF gets the usual "all pages?" question. Several would mean
            # a dialog per file, so a multi-file drop takes the first page of
            # each — the whole document is still one insert away.
            self._insert_pdf_file(
                path,
                insert_all_pages=False if len(pdfs) > 1 else None,
                at=scene_pos + QPointF(cascade, cascade),
            )
            cascade += 28.0

        if unsupported:
            listed = ", ".join(unsupported[:4])
            if len(unsupported) > 4:
                listed += f" and {len(unsupported) - 4} more"
            glass_warn(
                self,
                "Insert",
                f"Nothing to place from {listed}.",
                detail="Images (PNG, JPEG, GIF, BMP, WebP, SVG) and PDFs can be "
                "dropped or pasted onto a page.",
            )

    def _insert_media_file(
        self,
        kind: str,
        path: str,
        *,
        page_index: int = 0,
        at: QPointF | None = None,
    ) -> None:
        """Bring *path* onto the page, centred on *at* or on the viewport."""
        page = self._scene.current_page
        if page is None:
            return

        source = Path(path)
        try:
            data = source.read_bytes()
        except OSError as exc:
            glass_warn(self, "Insert Media", f"Failed to read file:\n{exc}")
            return

        width, height = self._default_media_size(kind, path, page_index=page_index)
        suffix = source.suffix.lower() or (".pdf" if kind == "pdf" else ".bin")
        self._place_media(
            kind,
            data,
            suffix,
            (width, height),
            source_path=path,
            page_index=page_index,
            at=at,
        )

    def _on_image_pasted(self, pane: CanvasPane, image: QImage, at: QPointF) -> None:
        """A screenshot or copied picture, kept as a PNG inside the notebook."""
        if pane in self._panes:
            self._set_active_pane(self._panes.index(pane))
        if self._scene.current_page is None:
            return
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        buffer.close()
        size = _fit_image_size(float(image.width()), float(image.height()))
        self._place_media("image", data.data(), ".png", size, at=at)

    def _place_media(
        self,
        kind: str,
        data: bytes,
        suffix: str,
        size: tuple[float, float],
        *,
        source_path: str | None = None,
        page_index: int = 0,
        at: QPointF | None = None,
    ) -> None:
        page = self._scene.current_page
        if page is None:
            return
        width, height = size
        center = (
            at
            if at is not None
            else self._view.mapToScene(self._view.viewport().rect().center())
        )
        center = self._scene.clamp_point_to_page_bounds(center)

        media_item = MediaItem(
            kind=kind,
            x=center.x() - (width / 2.0),
            y=center.y() - (height / 2.0),
            width=width,
            height=height,
            source_path=source_path,
            page_index=max(0, page_index),
            asset_bytes=data,
        )
        media_item.asset_path = f"assets/{media_item.uid}{suffix}"

        self._scene.add_media_item(media_item)
        self._notebook.touch()

    def _insert_pdf_file(
        self,
        path: str,
        *,
        insert_all_pages: bool | None = None,
        at: QPointF | None = None,
    ) -> None:
        """Bring *path* onto the page. ``None`` asks, but only if it matters."""
        page = self._scene.current_page
        if page is None:
            return

        source = Path(path)
        try:
            data = source.read_bytes()
        except OSError as exc:
            glass_warn(self, "Insert PDF", f"Failed to read file:\n{exc}")
            return

        page_count = 1
        page_size_pt: tuple[float, float] | None = None
        qpdf_document = _get_qpdf_document_class()
        if qpdf_document is not None:
            doc = qpdf_document(None)
            doc.load(path)
            if doc.status() == qpdf_document.Status.Ready and doc.pageCount() > 0:
                page_count = doc.pageCount()
                size_pt = doc.pagePointSize(0)
                page_size_pt = (float(size_pt.width()), float(size_pt.height()))

        if insert_all_pages is None:
            insert_all_pages = False
            if page_count > 1:
                answer = glass_choose(
                    self,
                    "Insert PDF",
                    f"This PDF has {page_count} pages. "
                    "Insert all pages as linked cards?",
                    [("Only first page", False), ("Insert all pages", True)],
                    detail=(
                        "Linked cards can be navigated quickly and deleted "
                        "individually or as a whole group."
                    ),
                    default=1,
                )
                if answer is None:
                    return
                insert_all_pages = answer

        if not insert_all_pages:
            self._insert_media_file("pdf", path, page_index=0, at=at)
            return

        viewport_center = (
            at
            if at is not None
            else self._view.mapToScene(self._view.viewport().rect().center())
        )
        viewport_center = self._scene.clamp_point_to_page_bounds(viewport_center)

        if page_size_pt is not None:
            width = max(220.0, page_size_pt[0] * 1.8)
            height = max(280.0, page_size_pt[1] * 1.8)
            scale = min(560.0 / width, 760.0 / height, 1.0)
            width = max(120.0, width * scale)
            height = max(120.0, height * scale)
        else:
            width, height = (420.0, 560.0)

        spacing = 38.0
        start_y = viewport_center.y() - (height / 2.0)
        # On infinite canvases the title/tag band lives at the very top; keep the
        # first card from landing on it when inserting near the top of the page.
        if page.size_px is None:
            start_y = max(start_y, self._scene.content_safe_top_y())

        source_uid = uuid.uuid4().hex[:12]
        suffix = source.suffix.lower() or ".pdf"
        shared_asset_path = f"assets/{source_uid}{suffix}"

        for index in range(page_count):
            y = start_y + index * (height + spacing)
            x = viewport_center.x() - (width / 2.0)
            media_item = MediaItem(
                kind="pdf",
                x=x,
                y=y,
                width=width,
                height=height,
                source_path=path,
                asset_path=shared_asset_path,
                pdf_source_uid=source_uid,
                pdf_page_count=max(1, page_count),
                page_index=index,
                asset_bytes=data,
            )
            self._scene.add_media_item(media_item)

        # Make sure the whole stack is reachable by scrolling on infinite layouts.
        self._scene.ensure_scene_rect_covers_non_fixed_content()
        self._notebook.touch()

    def _open_pdf_text_selector(self, media_item: MediaItem, text: str) -> None:
        if not text:
            glass_info(
                self, "PDF Text", "No selectable text found on this page."
            )
            return

        dialog = QDialog(self)
        dialog.setWindowTitle(
            f"PDF Text — Page {media_item.page_index + 1}/{max(1, media_item.pdf_page_count)}"
        )
        dialog.resize(780, 520)

        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        editor = QTextEdit(dialog)
        editor.setReadOnly(True)
        editor.setPlainText(text)
        pal = self._palette
        editor.setStyleSheet(
            f"""
            QTextEdit {{
                border: 1px solid {pal["group_border"]};
                border-radius: {css_radius(10)}px;
                background: {pal["control"]};
                color: {pal["text"]};
                padding: 10px;
                selection-background-color: {pal["selection"]};
                selection-color: {pal["text"]};
            }}
            """
        )
        layout.addWidget(editor)

        wrap_toggle = QCheckBox("Wrap lines", dialog)
        wrap_toggle.setChecked(True)
        wrap_toggle.toggled.connect(
            lambda checked: editor.setLineWrapMode(
                QTextEdit.LineWrapMode.WidgetWidth
                if checked
                else QTextEdit.LineWrapMode.NoWrap
            )
        )
        layout.addWidget(wrap_toggle)

        buttons = QDialogButtonBox(dialog)
        copy_all_btn = buttons.addButton(
            "Copy All", QDialogButtonBox.ButtonRole.ActionRole
        )
        close_btn = buttons.addButton(QDialogButtonBox.StandardButton.Close)
        copy_all_btn.clicked.connect(lambda: self._scene.copy_text_to_clipboard(text))
        close_btn.clicked.connect(dialog.accept)
        layout.addWidget(buttons)

        dialog.exec()

    def _default_media_size(
        self, kind: str, path: str, *, page_index: int = 0
    ) -> tuple[float, float]:
        if kind == "image":
            if path.lower().endswith(".svg"):
                from PySide6.QtSvg import QSvgRenderer

                renderer = QSvgRenderer(path)
                if renderer.isValid():
                    svg_size = renderer.defaultSize()
                    if svg_size.isValid() and svg_size.width() > 0 and svg_size.height() > 0:
                        return _fit_image_size(
                            float(svg_size.width()), float(svg_size.height())
                        )
                return (320.0, 220.0)
            reader = QImageReader(path)
            size = reader.size()
            if size.isValid() and size.width() > 0 and size.height() > 0:
                return _fit_image_size(float(size.width()), float(size.height()))
            return (320.0, 220.0)

        qpdf_document = _get_qpdf_document_class()
        if qpdf_document is not None:
            doc = qpdf_document(None)
            doc.load(path)
            if doc.status() == qpdf_document.Status.Ready and doc.pageCount() > 0:
                index = min(max(page_index, 0), doc.pageCount() - 1)
                size_pt = doc.pagePointSize(index)
                width = max(220.0, float(size_pt.width()) * 1.8)
                height = max(280.0, float(size_pt.height()) * 1.8)
                scale = min(560.0 / width, 760.0 / height, 1.0)
                return max(120.0, width * scale), max(120.0, height * scale)
        return (420.0, 560.0)

    def _open_settings_popup(self) -> None:
        popup = self._ensure_settings_popup()
        popup.open_at(self._toolbar.settings_anchor_pos())

    def _ensure_settings_popup(self) -> SettingsPopup:
        popup = self._settings_popup
        if popup is not None:
            return popup

        from ..ui.settings_popup import SettingsPopup

        popup = SettingsPopup(self)
        popup.new_notebook_requested.connect(self._new_notebook)
        popup.open_notebook_requested.connect(self._on_open_notebook)
        popup.save_notebook_requested.connect(self._save)
        popup.save_as_notebook_requested.connect(self._save_as)
        popup.export_pdf_requested.connect(self._export_pdf)
        popup.print_requested.connect(self._print_notebook)
        popup.export_copy_requested.connect(self._export_workspace_copy)
        popup.settings_requested.connect(self._open_settings_window)
        popup.shortcuts_requested.connect(self._open_shortcuts_dialog)
        popup.guided_tour_requested.connect(
            lambda: self._open_settings_window("help")
        )
        self._settings_popup = popup
        popup.update_theme(self._palette, self._theme_is_dark)
        return popup

    # ── Settings window ──────────────────────────────────────────────
    def _open_settings_window(self, category: str = "") -> None:
        self._hide_settings_popup()  # not _dismiss_settings: we are the window
        self._show_canvas()
        window = self._ensure_settings_window()
        already_open = window.is_open()
        window.set_theme(self._theme_is_dark, self._palette)
        self._sync_settings_window_from_state()
        self._refresh_gh_account()
        if category:
            window.show_category(category)
        window.open_animated()
        self._position_settings_window()
        if not already_open:
            window.play_open()
            # Watch every press in the app so a click anywhere else dismisses us.
            QApplication.instance().installEventFilter(self)

    def _ensure_settings_window(self) -> SettingsWindow:
        window = self._settings_window
        if window is not None:
            return window

        from ..ui.settings_window import SettingsWindow

        window = SettingsWindow(self._view.viewport())
        window.hide()
        window.closed.connect(self._on_settings_window_closed)
        window.history_settings_requested.connect(self._open_history_settings_panel)
        window.antialiasing_toggled.connect(self._on_antialiasing_toggled)
        window.smooth_images_toggled.connect(self._on_smooth_images_toggled)
        window.render_mode_changed.connect(self._on_render_mode_changed)
        window.page_layout_changed.connect(self._on_page_layout_changed)
        window.stroke_recognition_mode_changed.connect(
            self._on_stroke_recognition_mode_changed
        )
        window.pen_stabilization_changed.connect(self._on_pen_stabilization_changed)
        window.pressure_smoothing_changed.connect(self._on_pressure_smoothing_changed)
        window.ignore_touch_while_pen_active_toggled.connect(
            self._on_ignore_touch_while_pen_active_toggled
        )
        window.theme_mode_changed.connect(self._on_theme_mode_changed)
        window.ui_style_changed.connect(self._on_ui_style_changed)
        window.accent_changed.connect(self._on_accent_changed)
        window.sidebar_side_changed.connect(self._on_sidebar_side_changed)
        window.graph_plotter_requested.connect(self._open_graph_plotter)
        window.graph_view_requested.connect(self._open_graph_view)
        window.presentation_panel_requested.connect(self._open_presentation_panel)
        window.year_in_ink_requested.connect(self._open_year_in_ink)
        window.shortcuts_requested.connect(self._open_shortcuts_dialog)
        window.tour_requested.connect(self.start_tour_chapter)
        window.daily_pages_toggled.connect(self._on_daily_pages_toggled)
        window.math_suggestions_toggled.connect(self._on_math_suggestions_toggled)
        window.voice_assistant_toggled.connect(self._on_voice_assistant_toggled)
        window.plots_3d_toggled.connect(self._on_plots_3d_toggled)
        window.handwriting_search_toggled.connect(
            self._on_handwriting_search_toggled
        )
        window.handwriting_reindex_requested.connect(
            self._on_handwriting_reindex_requested
        )
        window.mcp_access_toggled.connect(self._on_mcp_access_toggled)
        window.mcp_read_only_toggled.connect(self._on_mcp_read_only_toggled)
        window.mcp_add_to_claude_requested.connect(self._add_mcp_to_claude_code)
        window.publish_requested.connect(self._publish_to_web)
        window.publish_preview_requested.connect(self._preview_site)
        window.unpublish_requested.connect(self._unpublish_site)
        window.publish_status_requested.connect(self._check_published_site)
        window.publish_text_mode_changed.connect(self._on_publish_text_mode_changed)
        window.publish_private_toggled.connect(self._on_publish_private_toggled)
        window.update_check_requested.connect(self._on_update_check_requested)
        window.update_apply_requested.connect(self._on_update_apply_requested)
        window.update_check_on_launch_toggled.connect(
            self._on_update_check_on_launch_toggled
        )
        self._settings_window = window
        return window

    def _position_settings_window(self) -> None:
        window = self._settings_window
        if window is None or not window.isVisible():
            return
        viewport = self._view.viewport()
        card_w = min(window.CARD_W, max(320, viewport.width() - 24))
        card_h = min(window.preferred_card_height(), max(260, viewport.height() - 56))
        window.set_card_size(card_w, card_h)
        x = max(12, (viewport.width() - card_w) // 2)
        y = max(12, (viewport.height() - card_h) // 2)
        window.move_card(x, y)
        self._refresh_overlay_backdrop(window)

    def _on_settings_window_closed(self) -> None:
        self._release_overlay_filter()
        self._return_focus_to_canvas()

    # ── Updates ──────────────────────────────────────────────────────
    def _push_update_status(self) -> None:
        window = self._settings_window
        if window is None:
            return
        window.set_update_status(
            self._update_checker.status,
            busy=self._update_checker.busy,
            pending_version=self._update_checker.pending_version(),
        )

    def _on_update_status(self, status) -> None:
        self._toolbar.set_update_available(status.available)
        self._push_update_status()

    def _on_update_busy_changed(self, _busy: bool) -> None:
        self._push_update_status()

    def _on_update_check_requested(self) -> None:
        self._update_checker.check(force=True)

    def _on_update_check_on_launch_toggled(self, enabled: bool) -> None:
        set_pref("update_check_on_launch", enabled)

    def _on_update_apply_requested(self) -> None:
        """Hand the update to a process that outlives us, then quit.

        The app never rewrites its own source while running — see
        :mod:`src.updater`. closeEvent is what saves the notebook, the session
        and a history anchor, and the runner waits for this process to exit
        before it touches a file, so quitting *is* the save step.
        """
        from ..updater import request_update_on_quit

        if not request_update_on_quit():
            glass_warn(
                self,
                "Could not start the update",
                "Penultimate could not launch the updater.",
                detail="Run `penultimate update` in a terminal instead.",
            )
            return
        self._update_checker.forget_pending()
        self.close()

    def _set_autosave_interval(self, interval_ms: int) -> None:
        self._autosave_interval_ms = interval_ms
        set_pref("autosave_interval_ms", interval_ms)
        if interval_ms <= 0:
            self._autosave_timer.stop()
            return
        self._autosave_timer.start(interval_ms)

    # ── History settings ─────────────────────────────────────────────
    def _open_history_settings_panel(self) -> None:
        self._dismiss_settings()
        self._show_canvas()
        if self._history_settings_panel is None:
            from ..ui.history_settings_panel import HistorySettingsPanel

            panel = HistorySettingsPanel(self._view.viewport())
            panel.hide()
            panel.closed.connect(self._on_history_settings_closed)
            panel.autosave_changed.connect(self._set_autosave_interval)
            panel.interval_changed.connect(self._on_history_interval_changed)
            panel.retention_changed.connect(
                lambda days: self._set_history_pref("history_retention_days", days)
            )
            panel.budget_changed.connect(
                lambda mb: self._set_history_pref("history_max_mb", mb)
            )
            panel.external_toggled.connect(self._on_history_external_toggled)
            panel.snapshot_now_requested.connect(self._on_snapshot_now)
            panel.trash_retention_changed.connect(self._on_trash_retention_changed)
            self._history_settings_panel = panel

        panel = self._history_settings_panel
        already_open = panel.is_open()
        panel.set_theme(self._theme_is_dark, self._palette)
        panel.set_options(
            autosave_ms=self._autosave_interval_ms,
            interval_min=self._history_interval_min(),
            retention_days=int(get_pref("history_retention_days")),
            budget_mb=int(get_pref("history_max_mb")),
            external=self._history_external(),
            trash_retention_days=self._trash_retention_days(),
        )
        panel.open_animated()
        self._position_history_settings_panel()
        self._refresh_history_status()
        if not already_open:
            panel.play_open()
            QApplication.instance().installEventFilter(self)

    def _position_history_settings_panel(self) -> None:
        panel = self._history_settings_panel
        if panel is None or not panel.isVisible():
            return
        viewport = self._view.viewport()
        wanted = panel.preferred_card_height()
        card_h = min(wanted, max(240, viewport.height() - 56))
        panel.set_card_size(panel.CARD_W, card_h)
        x = max(12, (viewport.width() - panel.CARD_W) // 2)
        y = max(12, (viewport.height() - card_h) // 2)
        panel.move_card(x, y)
        self._refresh_overlay_backdrop(panel)

    def _on_history_settings_closed(self) -> None:
        self._release_overlay_filter()
        self._return_focus_to_canvas()

    def _set_history_pref(self, key: str, value: int) -> None:
        set_pref(key, value)
        self._prune_history()
        self._refresh_history_status()

    def _on_history_interval_changed(self, minutes: int) -> None:
        set_pref("history_interval_min", minutes)
        # Turning history back on should not wait out a stale floor from the
        # last time it ran.
        self._last_snapshot_at = 0.0
        self._refresh_history_status()

    def _on_history_external_toggled(self, external: bool) -> None:
        """Move the store, rather than orphaning what is already recorded."""
        if not self.current_workspace_path or external == self._history_external():
            return
        source = history_dir(self.current_workspace_path, external=not external)
        target = history_dir(self.current_workspace_path, external=external)
        set_pref("history_external", external)
        if source.is_dir() and not target.exists():
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(source), str(target))
            except OSError as exc:
                print(f"Moving history failed: {exc}")
        self._refresh_history_status()

    def _on_snapshot_now(self) -> None:
        self._autosave()
        taken = self._snapshot_history("manual", force=True)
        self._refresh_history_status()
        if taken is None:
            glass_info(
                self,
                "Version History",
                "Nothing has changed since the last version was stored.",
            )

    def _on_trash_retention_changed(self, days: int) -> None:
        set_pref("trash_retention_days", days)
        self._purge_expired_trash()
        self._refresh_history_status()

    def _refresh_history_status(self) -> None:
        """The "what is this costing me" line: the honest answer, measured."""
        panel = self._history_settings_panel
        if panel is None:
            return
        if not self.current_workspace_path:
            panel.set_status("Open a notebook to store versions.")
            return
        if self._history_interval_min() <= 0:
            panel.set_status("History is off. No versions are being stored.")
            return
        try:
            external = self._history_external()
            entries = list_snapshots(self.current_workspace_path, external=external)
            used = history_usage_bytes(self.current_workspace_path, external=external)
        except Exception:
            panel.set_status("")
            return
        if not entries:
            panel.set_status("No versions stored yet.")
            return
        from ..ui.trash_panel import format_age

        kept = "1 snapshot" if len(entries) == 1 else f"{len(entries)} snapshots"
        panel.set_status(
            f"Last saved {format_age(entries[0]['created_at'])} · "
            f"{kept} kept · using {_format_bytes(used)}"
        )

    def _export_workspace_copy(self) -> None:
        """Zip the whole notebook folder — the answer to losing the disk.

        Deliberately not a sync feature: one file, chosen by the user, that any
        backup they already have will pick up.
        """
        if not self.current_workspace_path:
            return
        source = Path(self.current_workspace_path)
        suggested = str(
            Path.home() / f"{source.name}-{datetime.now():%Y%m%d}.zip"
        )
        path, _ = QFileDialog.getSaveFileName(
            self, "Export a Full Copy", suggested, "Zip archives (*.zip)"
        )
        if not path:
            return
        self._autosave()
        target = Path(path)
        if target.suffix.lower() == ".zip":
            target = target.with_suffix("")
        try:
            archive = shutil.make_archive(str(target), "zip", root_dir=str(source))
        except (OSError, shutil.Error) as exc:
            glass_warn(self, "Export Copy", f"Could not write the copy:\n{exc}")
            return
        glass_info(self, "Export Copy", "Copied the notebook to", path=str(archive))

    def _on_antialiasing_toggled(self, enabled: bool) -> None:
        self._antialiasing_enabled = enabled
        set_pref("antialiasing", enabled)
        self._refresh_canvas_settings()

    def _on_smooth_images_toggled(self, enabled: bool) -> None:
        self._smooth_images_enabled = enabled
        set_pref("smooth_images", enabled)
        self._refresh_canvas_settings()

    def _apply_render_mode(self) -> None:
        self._refresh_canvas_settings()

    def _on_render_mode_changed(self, mode: str) -> None:
        self._render_mode = mode
        set_pref("render_mode", mode)
        # Kept in step so a downgrade to an older build still starts up sane:
        # there, "compatibility" has to land on the one setting that was safe.
        set_pref("full_redraw", mode == "compatibility")
        self._apply_render_mode()

    def _on_page_layout_changed(self, layout: PageLayout) -> None:
        page = self._scene.current_page
        if page is None or page.layout == layout:
            self._sync_background_controls_from_current_page()
            return
        page.layout = layout
        self._notebook.touch()
        self._save_current_page_metadata(page)
        self._scene.load_page(page)
        if page.size_px is not None:
            self._view.fit_to_page()
        self._sync_background_controls_from_current_page()
        self._sync_settings_window_from_state()

    def _on_eraser_radius_changed(self, radius: float) -> None:
        self._eraser_radius = radius
        set_pref("eraser_radius", radius)
        if self._current_tool_type == ToolType.ERASER:
            self._toolbar.set_current_width(radius)
            self._apply_tool()

    def _on_page_selected(self, section_uid: str, page_uid: str) -> None:
        page = self._notebook.find_page(section_uid, page_uid)
        # Tell the walker before anything loads: it must never close the page
        # somebody is about to look at.
        if self._ink_indexer is not None:
            self._ink_indexer.set_current_page(page_uid)
            self._ink_indexer.note_activity()
        if page is not None:
            holder = self._pane_for_page(page)
            if holder is not None and holder is not self._pane:
                # The other half already has it. Go there, rather than put one
                # Page model on two live canvases — both would edit the same
                # lists and whichever saved last would win.
                self._set_active_pane(self._panes.index(holder))
                return
            # Already on this canvas — re-selecting it in the sidebar, or the
            # split handing the highlight back, must not rebuild the scene
            # under a caret or a press in flight. Everything below still runs:
            # the toolbar has to agree with the page either way.
            if self._scene.current_page is not page:
                # Write the page being left behind first. Autosave only ever
                # writes what is open, so the edits of the last few seconds
                # would otherwise sit in memory with nothing left to write
                # them — and a page held unsaved is also a page another device
                # cannot safely update underneath us.
                self._autosave()
                if not page.is_loaded and self.current_workspace_path:
                    page.load_content(self.current_workspace_path)
                self._scene.load_page(page)
                self._frame_page(self._pane)
            self._sync_background_controls_from_current_page()
            self._toolbar.set_ruler_style(page.ruler_style)
            self._sync_settings_window_from_state()
            self._persist_session()
            self._maybe_show_tip()
            # In fullscreen the sidebar is summoned for one errand; picking the
            # page is the errand finishing, so give the canvas its width back.
            if self._is_fullscreen and self._sidebar.isVisible():
                self._set_sidebar_visible(False, persist=False)

    def _on_no_page_selected(self) -> None:
        if self._daily_pages_enabled:
            self._open_today_daily_page()
            return
        self._scene.clear_active_page()
        self._sync_background_controls_from_current_page()
        self._sync_settings_window_from_state()

    def _on_new_section(self) -> None:
        section = self._notebook.add_section(
            Section(title=f"Section {len(self._notebook.sections) + 1}")
        )
        if self.current_workspace_path:
            save_workspace(self.current_workspace_path, self._notebook)
        self._sidebar.refresh()
        self._sidebar.select_section(section.uid)

    def _on_new_subsection(self, parent_uid: str) -> None:
        parent = self._notebook.find_section(parent_uid)
        if parent is None:
            return
        child_count = len(self._notebook.child_sections(parent_uid))
        section = self._notebook.add_section(
            Section(title=f"Subsection {child_count + 1}")
        )
        # Nested by set_section_parent rather than by hand, so the flat list is
        # put in the order the sidebar draws it at the same time.
        self._notebook.set_section_parent(section.uid, parent_uid)
        if self.current_workspace_path:
            save_workspace(self.current_workspace_path, self._notebook)
        self._sidebar.refresh()
        self._sidebar.select_section(section.uid)

    def _on_move_section_requested(self, section_uid: str, parent_uid: str) -> None:
        if not self._notebook.set_section_parent(section_uid, parent_uid or None):
            return
        if self.current_workspace_path:
            save_workspace_metadata_checkpoint(
                self.current_workspace_path, self._notebook
            )
        self._sidebar.refresh()
        self._sidebar.select_section(section_uid)

    def _on_new_page(self, section_uid: str) -> None:
        section = self._notebook.find_section(section_uid)
        if section is None:
            return

        page = self._notebook.add_page(
            Page(title=f"Page {len(section.pages) + 1}"),
            section_uid=section_uid,
        )
        if self.current_workspace_path:
            save_page(self.current_workspace_path, section.title, page, section.uid)
        self._sidebar.refresh()
        self._sidebar.select_page(section_uid, page.uid)

    def _on_add_page_below_requested(self, layout_value: str = "") -> None:
        page = self._scene.current_page
        if page is None:
            return

        # The button only exists on fixed layouts, and it always stacks another
        # sheet onto *this* page — never a new page in the section. An empty
        # layout_value repeats the page's own format; anything else stacks a
        # sheet at that format's real size.
        if page.size_px is None:
            return

        requested_layout: PageLayout | None = None
        if layout_value:
            try:
                requested_layout = PageLayout(layout_value)
            except ValueError:
                requested_layout = None

        page.add_sheet(requested_layout)
        self._notebook.touch()
        self._save_current_page_metadata(page)
        self._scene.recalculate_scene_rect()
        self._scene.update()

    def _on_remove_last_sheet_requested(self) -> None:
        page = self._scene.current_page
        if page is None or page.size_px is None:
            return
        if not page.remove_last_sheet():
            return
        self._notebook.touch()
        self._save_current_page_metadata(page)
        self._scene.recalculate_scene_rect()
        self._scene.update()

    def _save_current_page_metadata(self, page: Page) -> None:
        # Everything that reaches here is the user reshaping the page itself —
        # its layout, a sheet added or taken away — so it is an edit whether or
        # not there is a workspace to write it to yet.
        page.touch()
        if not self.current_workspace_path:
            return
        section = next(
            (s for s in self._notebook.sections if any(p.uid == page.uid for p in s.pages)),
            None,
        )
        if section is not None:
            save_page(self.current_workspace_path, section.title, page, section.uid)

    def _on_delete_current_page_from_canvas(self) -> None:
        page = self._scene.current_page
        if page is None:
            return
        for section in self._notebook.sections:
            for candidate in section.pages:
                if candidate.uid == page.uid:
                    self._on_delete_page_requested(section.uid, page.uid)
                    return

    def _find_section(self, section_uid: str):
        for section in self._notebook.sections:
            if section.uid == section_uid:
                return section
        return None

    def _find_page_location(self, page_uid: str) -> tuple[str, str] | None:
        for section in self._notebook.sections:
            for page in section.pages:
                if page.uid == page_uid:
                    return section.uid, page.uid
        return None

    def _reselect_after_delete(
        self,
        *,
        keep_page_uid: str | None,
        fallback_section_uid: str | None,
        fallback_page_uid: str | None,
    ) -> None:
        self._sidebar.refresh()

        if keep_page_uid is not None:
            keep_location = self._find_page_location(keep_page_uid)
            if keep_location is not None:
                self._sidebar.select_page(*keep_location)
                self._drop_orphaned_pane()
                return

        if fallback_section_uid is not None and fallback_page_uid is not None:
            if (
                self._notebook.find_page(fallback_section_uid, fallback_page_uid)
                is not None
            ):
                self._sidebar.select_page(fallback_section_uid, fallback_page_uid)
                self._drop_orphaned_pane()
                return

        if self._sidebar.select_first_page():
            self._drop_orphaned_pane()
            return
        self._scene.clear_active_page()
        self._drop_orphaned_pane()
        self._sync_settings_window_from_state()

    def _on_delete_page_requested(self, section_uid: str, page_uid: str) -> None:
        section = self._notebook.find_section(section_uid)
        page = self._notebook.find_page(section_uid, page_uid)
        if section is None or page is None:
            return

        if not glass_confirm(self, "Delete Page", f'Delete page "{page.title}"?'):
            return

        current_page_uid = (
            self._scene.current_page.uid
            if self._scene.current_page is not None
            else None
        )
        keep_page_uid = current_page_uid if current_page_uid != page_uid else None

        deleted_index = next(
            (
                index
                for index, candidate in enumerate(section.pages)
                if candidate.uid == page_uid
            ),
            -1,
        )
        fallback_page_uid: str | None = None
        if deleted_index >= 0 and len(section.pages) > 1:
            if deleted_index + 1 < len(section.pages):
                fallback_page_uid = section.pages[deleted_index + 1].uid
            else:
                fallback_page_uid = section.pages[deleted_index - 1].uid

        if not self._notebook.remove_page(section_uid, page_uid):
            return

        if self.current_workspace_path:
            delete_page_file(
                self.current_workspace_path, section.title, page_uid, section.uid
            )
            self._refresh_trash_count()

        self._reselect_after_delete(
            keep_page_uid=keep_page_uid,
            fallback_section_uid=section_uid,
            fallback_page_uid=fallback_page_uid,
        )

    def _on_delete_section_requested(self, section_uid: str) -> None:
        section = self._notebook.find_section(section_uid)
        if section is None:
            return

        doomed = self._notebook.section_subtree(section_uid)
        page_count = sum(len(candidate.pages) for candidate in doomed)
        nested = len(doomed) - 1
        if nested:
            body = (
                f"The section goes, with the {nested} "
                f"{'subsection' if nested == 1 else 'subsections'} inside it "
                f"and all {page_count} {'page' if page_count == 1 else 'pages'}."
            )
        else:
            label = "page goes" if page_count == 1 else "pages go"
            body = f"The section goes, and its {page_count} {label} with it."
        if not glass_confirm(
            self,
            f"Delete “{section.title}”?",
            body,
            detail=self._trash_window_note(),
        ):
            return

        self._snapshot_before("delete-section")

        current_page_uid = (
            self._scene.current_page.uid
            if self._scene.current_page is not None
            else None
        )
        # Against the whole branch, not just its root: the open page may be in
        # a subsection, and that goes too.
        doomed_uids = {candidate.uid for candidate in doomed}
        keep_page_uid = None
        if current_page_uid is not None:
            keep_location = self._find_page_location(current_page_uid)
            if keep_location is not None and keep_location[0] not in doomed_uids:
                keep_page_uid = current_page_uid

        fallback_page_uid: str | None = None
        fallback_section_uid: str | None = None
        section_index = next(
            (
                index
                for index, candidate in enumerate(self._notebook.sections)
                if candidate.uid == section_uid
            ),
            -1,
        )
        if section_index >= 0:
            neighbor_sections = (
                self._notebook.sections[section_index + 1 :]
                + self._notebook.sections[:section_index]
            )
            for candidate in neighbor_sections:
                if candidate.uid in doomed_uids:
                    continue
                if candidate.pages:
                    fallback_section_uid = candidate.uid
                    fallback_page_uid = candidate.pages[0].uid
                    break

        if not self._notebook.remove_section_tree(section_uid):
            return

        if self.current_workspace_path:
            # Outermost first, so a subsection is in the trash before the branch
            # it hung off stops being able to name it.
            for candidate in doomed:
                delete_section_dir(
                    self.current_workspace_path, candidate.title, candidate.uid
                )
            self._refresh_trash_count()

        self._reselect_after_delete(
            keep_page_uid=keep_page_uid,
            fallback_section_uid=fallback_section_uid,
            fallback_page_uid=fallback_page_uid,
        )

    def _on_duplicate_page_requested(self, section_uid: str, page_uid: str) -> None:
        page = self._notebook.find_page(section_uid, page_uid)
        if page is not None and not page.is_loaded and self.current_workspace_path:
            page.load_content(self.current_workspace_path)

        duplicate = self._notebook.duplicate_page(section_uid, page_uid)
        if duplicate is None:
            return

        if self.current_workspace_path:
            section = self._notebook.find_section(section_uid)
            if section is not None:
                save_page(
                    self.current_workspace_path, section.title, duplicate, section.uid
                )

        self._sidebar.refresh()
        self._sidebar.select_page(section_uid, duplicate.uid)

    def _on_move_page_requested(self, page_uid: str, target_section_uid: str) -> None:
        current_page_uid = (
            self._scene.current_page.uid
            if self._scene.current_page is not None
            else None
        )
        old_location = self._find_page_location(page_uid)
        moved_location = self._notebook.move_page_to_section(
            page_uid, target_section_uid
        )
        if moved_location is None:
            return

        if old_location is not None and self.current_workspace_path:
            old_section = self._notebook.find_section(old_location[0])
            target_section = self._notebook.find_section(target_section_uid)
            if old_section is not None and target_section is not None:
                move_page_file(
                    self.current_workspace_path,
                    page_uid,
                    old_section.title,
                    target_section.title,
                    old_section.uid,
                    target_section.uid,
                )

        moved_page = self._notebook.find_page(*moved_location)
        if moved_page is not None and self.current_workspace_path:
            target_section = self._notebook.find_section(target_section_uid)
            if target_section is not None:
                dir_name = section_dir_name(
                    self.current_workspace_path,
                    target_section.title,
                    target_section.uid,
                )
                moved_page.file_path = str(
                    (
                        Path(self.current_workspace_path)
                        / dir_name
                        / f"{page_uid}.page"
                    ).resolve()
                )

        self._sidebar.refresh()
        if current_page_uid == page_uid:
            self._sidebar.select_page(*moved_location)
            return

        if current_page_uid is not None:
            keep_location = self._find_page_location(current_page_uid)
            if keep_location is not None:
                self._sidebar.select_page(*keep_location)
                return

        self._sidebar.select_page(*moved_location)

    def _on_export_page_requested(self, section_uid: str, page_uid: str) -> None:
        page = self._notebook.find_page(section_uid, page_uid)
        if page is None:
            return
        filename = self._safe_export_filename(page.title)
        self._export_pages_to_pdf([page], filename, "Export Page")

    def _section_tree_pages(self, section_uid: str) -> list[Page]:
        """Every page under a section, its subsections included, in reading order."""
        return [
            page
            for branch in self._notebook.section_subtree(section_uid)
            for page in branch.pages
        ]

    def _on_export_section_requested(self, section_uid: str) -> None:
        section = self._notebook.find_section(section_uid)
        if section is None:
            return
        pages = self._section_tree_pages(section_uid)
        if not pages:
            glass_info(
                self, "Export Section", "This section has no pages to export."
            )
            return
        filename = self._safe_export_filename(section.title)
        self._export_pages_to_pdf(pages, filename, "Export Section")

    def _on_page_renamed(self, section_uid: str, page_uid: str, new_title: str) -> None:
        page = self._notebook.find_page(section_uid, page_uid)
        if page:
            page.title = new_title
            # A title is the one part of a page that can be rewritten without
            # the canvas hearing about it: the rename signals carry no
            # content_changed, so autosave would never stamp this one.
            page.touch()
            self._notebook.touch()
            current = self._scene.current_page
            if current is not None and current.uid == page_uid:
                self._scene.set_page_header_title(new_title, emit_signal=False)
        if self.current_workspace_path:
            if page:
                section = self._notebook.find_section(section_uid)
                if section is not None:
                    rename_page(
                        self.current_workspace_path, section.title, page, section.uid
                    )

    def _on_section_renamed(self, section_uid: str, new_title: str) -> None:
        if self.current_workspace_path:
            section = self._notebook.find_section(section_uid)
            if section is not None:
                rename_section(
                    self.current_workspace_path, section.title, new_title, section.uid
                )

    def _on_delete_empty_sections_requested(self) -> None:
        # A page-less section that still holds subsections is a folder, not a
        # leftover — the model decides which is which.
        doomed_uids = set(self._notebook.empty_section_uids())
        empty_sections = [
            section for section in self._notebook.sections
            if section.uid in doomed_uids
        ]
        if not empty_sections:
            glass_info(
                self, "Delete Empty Sections", "No empty sections found."
            )
            return

        count = len(empty_sections)
        label = "section" if count == 1 else "sections"
        if not glass_confirm(
            self, "Delete Empty Sections", f"Delete {count} empty {label}?"
        ):
            return

        self._snapshot_before("delete-empty-sections")

        current_page_uid = (
            self._scene.current_page.uid
            if self._scene.current_page is not None
            else None
        )
        removed_uids = self._notebook.remove_empty_sections()
        if not removed_uids:
            return

        if self.current_workspace_path:
            for empty_section in empty_sections:
                delete_section_dir(
                    self.current_workspace_path, empty_section.title, empty_section.uid
                )
            self._refresh_trash_count()

        self._sidebar.refresh()
        if current_page_uid is not None:
            keep_location = self._find_page_location(current_page_uid)
            if keep_location is not None:
                self._sidebar.select_page(*keep_location)
                return
        if self._sidebar.select_first_page():
            self._drop_orphaned_pane()
            return
        self._scene.clear_active_page()
        self._drop_orphaned_pane()
        self._sync_settings_window_from_state()

    def _on_scene_page_title_changed(self, title: str) -> None:
        page = self._scene.current_page
        if page is None:
            return
        page.title = title
        page.touch()
        self._notebook.touch()

        section = None
        for s in self._notebook.sections:
            if any(candidate.uid == page.uid for candidate in s.pages):
                section = s
                break
        if section is None:
            return

        self._sidebar.update_page_title(section.uid, page.uid, title)
        if self.current_workspace_path:
            rename_page(self.current_workspace_path, section.title, page, section.uid)

    # ── File operations ──────────────────────────────────────────────

    def _notebook_dialog_dir(self, *, ensure_notebooks_dir: bool) -> str:
        if self.current_workspace_path:
            return str(Path(self.current_workspace_path).expanduser().parent)

        notes_root = Path.home() / "Documents" / "notes"
        notebooks_dir = notes_root / "notebooks"

        if ensure_notebooks_dir:
            try:
                notebooks_dir.mkdir(parents=True, exist_ok=True)
                return str(notebooks_dir)
            except OSError:
                return str(notes_root)

        if notebooks_dir.exists():
            return str(notebooks_dir)
        return str(notes_root)

    def _save(self) -> None:
        if self.current_workspace_path:
            self._scene.sync_text_items_to_model()
            save_workspace(self.current_workspace_path, self._notebook)
            self._mark_clean()
        else:
            self._save_as()

    def _save_as(self) -> None:
        self._scene.sync_text_items_to_model()
        path = QFileDialog.getExistingDirectory(
            self,
            "Save Workspace As",
            self._notebook_dialog_dir(ensure_notebooks_dir=True),
        )
        if path:
            self.current_workspace_path = path
            self._watcher.pause()
            save_workspace(path, self._notebook)
            self._mark_clean()
            settings = QSettings("Penultimate", "NoteTaking")
            settings.setValue("last_workspace_path", path)
            recent_notebooks.remember(path, name=self._notebook.title)
            self.setWindowTitle(f"penultimate — {Path(path).name}")
            self._sidebar.set_workspace_path(path)
            self._watcher.set_workspace(path)
            self._watcher.resume()

    def _export_pdf(self) -> None:
        self._scene.sync_text_items_to_model()

        pages = [page for section in self._notebook.sections for page in section.pages]
        if not pages:
            glass_info(self, "Export", "There are no pages to export.")
            return

        default_name = self._safe_export_filename(self._notebook.title)
        self._export_pages_to_pdf(pages, default_name, "Export")

    # The save dialog's filter list *is* the format picker — choosing "PNG"
    # and choosing a name are one step instead of two.
    _EXPORT_FILTERS = (
        "PDF document (*.pdf);;"
        "PNG image (*.png);;"
        "SVG vector image (*.svg);;"
        "Web page (*.html)"
    )
    _FILTER_SUFFIX = {"PDF": ".pdf", "PNG": ".png", "SVG": ".svg", "Web": ".html"}

    def _export_pages_to_pdf(
        self, pages: list[Page], default_name: str, dialog_title: str
    ) -> None:
        if not pages:
            glass_info(self, dialog_title, "There are no pages to export.")
            return

        default_path = Path(self._notebook_dialog_dir(ensure_notebooks_dir=False))
        path, chosen = QFileDialog.getSaveFileName(
            self,
            dialog_title,
            str(default_path / f"{default_name}.pdf"),
            self._EXPORT_FILTERS,
        )
        if not path:
            return

        output_path = Path(path)
        # An explicit extension wins; otherwise the picked filter names it.
        suffix = output_path.suffix.lower()
        if suffix not in {".pdf", ".png", ".svg", ".html"}:
            suffix = self._FILTER_SUFFIX.get(chosen.split(" ")[0], ".pdf")
            output_path = output_path.with_suffix(suffix)

        try:
            if suffix == ".pdf":
                self._write_pages_pdf(output_path, pages)
                written = [output_path]
            elif suffix == ".html":
                written = [self._write_pages_site(output_path, pages)]
            else:
                written = self._write_pages_images(output_path, pages, suffix)
        except Exception as exc:
            glass_warn(self, dialog_title, f"Failed to export:\n{exc}")
            return

        if len(written) == 1:
            glass_info(self, dialog_title, "Exported to", path=str(written[0]))
        else:
            glass_info(
                self,
                dialog_title,
                f"Exported {len(written)} pages to",
                path=str(written[0].parent),
            )

    def _write_pages_images(
        self, output_path: Path, pages: list[Page], suffix: str
    ) -> list[Path]:
        """One image per page — PNG raster or SVG vector.

        Neither format has a concept of multiple pages, so a multi-page export
        gets numbered files next to the name the user picked.
        """
        output_path.parent.mkdir(parents=True, exist_ok=True)
        export_scene = self._build_export_scene()
        written: list[Path] = []
        try:
            for index, page in enumerate(pages, start=1):
                export_rect = self._load_page_into(export_scene, page)
                if len(pages) == 1:
                    target_path = output_path
                else:
                    target_path = output_path.with_name(
                        f"{output_path.stem}-{index:02d}{suffix}"
                    )

                if suffix == ".svg":
                    self._render_scene_svg(export_scene, export_rect, target_path)
                else:
                    self._render_scene_png(export_scene, export_rect, target_path)
                written.append(target_path)
        finally:
            export_scene.clear_active_page()
        return written

    def _write_pages_site(
        self, output_path: Path, pages: list[Page], *, text_mode: str | None = None
    ) -> Path:
        """Every page as a small static website, returning its index.

        A website is a folder, not a file, so the name picked in the save dialog
        names the *folder* and the link to open is the ``index.html`` inside it.

        Pages are grouped back into their sections rather than published as a
        flat list: the section is how the notebook is organised, so it is what
        the contents page should show.
        """
        if text_mode is None:
            text_mode = str(get_pref("publish_text_mode"))

        wanted = {page.uid for page in pages}
        export_scene = self._build_export_scene()
        sections: list[RenderedSection] = []
        try:
            for section in self._notebook.sections:
                rendered = [
                    render_page(
                        export_scene,
                        page,
                        self._load_page_into(export_scene, page),
                        text_mode=text_mode,
                        workspace=self.current_workspace_path,
                    )
                    for page in section.pages
                    if page.uid in wanted
                ]
                if rendered:
                    sections.append(
                        RenderedSection(section.uid, section.title, rendered)
                    )
        finally:
            export_scene.clear_active_page()

        root = output_path.with_suffix("")
        build_site(
            root,
            title=self._notebook.title,
            sections=sections,
            text_mode=text_mode,
        )
        return root / "index.html"

    # 2x keeps ink crisp when the PNG is zoomed or dropped into a document,
    # while staying well clear of any single-image memory cliff.
    _PNG_SCALE = 2.0

    def _render_scene_png(
        self, scene: CanvasScene, export_rect: QRectF, target_path: Path
    ) -> None:
        width = max(1, round(export_rect.width() * self._PNG_SCALE))
        height = max(1, round(export_rect.height() * self._PNG_SCALE))
        image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)

        painter = QPainter()
        if not painter.begin(image):
            raise RuntimeError("Could not initialize the image painter.")
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            scene.render(
                painter, QRectF(0.0, 0.0, float(width), float(height)), export_rect
            )
        finally:
            painter.end()

        if not image.save(str(target_path), "PNG"):
            raise RuntimeError(f"Could not write {target_path}.")

    def _render_scene_svg(
        self, scene: CanvasScene, export_rect: QRectF, target_path: Path
    ) -> None:
        generator = QSvgGenerator()
        generator.setFileName(str(target_path))
        width = max(1, round(export_rect.width()))
        height = max(1, round(export_rect.height()))
        generator.setSize(QSize(width, height))
        generator.setViewBox(QRectF(0.0, 0.0, float(width), float(height)))
        generator.setTitle(self._notebook.title)
        generator.setDescription("Exported from penultimate")

        painter = QPainter()
        if not painter.begin(generator):
            raise RuntimeError("Could not initialize the SVG painter.")
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            scene.render(
                painter, QRectF(0.0, 0.0, float(width), float(height)), export_rect
            )
        finally:
            painter.end()

    # ── publishing to the web ─────────────────────────────────────────

    def _publish_scope_pages(self, dialog_title: str) -> list[Page] | None:
        """Ask what to publish, the way printing asks what to print.

        The whole notebook is never the default and never the only option: a
        notebook holds whatever its owner put in it, and this is the one action
        in the app that makes something public.
        """
        self._scene.sync_text_items_to_model()

        page = self._scene.current_page
        location = self._find_page_location(page.uid) if page is not None else None
        section = self._find_section(location[0]) if location is not None else None
        visible = [s for s in self._notebook.sections if not s.hidden]
        all_pages = [p for s in visible for p in s.pages]
        if not all_pages:
            glass_info(self, dialog_title, "There are no pages to publish.")
            return None

        choices: list[tuple[str, str]] = []
        if page is not None:
            choices.append(("This page", "page"))
        if section is not None and len(section.pages) > 1:
            choices.append((f"This section ({len(section.pages)})", "section"))
        choices.append((f"Whole notebook ({len(all_pages)})", "notebook"))

        scope = glass_choose(
            self,
            dialog_title,
            "What would you like to publish?",
            choices,
            detail="Anyone with the link can read it.",
            cancel_value=None,
        )
        if scope is None:
            return None
        if scope == "page" and page is not None:
            return [page]
        if scope == "section" and section is not None:
            return list(section.pages)

        # The whole notebook is the one scope that can publish something the
        # user has forgotten is in there, so it is asked about twice.
        named = ", ".join(s.title for s in visible[:4])
        if len(visible) > 4:
            named += f" and {len(visible) - 4} more"
        if not glass_confirm(
            self,
            dialog_title,
            f"All {len(all_pages)} pages?",
            detail=named,
            confirm="Publish everything",
            destructive=False,
        ):
            return None
        return all_pages

    def _discard_previews(self) -> None:
        """Throw away the preview sites built this session."""
        for directory in self._preview_dirs:
            shutil.rmtree(directory, ignore_errors=True)
        self._preview_dirs.clear()

    def _preview_site(self) -> None:
        """Build the site into a scratch folder and open it in a browser.

        Where you find out whether the words sit where they should, and exactly
        what would become public, before any of it does.
        """
        pages = self._publish_scope_pages("Preview")
        if pages is None:
            return

        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        target = Path(tempfile.mkdtemp(prefix="penultimate-preview-"))
        try:
            index = self._write_pages_site(target / "preview.html", pages)
        except Exception as exc:
            glass_warn(self, "Preview", f"Could not build the preview:\n{exc}")
            return

        self._preview_dirs.append(target)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(index)))
        glass_info(
            self,
            "Preview",
            f"Built {len(pages)} page{'s' if len(pages) != 1 else ''}. "
            "Nothing has been published.",
            path=str(index),
        )

    def _publish_to_web(self) -> None:
        """Build the chosen pages and push them to GitHub Pages."""
        if not has_gh():
            glass_warn(
                self,
                "Publish",
                "Publishing needs the GitHub CLI, which is not installed.",
                detail="Install it from cli.github.com, then run `gh auth login`.",
            )
            return

        account = self._measure_gh_account()
        if account is None:
            glass_warn(
                self,
                "Publish",
                "The GitHub CLI is installed but not signed in.",
                detail="Run `gh auth login` in a terminal, then try again.",
            )
            return

        if self._publisher.busy():
            glass_info(self, "Publish", "A publish is already running.")
            return

        pages = self._publish_scope_pages("Publish")
        if pages is None:
            return

        repo = str(get_pref("publish_repo")) or repo_name_for(self._notebook.title)
        private = bool(get_pref("publish_private"))
        target = Target(
            owner=account,
            repo=repo,
            branch=str(get_pref("publish_branch")) or DEFAULT_BRANCH,
            private=private,
        )

        # The last thing said before it becomes public, and the one place the
        # address is shown before it exists.
        if not glass_confirm(
            self,
            "Publish",
            f"Publish {len(pages)} page{'s' if len(pages) != 1 else ''} to the web?",
            detail=(
                f"Anyone with the link can read them: {target.url}\n"
                f"The files go to a {'private' if private else 'public'} "
                f"repository, {target.slug}."
            ),
            confirm="Publish",
            destructive=False,
        ):
            return

        staging = Path(tempfile.mkdtemp(prefix="penultimate-publish-"))
        self._preview_dirs.append(staging)
        try:
            self._write_pages_site(staging / "site.html", pages)
        except Exception as exc:
            glass_warn(self, "Publish", f"Could not build the site:\n{exc}")
            return

        set_pref("publish_repo", target.repo)
        flush_prefs()
        self._publisher.start(staging / "site", target)

    def _on_publish_step(self, message: str) -> None:
        if self._settings_window is not None:
            self._settings_window.set_publish_message(message)

    def _on_publish_finished(self, result: object) -> None:
        if self._settings_window is not None:
            self._settings_window.set_publish_message("")
        if not result.ok:
            glass_warn(self, "Publish", "Could not publish:", detail=result.error)
            return

        # A declined site has an address that does not answer, so it is not
        # remembered as one: the page would offer a dead link, and "Take it
        # down" — which is enabled by having published something — would offer
        # to stop serving a site nobody is serving.
        set_pref("publish_last_url", "" if result.pages_declined else result.url or "")
        flush_prefs()
        self._sync_settings_window_from_state()

        if result.pages_declined:
            glass_info(
                self,
                "Publish",
                "The site is uploaded, but GitHub would not turn the web page on.",
                detail=(
                    "Serving a site from a private repository needs GitHub "
                    "Pro. Switch the repository back to public, or upgrade the "
                    f"plan. The files are in {result.target.slug}."
                    if result.target.private
                    else "The files are in "
                    f"{result.target.slug}, ready for Pages to be turned on."
                ),
            )
            return

        glass_info(
            self,
            "Publish",
            "Published. It can take a minute for the address to answer.",
            detail=result.url or result.target.url,
        )

    # ── printing ──────────────────────────────────────────────────────

    def _print_notebook(self) -> None:
        """Ask what to print before building a preview of it.

        The preview holds every page it renders in memory at once, so sending
        the whole notebook is a deliberate choice rather than what a shortcut
        does by default — and the counts are on the buttons to make it one.
        """
        self._scene.sync_text_items_to_model()

        page = self._scene.current_page
        location = self._find_page_location(page.uid) if page is not None else None
        section = self._find_section(location[0]) if location is not None else None
        all_pages = [p for s in self._notebook.sections for p in s.pages]

        choices: list[tuple[str, str]] = []
        if page is not None:
            choices.append(("This page", "page"))
        if section is not None and len(section.pages) > 1:
            choices.append((f"This section ({len(section.pages)})", "section"))
        choices.append((f"Whole notebook ({len(all_pages)})", "notebook"))

        # Nothing to ask when every option would print the same sheet.
        if len(choices) == 1 or len(all_pages) <= 1:
            scope = choices[0][1]
        else:
            scope = glass_choose(
                self,
                "Print",
                "What would you like to print?",
                choices,
                cancel_value=None,
            )
        if scope is None:
            return

        if scope == "page" and page is not None:
            self._print_pages([page], "Print Page")
        elif scope == "section" and section is not None:
            self._print_pages(list(section.pages), "Print Section")
        else:
            self._print_pages(all_pages, "Print")

    def _on_print_page_requested(self, section_uid: str, page_uid: str) -> None:
        page = self._find_page(section_uid, page_uid)
        if page is None:
            return
        self._scene.sync_text_items_to_model()
        self._print_pages([page], "Print Page")

    def _on_print_section_requested(self, section_uid: str) -> None:
        section = self._find_section(section_uid)
        if section is None:
            return
        self._scene.sync_text_items_to_model()
        self._print_pages(self._section_tree_pages(section_uid), "Print Section")

    def _print_pages(self, pages: list[Page], dialog_title: str) -> None:
        if not pages:
            glass_info(self, dialog_title, "There are no pages to print.")
            return

        from ..ui.print_dialog import PrintDialog, PrintOptions

        # One scene for the whole session: every preview reloads the page into
        # it, and building a CanvasScene per repaint is the expensive half.
        preview_scene = self._build_export_scene()
        # Which page that scene is currently holding, and how big it came out.
        # The dialog asks for a sheet count and then for a render of the same
        # page; without this each of those is a fresh load of its content.
        held: dict[str, object] = {"key": None, "rect": QRectF()}

        def export_rect_for(page: Page, include_header: bool) -> QRectF:
            key = (id(page), include_header)
            if held["key"] != key:
                preview_scene._suppress_page_header = not include_header
                held["rect"] = self._load_page_into(preview_scene, page)
                held["key"] = key
            return cast(QRectF, held["rect"])

        def sheets_of(page: Page, options: PrintOptions) -> tuple[list[QRectF], bool]:
            rect = export_rect_for(page, options.include_header)
            sheets = self._print_sheet_rects(page, rect)
            if options.split:
                return sheets, options.fit
            return [rect], self._one_sheet_fit(options.fit, len(sheets))

        def sheet_count(index: int, options: PrintOptions) -> int:
            page = pages[index]
            # A fixed page knows its stack without its content being read.
            rects = page.sheet_rects()
            if rects:
                return len(rects)
            return len(sheets_of(page, options)[0])

        def render(
            index: int, sheet: int, printer: QPrinter, size: QSize,
            options: PrintOptions,
        ) -> QPixmap | None:
            rects, fit = sheets_of(pages[index], options)
            source = rects[min(max(0, sheet), len(rects) - 1)]
            return self._render_print_preview(
                preview_scene, source, printer, size, options, fit=fit
            )

        try:
            request = PrintDialog(
                self,
                title=dialog_title,
                page_count=len(pages),
                render=render,
                sheet_count=sheet_count,
                can_split=any(self._page_splits(page) for page in pages),
                doc_name=self._safe_export_filename(self._notebook.title),
                start_dir=self._notebook_dialog_dir(ensure_notebooks_dir=False),
            ).exec()
        finally:
            preview_scene.clear_active_page()
        if request is None:
            return

        request.printer.setDocName(self._safe_export_filename(self._notebook.title))
        try:
            self._paint_pages_to_device(
                request.printer,
                [pages[index] for index in request.pages],
                fit_to_device=True,
                include_header=request.options.include_header,
                fit=request.options.fit,
                split=request.options.split,
            )
        except Exception as exc:
            glass_warn(self, dialog_title, f"Failed to print:\n{exc}")
            return

        if request.pdf_path:
            glass_info(self, dialog_title, "Saved to", path=request.pdf_path)

    # Layouts with no bottom edge. Printing one means cutting the roll into
    # pieces of paper, because nothing else says where a sheet ends.
    _BANDED_LAYOUTS = {
        PageLayout.SEMI_INFINITE,
        PageLayout.A4_INFINITE,
        PageLayout.A5_INFINITE,
    }

    @staticmethod
    def _one_sheet_fit(fit: bool, sheets: int) -> bool:
        """Whether a page printed on one piece of paper is shrunk to fit it.

        "Together" promises the whole page on a single sheet however tall it
        is, and "actual size" promises it at the size it was drawn — for a page
        that is several sheets tall those cannot both be kept, and cropping it
        to the paper keeps neither: a column of inserted PDF pages came out as
        the middle of page two with the rest of the PDF nowhere. The page that
        was asked for wins; a page that does fit is still printed 1:1.
        """
        return fit or sheets > 1

    @classmethod
    def _page_splits(cls, page: Page) -> bool:
        """Whether *page* could need more than one sheet — no content load.

        A column of inserted PDF cards is several pieces of paper on any
        layout, including the plain infinite canvas that is most notes' format
        — without this the choice is never offered there and a whole PDF is
        squeezed onto one sheet. A page still waiting on ``load_content()`` has
        no media to look at and answers from its stub alone.
        """
        if page.sheet_count > 1 or page.layout in cls._BANDED_LAYOUTS:
            return True
        return cls._pdf_card_column(page) is not None

    @classmethod
    def _print_sheet_rects(cls, page: Page, export_rect: QRectF) -> list[QRectF]:
        """The regions of *page* that each get their own piece of paper.

        A stacked page hands back its sheets — an A5 under an A4 really is
        smaller, and each goes on paper at its own size. A page holding an
        inserted PDF is cut between its cards. Anything else that only grows
        downward is cut into bands the height of its own format, all of them
        full height so every sheet comes out at the same scale.
        """
        rects = page.sheet_rects()
        if rects:
            return [QRectF(x, y, w, h) for x, y, w, h in rects]

        # Before the format's own bands, because a column of inserted PDF cards
        # is paper already — and it is paper on the plain infinite canvas too,
        # which has no bands of its own to fall back on.
        cards = cls._pdf_card_sheet_rects(page, export_rect)
        if cards is not None:
            return cards

        if page.layout not in cls._BANDED_LAYOUTS:
            return [QRectF(export_rect)]

        template = page.layout_template_size_px
        band = (
            float(template[1])
            if template is not None
            else PAGE_SIZES_MM[PageLayout.A4][1] * MM_TO_PX
        )
        # A stroke a few pixels past the fold is not worth a second sheet —
        # the same 2% of slack whether it is the first fold or the fourth.
        if band <= 0.0 or export_rect.height() <= band * 1.02:
            return [QRectF(export_rect)]
        count = max(1, ceil(export_rect.height() / band - 0.02))
        return [
            QRectF(export_rect.x(), export_rect.y() + index * band,
                   export_rect.width(), band)
            for index in range(count)
        ]

    @classmethod
    def _pdf_card_column(cls, page: Page) -> list[MediaItem] | None:
        """The inserted-PDF cards of *page* top to bottom, if it is a column.

        Shared with presentation, which reads the same column as a deck.
        """
        return page_deck.pdf_card_column(page)

    @classmethod
    def _pdf_card_sheet_rects(
        cls, page: Page, export_rect: QRectF
    ) -> list[QRectF] | None:
        """The sheets of a page that is an inserted PDF, or ``None`` if it isn't.

        Inserting a PDF's pages lays them out as a column of linked cards with a
        gap between each. Those cards are already pages of paper, and they are
        not the note format's height, so cutting the column at fixed intervals
        puts a fold through every one of them — a four-page PDF comes back as
        three or five sheets of halves. Cut it between the cards instead.

        The cuts run down the middle of each gap and tile the whole export rect,
        so ink written beside or between the cards goes with the card it is
        nearest rather than being dropped. Cards dragged into each other have no
        gap to cut down the middle of, so their sheets reach far enough to hold
        their whole card and overlap by as much as the cards do: the seam prints
        on both sheets rather than off the end of either.
        """
        cards = cls._pdf_card_column(page)
        if cards is None:
            return None

        folds = [
            (above.y + above.height + below.y) / 2.0
            for above, below in zip(cards, cards[1:])
        ]
        # Overlapping cards can put a fold at or above the one before it, and
        # sheets have to come off the page in order.
        if any(later <= earlier for earlier, later in zip(folds, folds[1:])):
            return None

        top = min(export_rect.top(), cards[0].y)
        bottom = max(export_rect.bottom(), cards[-1].y + cards[-1].height)
        edges = [top, *folds, bottom]
        sheets = []
        for index, card in enumerate(cards):
            sheet_top = min(edges[index], card.y)
            sheet_bottom = max(edges[index + 1], card.y + card.height)
            sheets.append(
                QRectF(
                    export_rect.x(),
                    sheet_top,
                    export_rect.width(),
                    sheet_bottom - sheet_top,
                )
            )
        return sheets

    def _render_print_preview(
        self,
        export_scene: CanvasScene,
        export_rect: QRectF,
        printer: QPrinter,
        size: QSize,
        options,
        fit: bool | None = None,
    ) -> QPixmap | None:
        """Draw one sheet of the loaded page as the printer's layout will place it.

        The whole paper is drawn, not just the printable area — the margin is
        the point of the preview, and a sheet with none looks different from a
        sheet with a centimetre of it. *fit* overrides the option of the same
        name for callers that have already resolved it against the page.
        """
        if fit is None:
            fit = options.fit
        layout = printer.pageLayout()
        paper = layout.fullRect(QPageLayout.Unit.Point)
        printable = layout.paintRect(QPageLayout.Unit.Point)
        if paper.width() <= 0.0 or paper.height() <= 0.0 or size.isEmpty():
            return None

        scale = min(size.width() / paper.width(), size.height() / paper.height())
        width = max(1, round(paper.width() * scale))
        height = max(1, round(paper.height() * scale))

        dpr = self.devicePixelRatioF()
        pixmap = QPixmap(round(width * dpr), round(height * dpr))
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(Qt.GlobalColor.white)

        painter = QPainter(pixmap)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            area = QRectF(
                (printable.x() - paper.x()) * scale,
                (printable.y() - paper.y()) * scale,
                printable.width() * scale,
                printable.height() * scale,
            )
            painter.setClipRect(area)
            # Points, not the printer's device pixels: the sheet is drawn at
            # `scale` px per point, and a note page is 96 px to the inch.
            target = self._page_target_rect(
                area.size(), export_rect, scale * 72.0 / 96.0, fit=fit
            )
            export_scene.render(painter, target.translated(area.topLeft()), export_rect)
        finally:
            painter.end()
        return pixmap

    @staticmethod
    def _safe_export_filename(title: str) -> str:
        cleaned = "".join(
            char if char.isalnum() or char in {" ", "-", "_"} else "_"
            for char in title.strip()
        ).strip()
        return cleaned or "notebook"

    def _write_notebook_pdf(self, output_path: Path) -> None:
        pages = [page for section in self._notebook.sections for page in section.pages]
        self._write_pages_pdf(output_path, pages)

    def _build_export_scene(self, *, include_header: bool | None = None) -> CanvasScene:
        """A detached scene that paints page content without editor chrome.

        The title and the tag/link row under it are page content, not chrome, so
        they are the user's call — kept by default, dropped when the print
        dialog (or a previous one) says so. The ghost "+" that opens the
        connection picker is chrome and never comes along either way.
        """
        if include_header is None:
            include_header = bool(get_pref("export_page_header"))
        export_scene = CanvasScene()
        export_scene.set_theme_mode(dark=self._theme_is_dark)
        export_scene._suppress_interactive_foreground = True
        export_scene._suppress_media_badges = True
        export_scene._suppress_ui_affordances = True
        export_scene._suppress_page_header = not include_header
        return export_scene

    def _load_page_into(self, scene: CanvasScene, page: Page) -> QRectF:
        if not page.is_loaded and self.current_workspace_path:
            page.load_content(self.current_workspace_path)
        scene.load_page(page)
        scene.prepare_media_for_export()
        return self._pdf_export_rect(scene, page)

    def _paint_pages_to_device(
        self,
        device: Any,
        pages: list[Page],
        *,
        fit_to_device: bool,
        include_header: bool | None = None,
        fit: bool = True,
        split: bool = False,
    ) -> None:
        """Render *pages* onto any paged paint device — PDF writer or printer.

        A printer owns its paper size, so there each page is laid out inside the
        paintable area; a PDF instead takes its page size *from* the note page,
        which is what keeps an A5 sheet exporting as A5. *fit* only reaches the
        first case: fitted to the paper, or printed at the size it was drawn.
        With *split*, a page that is several sheets tall gets that many pieces
        of paper rather than being shrunk onto one.
        """
        export_scene = self._build_export_scene(include_header=include_header)
        painter = QPainter()
        started = False
        printed = 0
        try:
            for page in pages:
                export_rect = self._load_page_into(export_scene, page)
                sheets = self._print_sheet_rects(page, export_rect)
                sources = sheets if split else [export_rect]
                page_fit = fit if split else self._one_sheet_fit(fit, len(sheets))
                for source in sources:
                    if not fit_to_device:
                        self._apply_pdf_page_layout(device, source)

                    if not started:
                        if not painter.begin(device):
                            raise RuntimeError("Could not initialize the page painter.")
                        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                        painter.setRenderHint(
                            QPainter.RenderHint.SmoothPixmapTransform, True
                        )
                        started = True
                    elif not device.newPage():
                        raise RuntimeError(f"Could not create page {printed + 1}.")
                    printed += 1

                    if fit_to_device:
                        target = self._fitted_target(device, source, fit=page_fit)
                    else:
                        target = QRectF(0.0, 0.0, source.width(), source.height())
                    export_scene.render(painter, target, source)
        finally:
            if started:
                painter.end()
            export_scene.clear_active_page()

    @classmethod
    def _fitted_target(
        cls, device: Any, export_rect: QRectF, *, fit: bool = True
    ) -> QRectF:
        """Place *export_rect* inside the device's paintable area, aspect kept."""
        paint_rect = device.pageLayout().paintRectPixels(device.resolution())
        return cls._page_target_rect(
            QSizeF(paint_rect.size()),
            export_rect,
            device.resolution() / 96.0,
            fit=fit,
        )

    @staticmethod
    def _page_target_rect(
        available: QSizeF, export_rect: QRectF, device_px_per_note_px: float, *,
        fit: bool,
    ) -> QRectF:
        """Where a page lands in *available*, centred and never distorted.

        Fitted, it takes as much of the area as its aspect allows. Unfitted, it
        is drawn at the size it was made — a note page is 96 px to the inch —
        and whatever falls outside is the caller's to clip.
        """
        avail_w = max(1.0, available.width())
        avail_h = max(1.0, available.height())
        if export_rect.width() <= 0.0 or export_rect.height() <= 0.0:
            return QRectF(0.0, 0.0, avail_w, avail_h)
        scale = (
            min(avail_w / export_rect.width(), avail_h / export_rect.height())
            if fit
            else device_px_per_note_px
        )
        width = export_rect.width() * scale
        height = export_rect.height() * scale
        return QRectF(
            (avail_w - width) * 0.5, (avail_h - height) * 0.5, width, height
        )

    def _write_pages_pdf(self, output_path: Path, pages: list[Page]) -> None:
        output_path.parent.mkdir(parents=True, exist_ok=True)

        writer = QPdfWriter(str(output_path))
        writer.setCreator("penultimate")
        writer.setTitle(self._notebook.title)
        writer.setResolution(96)
        self._paint_pages_to_device(writer, pages, fit_to_device=False)

    @staticmethod
    def _apply_pdf_page_layout(writer: QPdfWriter, export_rect: QRectF) -> None:
        px_to_pt = 72.0 / 96.0
        size_pt = QSizeF(
            max(1.0, export_rect.width() * px_to_pt),
            max(1.0, export_rect.height() * px_to_pt),
        )
        page_size = QPageSize(size_pt, QPageSize.Unit.Point, "penultimate-export")
        layout = QPageLayout(
            page_size,
            QPageLayout.Orientation.Portrait,
            QMarginsF(0.0, 0.0, 0.0, 0.0),
            QPageLayout.Unit.Point,
        )
        writer.setPageLayout(layout)

    @staticmethod
    def _sheet_origin_y(scene: CanvasScene, content: QRectF) -> float:
        """Where the first sheet of a downward-growing page starts.

        Normally the page origin, because that is where the title band sits and
        the sheets are that format's height measured from it. Content on such a
        page is inserted *below* the band (see ``content_safe_top_y``), so with
        the title dropped the top of the first sheet is empty space — and empty
        space at the top pushes the bottom of every sheet onto the next one's
        paper, which turns four pages of notes into five cut across the fold.
        Dropping the title has to drop the space it occupied with it, so the
        sheets start at the topmost content instead.
        """
        top = content.top()
        return top if scene._suppress_page_header else min(0.0, top)

    @classmethod
    def _pdf_export_rect(cls, scene: CanvasScene, page: Page) -> QRectF:
        fixed_size = page.size_px
        if fixed_size is not None:
            return QRectF(0.0, 0.0, float(fixed_size[0]), float(fixed_size[1]))

        fallback_w_mm, fallback_h_mm = PAGE_SIZES_MM[PageLayout.A4]
        fallback = QRectF(
            0.0,
            0.0,
            fallback_w_mm * MM_TO_PX,
            fallback_h_mm * MM_TO_PX,
        )
        content = scene.itemsBoundingRect()
        if content.isNull() or content.isEmpty():
            content = fallback

        padding = 48.0
        rect = content.adjusted(-padding, -padding, padding, padding)

        if page.layout == PageLayout.SEMI_INFINITE:
            rect = rect.united(fallback)
            top = cls._sheet_origin_y(scene, content)
            return QRectF(
                0.0,
                top,
                max(fallback.width(), rect.right()),
                max(fallback.height(), rect.bottom() - top),
            )

        template_size = page.layout_template_size_px
        if template_size is not None and page.layout in {
            PageLayout.A4_INFINITE,
            PageLayout.A5_INFINITE,
        }:
            width = float(template_size[0])
            # No padding here: on a page cut into sheets of its own format, the
            # band is the margin, and 48px of it is enough to spill onto a sheet
            # of its own.
            top = cls._sheet_origin_y(scene, content)
            height = max(float(template_size[1]), content.bottom() - top)
            return QRectF(0.0, top, width, height)

        if rect.width() < fallback.width() or rect.height() < fallback.height():
            rect = rect.united(fallback)
        return rect

    @staticmethod
    def _dir_is_empty(path: Path) -> bool:
        junk = {".DS_Store", "Thumbs.db"}
        return not any(entry.name not in junk for entry in path.iterdir())

    def _load_or_init_workspace(
        self, selected_dir: Path, *, confirm_existing: bool = False
    ) -> bool:
        """Load `selected_dir` as a workspace, or initialize it as a new one if empty.

        Returns False (after showing a message) if the folder is neither a
        valid workspace nor empty enough to become one.
        """
        workspace_file = selected_dir / "workspace.json"
        if workspace_file.is_file():
            if confirm_existing:
                if not glass_confirm(
                    self,
                    "Notebook Already Exists",
                    f'"{selected_dir.name}" already contains a notebook. '
                    "Open it instead?",
                    confirm="Open",
                    destructive=False,
                ):
                    return False
            try:
                self._notebook = load_workspace(selected_dir)
                return True
            except Exception as e:
                glass_warn(self, "Error", f"Failed to open workspace:\n{e}")
                return False

        if not self._dir_is_empty(selected_dir):
            note_hint = ""
            if any(selected_dir.glob("*.note")):
                note_hint = (
                    "\n\nHint: This folder contains .note files. "
                    "Use Import notes from another app to bring them in."
                )
            glass_info(
                self,
                "Invalid Workspace",
                "That folder is not a valid workspace, and isn't empty. "
                "Select a folder that contains workspace.json, or an empty "
                f"folder to start a new notebook there.{note_hint}",
            )
            return False

        self._notebook = self._create_default_notebook(selected_dir.name or "New Notebook")
        save_workspace(selected_dir, self._notebook)
        return True

    def _leave_current_notebook(self) -> None:
        """Write the notebook being closed before another takes its place.

        The same hole quitting had: ``_autosave`` runs on a 30 s timer, so the
        last stretch of work only ever reaches the disk because something on
        the way out asks for it. Switching notebook replaces ``self._notebook``
        outright — whatever was in the old one and not yet written had nowhere
        left to be written from.
        """
        if not self.current_workspace_path:
            return
        try:
            self._persist_session()
            self._autosave()
        except Exception:
            pass

    def _adopt_notebook(self, path: str) -> None:
        """Put an already-loaded notebook on screen and remember we were in it."""
        self.current_workspace_path = path
        settings = QSettings("Penultimate", "NoteTaking")
        settings.setValue("last_workspace_path", path)
        recent_notebooks.remember(path, name=self._notebook.title)
        self.setWindowTitle(f"penultimate — {Path(path).name}")
        self._sidebar.load_notebook(self._notebook)
        self._load_initial_selection()
        self._attach_dirty_callback()
        self._mark_clean()
        self._on_workspace_ready()

    def _switch_to_notebook(self, path: str) -> None:
        """Open one off the recent list, without going through a file dialog."""
        if not path or path == self.current_workspace_path:
            return
        target = Path(path)
        if not recent_notebooks.is_notebook(target):
            if glass_confirm(
                self,
                "Notebook not found",
                f"Nothing that looks like a notebook is at {path}.",
                detail=(
                    "It may be on a drive that is not connected, or it may "
                    "have been moved. Remove it from the list?"
                ),
                confirm="Remove",
            ):
                recent_notebooks.forget(target)
            return
        self._leave_current_notebook()
        if not self._load_or_init_workspace(target):
            return
        self._adopt_notebook(str(target))

    def _on_forget_notebook(self, path: str) -> None:
        """Drop one off the switcher's list. The folder itself is not touched."""
        if not path or path == self.current_workspace_path:
            return
        name = Path(path).name or path
        if not glass_confirm(
            self,
            f"Remove “{name}” from the list?",
            "It stops appearing in the notebook switcher.",
            detail=(
                f"Nothing is deleted — the folder stays at {path}, and Open "
                "Notebook… will find it again."
            ),
            confirm="Remove",
            destructive=False,
        ):
            return
        recent_notebooks.forget(path)

    def _notebook_page_count(self, path: Path) -> int:
        """How many pages are in a notebook we are not in — read off its
        metadata, never by opening every page body (see the launch cost)."""
        try:
            with open(path / "workspace.json", "r", encoding="utf-8") as handle:
                json.load(handle)
        except (OSError, ValueError):
            return 0
        total = 0
        for section_file in path.glob("*/section.json"):
            try:
                with open(section_file, "r", encoding="utf-8") as handle:
                    total += len(json.load(handle).get("page_order", []))
            except (OSError, ValueError):
                continue
        return total

    def _on_rename_notebook(self) -> None:
        """Rename the notebook itself — its name, not the folder holding it.

        The folder keeps the name it was made with on purpose: it is what the
        recent list, every open file handle and any sync client between here
        and another machine identify this notebook by, and none of those should
        move because a title was reworded.
        """
        current = self._notebook.title
        new_title = glass_text(
            self,
            "Rename notebook",
            "",
            value=current,
            detail="The folder on disk keeps the name it has.",
        )
        if new_title is None or new_title == current:
            return

        self._notebook.title = new_title
        self._notebook.touch()
        if self.current_workspace_path:
            save_workspace_metadata_checkpoint(
                self.current_workspace_path, self._notebook
            )
            recent_notebooks.remember(self.current_workspace_path, name=new_title)
        # The title reads off the model, but only refresh() looks — and the
        # tree has not changed, so say it directly instead of rebuilding it.
        self._sidebar.set_notebook_title(self._notebook.title)

    def _on_delete_notebook(self, path: str) -> None:
        """Put a whole notebook folder in the desktop's trash.

        Nothing inside the app can undo this — the notebook *is* the thing that
        holds the trash and the history — so it is the one delete that asks
        properly, and it never touches the notebook currently open.
        """
        if not path or path == self.current_workspace_path:
            return
        target = Path(path)
        name = next(
            (
                entry["name"]
                for entry in recent_notebooks.entries()
                if entry["path"] == str(target)
            ),
            target.name,
        )
        if not recent_notebooks.is_notebook(target):
            glass_warn(
                self,
                "Notebook not found",
                f"Nothing that looks like a notebook is at {path}.",
                detail="Remove it from the list instead — there is nothing here to delete.",
            )
            return

        pages = self._notebook_page_count(target)
        # An empty notebook has no page count worth reciting, and one page is
        # not "all 1 pages" — the wording is the whole point of this prompt.
        if pages == 0:
            inventory = "its sections, its trash and its history"
            acknowledge = "I know the whole folder goes"
        elif pages == 1:
            inventory = "its sections, its one page, its trash and its history"
            acknowledge = "I know this takes its one page with it"
        else:
            inventory = f"its sections, its {pages} pages, its trash and its history"
            acknowledge = f"I know this takes all {pages} pages with it"
        if not glass_gauntlet(
            self,
            f"Delete the notebook “{name}”?",
            f"The whole folder goes — {inventory}.",
            detail=(
                "It goes to your desktop's trash, so your file manager can "
                "still get it back. Nothing in this app can."
            ),
            checks=[acknowledge, "I understand this app cannot undo it"],
            verify=name,
            verify_label=f"Type the notebook's name — {name} — to confirm",
            confirm="Delete notebook",
        ):
            return

        # PySide6's static form drops the trash path; the member form writes it
        # back into fileName().
        trashed = QFile(str(target))
        moved = trashed.moveToTrash()
        destination = trashed.fileName() if moved else ""
        if not moved:
            glass_warn(
                self,
                "Could not delete the notebook",
                f"{name} is still where it was.",
                detail=(
                    "The desktop's trash would not take it — a drive that has "
                    "no trash folder does this. Nothing has been changed."
                ),
            )
            return

        recent_notebooks.forget(target)
        glass_info(
            self,
            "Notebook deleted",
            f"“{name}” is in your desktop's trash.",
            path=destination or "",
        )

    def _on_open_notebook(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self,
            "Open Workspace (or select an empty folder to create one)",
            self._notebook_dialog_dir(ensure_notebooks_dir=False),
        )
        if not path:
            return
        self._leave_current_notebook()
        if not self._load_or_init_workspace(Path(path)):
            return
        self._adopt_notebook(path)

    def _on_import_notes(self) -> None:
        """Bring notes in from another app, beside what is already here.

        Two questions before the file dialog — which app, and one file or a
        folder of them — because a folder is what somebody moving years of
        notes across actually has, and asking afterwards would mean opening
        the wrong dialog first.
        """
        if not self.current_workspace_path:
            glass_warn(
                self,
                "Import",
                "Open or create a notebook first — imported notes land in the "
                "one that is open.",
            )
            return

        key = glass_choose(
            self,
            "Import Notes",
            "Which app are these notes coming from?",
            [(source.label, source.key) for source in SOURCES],
            detail="They arrive as new sections. Nothing already here is touched.",
        )
        source = source_for(key) if key else None
        if source is None:
            return

        scope = glass_choose(
            self,
            f"Import from {source.label}",
            "One file, or everything in a folder?",
            [("Choose files", "files"), ("Choose a folder", "folder")],
            detail=source.note,
            default=1,
        )
        if scope is None:
            return

        start_dir = self._notebook_dialog_dir(ensure_notebooks_dir=False)
        if scope == "folder":
            chosen = QFileDialog.getExistingDirectory(
                self, f"Import every {source.suffixes[0]} in a folder", start_dir
            )
            if not chosen:
                return
            root = Path(chosen)
            paths = find_files(source, root)
            if not paths:
                glass_info(
                    self,
                    "Import",
                    f"No {source.suffixes[0]} files in that folder or below it.",
                )
                return
        else:
            selected, _ = QFileDialog.getOpenFileNames(
                self, f"Import from {source.label}", start_dir, source.dialog_filter
            )
            if not selected:
                return
            paths = [Path(name) for name in selected]
            # Files picked by hand can come from anywhere; each one's own folder
            # is what its assets are allowed to be read from.
            root = common_root(paths)

        self._run_import(source, paths, root)

    def _run_import(
        self, source: ImportSource, paths: list[Path], root: Path
    ) -> None:
        """Read *paths* in and save them, with the state to undo it first."""
        self._snapshot_before("import")

        # One set/restore pair around the whole of the slow part: the override
        # cursor is a stack, and restoring more times than we set pops whatever
        # the canvas had put there. Dialogs wait until after it is back.
        result: ImportResult | None = None
        failure: Exception | None = None
        QApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)
        try:
            result = read_files(source, paths, root=root)
            if result.sections:
                merge_into(self._notebook, result.sections)
                save_workspace(self.current_workspace_path, self._notebook)
        except Exception as exc:
            failure = exc
        finally:
            QApplication.restoreOverrideCursor()

        if failure is not None:
            glass_warn(self, "Import", f"Could not read those notes:\n{failure}")
            return
        if result is None or not result.sections:
            glass_warn(
                self,
                "Import",
                "Nothing could be read from those files.",
                detail=self._import_failure_detail(result) if result else "",
            )
            return

        self._sidebar.load_notebook(self._notebook)
        self._attach_dirty_callback()
        self._mark_clean()
        first = result.sections[0]
        self._sidebar.select_section(first.uid)
        if first.pages:
            self._sidebar.select_page(first.uid, first.pages[0].uid)

        pages = result.pages
        sections = len(result.sections)
        glass_info(
            self,
            "Import Complete",
            f"{pages} page{'s' if pages != 1 else ''} in "
            f"{sections} section{'s' if sections != 1 else ''}"
            f" from {result.files - len(result.failures)} file"
            f"{'s' if result.files - len(result.failures) != 1 else ''}.",
            detail=self._import_failure_detail(result),
            tone="warning" if result.failures else "normal",
        )

    @staticmethod
    def _import_failure_detail(result: ImportResult) -> str:
        """Name what did not arrive — never just a count of what did."""
        if not result.failures:
            return ""
        shown = [f"{name} — {reason}" for name, reason in result.failures[:6]]
        if len(result.failures) > len(shown):
            shown.append(f"…and {len(result.failures) - len(shown)} more")
        return "Could not be read:\n" + "\n".join(shown)

    def _new_notebook(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self,
            "New Notebook — choose or create an empty folder",
            self._notebook_dialog_dir(ensure_notebooks_dir=True),
        )
        if not path:
            return
        self._leave_current_notebook()
        if not self._load_or_init_workspace(Path(path), confirm_existing=True):
            return
        self._adopt_notebook(path)

    def _autosave_pane(self, pane: CanvasPane) -> None:
        """Write one pane's page, if it holds anything the last write did not.

        Gated per pane rather than per window: with a split open, one global
        "last written" would have every tick decide the other half's page had
        moved and rewrite a file nobody touched.
        """
        pane.scene.sync_text_items_to_model()
        page = pane.scene.current_page
        if page is None:
            return
        token = (self.current_workspace_path, page.save_state_token())
        if not (pane.dirty or token != pane.saved_page_token):
            return
        section = next(
            (
                candidate
                for candidate in self._notebook.sections
                if any(p.uid == page.uid for p in candidate.pages)
            ),
            None,
        )
        if section is None:
            return
        # A token nobody recorded (another notebook was just adopted) says
        # nothing about edits, so only a scene signal counts then.
        moved = pane.saved_page_token is not None and token != pane.saved_page_token
        if pane.edited or moved:
            page.modified_at = time.time()
        conflict = save_page(
            self.current_workspace_path, section.title, page, section.uid
        )
        pane.saved_page_token = token
        # Another device's copy of this page was parked rather than
        # overwritten. Say so where it can be acted on.
        if conflict is not None:
            self._refresh_conflicts()

    def _autosave(self) -> None:
        """Silent autosave of every open page to the workspace.

        Both writes are gated, because serialising a big page costs hundreds of
        milliseconds on the GUI thread and an idle app was paying it every tick.
        The page is written when the dirty flag is set *or* its save-state token
        moved — the flag alone is not enough, since page metadata is assigned
        with no signal behind it (see ``Page.save_state_token``).
        """
        try:
            if not self.current_workspace_path:
                return

            for pane in self._panes:
                self._autosave_pane(pane)
            checkpoint_token = (
                self.current_workspace_path,
                self._notebook.checkpoint_token(),
            )
            if checkpoint_token != self._saved_checkpoint_token:
                adopted = save_workspace_metadata_checkpoint(
                    self.current_workspace_path, self._notebook
                )
                if adopted:
                    # The write merged in a rename or a reordering from another
                    # device. Re-take the token after it, not before, or the
                    # next tick reads the adoption as our own unsaved change.
                    checkpoint_token = (
                        self.current_workspace_path,
                        self._notebook.checkpoint_token(),
                    )
                    self._sidebar.refresh()
                self._saved_checkpoint_token = checkpoint_token
            # Snapshot count should track hours of work, not keystrokes: only a
            # dirty tick is a candidate, and the interval floor does the rest.
            if self._dirty:
                self._maybe_snapshot_history()
            self._mark_clean()
        except Exception as exc:
            self._on_autosave_failed(exc)
        else:
            self._autosave_failure = None

    def _on_autosave_failed(self, exc: Exception) -> None:
        """Say it, rather than write "Autosave failed" to a terminal nobody has open.

        A save that cannot happen is the one failure this app must not keep to
        itself: the pages look saved, the window goes on accepting ink, and the
        notebook on disk quietly stops being the one on screen — a folder on an
        unplugged drive or a full disk is all it takes. Said once per run of
        bad luck and not again until a write works; repeating it every thirty
        seconds would only teach the user to dismiss it.
        """
        first = self._autosave_failure is None
        self._autosave_failure = str(exc)
        print(f"Autosave failed: {exc}", file=sys.stderr)
        if not first or self._closing:
            return
        close_active_popups()
        glass_warn(
            self,
            "Could not save",
            "Your notebook could not be written to disk, so the last few "
            "changes exist only in this window.",
            detail=(
                f"{self.current_workspace_path}\n{exc}\n\n"
                "Check the folder is still there and the disk has room. "
                "Saving keeps being tried."
            ),
        )

    def _on_unexpected_failure(self, summary: str, detail: str) -> None:
        """Something failed where nothing expected it to.

        Registered with :mod:`core.crash_guard`, which is why the window is
        still standing to run this at all. Two things are worth doing and no
        more: get what is open onto the disk before the next failure, and say
        plainly that something went wrong — a window that starts behaving
        oddly with no explanation is worse than one that admits it.
        """
        self._autosave()
        saved = self._autosave_failure is None
        close_active_popups()
        glass_warn(
            self,
            "Something went wrong",
            (
                "Your work has been saved and the app is still running."
                if saved
                else "The app is still running, but your work could not be saved."
            ),
            detail=f"{summary}\n\nWritten down in {crash_guard.log_path()}",
        )

    # ── Theming ──────────────────────────────────────────────────────

    def _apply_style(self) -> None:
        if self._applying_style:
            return
        self._applying_style = True
        try:
            # The material is app-wide module state rather than a palette entry,
            # because the popups and menus that read it outlive this window.
            set_ui_style(self._ui_style == "plain")
            r = css_radius  # every corner below is quoted at its glass radius
            dark = self._resolved_theme_is_dark()
            theme_changed = dark != self._theme_is_dark
            self._theme_is_dark = dark
            # Publish the accent first: the tool glyphs are drawn in it.
            accent_roles = set_accent(self._accent, dark)
            self._toolbar.set_tool_icon_theme(dark)
            if dark:
                palette = {
                    "window": "#1f1e1d",
                    "toolbar": "#262624",
                    "group": "#2f2f2d",
                    "group_border": "#3e3e38",
                    "control": "#30302e",
                    "control_border": "#52514a",
                    "text": "#e8e5dc",
                    "muted_text": "#b7b5a9",
                    "tree": "#262624",
                    "tree_border": "#3e3e38",
                    "tree_text": "#e8e5dc",
                    "tree_selected_bg": accent_roles["bg"],
                    "tree_selected_text": accent_roles["text"],
                    "hover": "#383836",
                    # Translucent so the sliding pill still reads through a
                    # button it happens to pass under.
                    "tool_hover": "rgba(232, 229, 220, 0.10)",
                    "checked": accent_roles["bg"],
                    "checked_border": accent_roles["border"],
                    "checked_text": accent_roles["text"],
                    "chip": "#30302e",
                    "chip_checked_text": accent_roles["text"],
                    "slider": "#3e3e38",
                    "slider_handle": accent_roles["border"],
                    "selection": accent_roles["selection"],
                    "combo_popup_bg": "#30302e",
                    "combo_popup_hover": "#383836",
                    "combo_popup_selected": accent_roles["bg"],
                    "combo_arrow": "#b7b5a9",
                    "settings_bg": "#262624",
                }
            else:
                palette = {
                    "window": "#ece9df",
                    "toolbar": "#f5f4ee",
                    "group": "#faf9f5",
                    "group_border": "#dad9d4",
                    "control": "#fdfcf8",
                    "control_border": "#cbc9bf",
                    "text": "#3d3929",
                    "muted_text": "#83827d",
                    "tree": "#fdfcf8",
                    "tree_border": "#e3e1d8",
                    "tree_text": "#3d3929",
                    "tree_selected_bg": accent_roles["bg"],
                    "tree_selected_text": accent_roles["text"],
                    "hover": "#eae6db",
                    "tool_hover": "rgba(61, 57, 41, 0.07)",
                    "checked": accent_roles["bg"],
                    "checked_border": accent_roles["border"],
                    "checked_text": accent_roles["text"],
                    "chip": "#f1eee4",
                    "chip_checked_text": accent_roles["text"],
                    "slider": "#dad9d4",
                    "slider_handle": accent_roles["border"],
                    "selection": accent_roles["selection"],
                    "combo_popup_bg": "#fdfcf8",
                    "combo_popup_hover": "#f1ede2",
                    "combo_popup_selected": accent_roles["bg"],
                    "combo_arrow": "#83827d",
                    "settings_bg": "#faf9f5",
                }

            self._toolbar.set_background_combo_arrow_color(palette["combo_arrow"])
            set_glass_theme(dark)  # menus/combo popups are their own windows
            set_tooltip_theme(dark, palette)
            self._palette = palette
            # Both halves, not "the canvas": a pane left on the old palette is
            # what a theme switch looked like with the split open.
            self._refresh_canvas_settings()
            self._empty_state.set_theme(dark, palette)

            if self._settings_popup is not None:
                self._settings_popup.update_theme(palette, dark)
            if self._settings_window is not None:
                self._settings_window.set_theme(dark, palette)

            if self._graph_window is not None:
                self._graph_window.set_theme(dark, palette)

            if self._graph_plotter is not None:
                self._graph_plotter.set_theme(dark, palette)

            self._search_panel.set_theme(dark, palette)

            if self._shortcuts_panel is not None:
                self._shortcuts_panel.set_theme(dark, palette)
            if self._voice_orb is not None:
                self._voice_orb.set_theme(dark, palette)
            if self._voice_setup is not None:
                self._voice_setup.set_theme(dark, palette)
            if self._trash_panel is not None:
                self._trash_panel.set_theme(dark, palette)
            if self._history_panel is not None:
                self._history_panel.set_theme(dark, palette)
            if self._history_settings_panel is not None:
                self._history_settings_panel.set_theme(dark, palette)

            if self._tour is not None:
                self._tour.set_theme(dark, palette)
            if self._recap is not None:
                self._recap.set_theme(dark, palette)
            if self._recap_offer is not None:
                self._recap_offer.set_theme(dark, palette)

            if self._presentation_panel is not None:
                self._presentation_panel.set_theme(dark, palette)
            self._presentation.set_theme(dark, palette["checked_border"])
            self._apply_presentation_theme()

            if self._pen_color_auto and theme_changed:
                self._pen_color = self._default_pen_color(dark)
                if self._current_tool_type != ToolType.HIGHLIGHTER:
                    self._toolbar.set_current_color(self._pen_color)
                self._apply_tool()

            # Selection pills replace the checked-state backgrounds below.
            pill_fill = QColor(palette["checked"])
            pill_edge = QColor(palette["checked_border"])
            hover_fill, hover_edge = hover_colors(dark)
            self._toolbar.set_pill_colors(pill_fill, pill_edge)
            self._toolbar.set_slider_theme(
                QColor(palette["slider"]), QColor(palette["slider_handle"]), dark
            )
            self._sidebar.set_pill_colors(
                pill_fill, pill_edge, hover_fill, hover_edge
            )

            # The toolbar and sidebar paint themselves as floating islands, so
            # their surface comes from here rather than from the stylesheet.
            island_tint = QColor(palette["toolbar"])
            self._toolbar.set_island_theme(island_tint, dark)
            self._sidebar.set_island_theme(island_tint, dark)
            for header in self._tool_headers:
                header.set_island_theme(island_tint, dark)

            # Nothing below may match QGraphicsView. Even `border: none`
            # alone puts the widget under QStyleSheetStyle, which repaints the
            # full viewport on every scroll instead of blitting the old pixels
            # and drawing only the newly exposed strip — measured at 1152x824:
            # 20.6 ms -> 0.39 ms of CPU per pan frame. The view is styled
            # directly instead, in _apply_canvas_settings. No background brush
            # either: QGraphicsView only defers to the scene's drawBackground
            # while its own brush is NoBrush, and CanvasScene paints every
            # pixel itself (sheets, surround, grid).
            self.setStyleSheet(
                f"""
            QMainWindow {{ background: {palette["window"]}; }}
            #topToolbar {{
                background: transparent;
                border: none;
            }}
            #toolbarGroup {{
                background: {palette["group"]};
                border: 1px solid {palette["group_border"]};
                border-radius: {r(18)}px;
                padding: 0px 2px;
            }}
            #topToolbar QToolButton {{
                font-size: 16px;
                border: 1px solid transparent;
                border-radius: {r(15)}px;
                background: {palette["control"]};
                min-width: 32px;
                min-height: 32px;
                padding: 2px 8px;
                color: {palette["text"]};
                outline: none;
            }}
            #topToolbar QToolButton:hover {{
                background: {palette["hover"]};
            }}
            #topToolbar QToolButton:checked {{
                background: {palette["checked"]};
                border-color: {palette["checked_border"]};
                color: {palette["checked_text"]};
            }}
            /* The tool group is a segmented control: the sliding pill *is* the
               selected segment's background, so the segments themselves must
               never paint an opaque fill — one would occlude the pill mid-flight
               (it is lowered behind them) and flash on the button being left. */
            #topToolbar QToolButton[isToolButton="true"][toolActive="false"] {{
                background: transparent;
                border-color: transparent;
                color: {palette["text"]};
            }}
            #topToolbar QToolButton[isToolButton="true"][toolActive="false"]:hover {{
                background: {palette["tool_hover"]};
                border-color: transparent;
            }}
            #topToolbar QToolButton[isToolButton="true"][toolActive="true"] {{
                background: transparent;
                border-color: transparent;
                color: {palette["checked_text"]};
            }}
            #topToolbar QToolButton[hasDropMenu="true"] {{
                padding-right: 20px;
            }}
            /* The ⋯ glyph already reads as "more"; a menu arrow beside it is
               noise, and the drop-menu padding would shove it off-centre. */
            #topToolbar QToolButton#overflowBtn::menu-indicator,
            #topToolbar QToolButton#overflowBtn::menu-arrow {{
                image: none;
                width: 0px;
                height: 0px;
            }}
            #topToolbar QToolButton[hasDropMenu="true"]:hover {{
                background: {palette["hover"]};
            }}
            #topToolbar QToolButton[hasDropMenu="true"][isToolButton="true"][toolActive="false"]:hover {{
                background: {palette["tool_hover"]};
            }}
            #topToolbar QToolButton[hasDropMenu="true"][isToolButton="true"][toolActive="true"] {{
                background: transparent;
                border-color: transparent;
                color: {palette["checked_text"]};
            }}
            #topToolbar QToolButton[hasDropMenu="true"]::menu-button {{
                width: 18px;
                border: none;
                background: none;
                margin-right: 1px;
            }}
            #topToolbar QToolButton[hasDropMenu="true"]::menu-indicator {{
                image: none;
                width: 0px;
                height: 0px;
            }}
            #topToolbar QToolButton[hasDropMenu="true"]::menu-arrow {{
                image: none;
                width: 0px;
                height: 0px;
                border: none;
            }}
            #topToolbar QToolButton#colorSwatchBtn {{
                border: 1px solid {palette["control_border"]};
                border-radius: {r(15)}px;
                padding: 0px 18px 0px 0px;
            }}
            #topToolbar QToolButton#colorSwatchBtn::menu-button {{
                width: 0px;
                margin: 0px;
            }}
            #topToolbar QToolButton#colorSwatchBtn:hover {{
                border-color: {palette["checked_border"]};
            }}
            #topToolbar QToolButton#textColorBtn {{
                border: 1px solid {palette["control_border"]};
                border-radius: {r(15)}px;
                padding: 0px 18px 0px 0px;
            }}
            #topToolbar QToolButton#textColorBtn::menu-button {{
                width: 0px;
                margin: 0px;
            }}
            #topToolbar QToolButton#textColorBtn:hover {{
                border-color: {palette["checked_border"]};
            }}
            #topToolbar QLabel {{ color: {palette["text"]}; }}
            #zoomLabel {{
                color: {palette["muted_text"]};
                font-size: 12px;
                font-weight: 500;
                letter-spacing: 0.5px;
            }}
            #settingsBtn {{
                font-size: 18px;
                border: 1px solid transparent;
                border-radius: {r(12)}px;
                background: transparent;
                color: {palette["muted_text"]};
            }}
            #settingsBtn:hover {{
                background: {palette["hover"]};
                color: {palette["text"]};
            }}
            #fullscreenBtn {{
                border: 1px solid transparent;
                border-radius: {r(12)}px;
                background: transparent;
            }}
            #fullscreenBtn:hover {{
                background: {palette["hover"]};
            }}
            #topToolbar QComboBox, #topToolbar QLineEdit {{
                border: 1px solid {palette["group_border"]};
                border-radius: {r(14)}px;
                background: {palette["control"]};
                color: {palette["text"]};
                padding: 5px 28px 5px 12px;
                min-height: 20px;
                outline: none;
            }}
            #topToolbar QComboBox::drop-down {{
                subcontrol-origin: padding;
                subcontrol-position: top right;
                width: 22px;
                border-left: 1px solid {palette["group_border"]};
                border-top-right-radius: 13px;
                border-bottom-right-radius: 13px;
                background: transparent;
            }}
            #topToolbar QComboBox::down-arrow {{
                image: none;
                width: 0px;
                height: 0px;
                border-left: 5px solid transparent;
                border-right: 5px solid transparent;
                border-top: 7px solid {palette["combo_arrow"]};
            }}
            /* Every _ChevronComboBox paints its own chevron — leaving the CSS
               triangle on too stacks the two into a grey box. */
            #topToolbar QComboBox#backgroundCombo::down-arrow,
            #topToolbar QComboBox#pageFormatCombo::down-arrow,
            #topToolbar QComboBox#spellLanguageCombo::down-arrow {{
                image: none;
                width: 0px;
                height: 0px;
                border: none;
            }}
            #topToolbar QComboBox#spellLanguageCombo {{
                padding: 6px 12px 6px 10px;
                font-size: 14px;
                min-width: 36px;
            }}
            #topToolbar QComboBox#spellLanguageCombo::drop-down {{
                border-left: none;
                background: transparent;
            }}
            #topToolbar QPushButton {{
                border: 1px solid {palette["control_border"]};
                border-radius: {r(15)}px;
                background: {palette["control"]};
                color: {palette["text"]};
                padding: 4px 8px;
                outline: none;
            }}
            #topToolbar QPushButton:hover {{ background: {palette["hover"]}; }}
            /* The header paints its own island; a background here would be a
               bar behind it, which is exactly what it stopped being. */
            #embeddedToolHeader, #embeddedToolChrome {{
                background: transparent;
                border: none;
            }}
            #embeddedToolBack {{
                border: 1px solid transparent;
                border-radius: {r(11)}px;
                background: transparent;
                color: {palette["text"]};
                padding: 5px 12px;
                font-size: 13px;
                outline: none;
            }}
            #embeddedToolBack:hover {{
                background: {palette["tool_hover"]};
                border-color: {palette["checked_border"]};
            }}
            #embeddedToolSep {{
                background: {palette["group_border"]};
                border: none;
            }}
            #embeddedToolTitle {{
                color: {palette["muted_text"]};
                font-size: 13px;
                font-weight: 600;
                letter-spacing: 0.3px;
            }}
            QLabel {{ color: {palette["text"]}; }}
            #sidebarRoot, #sidebarHeader, #sidebarButtons {{
                background: transparent;
                border: none;
            }}
            /* The notebook's name, which is also the switcher. Sits flush
               with the header until the pointer is on it — a heading that
               happens to be a button, not a button dressed as a heading. */
            #sidebarTitle {{
                color: {palette["muted_text"]};
                font-size: 13px;
                font-weight: 600;
                letter-spacing: 0.3px;
                background: transparent;
                border: 1px solid transparent;
                /* Half the row's height: a pill, like the segment under it
                   and the buttons on every glass card.

                   No negative margin to pull the label back flush with the
                   panel edge — Qt lays the background box out *outside* the
                   widget rect and then clips it, which takes the rounded ends
                   off with it and leaves a square band. The label is inset by
                   the padding instead, and the pill spans the full row. */
                border-radius: {r(15)}px;
                padding: 4px 10px;
                text-align: left;
                outline: none;
            }}
            #sidebarTitle:hover {{
                color: {palette["text"]};
                background: {palette["tool_hover"]};
                border-color: {palette["group_border"]};
            }}
            #sidebarSegment {{
                background: {palette["window"]};
                border: 1px solid {palette["group_border"]};
                border-radius: {r(13)}px;
            }}
            #sidebarTab {{
                border: none;
                background: transparent;
                color: {palette["muted_text"]};
                padding: 5px 8px;
                font-size: 12px;
                font-weight: 600;
                outline: none;
            }}
            #sidebarTab:checked {{
                color: {palette["checked_text"]};
            }}
            QListWidget#openPagesList {{
                border: none;
                background: transparent;
                padding: 0px;
                outline: none;
            }}
            QListWidget#openPagesList::item {{
                border-radius: {r(10)}px;
                margin: 2px 0;
                padding: 0px;
            }}
            QListWidget#openPagesList::item:selected {{
                background: transparent;
            }}
            #openTabLabel {{
                color: {palette.get("tree_text", palette["text"])};
                font-size: 13px;
                background: transparent;
            }}
            #openTabClose {{
                border: none;
                border-radius: {r(9)}px;
                background: transparent;
                color: {palette["muted_text"]};
                font-size: 11px;
                padding: 0px;
            }}
            #openTabClose:hover {{
                background: {palette["hover"]};
                color: {palette["text"]};
            }}
            QTreeWidget {{
                border: none;
                background: transparent;
                color: {palette.get("tree_text", palette["text"])};
                font-size: 13px;
                padding: 0px;
                outline: none;
                selection-background-color: transparent;
                selection-color: {palette.get("tree_selected_text", palette["text"])};
            }}
            /* The row backgrounds are painted by the tree itself (a pill that
               slides between rows), so the stylesheet only sets text colour —
               any background here would come out as two lozenges, one over the
               indent strip and one over the label. */
            QTreeWidget::item {{
                padding: 7px 8px;
                background: transparent;
                color: {palette.get("tree_text", palette["text"])};
            }}
            QTreeWidget::item:selected {{
                background: transparent;
                color: {palette.get("tree_selected_text", palette["text"])};
            }}
            QTreeWidget QMenu {{
                background: {palette["group"]};
                border: 1px solid {palette["group_border"]};
                border-radius: {r(10)}px;
                padding: 6px;
                color: {palette["text"]};
            }}
            QTreeWidget QMenu::item {{
                padding: 6px 10px;
                border-radius: {r(7)}px;
            }}
            QTreeWidget QMenu::item:selected {{
                background: {palette["hover"]};
                color: {palette["text"]};
            }}
            QTreeWidget QMenu::separator {{
                height: 1px;
                background: {palette["group_border"]};
                margin: 4px 8px;
            }}
            #sidebarRoot QScrollBar:vertical {{
                background: transparent;
                width: 8px;
                margin: 2px 0;
            }}
            #sidebarRoot QScrollBar::handle:vertical {{
                background: {palette["slider"]};
                border-radius: {r(4)}px;
                min-height: 28px;
            }}
            #sidebarRoot QScrollBar::handle:vertical:hover {{
                background: {palette["slider_handle"]};
            }}
            #sidebarRoot QScrollBar::add-line:vertical,
            #sidebarRoot QScrollBar::sub-line:vertical {{
                height: 0px;
            }}
            #sidebarRoot QScrollBar::add-page:vertical,
            #sidebarRoot QScrollBar::sub-page:vertical {{
                background: transparent;
            }}
            QPushButton {{
                padding: 4px 10px;
                border: 1px solid {palette["control_border"]};
                border-radius: {r(8)}px;
                background: {palette["control"]};
                color: {palette["text"]};
                outline: none;
            }}
            QPushButton:hover {{ background: {palette["hover"]}; }}
            QPushButton:pressed {{ background: {palette["checked"]}; }}
            #sidebarBtn {{
                border: 1px solid {palette["control_border"]};
                border-radius: {r(10)}px;
                background: {palette["control"]};
                color: {palette["text"]};
                padding: 6px 12px;
                font-size: 13px;
                outline: none;
            }}
            #sidebarBtn:hover {{
                background: {palette["hover"]};
                border-color: {palette["checked_border"]};
            }}
            #sidebarBtn:pressed {{
                background: {palette["checked"]};
            }}
            #sidebarTrashBtn {{
                border: none;
                background: transparent;
                color: {palette["muted_text"]};
                padding: 4px 6px;
                font-size: 12px;
                text-align: left;
                outline: none;
            }}
            #sidebarTrashBtn:hover {{
                color: {palette["text"]};
                background: {palette["hover"]};
                border-radius: {r(8)}px;
            }}
            QSlider::groove:horizontal {{
                height: 4px;
                background: {palette["slider"]};
                border-radius: {r(2)}px;
            }}
            QSlider::handle:horizontal {{
                background: {palette["slider_handle"]};
                width: 14px;
                margin: -5px 0;
                border-radius: {r(7)}px;
            }}
            #settingsPopup {{
                background: transparent;
                border: none;
            }}
            #settingsPopup #settingsPopupPanel {{
                background: {palette["settings_bg"]};
                border: 1px solid {palette["group_border"]};
                border-radius: {r(14)}px;
            }}
            #settingsPopup QLabel[sectionTitle="true"] {{
                font-weight: 600;
                color: {palette["muted_text"]};
            }}
            #settingsPopup QPushButton[chip="true"] {{
                border: 1px solid {palette["control_border"]};
                border-radius: {r(15)}px;
                background: {palette["chip"]};
                padding: 4px 10px;
                color: {palette["text"]};
                outline: none;
            }}
            #settingsPopup QPushButton[chip="true"]:hover {{
                background: {palette["hover"]};
            }}
            #settingsPopup QPushButton[chip="true"]:checked {{
                background: {palette["checked"]};
                border-color: {palette["checked_border"]};
                color: {palette["chip_checked_text"]};
            }}
            #settingsPopup #settingsPopupContent {{
                background: transparent;
            }}
            QMenu {{
                background: {palette["group"]};
                border: 1px solid {palette["group_border"]};
                border-radius: {r(10)}px;
                padding: 6px;
                color: {palette["text"]};
            }}
            QMenu::item {{
                padding: 6px 10px 6px 30px;
                border-radius: {r(7)}px;
            }}
            QMenu::indicator {{
                width: 14px;
                height: 14px;
                left: 8px;
            }}
            QMenu::item:selected {{
                background: {palette["hover"]};
                color: {palette["text"]};
            }}
            QMenu::separator {{
                height: 1px;
                background: {palette["group_border"]};
                margin: 4px 8px;
            }}
                """
            )
            # Not inline: the canvas repaints in the new theme on the next turn
            # of the event loop (QGraphicsScene defers its changed signal, and
            # the render buffer only drops on that), so a snapshot taken here
            # would still be of the outgoing one.
            self._restyle_settled.start(0)
        finally:
            self._applying_style = False

    @staticmethod
    def _default_pen_color(dark: bool) -> str:
        return "#ffffff" if dark else "#000000"

    def _resolved_theme_is_dark(self) -> bool:
        if self._theme_mode == "dark":
            return True
        if self._theme_mode == "light":
            return False
        window_color = self.palette().window().color()
        return window_color.lightness() < 128

    def resizeEvent(self, a0) -> None:
        super().resizeEvent(a0)
        self._reposition_dock()
        if self._tour is not None:
            self._tour.relayout()
        if self._recap is not None:
            self._recap.relayout()
        if self._recap_offer is not None:
            self._recap_offer.place(self.rect())

    def changeEvent(self, a0) -> None:
        event_type = None
        if a0 is not None:
            try:
                event_type = a0.type()
            except RecursionError:
                pass
        if (
            event_type
            in {QtEvent.Type.PaletteChange, QtEvent.Type.ApplicationPaletteChange}
            and self._theme_mode == "auto"
            and not self._applying_style
        ):
            self._apply_style()
        elif event_type == QtEvent.Type.ActivationChange:
            self._on_activation_changed()
        super().changeEvent(a0)

    def _on_activation_changed(self) -> None:
        """Close the microphone when the app itself stops being the foreground.

        Leaving a stream open behind somebody's back is the wrong default, so
        switching away ends the capture — but it ends it the way the shortcut
        does, transcribing what was already said rather than dropping it.

        Our own menus do not count. A ``Qt.Popup`` can take the activation off
        the window on some window managers, and losing a sentence because the
        burger menu was opened would be its own bug.
        """
        if self.isActiveWindow():
            return
        app = QApplication.instance()
        if app is not None and (
            app.activePopupWidget() is not None or app.activeModalWidget() is not None
        ):
            return
        if self._voice_orb is not None:
            self._voice_orb.finish_if_listening()

    def _sync_settings_window_from_state(self) -> None:
        window = self._settings_window
        if window is None:
            return

        window.set_theme_mode(self._theme_mode)
        window.set_ui_style(self._ui_style)
        window.set_accent(self._accent)
        window.set_sidebar_side(self._sidebar_side)
        window.set_render_options(
            antialiasing=self._antialiasing_enabled,
            smooth_images=self._smooth_images_enabled,
        )
        window.set_render_mode(self._render_mode)
        window.set_stroke_recognition_mode(self._stroke_recognition_mode)
        window.set_pen_stabilization(self._pen_stabilization_strength)
        window.set_pressure_smoothing(self._pressure_smoothing_strength)
        window.set_ignore_touch_while_pen_active(self._ignore_touch_while_pen_active)
        window.set_daily_pages_enabled(self._daily_pages_enabled)
        window.set_math_suggestions_enabled(self._math_suggestions_enabled)
        # The plotter carries the same 3D switch and writes the preference
        # itself, so the preference — not what we last heard — is what the chip
        # has to show.
        self._plots_3d_enabled = bool(get_pref("experimental_3d_plots"))
        window.set_experimental(
            self._voice_enabled, self._plots_3d_enabled, self._handwriting_enabled
        )
        self._push_handwriting_state()
        self._push_mcp_state()
        self._push_publish_state()
        window.set_update_check_on_launch(bool(get_pref("update_check_on_launch")))
        self._push_update_status()

        page = self._scene.current_page
        if page is None:
            return
        window.set_page_layout(page.layout)
        self._sync_background_controls_from_current_page()

    def _sync_background_controls_from_current_page(self) -> None:
        page = self._scene.current_page
        if page is None:
            self._toolbar.set_page_layout(None)
            return
        self._toolbar.set_background_style(page.background)
        self._toolbar.set_page_layout(page.layout)

    def _create_default_notebook(self, title: str) -> Notebook:
        notebook = Notebook(title=title)
        section = notebook.add_section(Section(title="Section 1"))
        notebook.add_page(Page(title="Page 1"), section_uid=section.uid)
        return notebook
