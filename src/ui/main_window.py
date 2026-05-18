"""Main application window — wires canvas, toolbar, sidebar, and file I/O."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING
import uuid

from PyQt6.QtCore import QEvent as QtEvent
from PyQt6.QtCore import QSettings, QTimer
from PyQt6.QtGui import QAction, QColor, QImageReader, QKeySequence, QPainter
from PyQt6.QtWidgets import (
    QColorDialog,
    QCheckBox,
    QFileDialog,
    QGraphicsView,
    QHBoxLayout,
    QInputDialog,
    QMainWindow,
    QMessageBox,
    QDialog,
    QDialogButtonBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..core.canvas_scene import CanvasScene
from ..core.canvas_view import CanvasView
from ..core.tools import (
    EraserTool,
    HighlighterTool,
    PenTool,
    SelectTool,
    TextTool,
    ToolType,
)
from ..io.file_io import (
    save_workspace,
    save_workspace_metadata_checkpoint,
    load_workspace,
    save_page,
    import_legacy_note,
    rename_section,
    rename_page,
    move_page_file,
    delete_page_file,
    delete_section_dir,
)
from ..model.media_item import MediaItem
from ..model.notebook import Notebook
from ..model.page import BackgroundStyle, Page, PageLayout, RulerStyle
from ..model.section import Section
from ..ui.sidebar import Sidebar
from ..ui.toolbar import ToolBar

if TYPE_CHECKING:
    from ..ui.graph_view import GraphWindow
    from ..ui.settings_popup import SettingsPopup


_AUTOSAVE_DIR = Path.home() / ".local" / "share" / "penultimate" / "autosave"
_AUTOSAVE_INTERVAL_MS = 30_000  # 30 seconds
_QPDF_DOCUMENT_CLASS_UNSET = object()
_QPDF_DOCUMENT_CLASS = _QPDF_DOCUMENT_CLASS_UNSET


def _get_qpdf_document_class():
    global _QPDF_DOCUMENT_CLASS
    if _QPDF_DOCUMENT_CLASS is _QPDF_DOCUMENT_CLASS_UNSET:
        try:
            from PyQt6.QtPdf import QPdfDocument
        except Exception:  # pragma: no cover - platform/packaging dependent
            _QPDF_DOCUMENT_CLASS = None
        else:
            _QPDF_DOCUMENT_CLASS = QPdfDocument
    return _QPDF_DOCUMENT_CLASS


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("penultimate")
        self.resize(1280, 800)

        # ── Data ─────────────────────────────────────────────────────
        self.current_workspace_path: str | None = None
        self._notebook = None  # Will be initialized in _init_workspace
        self._init_workspace()

        # ── Core ─────────────────────────────────────────────────────
        self._scene = CanvasScene()
        self._view = CanvasView(self._scene)

        # ── UI pieces ────────────────────────────────────────────────
        self._toolbar = ToolBar()
        self._toolbar.scene = (
            self._scene
        )  # Connect toolbar to scene for text box access
        self._sidebar = Sidebar()
        self._settings_popup: SettingsPopup | None = None
        self._graph_window: GraphWindow | None = None

        # ── Layout ───────────────────────────────────────────────────
        central = QWidget()
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        root_layout.addWidget(self._toolbar)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._sidebar)
        body.addWidget(self._view, stretch=1)
        root_layout.addLayout(body)

        self.setCentralWidget(central)

        # ── Signal wiring ────────────────────────────────────────────
        self._toolbar.tool_changed.connect(self._on_tool_changed)
        self._toolbar.color_changed.connect(self._on_color_changed)
        self._toolbar.width_changed.connect(self._on_width_changed)
        self._toolbar.pen_style_changed.connect(self._on_pen_style_changed)
        self._toolbar.select_style_changed.connect(self._on_select_style_changed)
        self._toolbar.ruler_toggled.connect(self._on_ruler_toggled)
        self._toolbar.undo_requested.connect(self._scene.undo)
        self._toolbar.redo_requested.connect(self._scene.redo)
        self._toolbar.text_style_changed.connect(self._on_text_style_changed)
        self._toolbar.text_color_requested.connect(self._on_text_color_requested)
        self._toolbar.text_size_changed.connect(self._scene.apply_text_size)
        self._toolbar.background_style_changed.connect(
            self._on_background_style_changed
        )
        self._toolbar.custom_background_requested.connect(
            self._on_custom_background_requested
        )
        self._toolbar.image_insert_requested.connect(self._on_insert_image_requested)
        self._toolbar.pdf_insert_requested.connect(self._on_insert_pdf_requested)
        self._toolbar.settings_requested.connect(self._open_settings_popup)
        self._toolbar.sidebar_toggled.connect(self._on_sidebar_toggled)
        self._view.zoom_changed.connect(self._toolbar.set_zoom_text)
        self._scene.ruler_center_changed.connect(self._on_ruler_center_changed)
        self._scene.pdf_text_requested.connect(self._open_pdf_text_selector)
        self._scene.page_title_changed.connect(self._on_scene_page_title_changed)
        self._scene.add_page_below_requested.connect(self._on_add_page_below_requested)
        self._scene.text_format_changed.connect(self._toolbar.set_text_style)
        self._sidebar.page_selected.connect(self._on_page_selected)
        self._sidebar.no_page_selected.connect(self._on_no_page_selected)
        self._sidebar.new_page_requested.connect(self._on_new_page)
        self._sidebar.new_section_requested.connect(self._on_new_section)
        self._sidebar.delete_page_requested.connect(self._on_delete_page_requested)
        self._sidebar.delete_section_requested.connect(
            self._on_delete_section_requested
        )
        self._sidebar.duplicate_page_requested.connect(
            self._on_duplicate_page_requested
        )
        self._sidebar.move_page_requested.connect(self._on_move_page_requested)
        self._sidebar.page_renamed.connect(self._on_page_renamed)
        self._sidebar.section_renamed.connect(self._on_section_renamed)
        self._sidebar.delete_empty_sections_requested.connect(
            self._on_delete_empty_sections_requested
        )

        # ── Keyboard shortcuts ───────────────────────────────────────
        self._add_shortcut("Ctrl+Z", self._scene.undo)
        self._add_shortcut("Ctrl+Shift+Z", self._scene.redo)
        self._add_shortcut("Ctrl+Y", self._scene.redo)
        self._add_shortcut("Ctrl+S", self._save)
        self._add_shortcut("Ctrl+O", self._on_open_notebook)
        self._add_shortcut("Ctrl+N", self._new_notebook)
        self._add_shortcut("Ctrl+G", self._open_graph_view)
        self._add_shortcut(
            "Ctrl++", lambda: self._view.zoom_to(self._view.zoom_level * 1.2)
        )
        self._add_shortcut(
            "Ctrl+Alt+-", lambda: self._view.zoom_to(self._view.zoom_level / 1.2)
        )
        self._add_shortcut("Ctrl+0", lambda: self._view.zoom_to(1.0))

        self._add_shortcut("Ctrl+Shift+8", self._scene.insert_bullet_list)
        self._add_shortcut("Ctrl+Shift+7", self._scene.insert_numbered_list)
        self._add_shortcut("Ctrl+Shift+9", self._scene.insert_checklist)

        # ── Tool shortcuts (Ctrl+Shift) ──────────────────────────────
        self._add_shortcut("Ctrl+Shift+1", lambda: self._switch_tool(ToolType.PEN))
        self._add_shortcut(
            "Ctrl+Shift+2", lambda: self._switch_tool(ToolType.HIGHLIGHTER)
        )
        self._add_shortcut("Ctrl+Shift+3", lambda: self._switch_tool(ToolType.ERASER))
        self._add_shortcut("Ctrl+Shift+4", lambda: self._switch_tool(ToolType.SELECT))
        self._add_shortcut("Ctrl+Shift+5", lambda: self._switch_tool(ToolType.TEXT))

        # ── Pen state ────────────────────────────────────────────────
        self._pen_color = "#000000"
        self._pen_color_auto = True
        self._pen_width = 2.5
        self._pen_style = "solid"
        self._stroke_recognition_mode = "auto"
        self._pen_stabilization_strength = 0.35
        self._pressure_smoothing_strength = 0.35
        self._ignore_touch_while_pen_active = True
        self._select_style = "lasso"
        self._eraser_radius = 12.0
        self._current_tool_type = ToolType.PEN

        # ── Rendering state ──────────────────────────────────────────
        self._antialiasing_enabled = True
        self._smooth_images_enabled = True
        self._full_redraw_enabled = False
        self._theme_mode = "auto"
        self._theme_is_dark = False
        self._applying_style = False

        # ── Autosave timer ───────────────────────────────────────────
        self._autosave_timer = QTimer(self)
        self._autosave_timer.timeout.connect(self._autosave)
        self._autosave_interval_ms = _AUTOSAVE_INTERVAL_MS
        self._autosave_timer.start(self._autosave_interval_ms)

        # ── Initial state ────────────────────────────────────────────
        self._sidebar.load_notebook(self._notebook)
        if not self._sidebar.select_first_page():
            self._scene.clear_active_page()

        self._apply_tool()

        self._sync_settings_popup_from_state()

        self._toolbar.set_pen_style(self._pen_style)
        self._toolbar.set_select_style(self._select_style)

        self._apply_style()

    # ── Helpers ──────────────────────────────────────────────────────

    def _init_workspace(self) -> None:
        settings = QSettings("Penultimate", "NoteTaking")
        path = str(settings.value("last_workspace_path", "") or "")
        workspace_path = Path(path) if path else None

        if workspace_path is not None and workspace_path.is_dir():
            workspace_file = workspace_path / "workspace.json"
            if workspace_file.is_file():
                self.current_workspace_path = str(workspace_path)
                try:
                    self._notebook = load_workspace(workspace_path)
                    return
                except Exception as e:
                    QMessageBox.warning(
                        self, "Error", f"Failed to load workspace:\n{e}"
                    )
            else:
                QMessageBox.information(
                    self,
                    "Workspace Not Found",
                    "The last workspace folder is missing workspace.json. "
                    "Please choose a workspace folder again.",
                )

        selected_path = QFileDialog.getExistingDirectory(
            None, "Where would you like to store your notebooks?"
        )
        if not selected_path:
            selected_path = str(Path.home() / "Documents" / "penultimate_workspace")

        selected_dir = Path(selected_path)
        selected_dir.mkdir(parents=True, exist_ok=True)
        settings.setValue("last_workspace_path", str(selected_dir))
        self.current_workspace_path = str(selected_dir)

        if (selected_dir / "workspace.json").is_file():
            try:
                self._notebook = load_workspace(selected_dir)
                return
            except Exception as e:
                QMessageBox.warning(self, "Error", f"Failed to load workspace:\n{e}")

        self._notebook = self._create_default_notebook("My Notebook")
        save_workspace(selected_dir, self._notebook)

    def _add_shortcut(self, key: str, callback) -> None:
        action = QAction(self)
        action.setShortcut(QKeySequence(key))
        action.triggered.connect(callback)
        self.addAction(action)

    def _open_graph_view(self) -> None:
        if self._graph_window is None:
            from ..ui.graph_view import GraphWindow

            self._graph_window = GraphWindow(parent=None)  # Top-level window
            self._graph_window.request_navigation.connect(
                self._on_graph_navigation_requested
            )

        self._graph_window.build_graph(self._notebook)
        self._graph_window.show()
        self._graph_window.raise_()
        self._graph_window.activateWindow()

    def _on_graph_navigation_requested(self, section_uid: str, page_uid: str) -> None:
        self._sidebar.select_page(section_uid, page_uid)
        # Bring main window to front if it was hidden behind graph
        self.raise_()
        self.activateWindow()

    def _on_sidebar_toggled(self) -> None:
        self._sidebar.setVisible(not self._sidebar.isVisible())

    # ── Slots ────────────────────────────────────────────────────────

    def _on_tool_changed(self, ttype: ToolType) -> None:
        self._current_tool_type = ttype
        self._toolbar.sync_active_tool(ttype)
        self._apply_tool()

    def _switch_tool(self, ttype: ToolType) -> None:
        """Switch to a tool via keyboard shortcut."""
        if self._current_tool_type == ttype:
            return
        self._current_tool_type = ttype
        self._toolbar.sync_active_tool(ttype)
        self._apply_tool()

    def _on_color_changed(self, color: str) -> None:
        self._pen_color = color
        self._pen_color_auto = False

        from ..core.stroke_item import StrokeItem

        selected_items = self._scene.selectedItems()
        recolor_payload = []
        for item in selected_items:
            if isinstance(item, StrokeItem):
                old_color = item.stroke.color
                if old_color != color:
                    recolor_payload.append(
                        {"item": item, "old_color": old_color, "new_color": color}
                    )
                    item.set_color(color)

        if recolor_payload:
            self._scene.push_undo("recolor_selection", recolor_payload)
            self._scene.stroke_added.emit()

        self._apply_tool()

    def _on_width_changed(self, width: float) -> None:
        self._pen_width = width
        self._apply_tool()

    def _on_pen_style_changed(self, style: str) -> None:
        self._pen_style = style
        self._toolbar.set_pen_style(style)
        if self._settings_popup is not None:
            self._settings_popup.set_pen_style(style)
        self._apply_tool()

    def _on_select_style_changed(self, style: str) -> None:
        self._select_style = style
        self._toolbar.set_select_style(style)
        if self._settings_popup is not None:
            self._settings_popup.set_select_style(style)
        self._apply_tool()

    def _on_stroke_recognition_mode_changed(self, mode: str) -> None:
        if mode not in {"off", "shift", "auto"}:
            return
        self._stroke_recognition_mode = mode
        if self._settings_popup is not None:
            self._settings_popup.set_stroke_recognition_mode(mode)
        if self._current_tool_type in {ToolType.PEN, ToolType.HIGHLIGHTER}:
            self._apply_tool()

    def _on_pen_stabilization_changed(self, strength: float) -> None:
        self._pen_stabilization_strength = max(0.0, min(float(strength), 0.85))
        if self._settings_popup is not None:
            self._settings_popup.set_pen_stabilization(self._pen_stabilization_strength)
        if self._current_tool_type in {ToolType.PEN, ToolType.HIGHLIGHTER}:
            self._apply_tool()

    def _on_pressure_smoothing_changed(self, strength: float) -> None:
        self._pressure_smoothing_strength = max(0.0, min(float(strength), 0.85))
        if self._settings_popup is not None:
            self._settings_popup.set_pressure_smoothing(
                self._pressure_smoothing_strength
            )
        if self._current_tool_type in {ToolType.PEN, ToolType.HIGHLIGHTER}:
            self._apply_tool()

    def _on_ignore_touch_while_pen_active_toggled(self, enabled: bool) -> None:
        self._ignore_touch_while_pen_active = bool(enabled)
        if self._settings_popup is not None:
            self._settings_popup.set_ignore_touch_while_pen_active(
                self._ignore_touch_while_pen_active
            )
        self._view.set_ignore_touch_while_pen_active(
            self._ignore_touch_while_pen_active
        )

    def _on_ruler_toggled(self, is_active: bool) -> None:
        page = self._scene.current_page
        if not page:
            return
        if is_active and page.ruler_style == RulerStyle.OFF:
            self._on_ruler_style_changed(RulerStyle.FLAT)
        elif not is_active and page.ruler_style != RulerStyle.OFF:
            self._on_ruler_style_changed(RulerStyle.OFF)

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

        if self._settings_popup is not None:
            self._settings_popup.set_ruler_style(style)

        self._toolbar.show_ruler_toggle(style != RulerStyle.OFF)
        self._scene.update()

    def _on_ruler_angle_changed(self, angle_deg: float) -> None:
        page = self._scene.current_page
        if page is None:
            return
        if abs(page.ruler_angle_deg - angle_deg) <= 1e-6:
            return
        page.ruler_angle_deg = float(angle_deg)
        self._notebook.touch()
        if self._settings_popup is not None:
            self._settings_popup.set_ruler_angle(page.ruler_angle_deg)
        self._scene.update()

    def _on_ruler_center_changed(self) -> None:
        if self._scene.current_page is None:
            return
        self._notebook.touch()

    def _apply_tool(self) -> None:
        tt = self._current_tool_type
        self._toolbar.sync_active_tool(tt)
        self._view.set_ignore_touch_while_pen_active(
            self._ignore_touch_while_pen_active
        )
        if tt == ToolType.PEN:
            self._view.set_tool(
                PenTool(
                    self._scene,
                    self._pen_color,
                    self._pen_width,
                    line_style=self._pen_style,
                    shape_recognition_mode=self._stroke_recognition_mode,
                    stabilization_strength=self._pen_stabilization_strength,
                    pressure_smoothing_strength=self._pressure_smoothing_strength,
                )
            )
        elif tt == ToolType.HIGHLIGHTER:
            self._view.set_tool(
                HighlighterTool(
                    self._scene,
                    self._pen_color,
                    max(self._pen_width, 8.0),
                    line_style=self._pen_style,
                    shape_recognition_mode=self._stroke_recognition_mode,
                    stabilization_strength=self._pen_stabilization_strength,
                    pressure_smoothing_strength=self._pressure_smoothing_strength,
                )
            )
        elif tt == ToolType.ERASER:
            self._view.set_tool(EraserTool(self._scene, radius=self._eraser_radius))
        elif tt == ToolType.SELECT:
            self._view.set_tool(
                SelectTool(self._scene, select_style=self._select_style)
            )
        elif tt == ToolType.TEXT:
            self._view.set_tool(TextTool(self._scene))

    def _on_theme_mode_changed(self, mode: str) -> None:
        if mode not in {"light", "dark", "auto"}:
            return
        self._theme_mode = mode
        if self._settings_popup is not None:
            self._settings_popup.set_theme_mode(mode)
        self._apply_style()

    def _on_text_style_changed(self, bold: bool, italic: bool, underline: bool) -> None:
        self._scene.apply_text_style(bold=bold, italic=italic, underline=underline)

    def _on_text_color_requested(self) -> None:
        color = QColorDialog.getColor(QColor(self._pen_color), self, "Text color")
        if color.isValid():
            self._scene.apply_text_color(color.name())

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
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Choose Background Image",
            "",
            "Images (*.png *.jpg *.jpeg *.bmp *.webp)",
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

    def _on_insert_image_requested(self) -> None:
        if self._scene.current_page is None:
            QMessageBox.information(self, "Insert Image", "Select a page first.")
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Insert Image",
            "",
            "Images (*.png *.jpg *.jpeg *.bmp *.gif *.webp)",
        )
        if not path:
            return
        self._insert_media_file("image", path, page_index=0)

    def _on_insert_pdf_requested(self) -> None:
        if self._scene.current_page is None:
            QMessageBox.information(self, "Insert PDF", "Select a page first.")
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Insert PDF",
            "",
            "PDF Files (*.pdf)",
        )
        if not path:
            return
        page_mode, ok = QInputDialog.getItem(
            self,
            "PDF Insertion",
            "Insert mode:",
            ["All pages", "Current page only"],
            current=0,
            editable=False,
        )
        if not ok:
            return
        if page_mode == "All pages":
            self._insert_pdf_file(path, insert_all_pages=True)
            return
        self._insert_pdf_file(path, insert_all_pages=False)

    def _insert_media_file(self, kind: str, path: str, *, page_index: int = 0) -> None:
        page = self._scene.current_page
        if page is None:
            return

        source = Path(path)
        try:
            data = source.read_bytes()
        except OSError as exc:
            QMessageBox.warning(self, "Insert Media", f"Failed to read file:\n{exc}")
            return

        width, height = self._default_media_size(kind, path, page_index=page_index)
        center = self._view.mapToScene(self._view.viewport().rect().center())
        center = self._scene.clamp_point_to_page_bounds(center)

        media_item = MediaItem(
            kind=kind,
            x=center.x() - (width / 2.0),
            y=center.y() - (height / 2.0),
            width=width,
            height=height,
            source_path=path,
            page_index=max(0, page_index),
            asset_bytes=data,
        )
        suffix = source.suffix.lower()
        if not suffix:
            suffix = ".pdf" if kind == "pdf" else ".bin"
        media_item.asset_path = f"assets/{media_item.uid}{suffix}"

        self._scene.add_media_item(media_item)
        self._notebook.touch()

    def _insert_pdf_file(self, path: str, *, insert_all_pages: bool) -> None:
        page = self._scene.current_page
        if page is None:
            return

        source = Path(path)
        try:
            data = source.read_bytes()
        except OSError as exc:
            QMessageBox.warning(self, "Insert PDF", f"Failed to read file:\n{exc}")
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

        if not insert_all_pages:
            include_full = False
            if page_count > 1:
                ask_all = QMessageBox(self)
                ask_all.setWindowTitle("Insert PDF")
                ask_all.setIcon(QMessageBox.Icon.Question)
                ask_all.setText(
                    f"This PDF has {page_count} pages. Insert all pages as linked cards?"
                )
                ask_all.setInformativeText(
                    "Linked cards can be navigated quickly and deleted individually or as a whole group."
                )
                yes_btn = ask_all.addButton(
                    "Insert all pages", QMessageBox.ButtonRole.YesRole
                )
                no_btn = ask_all.addButton(
                    "Only first page", QMessageBox.ButtonRole.NoRole
                )
                ask_all.setDefaultButton(yes_btn)
                ask_all.exec()
                include_full = ask_all.clickedButton() is yes_btn
                if (
                    ask_all.clickedButton() is not yes_btn
                    and ask_all.clickedButton() is not no_btn
                ):
                    return

            if not include_full:
                self._insert_media_file("pdf", path, page_index=0)
                return

        viewport_center = self._view.mapToScene(self._view.viewport().rect().center())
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

        self._notebook.touch()

    def _open_pdf_text_selector(self, media_item: MediaItem, text: str) -> None:
        if not text:
            QMessageBox.information(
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
        editor.setStyleSheet(
            """
            QTextEdit {
                border: 1px solid #dbe3ed;
                border-radius: 10px;
                background: #f8fafc;
                color: #1f2937;
                padding: 10px;
                selection-background-color: #dbeafe;
                selection-color: #1e3a8a;
            }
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
            reader = QImageReader(path)
            size = reader.size()
            if size.isValid() and size.width() > 0 and size.height() > 0:
                width = float(size.width())
                height = float(size.height())
                scale = min(520.0 / width, 380.0 / height, 1.0)
                return max(64.0, width * scale), max(64.0, height * scale)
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
        self._sync_settings_popup_from_state()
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
        popup.autosave_interval_changed.connect(self._set_autosave_interval)
        popup.antialiasing_toggled.connect(self._on_antialiasing_toggled)
        popup.smooth_images_toggled.connect(self._on_smooth_images_toggled)
        popup.full_redraw_toggled.connect(self._on_full_redraw_toggled)
        popup.page_layout_changed.connect(self._on_page_layout_changed)
        popup.background_style_changed.connect(self._on_background_style_changed)
        popup.custom_background_requested.connect(self._on_custom_background_requested)
        popup.eraser_radius_changed.connect(self._on_eraser_radius_changed)
        popup.pen_style_changed.connect(self._on_pen_style_changed)
        popup.select_style_changed.connect(self._on_select_style_changed)
        popup.stroke_recognition_mode_changed.connect(
            self._on_stroke_recognition_mode_changed
        )
        popup.pen_stabilization_changed.connect(self._on_pen_stabilization_changed)
        popup.pressure_smoothing_changed.connect(self._on_pressure_smoothing_changed)
        popup.ignore_touch_while_pen_active_toggled.connect(
            self._on_ignore_touch_while_pen_active_toggled
        )
        popup.ruler_style_changed.connect(self._on_ruler_style_changed)
        popup.ruler_angle_changed.connect(self._on_ruler_angle_changed)
        popup.zoom_out_requested.connect(
            lambda: self._view.zoom_to(self._view.zoom_level / 1.2)
        )
        popup.zoom_reset_requested.connect(lambda: self._view.zoom_to(1.0))
        popup.zoom_in_requested.connect(
            lambda: self._view.zoom_to(self._view.zoom_level * 1.2)
        )
        popup.theme_mode_changed.connect(self._on_theme_mode_changed)
        self._settings_popup = popup
        return popup

    def _set_autosave_interval(self, interval_ms: int) -> None:
        self._autosave_interval_ms = interval_ms
        if self._settings_popup is not None:
            self._settings_popup.set_autosave_interval(interval_ms)
        if interval_ms <= 0:
            self._autosave_timer.stop()
            return
        self._autosave_timer.start(interval_ms)

    def _on_antialiasing_toggled(self, enabled: bool) -> None:
        self._antialiasing_enabled = enabled
        self._view.setRenderHint(QPainter.RenderHint.Antialiasing, enabled)

    def _on_smooth_images_toggled(self, enabled: bool) -> None:
        self._smooth_images_enabled = enabled
        self._view.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, enabled)

    def _on_full_redraw_toggled(self, enabled: bool) -> None:
        self._full_redraw_enabled = enabled
        mode = (
            QGraphicsView.ViewportUpdateMode.FullViewportUpdate
            if enabled
            else QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate
        )
        self._view.setViewportUpdateMode(mode)

    def _on_page_layout_changed(self, layout: PageLayout) -> None:
        page = self._scene.current_page
        if page is None or page.layout == layout:
            return
        page.layout = layout
        self._notebook.touch()
        self._scene.load_page(page)
        if page.size_px is not None:
            self._view.fit_to_page()
        self._sync_settings_popup_from_state()

    def _on_eraser_radius_changed(self, radius: float) -> None:
        self._eraser_radius = radius
        if self._settings_popup is not None:
            self._settings_popup.set_eraser_radius(radius)
        if self._current_tool_type == ToolType.ERASER:
            self._apply_tool()

    def _on_page_selected(self, section_uid: str, page_uid: str) -> None:
        page = self._notebook.find_page(section_uid, page_uid)
        if page is not None:
            if not page.is_loaded and self.current_workspace_path:
                page.load_content(self.current_workspace_path)
            self._scene.load_page(page)
            if page.size_px is not None:
                self._view.center_on_page()
            else:
                self._view.zoom_to(1.0)
            self._sync_background_controls_from_current_page()
            self._sync_settings_popup_from_state()

    def _on_no_page_selected(self) -> None:
        self._scene.clear_active_page()
        self._sync_settings_popup_from_state()

    def _on_new_section(self) -> None:
        section = self._notebook.add_section(
            Section(title=f"Section {len(self._notebook.sections) + 1}")
        )
        if self.current_workspace_path:
            save_workspace(self.current_workspace_path, self._notebook)
        self._sidebar.refresh()
        self._sidebar.select_section(section.uid)

    def _on_new_page(self, section_uid: str) -> None:
        section = self._notebook.find_section(section_uid)
        if section is None:
            return

        page = self._notebook.add_page(
            Page(title=f"Page {len(section.pages) + 1}"),
            section_uid=section_uid,
        )
        if self.current_workspace_path:
            save_page(self.current_workspace_path, section_uid, page)
        self._sidebar.refresh()
        self._sidebar.select_page(section_uid, page.uid)

    def _on_add_page_below_requested(self, layout_value: str = "") -> None:
        page = self._scene.current_page
        if page is None:
            return

        if page.size_px is not None:
            # For fixed layouts, append a new canvas sheet to the current page.
            page.sheet_count += 1
            if self.current_workspace_path:
                section_uid = None
                for section in self._notebook.sections:
                    if any(candidate.uid == page.uid for candidate in section.pages):
                        section_uid = section.uid
                        break
                if section_uid is not None:
                    save_page(self.current_workspace_path, section_uid, page)

            # Re-set the current page to recalculate scene bounds
            self._scene.recalculate_scene_rect()
            self._scene.update()
            return

        section_uid: str | None = None
        for section in self._notebook.sections:
            if any(candidate.uid == page.uid for candidate in section.pages):
                section_uid = section.uid
                break

        if section_uid is None:
            return

        target_layout = page.layout
        if layout_value:
            try:
                target_layout = PageLayout(layout_value)
            except ValueError:
                pass

        section = self._notebook.find_section(section_uid)
        new_page = self._notebook.add_page(
            Page(
                title=f"Page {len(section.pages) + 1}",
                layout=target_layout,
                background=page.background,
            ),
            section_uid=section_uid,
        )
        if self.current_workspace_path:
            save_page(self.current_workspace_path, section_uid, new_page)
        self._sidebar.refresh()
        self._sidebar.select_page(section_uid, new_page.uid)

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
                return

        if fallback_section_uid is not None and fallback_page_uid is not None:
            if (
                self._notebook.find_page(fallback_section_uid, fallback_page_uid)
                is not None
            ):
                self._sidebar.select_page(fallback_section_uid, fallback_page_uid)
                return

        if self._sidebar.select_first_page():
            return
        self._scene.clear_active_page()
        self._sync_settings_popup_from_state()

    def _on_delete_page_requested(self, section_uid: str, page_uid: str) -> None:
        section = self._notebook.find_section(section_uid)
        page = self._notebook.find_page(section_uid, page_uid)
        if section is None or page is None:
            return

        confirm = QMessageBox.question(
            self,
            "Delete Page",
            f'Delete page "{page.title}"?',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if confirm != QMessageBox.StandardButton.Yes:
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
            delete_page_file(self.current_workspace_path, section_uid, page_uid)

        self._reselect_after_delete(
            keep_page_uid=keep_page_uid,
            fallback_section_uid=section_uid,
            fallback_page_uid=fallback_page_uid,
        )

    def _on_delete_section_requested(self, section_uid: str) -> None:
        section = self._notebook.find_section(section_uid)
        if section is None:
            return

        page_count = len(section.pages)
        label = "page" if page_count == 1 else "pages"
        confirm = QMessageBox.question(
            self,
            "Delete Section",
            f'Delete section "{section.title}" and its {page_count} {label}?',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return

        current_page_uid = (
            self._scene.current_page.uid
            if self._scene.current_page is not None
            else None
        )
        keep_page_uid = None
        if current_page_uid is not None:
            keep_location = self._find_page_location(current_page_uid)
            if keep_location is not None and keep_location[0] != section_uid:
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
                if candidate.pages:
                    fallback_section_uid = candidate.uid
                    fallback_page_uid = candidate.pages[0].uid
                    break

        if not self._notebook.remove_section(section_uid):
            return

        if self.current_workspace_path:
            delete_section_dir(self.current_workspace_path, section_uid)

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
            save_page(self.current_workspace_path, section_uid, duplicate)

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
            move_page_file(
                self.current_workspace_path,
                page_uid,
                old_location[0],
                target_section_uid,
            )

        moved_page = self._notebook.find_page(*moved_location)
        if moved_page is not None and self.current_workspace_path:
            moved_page.file_path = str(
                (
                    Path(self.current_workspace_path)
                    / target_section_uid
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

    def _on_page_renamed(self, section_uid: str, page_uid: str, new_title: str) -> None:
        page = self._notebook.find_page(section_uid, page_uid)
        if page:
            page.title = new_title
            self._notebook.touch()
            current = self._scene.current_page
            if current is not None and current.uid == page_uid:
                self._scene.set_page_header_title(new_title, emit_signal=False)
        if self.current_workspace_path:
            if page:
                rename_page(self.current_workspace_path, section_uid, page)

    def _on_section_renamed(self, section_uid: str, new_title: str) -> None:
        if self.current_workspace_path:
            rename_section(self.current_workspace_path, section_uid, new_title)

    def _on_delete_empty_sections_requested(self) -> None:
        empty_sections = [
            section for section in self._notebook.sections if not section.pages
        ]
        if not empty_sections:
            QMessageBox.information(
                self, "Delete Empty Sections", "No empty sections found."
            )
            return

        count = len(empty_sections)
        label = "section" if count == 1 else "sections"
        confirm = QMessageBox.question(
            self,
            "Delete Empty Sections",
            f"Delete {count} empty {label}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return

        current_page_uid = (
            self._scene.current_page.uid
            if self._scene.current_page is not None
            else None
        )
        removed_uids = self._notebook.remove_empty_sections()
        if not removed_uids:
            return

        if self.current_workspace_path:
            for suid in removed_uids:
                delete_section_dir(self.current_workspace_path, suid)

        self._sidebar.refresh()
        if current_page_uid is not None:
            keep_location = self._find_page_location(current_page_uid)
            if keep_location is not None:
                self._sidebar.select_page(*keep_location)
                return
        if self._sidebar.select_first_page():
            return
        self._scene.clear_active_page()
        self._sync_settings_popup_from_state()

    def _on_scene_page_title_changed(self, title: str) -> None:
        page = self._scene.current_page
        if page is None:
            return
        page.title = title
        self._notebook.touch()

        section_uid: str | None = None
        for section in self._notebook.sections:
            if any(candidate.uid == page.uid for candidate in section.pages):
                section_uid = section.uid
                break
        if section_uid is None:
            return

        self._sidebar.update_page_title(section_uid, page.uid, title)
        if self.current_workspace_path:
            rename_page(self.current_workspace_path, section_uid, page)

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
            save_workspace(path, self._notebook)
            settings = QSettings("Penultimate", "NoteTaking")
            settings.setValue("last_workspace_path", path)
            self.setWindowTitle(f"penultimate — {Path(path).name}")

    def _on_open_notebook(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self,
            "Open Workspace",
            self._notebook_dialog_dir(ensure_notebooks_dir=False),
        )
        if path:
            selected_dir = Path(path)
            workspace_file = selected_dir / "workspace.json"
            if not workspace_file.is_file():
                note_hint = ""
                if any(selected_dir.glob("*.note")):
                    note_hint = (
                        "\n\nHint: This folder contains .note files. "
                        "Use Import Legacy Notebook to import them."
                    )
                QMessageBox.information(
                    self,
                    "Invalid Workspace",
                    "That folder is not a valid workspace. "
                    "Please select a folder that contains workspace.json."
                    f"{note_hint}",
                )
                return
            try:
                self._notebook = load_workspace(path)
            except Exception as e:
                QMessageBox.warning(self, "Error", f"Failed to open workspace:\n{e}")
                return
            self.current_workspace_path = path
            settings = QSettings("Penultimate", "NoteTaking")
            settings.setValue("last_workspace_path", path)
            self.setWindowTitle(f"penultimate — {Path(path).name}")
            self._sidebar.load_notebook(self._notebook)
            if not self._sidebar.select_first_page():
                self._scene.clear_active_page()
                self._sync_settings_popup_from_state()

    def _on_import_legacy(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Import Legacy Notebook",
            self._notebook_dialog_dir(ensure_notebooks_dir=False),
            "Notebooks (*.note)",
        )
        if path:
            try:
                self._notebook = import_legacy_note(path)
            except Exception as e:
                QMessageBox.warning(
                    self, "Error", f"Failed to import legacy note:\n{e}"
                )
                return
            # Optional: save right away into current workspace
            if self.current_workspace_path:
                save_workspace(self.current_workspace_path, self._notebook)
            self._sidebar.load_notebook(self._notebook)
            if not self._sidebar.select_first_page():
                self._scene.clear_active_page()
                self._sync_settings_popup_from_state()

    def _new_notebook(self) -> None:
        self._notebook = self._create_default_notebook("New Notebook")
        self.current_workspace_path = None
        self.setWindowTitle("penultimate")
        self._sidebar.load_notebook(self._notebook)
        if not self._sidebar.select_first_page():
            self._scene.clear_active_page()
            self._sync_settings_popup_from_state()

    def _autosave(self) -> None:
        """Silent autosave of the current page to the workspace."""
        try:
            if not self.current_workspace_path:
                return

            self._scene.sync_text_items_to_model()
            page = self._scene.current_page
            if page is not None:
                # Find the section for the current page
                section_uid = None
                for section in self._notebook.sections:
                    if any(p.uid == page.uid for p in section.pages):
                        section_uid = section.uid
                        break

                if section_uid:
                    save_page(self.current_workspace_path, section_uid, page)
            save_workspace_metadata_checkpoint(
                self.current_workspace_path, self._notebook
            )
        except Exception as exc:
            print(f"Autosave failed: {exc}")

    # ── Theming ──────────────────────────────────────────────────────

    def _apply_style(self) -> None:
        if self._applying_style:
            return
        self._applying_style = True
        try:
            dark = self._resolved_theme_is_dark()
            theme_changed = dark != self._theme_is_dark
            self._theme_is_dark = dark
            self._toolbar.set_tool_icon_theme(dark)
            if dark:
                palette = {
                    "window": "#0b1220",
                    "toolbar": "#0f172a",
                    "group": "#182235",
                    "group_border": "#2e3d57",
                    "control": "#1a263a",
                    "control_border": "#4d607f",
                    "text": "#eef4ff",
                    "muted_text": "#d7e3fb",
                    "tree": "#1a263a",
                    "tree_border": "#2e3d57",
                    "tree_text": "#e5f0ff",
                    "tree_selected_bg": "#2563eb",
                    "tree_selected_text": "#ffffff",
                    "hover": "#25314a",
                    "checked": "#2563eb",
                    "checked_border": "#93c5fd",
                    "checked_text": "#ffffff",
                    "chip": "#22314a",
                    "chip_checked_text": "#ffffff",
                    "slider": "#3a4b69",
                    "slider_handle": "#93c5fd",
                    "selection": "#1e3a8a",
                    "combo_popup_bg": "#132039",
                    "combo_popup_hover": "#1d3358",
                    "combo_popup_selected": "#2563eb",
                    "combo_arrow": "#c9dcff",
                    "settings_bg": "#1a263a",
                }
            else:
                palette = {
                    "window": "#f4f6f8",
                    "toolbar": "#f8fafc",
                    "group": "#ffffff",
                    "group_border": "#dbe3ed",
                    "control": "#ffffff",
                    "control_border": "#d5dbe3",
                    "text": "#1f2937",
                    "muted_text": "#334155",
                    "tree": "#ffffff",
                    "tree_border": "#e3e8ef",
                    "hover": "#eef4ff",
                    "checked": "#dbeafe",
                    "checked_border": "#2563eb",
                    "checked_text": "#1e3a8a",
                    "chip": "#f8fafc",
                    "chip_checked_text": "#0f4bb8",
                    "slider": "#cfd8e3",
                    "slider_handle": "#3b82f6",
                    "selection": "#dcecff",
                    "combo_popup_bg": "#ffffff",
                    "combo_popup_hover": "#eff6ff",
                    "combo_popup_selected": "#dbeafe",
                    "combo_arrow": "#1d4ed8",
                    "settings_bg": "#ffffff",
                }

            self._toolbar.set_background_combo_arrow_color(palette["combo_arrow"])
            self._toolbar.set_combo_popup_theme(
                background=palette["combo_popup_bg"],
                border=palette["group_border"],
                text=palette["text"],
                hover=palette["combo_popup_hover"],
                selected=palette["combo_popup_selected"],
            )
            self._scene.set_theme_mode(dark=dark)

            if self._pen_color_auto and theme_changed:
                self._pen_color = self._default_pen_color(dark)
                self._toolbar.set_current_color(self._pen_color)
                self._apply_tool()

            self._scene.set_selection_theme_colors(
                outline=QColor(palette["checked_border"]),
                handle_fill=QColor(palette["control"]),
                handle_border=QColor(palette["checked_border"]),
                guide=QColor(palette["checked"]),
            )

            self.setStyleSheet(
                f"""
            QMainWindow {{ background: {palette["window"]}; }}
            QGraphicsView {{
                background: {palette["window"]};
                border: none;
            }}
            #topToolbar {{
                background: {palette["toolbar"]};
                border-bottom: 1px solid {palette["group_border"]};
            }}
            #toolbarGroup {{
                background: {palette["group"]};
                border: 1px solid {palette["group_border"]};
                border-radius: 18px;
                padding: 0px 2px;
            }}
            #topToolbar QToolButton {{
                font-size: 16px;
                border: 1px solid transparent;
                border-radius: 15px;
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
            #topToolbar QToolButton[isToolButton="true"][toolActive="false"] {{
                background: {palette["control"]};
                border-color: transparent;
                color: {palette["text"]};
            }}
            #topToolbar QToolButton[isToolButton="true"][toolActive="false"]:hover {{
                background: {palette["hover"]};
                border-color: {palette["group_border"]};
            }}
            #topToolbar QToolButton[isToolButton="true"][toolActive="true"] {{
                background: {palette["checked"]};
                border-color: {palette["checked_border"]};
                color: {palette["checked_text"]};
            }}
            #topToolbar QToolButton[hasDropMenu="true"] {{
                padding-right: 20px;
            }}
            #topToolbar QToolButton[hasDropMenu="true"]:hover {{
                background: {palette["hover"]};
            }}
            #topToolbar QToolButton[hasDropMenu="true"][isToolButton="true"][toolActive="false"]:hover {{
                background: {palette["hover"]};
            }}
            #topToolbar QToolButton[hasDropMenu="true"][isToolButton="true"][toolActive="true"] {{
                background: {palette["checked"]};
                border-color: {palette["checked_border"]};
                color: {palette["checked_text"]};
            }}
            #topToolbar QToolButton[hasDropMenu="true"]::menu-button {{
                width: 18px;
                border: none;
                background: none;
                margin-right: 1px;
            }}
            #topToolbar QToolButton[hasDropMenu="true"]::menu-arrow {{
                image: none;
                width: 0px;
                height: 0px;
                border: none;
            }}
            #topToolbar QToolButton[chipColor="true"] {{
                border: 1px solid {palette["control_border"]};
                border-radius: 15px;
                padding: 0px;
            }}
            #topToolbar QToolButton[chipColor="true"]:checked {{
                border: 2px solid {palette["checked_border"]};
                background: {palette["checked"]};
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
                border-radius: 12px;
                background: transparent;
                color: {palette["muted_text"]};
            }}
            #settingsBtn:hover {{
                background: {palette["hover"]};
                color: {palette["text"]};
            }}
            #topToolbar QComboBox, #topToolbar QLineEdit {{
                border: 1px solid {palette["group_border"]};
                border-radius: 14px;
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
            #topToolbar QComboBox#backgroundCombo::down-arrow {{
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
            #topToolbar QComboBox#spellLanguageCombo::down-arrow {{
                image: none;
                width: 0px;
                height: 0px;
                border: none;
            }}
            #topToolbar QPushButton {{
                border: 1px solid {palette["control_border"]};
                border-radius: 15px;
                background: {palette["control"]};
                color: {palette["text"]};
                padding: 4px 8px;
                outline: none;
            }}
            #topToolbar QPushButton:hover {{ background: {palette["hover"]}; }}
            QLabel {{ color: {palette["text"]}; }}
            #sidebarRoot {{
                background: {palette["toolbar"]};
                border-right: 1px solid {palette["group_border"]};
            }}
            #sidebarTitleCard, #sidebarButtonsCard {{
                background: {palette["group"]};
                border: 1px solid {palette["group_border"]};
                border-radius: 12px;
            }}
            #sidebarTitle {{
                color: {palette["muted_text"]};
                font-size: 13px;
                font-weight: 600;
                letter-spacing: 0.3px;
            }}
            QTreeWidget {{
                border: 1px solid {palette["tree_border"]};
                border-radius: 14px;
                background: {palette["tree"]};
                color: {palette.get("tree_text", palette["text"])};
                font-size: 13px;
                padding: 8px;
                outline: none;
                show-decoration-selected: 0;
            }}
            QTreeWidget::item {{ 
                padding: 7px 10px;
                border-radius: 8px;
                color: {palette.get("tree_text", palette["text"])};
            }}
            QTreeWidget::item:selected {{
                background: {palette.get("tree_selected_bg", palette["selection"])};
                color: {palette.get("tree_selected_text", palette["text"])};
            }}
            QTreeWidget::item:hover {{
                background: {palette["hover"]};
            }}
            QTreeWidget QMenu {{
                background: {palette["group"]};
                border: 1px solid {palette["group_border"]};
                border-radius: 10px;
                padding: 6px;
                color: {palette["text"]};
            }}
            QTreeWidget QMenu::item {{
                padding: 6px 10px;
                border-radius: 7px;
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
            QPushButton {{
                padding: 4px 10px;
                border: 1px solid {palette["control_border"]};
                border-radius: 8px;
                background: {palette["control"]};
                color: {palette["text"]};
                outline: none;
            }}
            QPushButton:hover {{ background: {palette["hover"]}; }}
            QPushButton:pressed {{ background: {palette["checked"]}; }}
            #sidebarBtn {{
                border: 1px solid {palette["control_border"]};
                border-radius: 10px;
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
            QSlider::groove:horizontal {{
                height: 4px;
                background: {palette["slider"]};
                border-radius: 2px;
            }}
            QSlider::handle:horizontal {{
                background: {palette["slider_handle"]};
                width: 14px;
                margin: -5px 0;
                border-radius: 7px;
            }}
            #settingsPopup {{
                background: transparent;
                border: none;
            }}
            #settingsPopup #settingsPopupPanel {{
                background: {palette["settings_bg"]};
                border: 1px solid {palette["group_border"]};
                border-radius: 14px;
            }}
            #settingsPopup QLabel[sectionTitle="true"] {{
                font-weight: 600;
                color: {palette["muted_text"]};
            }}
            #settingsPopup QPushButton[chip="true"] {{
                border: 1px solid {palette["control_border"]};
                border-radius: 15px;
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
            #settingsPopup QScrollArea {{
                border: none;
                background: transparent;
                border-radius: 14px;
            }}
            #settingsPopup #settingsPopupViewport {{
                background: transparent;
                border-radius: 12px;
            }}
            #settingsPopup #settingsPopupContent {{
                background: transparent;
            }}
            #settingsPopup QScrollBar:vertical {{
                background: transparent;
                width: 8px;
                margin: 6px 4px;
            }}
            #settingsPopup QScrollBar::handle:vertical {{
                background: {palette["control_border"]};
                border-radius: 4px;
                min-height: 24px;
            }}
            #settingsPopup QScrollBar::add-line:vertical,
            #settingsPopup QScrollBar::sub-line:vertical,
            #settingsPopup QScrollBar::add-page:vertical,
            #settingsPopup QScrollBar::sub-page:vertical {{
                background: transparent;
                border: none;
                height: 0px;
            }}
            QMenu {{
                background: {palette["group"]};
                border: 1px solid {palette["group_border"]};
                border-radius: 10px;
                padding: 6px;
                color: {palette["text"]};
            }}
            QMenu::item {{
                padding: 6px 10px 6px 30px;
                border-radius: 7px;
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
        super().changeEvent(a0)

    def _sync_settings_popup_from_state(self) -> None:
        popup = self._settings_popup
        if popup is None:
            return

        popup.set_autosave_interval(self._autosave_interval_ms)
        popup.set_theme_mode(self._theme_mode)
        popup.set_render_options(
            antialiasing=self._antialiasing_enabled,
            smooth_images=self._smooth_images_enabled,
        )
        popup.set_full_redraw(self._full_redraw_enabled)
        popup.set_eraser_radius(self._eraser_radius)
        popup.set_pen_style(self._pen_style)
        popup.set_select_style(self._select_style)
        popup.set_stroke_recognition_mode(self._stroke_recognition_mode)
        popup.set_pen_stabilization(self._pen_stabilization_strength)
        popup.set_pressure_smoothing(self._pressure_smoothing_strength)
        popup.set_ignore_touch_while_pen_active(self._ignore_touch_while_pen_active)

        page = self._scene.current_page
        if page is None:
            return
        popup.set_page_layout(page.layout)
        popup.set_ruler_style(page.ruler_style)
        popup.set_ruler_angle(page.ruler_angle_deg)
        self._sync_background_controls_from_current_page()

    def _sync_background_controls_from_current_page(self) -> None:
        page = self._scene.current_page
        if page is None:
            return
        self._toolbar.set_background_style(page.background)
        if self._settings_popup is not None:
            self._settings_popup.set_background_style(page.background)

    def _create_default_notebook(self, title: str) -> Notebook:
        notebook = Notebook(title=title)
        section = notebook.add_section(Section(title="Section 1"))
        notebook.add_page(Page(title="Page 1"), section_uid=section.uid)
        return notebook
