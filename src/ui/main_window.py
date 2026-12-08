"""Main application window — wires canvas, toolbar, sidebar, and file I/O."""

from __future__ import annotations

import contextlib
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from PySide6.QtCore import QEvent as QtEvent
from PySide6.QtCore import (
    QByteArray,
    QEasingCurve,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSettings,
    QTimer,
    QVariantAnimation,
)
from PySide6.QtGui import (
    QColor,
    QPainter,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QMainWindow,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.accent import set_accent
from ..core.canvas_scene import CanvasScene
from ..core.canvas_view import CanvasView
from ..core.glass_menu import set_glass_theme
from ..core.glass_tooltip import set_theme as set_tooltip_theme
from ..core.glass_popup import (
    TRANSPARENCY_DEFAULT,
    TRANSPARENCY_OF,
    blur_pixmap,
    is_plain,
    set_transparency,
)
from ..core import crash_guard, glass_lens, motion
from ..core.media_item_graphics import set_dark_pdfs
from ..core.paper_background import set_ruling_strength
from ..core.preferences import get_pref, has_pref, set_pref
from ..core.morph_overlay import finish_running, snapshot
from ..core.qt_compat import is_deleted
from ..core.window_edge import keep_last_pixel
from ..core.publish_task import Publisher
from ..core.update_check import UpdateChecker
from ..core.shortcuts import ShortcutManager
from ..core.history_controller import HistoryController
from ..io.history import SYNC_LABEL
from ..core.navigation_controller import Destination, NavigationController
from ..core.search_controller import SearchController
from ..core.theme import build as build_theme
from ..core.trash_controller import TrashController
from ..core.workspace_controller import WorkspaceController
from ..core.workspace_watcher import WorkspaceWatcher
from ..core.cloud_sync_controller import CloudSync
from ..core.tools import (
    ToolType,
)
from ..model.notebook import Notebook
from ..model.page import (
    Page,
)
from ..core.presentation import PresentationController
from .window.activity import ActivityMixin
from .window.assistant import AssistantAccessMixin
from .window.cloud_sync import CloudSyncMixin
from .window.export import ExportMixin
from .window.finders import FindersMixin
from .window.folder_sync import FolderSyncMixin
from .window.history import HistoryMixin
from .window.ink_search import InkSearchMixin
from .window.media import MediaMixin
from .window.notebooks import NotebookMixin
from .window.page_map import PageMapMixin
from .window.pages import PageActionsMixin
from .window.presentation import PresentationMixin
from .window.remove_app import RemoveAppMixin
from .window.session import SessionMixin
from .window.settings import SettingsMixin
from .window.split_view import SplitViewMixin
from .window.start import StartPageMixin
from .window.studio import StudioMixin
from .window.templates import TemplatesMixin
from .window.tool_pages import ToolHeader, ToolPagesMixin
from .window.tools import ToolsMixin
from .window.voice import VoiceMixin
from .window.year_in_ink import YearInInkMixin
from ..core.glass_dialog import (
    glass_confirm,
)
from ..ui.presentation_minimap import PresentationMinimap
from ..ui.canvas_panes import CanvasPane, CanvasSplit, make_pane
from ..ui.command_palette import CommandPalette
from ..ui.connections_popup import ConnectionsPopup
from ..ui.presentation_pacing import PacingBar
from ..ui.presentation_panel import PresentationPanel
from ..ui.presentation_rehearsal import RehearsalPanel, RehearsalReadout
from ..ui.presentation_save_panel import PresentationSavePanel
from ..ui.presentation_toolbar import PresentationToolbar
from ..ui.presenter_view import AudienceView, PresenterStrip
from ..ui.search_panel import NotebookSearchPanel
from ..ui.sidebar import Sidebar
from ..ui.toolbar import ToolBar
from ..ui.window_style import window_sheet

if TYPE_CHECKING:
    from ..ui.graph_plotter import GraphPlotterWindow
    from ..ui.history_panel import HistoryPanel
    from ..ui.graph_view import GraphWindow
    from ..ui.settings_popup import SettingsPopup
    from ..ui.settings_window import SettingsWindow
    from ..ui.shortcuts_dialog import ShortcutsPanel
    from ..ui.tour import TourController
    from ..ui.trash_panel import TrashPanel
    from ..ui.voice_orb import VoiceOrb
    from ..ui.voice_setup_card import VoiceSetupCard



# How often the open tabs are re-stamped as the current session (window/session.py).
_SESSION_TICK_MS = 60_000







from PySide6.QtCore import Signal, Qt

from ..core.island import MARGIN


class SidebarEdge(QWidget):
    """The window's edge on the sidebar's side: click it to bring the sidebar
    in or send it away.

    It floats over the canvas instead of taking a column of the layout, so the
    page runs to the window's edge. At rest it is a sliver; the pointer finding
    it widens the catch and shows a grabber that follows the pointer up and
    down. The grabber lingers after the pointer leaves, so a fling that
    overshoots the window can come back and still find it.
    """

    toggled = Signal()

    _REST = 8  # stops a flung pointer on a maximised window
    _REACH = 22  # room to land in on the way back from an overshoot
    _LINGER_MS = 700
    _GRIP = 56.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.setToolTip("Show or hide the notebook sidebar")
        self._sidebar_visible = True
        self._on_right = False
        self._area = QRect()
        self._found = False
        self._y = 0.0
        self._glow = 0.0
        self._glow_anim = QVariantAnimation(self)
        motion.timed(self._glow_anim, 220)
        self._glow_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._glow_anim.valueChanged.connect(self._on_glow)
        self._glow_anim.finished.connect(self._settle)
        self._linger = QTimer(self)
        self._linger.setSingleShot(True)
        self._linger.setInterval(self._LINGER_MS)
        self._linger.timeout.connect(lambda: self._glow_to(0.0))

    def set_sidebar_visible(self, visible: bool) -> None:
        self._sidebar_visible = visible
        self._fit()
        self.update()

    def set_on_right(self, on_right: bool) -> None:
        self._on_right = on_right
        self._fit()
        self.update()

    def place(self, area: QRect) -> None:
        """Pin to the outer edge of *area*, the canvas's rect in the parent."""
        self._area = QRect(area)
        self._fit()

    def _fit(self) -> None:
        area = self._area
        if area.isEmpty():
            return
        # An open sidebar's card reaches to MARGIN from the edge; the catch
        # stays out in that gap so it never takes a click meant for the card.
        width = self._REST
        if self._found:
            width = MARGIN if self._sidebar_visible else self._REACH
        x = area.right() + 1 - width if self._on_right else area.left()
        self.setGeometry(x, area.top(), width, area.height())

    def _glow_to(self, target: float) -> None:
        self._glow_anim.stop()
        self._glow_anim.setStartValue(self._glow)
        self._glow_anim.setEndValue(target)
        self._glow_anim.start()

    def _on_glow(self, value) -> None:
        self._glow = float(value)
        self.update()

    def _settle(self) -> None:
        if self._glow <= 0.0 and self._found:
            self._found = False
            self._fit()

    def enterEvent(self, event) -> None:
        self._linger.stop()
        self._y = event.position().y()
        if not self._found:
            self._found = True
            self._fit()
        self._glow_to(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._linger.start()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event) -> None:
        self._y = event.position().y()
        self.update()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.toggled.emit()
        super().mousePressEvent(event)

    def _capsule(self, p: QPainter, cy: float, w: float, h: float, colour: QColor) -> None:
        cx = self.width() - MARGIN / 2 if self._on_right else MARGIN / 2
        p.setBrush(colour)
        p.drawRoundedRect(QRectF(cx - w / 2, cy - h / 2, w, h), w / 2, w / 2)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        g = self._glow
        # A folded sidebar leaves a faint tick mid-edge, so the edge says it
        # does something without being a bar.
        if not self._sidebar_visible and g < 1.0:
            self._capsule(p, self.height() / 2, 3.0, 28.0, QColor(150, 150, 150, round(70 * (1 - g))))
        if g > 0.0:
            h = self._GRIP * (0.6 + 0.4 * g)
            y = min(max(self._y, h / 2 + 6), self.height() - h / 2 - 6)
            self._capsule(p, y, 3.0 + 2.0 * g, h, QColor(120, 120, 120, round(200 * g)))



class MainWindow(
    NotebookMixin,
    PageActionsMixin,
    TemplatesMixin,
    SessionMixin,
    FolderSyncMixin,
    CloudSyncMixin,
    HistoryMixin,
    ToolsMixin,
    MediaMixin,
    SplitViewMixin,
    StartPageMixin,
    FindersMixin,
    ToolPagesMixin,
    PresentationMixin,
    PageMapMixin,
    ExportMixin,
    SettingsMixin,
    RemoveAppMixin,
    InkSearchMixin,
    VoiceMixin,
    AssistantAccessMixin,
    StudioMixin,
    YearInInkMixin,
    ActivityMixin,
    QMainWindow,
):
    """The composition root: builds the window and wires its parts together.

    Each feature's methods live in a mixin under ui/window/. The state they
    share is all set up in __init__ here, and Qt's event overrides stay here.
    """

    def __init__(self, just_set_up: bool = False):
        super().__init__()
        # Setup (ui/setup_window.py) ran this launch: the tour follows it.
        self._just_set_up = just_set_up
        self.setWindowTitle("penultimate")
        self._restore_window_geometry()

        # ── Data ─────────────────────────────────────────────────────
        # The open folder and notebook; current_workspace_path and _notebook
        # below read through to it.
        self._workspace = WorkspaceController()
        self._trash = TrashController(self._workspace)
        self._navigation = NavigationController(self._workspace)
        # Live edits are not in the model until the canvas flushes them.
        self._search = SearchController(
            self._workspace, before_search=lambda: self._scene.sync_text_items_to_model()
        )
        # Commands address models by identity, and after a restore none of
        # those models are on the page any more.
        self._history = HistoryController(
            self._workspace,
            on_content_replaced=lambda uid: [
                pane.scene.discard_undo_history(uid) for pane in self._panes
            ],
        )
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
        self._studio = None  # ui/studio/panel.StudioPanel, built on first open
        self._quick_ask = None  # ui/studio/quick_ask.QuickAsk, beside a selection
        self._studio_expanded = False  # filling the window in place of the canvas
        self._trash_panel: TrashPanel | None = None
        self._history_panel: HistoryPanel | None = None
        self._history_page: tuple[str, str] | None = None  # section_uid, page_uid
        self._history_thumb_queue: list[str] = []
        self._thumb_scene: CanvasScene | None = None
        # (digest, dark, dpr) → pixmap. A stored version never changes, so
        # its thumbnail is drawn once per session, not on every panel open.
        self._history_thumbs: dict[tuple, QPixmap] = {}
        self._history_previews: dict[tuple, QPixmap] = {}
        self._history_preview_wanted: str | None = None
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

        self._hover_strip = SidebarEdge()
        self._hover_strip.toggled.connect(self._on_sidebar_toggled)

        # Canvas and embedded tool views (plotter, graph) share this slot so
        # tools open inside the app instead of as separate windows.
        self._center_stack = QStackedWidget()
        # One pane fills it; a second joins it beside the first. A splitter
        # even at one pane keeps the widget the stack shows the same either
        # way, so nothing has to be swapped in and out to open a split.
        self._canvas_split = CanvasSplit()
        self._canvas_split.setObjectName("canvasSplit")
        self._canvas_split.setChildrenCollapsible(False)
        self._canvas_split.setHandleWidth(2)
        self._canvas_split.addWidget(self._panes[0].frame)
        self._center_stack.addWidget(self._canvas_split)
        self._center_stack.currentChanged.connect(lambda _i: self._sync_toolbar_for_start())
        # Covers the canvas while no page is open, so an empty section never
        # shows a stale or half-painted canvas.
        self._build_start_page()
        self._plotter_page: QWidget | None = None
        self._graph_view_page: QWidget | None = None

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self._body = body
        self._sidebar_side = get_pref("sidebar_side")
        # The sidebar and its edge float over the canvas rather than taking a
        # column of the layout, so opening it never shifts the page.
        self._sidebar.setParent(central)
        self._hover_strip.setParent(central)
        self._hover_strip.show()
        self._center_stack.installEventFilter(self)
        self._apply_sidebar_side()
        self._set_sidebar_visible(not get_pref("sidebar_collapsed"), persist=False)
        root_layout.addLayout(body)
        # Adding the layout reparents the canvas, which stacks it above the edge.
        self._hover_strip.raise_()

        self.setCentralWidget(central)

        # ── Notebook search (Ctrl+F) ─────────────────────────────────
        # Floating panel overlaid on the canvas; the window does the searching.
        self._search_panel = NotebookSearchPanel(self._view.viewport())
        self._search_panel.hide()
        self._search_panel.query_changed.connect(self._on_search_query)
        self._search_panel.activated.connect(self._on_search_activated)
        # Emitted once the exit animation has finished, not when it starts.
        self._search_panel.closed.connect(self._on_search_closed)
        # Loads stubs between events while the panel is open; see _load_search_slice.
        self._search_loader = QTimer(self)
        self._search_loader.setInterval(0)
        self._search_loader.timeout.connect(self._load_search_slice)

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
        self._note_font = str(get_pref("note_font"))
        self._motion_mode = str(get_pref("motion"))
        motion.set_mode(self._motion_mode)
        self._grid_strength = float(get_pref("grid_strength"))
        set_ruling_strength(self._grid_strength)
        self._presentation_toolbar: PresentationToolbar | None = None
        self._presentation_minimap: PresentationMinimap | None = None
        self._save_panel: PresentationSavePanel | None = None
        self._pacing_bar: PacingBar | None = None
        self._rehearsal_readout: RehearsalReadout | None = None
        self._rehearsal_panel: RehearsalPanel | None = None
        self._audience_view: AudienceView | None = None
        self._presenter_strip: PresenterStrip | None = None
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
        self._toolbar.eraser_mode_changed.connect(self._on_eraser_mode_changed)
        self._toolbar.fill_toggled.connect(self._on_fill_toggled)
        self._toolbar.fill_color_picked.connect(self._on_fill_color_picked)
        self._toolbar.highlighter_snap_changed.connect(self._on_highlighter_snap_changed)
        self._toolbar.selection_text_size_changed.connect(
            lambda size: self._restyle_selection(text_size=size)
        )
        self._toolbar.selection_text_size_custom_requested.connect(
            self._on_selection_custom_text_size
        )
        self._toolbar.ruler_style_changed.connect(self._on_ruler_style_changed)
        # Through the property, not bound to one scene: undo belongs to
        # whichever pane you are writing in.
        self._toolbar.undo_requested.connect(lambda: self._scene.undo())
        self._toolbar.redo_requested.connect(lambda: self._scene.redo())
        self._toolbar.undo_steps_requested.connect(lambda n: self._scene.undo(n))
        self._toolbar.redo_steps_requested.connect(lambda n: self._scene.redo(n))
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
        self._toolbar.paste_requested.connect(self._on_paste_pill)
        QApplication.clipboard().dataChanged.connect(self._sync_paste_pill)
        self._sync_paste_pill()
        self._toolbar.settings_requested.connect(self._open_settings_popup)
        self._toolbar.activity_clicked.connect(self._on_activity_clicked)
        self._toolbar.fullscreen_toggle_requested.connect(self._toggle_fullscreen)
        # self._toolbar.sidebar_toggled removed
        # Stylus side-button hold → temporary tool; release restores the
        # previous one. Which tool is the user's pick — see _load_stylus_buttons.
        self._load_stylus_buttons()
        self._stylus_hold_prev_tool: ToolType | None = None
        # Where to go home to once a selection a hold caught is put back down.
        self._stylus_kept_selection_from: ToolType | None = None
        # The toolbar follows what the select tool is holding. A tick late: a
        # lasso selects its items one at a time, and the handles go up after.
        # Made before any pane is wired, so each scene connects to the timer
        # itself and the connection dies with it.
        self._selection_sync = QTimer(self)
        self._selection_sync.setSingleShot(True)
        self._selection_sync.setInterval(0)
        self._selection_sync.timeout.connect(self._sync_toolbar_to_selection)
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
        self._sidebar.set_template_source(self._templates)
        self._sidebar.save_template_requested.connect(self._on_save_template_requested)
        self._sidebar.new_page_from_template_requested.connect(
            self._on_new_page_from_template_requested
        )
        self._sidebar.rename_template_requested.connect(self._on_rename_template_requested)
        self._sidebar.delete_template_requested.connect(
            self._on_delete_template_requested
        )
        self._sidebar.section_template_requested.connect(
            self._on_section_template_requested
        )
        self._sidebar.print_page_requested.connect(self._on_print_page_requested)
        self._sidebar.print_section_requested.connect(
            self._on_print_section_requested
        )
        self._sidebar.publish_page_requested.connect(self._on_publish_page_requested)
        self._sidebar.publish_section_requested.connect(
            self._on_publish_section_requested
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
        self._highlighter_snap = get_pref("highlighter_snap")
        self._eraser_mode = get_pref("eraser_mode")
        self._eraser_radius = get_pref("eraser_radius")
        self._current_tool_type = ToolType.PEN

        # ── Rendering state ──────────────────────────────────────────
        self._antialiasing_enabled = get_pref("antialiasing")
        self._smooth_images_enabled = get_pref("smooth_images")
        set_dark_pdfs(bool(get_pref("dark_pdfs")))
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
        if has_pref("interface_transparency"):
            self._transparency = get_pref("interface_transparency")
        else:
            old = "plain" if get_pref("ui_style") == "plain" else get_pref("glass_density")
            self._transparency = TRANSPARENCY_OF.get(old, TRANSPARENCY_DEFAULT)
        # Before anything paints: the material is module state, and a panel
        # built during __init__ would otherwise get one frame of the wrong one.
        set_transparency(self._transparency)
        self._theme = build_theme(dark=False)
        self._applying_style = False
        # Fires once the restyle has actually reached the pixels — see the tail
        # of _apply_style. Owned by the window so teardown cancels it.
        self._restyle_settled = QTimer(self)
        self._restyle_settled.setSingleShot(True)
        self._restyle_settled.timeout.connect(self._on_restyle_settled)

        self._math_suggestions_enabled = get_pref("math_suggestions")

        # ── Experimental opt-ins ─────────────────────────────────────
        self._voice_enabled = get_pref("experimental_voice")
        self._plots_3d_enabled = get_pref("experimental_3d_plots")
        self._shortcuts.set_available("voice_orb", self._voice_enabled)
        self._studio_enabled = get_pref("experimental_ai_studio")
        self._apply_studio_availability()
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
        self._watcher = WorkspaceWatcher(self._workspace.held_page_stamp, self)
        self._watcher.pages_changed.connect(self._on_pages_changed_externally)
        self._watcher.structure_changed.connect(self._on_workspace_structure_changed)
        self._watcher.conflicts_changed.connect(self._on_conflicts_changed)
        self._watcher.assets_arrived.connect(self._on_assets_arrived)
        self._watcher.agenda_changed.connect(self._start_page.refresh_agenda)
        # ── The same folder, mirrored to a cloud drive by the app itself ──
        self._cloud = CloudSync(self)
        self._cloud.changed.connect(self._push_cloud_state)
        self._cloud.changed.connect(self._refresh_activity)
        # What another device is about to overwrite stays in this one's history.
        self._cloud.before_overwrite = lambda: self._history.snapshot(SYNC_LABEL)
        self._cloud.keep_version = self._history.keep_page_version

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
        if self._studio_enabled and get_pref("studio_open"):
            # Once the window has laid out, and without taking the canvas's focus.
            QTimer.singleShot(0, lambda: self._open_studio(tab="restore"))

        self._toolbar.set_pen_style(self._pen_style)
        self._toolbar.set_select_style(self._select_style)
        self._toolbar.set_highlighter_snap(self._highlighter_snap)
        self._toolbar.set_eraser_mode(self._eraser_mode)
        self._toolbar.set_text_size(self._text_point_size)
        self._toolbar.set_current_color(self._pen_color)
        self._toolbar.set_color_is_auto(self._pen_color_auto)
        self._toolbar.set_current_width(self._pen_width)
        # Restored prefs have to be pushed at the canvas, which builds itself
        # with its own defaults.
        self._refresh_canvas_settings()

        self._build_page_map()
        self._sidebar.set_animated(self._motion_mode != "off")
        self._apply_style()

        # Start clean: attach the dirty callback only after startup mutations
        # (an unhidden daily section, etc.) have already been saved to disk.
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
        self._update_checker.downloaded.connect(self._on_update_downloaded)
        self._toolbar.set_update_available(
            bool(self._update_checker.pending_version())
        )
        QTimer.singleShot(4000, self._update_checker.check)
        # Deferred: the tour spotlights widgets, and their geometry is only
        # real once the window has been shown and laid out.
        QTimer.singleShot(0, self._maybe_start_tour)
        QTimer.singleShot(1500, glass_lens.warm_up)

        # Registered last, so a failure never finds a half-built window: from
        # here on an unhandled exception saves the page and says so instead of
        # aborting the process (see core/crash_guard).
        crash_guard.on_crash(self._on_unexpected_failure)

    # ── The open notebook ────────────────────────────────────────────
    # Both live on the WorkspaceController; these names predate it.

    @property
    def current_workspace_path(self) -> str | None:
        return self._workspace.path

    @current_workspace_path.setter
    def current_workspace_path(self, path: str | None) -> None:
        self._workspace.path = path

    @property
    def _notebook(self) -> Notebook:
        return self._workspace.notebook

    @_notebook.setter
    def _notebook(self, notebook: Notebook) -> None:
        self._workspace.notebook = notebook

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
        # An open card holds the canvas still wherever the pointer is, not just
        # over itself — the same cards an outside click dismisses.
        view.set_navigation_guard(self._canvas_held)
        view.flight_finished.connect(self._on_flight_finished)
        view.zoom_changed.connect(lambda z, p=pane: self._on_pane_zoomed(p, z))
        view.stylus_hold_changed.connect(self._on_stylus_hold_changed)
        view.files_dropped.connect(
            lambda paths, pos, p=pane: self._on_files_dropped(p, paths, pos)
        )
        view.image_pasted.connect(
            lambda image, pos, p=pane: self._on_image_pasted(p, image, pos)
        )
        view.paste_placement_changed.connect(self._toolbar.set_paste_placing)
        view.set_selection_handoff(
            self._take_dragged_selection, self._hover_dragged_selection
        )

        scene.page_loaded.connect(lambda p=pane: self._on_page_loaded(p))
        scene.undo_availability_changed.connect(self._sync_history_buttons)
        scene.tool_change_requested.connect(self._switch_tool)
        scene.selection_emptied.connect(self._on_selection_emptied)
        scene.selectionChanged.connect(self._selection_sync.start)
        scene.ruler_center_changed.connect(self._on_ruler_center_changed)
        scene.ruler_angle_changed.connect(self._on_ruler_angle_changed)
        scene.pdf_highlight_requested.connect(
            lambda overlay: overlay.highlight_selection(self._highlighter_color)
        )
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
        scene.set_title_suggestion_provider(self._navigation.title_suggestions)
        scene.set_connection_resolver(self._navigation.connection_title)
        scene.connection_add_requested.connect(self._open_connections_picker)
        scene.history_requested.connect(self._open_page_history)
        scene.plot_table_requested.connect(self._plot_table)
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
        scene.set_default_text_family(self._note_font)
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
        t = self._theme
        scene.set_theme_mode(dark=t.dark)
        scene.set_selection_theme_colors(
            outline=QColor(t.accent),
            handle_fill=QColor(t.control),
            handle_border=QColor(t.accent),
            guide=QColor(t.accent_fill),
        )
        pane.frame.set_accent(QColor(t.accent))
        self._canvas_split.set_seam_color(QColor(t.faint))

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

    def _zoom_from_keys(self, factor: float | None) -> None:
        """Zoom by *factor*, or back to 100% for None — unless a card is open.

        The canvas behind a card is a still backdrop (see set_navigation_guard),
        and re-rendering the page under the settings window's glass is what
        made zooming there lag.
        """
        if self._canvas_held():
            return
        view = self._view
        view.zoom_to(1.0 if factor is None else view.zoom_level * factor)

    def _canvas_held(self) -> bool:
        """Whether the canvas is a still backdrop: a card is open over it.

        The presentation panel counts although a click on the canvas does not
        dismiss it (that click draws a frame): panning under it slid the page
        out from under its frosted snapshot and re-blurred it every tick.
        """
        panel = self._presentation_panel
        return bool(self._open_overlays()) or (panel is not None and panel.is_open())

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
            location = self._workspace.locate_page(page.uid)
            if location is not None:
                self._sidebar.select_page(*location)
        self._toolbar.set_zoom_text(self._view.zoom_level)
        self._sync_settings_window_from_state()
        self._position_overlays()
        self._studio_follow_page()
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
        # Not a panel: it stays up across the move, over whichever half has no page.
        if self._start_page.parent() is not viewport:
            self._sync_start_page()

    # ── Unsaved changes ──────────────────────────────────────────────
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
        # …and a different notebook is a different index. Deferred, because
        # opening the model held the first frame back by half a second.
        self._ink_reader = None
        QTimer.singleShot(2000, self._start_ink_indexing_when_ready)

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

    # ── The shortcut registry ────────────────────────────────────────
    def _register_shortcuts(self) -> None:
        reg = self._shortcuts.register
        # Lambdas, not bound methods: QAction.triggered hands over `checked`,
        # which undo() would take as steps=False and do nothing — and a bound
        # method would stay with the first pane in split view.
        reg("undo", lambda: self._scene.undo())
        reg("redo", lambda: self._scene.redo())
        reg("redo_alt", lambda: self._scene.redo())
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
        reg("highlight_text", self._on_highlight_text)
        reg("zoom_in", lambda: self._zoom_from_keys(1.2))
        reg("zoom_out", lambda: self._zoom_from_keys(1 / 1.2))
        reg("zoom_reset", lambda: self._zoom_from_keys(None))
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
        reg("start_page", self._go_to_start_page)
        reg("tool_pen", lambda: self._switch_tool(ToolType.PEN))
        reg("tool_highlighter", lambda: self._switch_tool(ToolType.HIGHLIGHTER))
        reg("tool_eraser", lambda: self._switch_tool(ToolType.ERASER))
        reg("tool_select", lambda: self._switch_tool(ToolType.SELECT))
        reg("tool_text", lambda: self._switch_tool(ToolType.TEXT))
        reg("tool_laser", lambda: self._switch_tool(ToolType.LASER))
        reg("voice_orb", self._toggle_voice_orb)
        reg("copy_ink_as_text", self._copy_ink_as_text)
        reg("studio_toggle", self._toggle_studio)
        self._toolbar.studio_requested.connect(self._toggle_studio)
        reg("studio_fullscreen", self._toggle_studio_expanded)
        reg("studio_review", self._studio_review)
        reg("studio_explain", lambda: self._studio_run("explain", selection=True))
        reg("studio_flashcards", lambda: self._studio_run("flashcards", selection=True))
        reg("studio_summarize", lambda: self._studio_run("summarize"))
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
            return {
                key: target if callable(target) else (lambda w=target: w)
                for key, target in source.items()
            }

        return {
            "canvas": lambda: self._view,
            "window": lambda: self,
            "page.heading": self._page_heading_tour_rect,
            **resolvers(self._toolbar.tour_targets()),
            **resolvers(self._sidebar.tour_targets()),
        }

    def _tour_stages(self) -> dict:
        """What a tour step can open, and how it is put away again."""
        from ..ui.settings_window import CATEGORIES

        def close_settings() -> None:
            if self._settings_window is not None and self._settings_window.is_open():
                self._settings_window.close_animated()

        def close_frames() -> None:
            panel = self._presentation_panel
            if panel is not None and panel.is_open():
                panel.close_animated()

        stages = {
            f"settings:{uid}": (lambda uid=uid: self._open_settings_window(uid), close_settings)
            for uid, _label in CATEGORIES
        }
        stages["search"] = (self._open_search, self._close_search)
        stages["frames"] = (self._open_presentation_panel, close_frames)
        stages["plotter"] = (self._open_graph_plotter, self._show_canvas)
        return stages

    def _tour_lookup(self, key: str) -> QRect | QWidget | None:
        """Targets named on the fly: ``settings/<category>/<group title>``, and
        the cards of the panels a stage opens (``search``, ``frames``)."""
        kind, _, rest = key.partition("/")
        if kind == "settings" and self._settings_window is not None:
            category, _, titles = rest.partition("/")
            united = QRect()
            # "Ink+Pen buttons": one spotlight over neighbouring groups.
            for title in titles.split("+"):
                rect = self._settings_window.tour_group(category, title)
                if rect is not None and not rect.isEmpty():
                    united = united.united(rect)
            if united.isEmpty():
                return None
            return united.translated(self._settings_window.mapTo(self, QPoint(0, 0)))
        panels = {"search": self._search_panel, "frames": self._presentation_panel}
        panel = panels.get(kind)
        if panel is not None and panel.isVisible():
            card = panel.card_geometry()  # in its parent's coordinates
            return QRect(panel.parentWidget().mapTo(self, card.topLeft()), card.size())
        return None

    def _page_heading_tour_rect(self) -> QRect | None:
        """The page title and its tag/link row, in window coordinates — or
        None while they are scrolled out of sight."""
        rect = self._scene.page_heading_rect()
        if rect is None:
            return None
        viewport = self._view.viewport()
        on_screen = self._view.mapFromScene(rect).boundingRect() & viewport.rect()
        if on_screen.isEmpty():
            return None
        return on_screen.translated(viewport.mapTo(self, QPoint(0, 0)))

    def _ensure_tour(self) -> TourController:
        if self._tour is None:
            from ..ui.tour import TourController

            self._tour = TourController(
                self, self._tour_targets(), self._tour_stages(), self._tour_lookup
            )
            self._tour.set_theme(self._theme)
            self._tour.finished.connect(self._view.setFocus)
        return self._tour

    def _maybe_start_tour(self) -> None:
        """After setup, walks the core chapter; after that it is opt-in."""
        from ..ui.tour import tour_is_seen

        if self._just_set_up:
            self._fetch_setup_models()
        if not self._just_set_up and not tour_is_seen():
            # The tour follows setup or not at all: settings kept from an
            # earlier install skip setup, and a reinstall then opened on a
            # tour with no word of hello.
            set_pref("tour_seen", True)
        asked = self._keep_menu_entry(may_ask=tour_is_seen())
        if not tour_is_seen():
            self.start_tour_chapter("core")
            return
        if asked:
            return
        if self._maybe_offer_year_in_ink():
            return  # one nudge a launch, and at the year's turn this is it
        self._maybe_show_tip()

    def _fetch_setup_models(self) -> None:
        """A model switched on in setup was agreed to there, size and all:
        fetch it now, behind the activity pill, rather than ask again."""
        from ..core import handwriting, speech

        def fetch(card_for):
            def answered(payload) -> None:
                if getattr(payload, "ready", True) or not getattr(payload, "installed", True):
                    return
                card_for(int(getattr(payload, "download_bytes", 0) or 0)).start_download()
                self._refresh_activity()

            return answered

        if self._handwriting_enabled:
            handwriting.check_ready(fetch(self._handwriting_card))
        if get_pref("experimental_voice"):
            speech.check_ready(fetch(self._voice_card))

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
        # The steps talk about the page in front of you, so leave the Start
        # page for the one last written on.
        if self._scene.current_page is None:
            entry = next(iter(self._start_entries()), None)
            if entry is not None:
                self._open_from_start(entry.section_uid, entry.page_uid)
        # Steps spotlight the sidebar, so it has to be on screen — but only for
        # the tour; the collapsed default is still what the next launch gets.
        if not self._sidebar.isVisible():
            self._set_sidebar_visible(True, persist=False)
        self._ensure_tour().start(chapter)

    # ── Keys, and the shortcuts panel ────────────────────────────────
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
        # Asked for from Settings, it opens over Settings and closing it lands
        # back there, rather than sending you out to the page.
        settings = self._settings_window
        over_settings = settings is not None and settings.is_open()
        self._hide_settings_popup()
        if not over_settings:
            self._show_canvas()
        if self._shortcuts_panel is None:
            from ..ui.shortcuts_dialog import ShortcutsPanel

            self._shortcuts_panel = ShortcutsPanel(
                self._shortcuts, self._view.viewport()
            )
            self._shortcuts_panel.hide()
            self._shortcuts_panel.closed.connect(self._on_shortcuts_closed)
        if over_settings and self._shortcuts_panel.parent() is not self.centralWidget():
            # Above the settings window, which covers the canvas viewport.
            self._shortcuts_panel.setParent(self.centralWidget())
        self._shortcuts_panel.set_theme(self._theme)
        self._present_overlay(self._shortcuts_panel, self._position_shortcuts_panel)

    def _position_shortcuts_panel(self) -> None:
        self._center_card(self._shortcuts_panel, 240, height=620)

    def _on_shortcuts_closed(self) -> None:
        self._release_overlay_filter()
        self._return_focus_to_canvas()

    # ── Overlays, and what fills the centre ──────────────────────────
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
        # Each of these returns at once for an overlay that is not showing.
        self._sync_page_map()
        self._position_start_page()
        self._position_search_panel()
        self._position_shortcuts_panel()
        # The orb is the exception: it hangs off the window, so a scroll leaves
        # it alone — but its home is still measured from the viewport's edges.
        self._position_voice_orb()
        self._position_voice_setup()
        self._position_trash_panel()
        self._position_history_panel()
        self._position_settings_window()
        self._position_presentation_panel()
        self._position_pacing_bar()
        self._position_presentation_toolbar()
        self._position_presentation_minimap()
        self._position_prompts()
        self._position_presenter_strip()
        if self._rehearsal_readout is not None and self._rehearsal_readout.isVisible():
            self._rehearsal_readout.pin()
            if self._presenter_strip is not None and self._presenter_strip.isVisible():
                readout = self._rehearsal_readout
                readout.move(readout.x() - self._presenter_strip.inset(), readout.y())
        # Not a viewport child but anchored to one: the equation \command
        # popup is a top-level glass window pinned to a scene position.
        text_item = self._scene.active_text_item()
        if text_item is not None:
            text_item.reanchor_math_suggestions()

    def _show_canvas(self, *, keep_studio: bool = False) -> None:
        # The panels this opens sit over the canvas, which a full-window Studio hides.
        if not keep_studio:
            self._set_studio_expanded(False)
        leaving = self._center_stack.currentWidget()
        tool_page = leaving is not None and leaving in (self._plotter_page, self._graph_view_page)
        before = self._center_snapshot() if tool_page else None
        self._center_stack.setCurrentWidget(self._canvas_split)
        self._sync_start_page()
        self._sync_page_map()
        self._play_center_transition(before, opening=False)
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

    def _on_navigation_requested(self, nav_type: str, target: str) -> None:
        """Handle navigation requests from the canvas (links/tags/urls)."""
        where = self._navigation.resolve(nav_type, target)
        if where.destination is Destination.URL:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices

            QDesktopServices.openUrl(QUrl(where.url))
        elif where.location is not None:
            self._sidebar.select_page(*where.location)
        elif where.destination is Destination.SECTION:
            self._sidebar.select_section(where.section_uid)
        elif where.destination is Destination.TAG:
            # A tag has no single home; the link graph shows everything wearing it.
            self._open_graph_view()

    # ── Connections row (tag/link chips under the page title) ────────
    def _open_connections_picker(self, scene_pos) -> None:
        page = self._scene.current_page
        if page is None:
            return
        popup = self._connections_popup
        if popup is None:
            popup = ConnectionsPopup(self)
            popup.chosen.connect(self._scene.add_page_connection)
            self._connections_popup = popup
        popup.set_theme(self._theme)

        taken = {("tag", tag) for tag in page.tags}
        taken |= {(link.kind, link.uid) for link in page.links}
        anchor = self._view.viewport().mapToGlobal(self._view.mapFromScene(scene_pos))
        popup.open_at(anchor, self._navigation.candidates(page.uid), taken)

    # ── Overlay cards: presenting, backdrops, dismissing ─────────────
    def _center_card(
        self, panel, floor: int, height: int | None = None, width: int | None = None
    ) -> None:
        """Size *panel*'s card and centre it on the canvas.

        *height* defaults to what the panel asks for, never less than *floor*;
        where the window allows, the card keeps 28 px clear above and below.
        """
        if panel is None or not panel.isVisible():
            return
        viewport = panel.parentWidget()
        if height is None:
            height = max(panel.preferred_card_height(), floor)
        width = width or panel.CARD_W
        height = min(height, max(floor, viewport.height() - 56))
        panel.set_card_size(width, height)
        panel.move_card(
            max(12, (viewport.width() - width) // 2),
            max(12, (viewport.height() - height) // 2),
        )
        self._refresh_overlay_backdrop(panel)

    def _present_overlay(
        self, panel, position: Callable[[], None], *, click_away: bool = True
    ) -> None:
        """Open *panel* where *position* puts it; the entrance plays only once.

        A panel that is already open is just refilled and re-pinned. With
        *click_away*, every press in the app is watched while it is open, so a
        click anywhere else dismisses it.
        """
        already_open = panel.is_open()
        panel.open_animated()
        position()
        if not already_open:
            panel.play_open()
            if click_away:
                QApplication.instance().installEventFilter(self)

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
        if panel.parent() is self.centralWidget():  # over Settings, not a page
            # Flat, not frosted: rows of settings text blurred through the
            # card read as smudges under the card's own rows.
            flat = QPixmap(geo.size())
            flat.fill(QColor(self._theme.window))
            panel.set_backdrop(flat)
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
            self._presentation_panel,
            self._presentation_minimap,
            self._save_panel,
            self._rehearsal_panel,
        ):
            if panel is not None:
                self._refresh_overlay_backdrop(panel)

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
        settings = self._settings_window
        if settings is not None and settings.is_open():
            if focused is None or not settings.isAncestorOf(focused):
                settings.setFocus()  # or its Esc never arrives
            return
        self._view.setFocus()

    def eventFilter(self, obj, event) -> bool:
        etype = event.type()
        if obj is self._view.viewport() and etype == QtEvent.Type.Resize:
            self._position_overlays()
        if obj is self._center_stack and etype in (QtEvent.Type.Resize, QtEvent.Type.Move):
            self._place_sidebar()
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
            if open_panels:
                pos = event.globalPosition().toPoint()
                if not any(panel.contains_global(pos) for panel in open_panels):
                    for panel in open_panels:
                        panel.close_animated()
                    return True
        return super().eventFilter(obj, event)

    # ── A page arriving, and the sidebar ─────────────────────────────
    def _on_page_loaded(self, pane: CanvasPane | None = None) -> None:
        """The scene cleared its items — rebuild anything we put there.

        Only for the primary pane: the presentation controller was handed that
        view and that scene when the window was built, and a page arriving in
        the split half is not its business.
        """
        if pane is None or pane is self._pane:
            self._studio_follow_page()
        if pane is not None and pane is not self._panes[0]:
            return
        self._presentation.reload()
        self._refresh_presentation_panel()
        # Don't yank the user out of an embedded tool page (plotter, graph).
        # The canvas is the *splitter*, not the view: reading `self._view` here
        # named a widget the stack has never held since the split landed, so a
        # page closing while the canvas was up never reached the empty state.
        if self._center_stack.currentWidget() is self._canvas_split:
            self._show_canvas(keep_studio=True)
        self._sync_page_map()

    def _on_sidebar_toggled(self) -> None:
        # A reveal in fullscreen is on loan for one errand, so it must not
        # become the arrangement the next windowed launch starts from.
        self._set_sidebar_visible(
            not self._sidebar.isVisible(), persist=not self._is_fullscreen, animate=True
        )

    def _set_sidebar_visible(
        self, visible: bool, *, persist: bool = True, animate: bool = False
    ) -> None:
        finish_running(self, "_sidebar_slide")
        sidebar = self._sidebar
        animate = (
            animate
            and visible != sidebar.isVisible()
            and sidebar.parentWidget() is not None
            and sidebar.window().isVisible()
        )
        if animate and not visible:
            # Its last picture, taken while it still has a place to be drawn in.
            picture, rect = snapshot(sidebar), sidebar.geometry()
        self._sidebar.setVisible(visible)
        if visible:
            self._place_sidebar()
            sidebar.raise_()
            self._hover_strip.raise_()
            if self._is_fullscreen:
                self._toolbar.raise_()  # the floating dock stays on top
        if animate:
            if visible:
                picture, rect = snapshot(sidebar), sidebar.geometry()
            self._slide_sidebar(visible, picture, rect)
        self._hover_strip.set_sidebar_visible(visible)
        self._sync_page_map()
        if persist:
            set_pref("sidebar_collapsed", not visible)

    def _place_sidebar(self) -> None:
        area, sidebar = self._center_stack.geometry(), self._sidebar
        x = area.right() + 1 - sidebar.width() if self._sidebar_side == "right" else area.left()
        sidebar.setGeometry(x, area.top(), sidebar.width(), area.height())
        self._hover_strip.place(area)

    def _slide_sidebar(self, showing: bool, picture: QPixmap, rect: QRect) -> None:
        """Slide a picture of the island in or out over the canvas."""
        from ..core.morph_overlay import Layer, MorphOverlay, hide_painting, restore_painting

        shift = 12.0 if self._sidebar_side == "right" else -12.0
        home = QRectF(rect)
        away = home.translated(shift, 0.0)
        sidebar = self._sidebar
        if showing:
            hide_painting(sidebar)

        def done() -> None:
            self._sidebar_slide = None
            restore_painting(sidebar)

        span = home.united(away).toAlignedRect().adjusted(-1, 0, 1, 0)
        slide = MorphOverlay(self._central, span, response=0.34, on_done=done)
        if showing:
            slide.add(Layer(picture, away, home, (0.0, 1.0), (0.0, 0.7)))
        else:
            slide.add(Layer(picture, home, away, (1.0, 0.0), (0.0, 0.7)))
        self._sidebar_slide = slide
        slide.start()

    # ── Fullscreen / floating dock ───────────────────────────────────

    def _toggle_fullscreen(self) -> None:
        if self._is_fullscreen:
            self._exit_fullscreen()
        else:
            self._enter_fullscreen()

    def _enter_fullscreen(self) -> None:
        finish_running(self, "_sidebar_slide")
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

        # Hide the sidebar for the full canvas, but leave its edge on the
        # screen edge: it is the only way back to another page or section once
        # the chrome is gone.
        self._sidebar.setVisible(False)
        self._hover_strip.set_sidebar_visible(False)

        # Lift the toolbar out of the top row so it floats over the canvas. It
        # already paints itself as an island, so nothing about its look changes
        # — only what sits behind it.
        self._root_layout.removeWidget(self._toolbar)
        self._toolbar.setParent(self._central)

        # Added on top of maximized, not swapped for it: dropping maximized
        # first has the window manager shrink the window to its normal size
        # and grow it back out, a visible flash on GNOME's X11 windows.
        self.setWindowState(self.windowState() | Qt.WindowState.WindowFullScreen)
        self._toolbar.show()
        self._toolbar.raise_()
        self._toolbar.set_fullscreen_state(True)
        self._reposition_dock()

    def _sync_toolbar_for_start(self) -> None:
        self._toolbar.set_start_page(
            not self._start_page.isHidden()
            and self._center_stack.currentWidget() is self._canvas_split
        )
        self._reposition_dock()

    def _exit_fullscreen(self) -> None:
        finish_running(self, "_sidebar_slide")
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
            self.setWindowState(
                (self.windowState() & ~Qt.WindowState.WindowFullScreen)
                | Qt.WindowState.WindowMaximized
            )
            return

        self.showNormal()
        rect = self._pre_fullscreen_geometry
        if rect is None:
            return
        self.setGeometry(rect)
        QTimer.singleShot(0, lambda: self.setGeometry(rect))

    def _reposition_dock(self) -> None:
        if not self._is_fullscreen:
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
        if self._toolbar.on_start_page():
            x = area.right() - width - 16  # just the window's controls: in the corner
        # y=6 on top of the toolbar's own 10px shadow margin.
        self._toolbar.setGeometry(x, 6, width, hint.height())
        self._toolbar.raise_()

    # ── Window geometry, and closing ─────────────────────────────────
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
            self._cloud.finish_on_quit()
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
            self._history.snapshot("quit")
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
        if self._studio is not None:
            self._studio.shutdown()
        # Tearing the interpreter down with a Qt.Popup still open segfaults in
        # the binding's final collection — dismiss ours rather than gamble on
        # GC order.
        self._dismiss_settings()
        if self._connections_popup is not None:
            self._connections_popup.hide()
        super().closeEvent(event)

    # ── Appearance: theme, accent, material, sidebar side ────────────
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

    def _on_transparency_changed(self, value: int) -> None:
        self._transparency = max(0, min(100, int(value)))
        set_pref("interface_transparency", self._transparency)
        if self._settings_window is not None:
            self._settings_window.set_transparency(self._transparency)
        # Every card takes its tint from the theme, and the open ones re-grab
        # their blurred backdrop once the restyle settles.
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
        self._sync_page_map()  # the floating map keeps to the sidebar's side

    def _apply_sidebar_side(self) -> None:
        on_right = self._sidebar_side == "right"
        order = [self._center_stack]
        # The Studio docks on the side the sidebar does not.
        if self._studio is not None:
            order.append(self._studio)
            self._studio.set_side(not on_right)
        if on_right:
            order.reverse()
        for widget in order:
            self._body.removeWidget(widget)
            self._body.addWidget(widget, 1 if widget is self._center_stack else 0)
        self._hover_strip.set_on_right(on_right)
        self._place_sidebar()

    # ── Theming ──────────────────────────────────────────────────────

    def _apply_style(self) -> None:
        if self._applying_style:
            return
        self._applying_style = True
        try:
            # The material is app-wide module state rather than a theme token,
            # because the popups and menus that read it outlive this window.
            set_transparency(self._transparency)
            dark = self._resolved_theme_is_dark()
            theme_changed = dark != self._theme.dark
            # Publish the accent first: the tool glyphs are drawn in it.
            set_accent(self._accent, dark)
            t = self._theme = build_theme(dark, self._accent)
            self._toolbar.set_tool_icon_theme(dark)
            self._toolbar.set_background_combo_arrow_color(t.muted)
            set_glass_theme(dark)  # menus/combo popups are their own windows
            set_tooltip_theme(t)
            # Both halves, not "the canvas": a pane left on the old theme is
            # what a theme switch looked like with the split open.
            self._refresh_canvas_settings()
            self._toolbar.set_theme_text_ink(self._scene.text_ink)
            self._start_page.set_theme(t)
            self._search_panel.set_theme(t)
            for surface in (
                self._settings_popup,
                self._settings_window,
                self._graph_window,
                self._graph_plotter,
                self._shortcuts_panel,
                self._voice_orb,
                self._voice_setup,
                self._trash_panel,
                self._history_panel,
                self._tour,
                self._recap,
                self._recap_offer,
                self._presentation_panel,
                self._studio,
                self._quick_ask,
            ):
                if surface is not None:
                    surface.set_theme(t)
            self._presentation.set_theme(dark, t.accent)
            self._apply_presentation_theme()

            if self._pen_color_auto and theme_changed:
                self._pen_color = self._default_pen_color(dark)
                if self._current_tool_type != ToolType.HIGHLIGHTER:
                    self._toolbar.set_current_color(self._pen_color)
                self._apply_tool()

            # Selection pills replace the checked-state backgrounds below.
            pill_fill, pill_edge = QColor(t.accent_fill), QColor(t.accent)
            self._toolbar.set_pill_colors(pill_fill, pill_edge)
            self._toolbar.set_slider_theme(QColor(t.slider), QColor(t.accent), dark)
            self._sidebar.set_pill_colors(pill_fill, pill_edge, t.hover_fill, t.hover_edge)
            self._apply_page_map_theme(t)

            # The toolbar and sidebar paint themselves as floating islands, so
            # their surface comes from here rather than from the stylesheet.
            island_tint = QColor(t.toolbar)
            self._toolbar.set_island_theme(island_tint, dark)
            self._sidebar.set_island_theme(island_tint, dark)
            for header in self._tool_headers:
                header.set_island_theme(island_tint, dark)

            self.setStyleSheet(window_sheet(t))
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

    @property
    def _theme_is_dark(self) -> bool:
        return self._theme.dark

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
        self._position_settings_window()  # after the dock, which raises itself
        if self._tour is not None:
            self._tour.relayout()
        if self._recap is not None:
            self._recap.relayout()
        if self._recap_offer is not None:
            self._recap_offer.place(self.rect())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if (handle := self.windowHandle()) is not None:
            keep_last_pixel(handle)

    def changeEvent(self, a0) -> None:
        event_type = None
        if a0 is not None:
            with contextlib.suppress(RecursionError):
                event_type = a0.type()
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

