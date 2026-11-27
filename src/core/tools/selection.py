"""The select tool: click or lasso to pick items up.

Its "text" style also selects the text inside PDF pages — the one place that
text is selectable, so every other tool can write over a PDF unhindered. For
the same reason a PDF's links answer only this tool: a tap follows one, and a
press that moves on becomes whatever it would have been without the link.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QTransform

from .. import highlight_marks
from ..highlight_marks import MarkItem
from .. import align_guides
from ..canvas_of import as_canvas
from ..media_item_graphics import MediaGraphicsItem
from ..pdf_text_overlay import PdfTextOverlayItem, pdf_link_at, pdf_text_at
from ..qt_compat import is_deleted, parent_item
from ..stroke_item import StrokeItem
from ..text_box_item import TextBoxItem, text_box_at
from .base import (
    CanvasTool,
    KeyboardModifiers,
    ToolType,
    _remove_overlay_item,
    place_caret_in_text_box,
)
from .selection_overlay import SelectionOverlayItem

if TYPE_CHECKING:
    from PySide6.QtGui import QCursor

    from ..canvas_scene import CanvasScene
    from ..pdf_render import PdfLink


class SelectTool(CanvasTool):
    tool_type = ToolType.SELECT
    _AREA_STROKE_MIN_INSIDE_RATIO = 0.18
    _AREA_BOX_MIN_INSIDE_POINTS = 5
    _AREA_MEDIA_MIN_INSIDE_POINTS = 7

    def __init__(self, scene: CanvasScene, select_style: str = "lasso"):
        super().__init__(scene)
        # Off the PDF's text, the text style lassoes like the plain one.
        self.selects_pdf_text = select_style == "text"
        self._pdf_text: PdfTextOverlayItem | None = None
        self._pdf_text_dragging = False
        # A press on a PDF link, held until it proves to be a tap or a drag.
        self._link_press: (
            tuple[PdfTextOverlayItem, PdfLink, QPointF, KeyboardModifiers] | None
        ) = None
        self._lasso_points: list[QPointF] = []
        self._lasso_active = False
        self._lasso_painted = QRectF()  # footprint of the last repaint we asked for
        self._guides_painted = QRectF()
        self._lasso_min_x = self._lasso_max_x = 0.0
        self._lasso_min_y = self._lasso_max_y = 0.0
        self._overlay: SelectionOverlayItem | None = None
        self._transforming = False
        self._click_tolerance_px = 9.0
        self._clicked_media_candidate: MediaGraphicsItem | None = None
        # Shift or Ctrl held at the press: add to the selection, or take a
        # clicked item out of it, instead of starting over.
        self._additive = False

    def get_cursor(self) -> QCursor | Qt.CursorShape | None:
        return Qt.CursorShape.ArrowCursor

    # ── Lasso outline, painted by the view ───────────────────────────

    def requires_live_render(self) -> bool:
        """Only a transform drag moves the page; drawing a lasso does not, and
        nor does a move carried as a picture."""
        if not self._transforming:
            return False
        overlay = self._overlay_alive()
        return overlay is None or overlay.lifted is None

    _LASSO_PEN_MARGIN = 2.0  # scene units: half the pen, plus its antialiasing

    def paint_overlay(self, painter: QPainter, rect: QRectF) -> None:
        overlay = self._overlay_alive()
        if overlay is not None and overlay.lifted is not None:
            overlay.lifted.paint(painter)
        self._paint_guides(painter)
        if not (self._lasso_active and self._lasso_points):
            return
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(
            QPen(self.scene.selection_outline_color, 1.5, Qt.PenStyle.DashLine)
        )
        painter.drawPath(self._selection_path(self._lasso_points))

    _GUIDE_TICK_PX = 3.0
    _GUIDE_WIDTH_PX = 1.5
    # Guides only say "lined up": they should sit behind the ink, not over it.
    _GUIDE_ALPHA = 0.45

    def _paint_guides(self, painter: QPainter) -> None:
        overlay = self._overlay_alive()
        if overlay is None or not overlay.guides:
            return
        world = painter.worldTransform()
        tick = self._GUIDE_TICK_PX / max(math.hypot(world.m11(), world.m12()), 1e-6)
        colour = QColor(self.scene.selection_outline_color)
        colour.setAlphaF(colour.alphaF() * self._GUIDE_ALPHA)
        painter.save()
        for guide in overlay.guides:
            pen = QPen(colour, self._GUIDE_WIDTH_PX)
            pen.setCosmetic(True)
            if guide.kind == "paper":
                pen.setDashPattern([2.0, 10.0 / 3.0])  # 3 px on, 5 off, in pen widths
            painter.setPen(pen)
            line = guide.line
            painter.drawLine(line)
            if guide.kind == "gap":
                # An equal spacing reads as a measured span: ticks at each end.
                normal = line.normalVector().unitVector()
                offset = QPointF(normal.dx() * tick, normal.dy() * tick)
                for end in (line.p1(), line.p2()):
                    painter.drawLine(end - offset, end + offset)
        painter.restore()

    def _repaint_guides(self, overlay: SelectionOverlayItem) -> None:
        """Repaint where the guides are now *and* where they just were."""
        rect = align_guides.guides_rect(overlay.guides)
        if not rect.isNull():
            pad = (self._GUIDE_TICK_PX + 1.0) * overlay._scale
            rect = rect.adjusted(-pad, -pad, pad, pad)
        self._repaint_scene_rect(rect.united(self._guides_painted))
        self._guides_painted = rect

    def _lasso_rect(self) -> QRectF:
        points = self._lasso_points
        if not (self._lasso_active and points):
            return QRectF()
        rect = QRectF(
            self._lasso_min_x,
            self._lasso_min_y,
            self._lasso_max_x - self._lasso_min_x,
            self._lasso_max_y - self._lasso_min_y,
        )
        margin = self._LASSO_PEN_MARGIN
        return rect.adjusted(-margin, -margin, margin, margin)

    def _repaint_lasso(self) -> None:
        """Repaint where the outline is now *and* where it just was."""
        rect = self._lasso_rect()
        dirty = rect.united(self._lasso_painted)
        self._lasso_painted = rect
        self._repaint_scene_rect(dirty)

    def _begin_lasso(self, pos: QPointF) -> None:
        # A press without its release — palm rejection, a stylus button, a tool
        # switch mid-drag — would otherwise leave the previous outline on screen,
        # where nothing owns it and nothing ever takes it back off.
        self._remove_lasso_visual()
        self._lasso_points = [pos]
        self._lasso_active = True
        self._lasso_min_x = self._lasso_max_x = pos.x()
        self._lasso_min_y = self._lasso_max_y = pos.y()
        self._repaint_lasso()

    def _extend_lasso(self, pos: QPointF) -> None:
        self._lasso_points.append(pos)
        x = pos.x()
        y = pos.y()
        if x < self._lasso_min_x:
            self._lasso_min_x = x
        if x > self._lasso_max_x:
            self._lasso_max_x = x
        if y < self._lasso_min_y:
            self._lasso_min_y = y
        if y > self._lasso_max_y:
            self._lasso_max_y = y

    def _scene_click_tolerance(self) -> float:
        views = self.scene.views()
        if not views:
            return self._click_tolerance_px
        transform = views[0].transform()
        scale_x = math.hypot(transform.m11(), transform.m12())
        scale_y = math.hypot(transform.m21(), transform.m22())
        scale = (scale_x + scale_y) * 0.5
        if scale <= 1e-6:
            return self._click_tolerance_px
        return self._click_tolerance_px / scale

    def on_view_scale_changed(self) -> None:
        overlay = self._overlay_alive()
        if overlay is not None:
            overlay.refresh_view_scale()

    def _overlay_alive(self) -> SelectionOverlayItem | None:
        if self._overlay is None:
            return None
        try:
            self._overlay.isVisible()
        except RuntimeError:
            self._overlay = None
            return None
        return self._overlay

    def _remove_lasso_visual(self) -> None:
        if not self._lasso_active:
            return
        self._lasso_active = False
        self._repaint_lasso()

    def _ensure_overlay(self) -> SelectionOverlayItem:
        overlay = self._overlay_alive()
        if overlay is None:
            self._overlay = SelectionOverlayItem()
            self.scene.addItem(self._overlay)
            return self._overlay
        return overlay

    def _sync_overlay(self) -> None:
        selected = [
            item
            for item in self.scene.selectedItems()
            if isinstance(item, (StrokeItem, TextBoxItem, MediaGraphicsItem, MarkItem))
        ]
        overlay = self._overlay_alive()
        if not selected:
            if overlay is not None:
                try:
                    overlay.hide()
                except RuntimeError:
                    self._overlay = None
            return
        overlay = self._ensure_overlay()
        overlay.set_targets(selected)
        overlay.show()

    def _clear_selection_visuals(self) -> None:
        self.scene.clearSelection()
        highlight_marks.clear(self.scene)
        overlay = self._overlay_alive()
        if overlay is not None:
            try:
                overlay.hide()
            except RuntimeError:
                self._overlay = None

    # ── PDF text ─────────────────────────────────────────────────────

    def over_pdf_link(self, pos: QPointF) -> PdfLink | None:
        hit = pdf_link_at(self.scene, pos)
        return hit[1] if hit is not None else None

    def over_pdf_text(self, pos: QPointF) -> bool:
        return self.selects_pdf_text and pdf_text_at(self.scene, pos) is not None

    def _pdf_text_alive(self) -> PdfTextOverlayItem | None:
        # The overlay is a child of its PDF card, which is rebuilt (re-render,
        # page reload) without telling the tool that selected text on it.
        if self._pdf_text is not None and is_deleted(self._pdf_text):
            self._pdf_text = None
            self._pdf_text_dragging = False
        return self._pdf_text

    def selected_pdf_text(self) -> str:
        overlay = self._pdf_text_alive()
        if overlay is None or overlay.scene() is not self.scene:
            return ""
        return overlay.get_selected_text()

    def highlight_pdf_text(self, color: str) -> bool:
        """Mark the selected PDF text in *color*. False with none selected."""
        overlay = self._pdf_text_alive()
        if overlay is None or not self.selected_pdf_text():
            return False
        overlay.highlight_selection(color)
        return True

    def _clear_pdf_text(self) -> None:
        overlay = self._pdf_text_alive()
        if overlay is not None:
            overlay.clear_selection()
        self._pdf_text = None
        self._pdf_text_dragging = False

    def _press_pdf_text(self, pos: QPointF, word: bool = False) -> bool:
        hit = pdf_text_at(self.scene, pos) if self.selects_pdf_text else None
        if hit is None:
            return False
        overlay, index = hit
        if overlay is not self._pdf_text:
            self._clear_pdf_text()
        self._clear_selection_visuals()
        self._pdf_text = overlay
        if word:
            overlay.select_word_at(index)
        else:
            overlay.select_from(index)
            self._pdf_text_dragging = True
        return True

    def deactivate(self) -> None:
        self._link_press = None
        highlight_marks.clear(self.scene)
        self._clear_pdf_text()
        self._remove_lasso_visual()
        overlay = self._overlay_alive()
        if overlay is not None:
            if self._transforming:
                try:
                    # A drag holds its result on the items and only writes it
                    # back to the models on release, so an interrupted one
                    # (switching tools with the pen still down) has to be
                    # closed out here or the move is lost on the next save.
                    overlay.end_interaction()
                    self._repaint_guides(overlay)
                except RuntimeError:
                    pass  # something it held is gone; the handles still go
            _remove_overlay_item(self.scene, overlay)
            self._overlay = None
        self._lasso_points.clear()
        self._transforming = False

    @staticmethod
    def _selection_path(points: list[QPointF]) -> QPainterPath:
        path = QPainterPath()
        if not points:
            return path
        path.moveTo(points[0])
        for point in points[1:]:
            path.lineTo(point)
        return path

    @staticmethod
    def _is_click_like(points: list[QPointF], tolerance: float) -> bool:
        if len(points) < 2:
            return True

        min_x = points[0].x()
        max_x = min_x
        min_y = points[0].y()
        max_y = min_y
        travel = 0.0
        prev = points[0]
        for point in points[1:]:
            travel += math.hypot(point.x() - prev.x(), point.y() - prev.y())
            min_x = min(min_x, point.x())
            max_x = max(max_x, point.x())
            min_y = min(min_y, point.y())
            max_y = max(max_y, point.y())
            prev = point

        bbox_diagonal = math.hypot(max_x - min_x, max_y - min_y)
        return travel <= tolerance * 1.5 and bbox_diagonal <= tolerance * 1.5

    def on_press(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        # A press that reaches this tool is a request to select something, so
        # any editing session a double-click opened ends here. (A press *inside*
        # the editing box never gets this far — the view routes it straight to
        # the caret — so the box is never both selected and typeable.)
        canvas = as_canvas(self.scene)
        active_text = canvas.active_text_item() if canvas is not None else None
        if active_text is not None and active_text.is_editing():
            self.scene.finalize_active_text_item(clear_selection=True)

        self._link_press = None
        hit = pdf_link_at(self.scene, pos)
        if hit is not None:
            self._link_press = (*hit, pos, modifiers)
            return
        self._press(pos, modifiers)

    def _press(self, pos: QPointF, modifiers: KeyboardModifiers) -> None:
        if self._press_pdf_text(pos):
            return
        self._clear_pdf_text()
        self._additive = bool(
            modifiers
            & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier)
        )

        overlay = self._overlay_alive()
        if (
            overlay is not None
            and overlay.isVisible()
            and overlay.start_interaction(pos, grab_body=not self._additive)
        ):
            self._transforming = True
            self._lasso_points.clear()
            self._remove_lasso_visual()
            return

        if self._additive:
            # Whether this is a click (toggle one item) or a lasso (add what
            # it encloses) is only known on release.
            self._clicked_media_candidate = None
            self._begin_lasso(pos)
            return

        hit = self._best_click_item(pos, self._scene_click_tolerance())
        if not isinstance(hit, StrokeItem) and highlight_marks.mark_at(self.scene, pos):
            # Tied to its words: selected on the press, never dragged.
            self._clear_selection_visuals()
            mark = highlight_marks.mark_at(self.scene, pos)
            if mark is not None:
                mark.setSelected(True)
            self._sync_overlay()
            self._lasso_points.clear()
            self._remove_lasso_visual()
            return
        if isinstance(hit, (StrokeItem, TextBoxItem)):
            if not hit.isSelected():
                self._clear_selection_visuals()
                hit.setSelected(True)
            self._sync_overlay()
            overlay = self._overlay_alive()
            if overlay is not None and overlay.start_interaction(
                pos, grab_handles=False
            ):
                self._transforming = True
            self._lasso_points.clear()
            self._remove_lasso_visual()
            return

        if isinstance(hit, MediaGraphicsItem):
            if hit.isSelected():
                # Already selected, start moving/transforming
                self._sync_overlay()
                overlay = self._overlay_alive()
                if overlay is not None and overlay.start_interaction(pos):
                    self._transforming = True
                self._lasso_points.clear()
                self._remove_lasso_visual()
                return
            else:
                # UNSELECTED media item: defer selection to on_release so we can start a lasso here.
                self._clicked_media_candidate = hit

        self._clear_selection_visuals()
        self._begin_lasso(pos)

    def refresh_handles(self) -> None:
        """Refit the handles to a selection that has changed size."""
        self._sync_overlay()

    def has_selection(self) -> bool:
        """Something is selected and wearing handles right now.

        Asked of the overlay rather than the scene's selection flags: items keep
        those flags after a tool switch has taken the handles away, so the flags
        alone would claim a selection the user can no longer see or grab.
        """
        overlay = self._overlay_alive()
        return overlay is not None and overlay.isVisible()

    def settle_gesture(self) -> None:
        """Say so if a gesture has just ended with nothing left selected.

        Only ever at the *end* of one. `on_press` empties the selection before
        starting a fresh lasso, so anything that acted the moment the selection
        went empty would pull the rug from under a drag just beginning.
        """
        if not self.has_selection():
            self.scene.selection_emptied.emit()

    def is_moving_selection(self) -> bool:
        """A selection is being dragged bodily right now (not resized/turned)."""
        overlay = self._overlay_alive()
        return bool(
            self._transforming
            and overlay is not None
            and overlay.interaction_mode() == "move"
        )

    def abandon_drag(self) -> None:
        """Let go of the drag in flight and leave the page as it was."""
        overlay = self._overlay_alive()
        if overlay is not None:
            overlay.abort_interaction()
            self._repaint_guides(overlay)
        self._transforming = False

    def on_double_click(self, pos: QPointF, modifiers: KeyboardModifiers) -> None:
        if pdf_link_at(self.scene, pos) is not None:
            return  # the first click already followed it
        if self._press_pdf_text(pos, word=True):
            return
        tolerance = self._scene_click_tolerance()
        hit = self._best_click_item(pos, tolerance)
        if not isinstance(hit, TextBoxItem):
            # _best_click_item answers by stacking order, so ink drawn across
            # the words wins the point even though double-clicking a stroke
            # does nothing. Ask text directly before giving up on it.
            hit = text_box_at(self.scene, pos, tolerance) or hit
        if isinstance(hit, TextBoxItem):
            # Double-clicking a text box drops the caret in so you can type
            # right away, mirroring the text tool.
            self._transforming = False
            self._lasso_points.clear()
            self._remove_lasso_visual()
            self._clear_selection_visuals()
            place_caret_in_text_box(hit, pos)
            # There is now a caret in a text box, which is the text tool's
            # mode — so make that the honest state of the toolbar. Requested
            # last so the swap (and this tool's deactivate) lands on a session
            # that is already open; switching *to* the text tool is the one
            # case set_tool leaves the editor alone.
            self.scene.tool_change_requested.emit(ToolType.TEXT)
            return
        if isinstance(hit, MediaGraphicsItem):
            # If we double-clicked on a background item, force start area selection
            self._clear_selection_visuals()
            self._begin_lasso(pos)
            self._transforming = False

    def on_move(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        if self._link_press is not None:
            _, _, start, press_mods = self._link_press
            if math.dist(
                (pos.x(), pos.y()), (start.x(), start.y())
            ) <= self._scene_click_tolerance():
                return
            self._link_press = None
            self._press(start, press_mods)
        overlay = self._pdf_text_alive()
        if self._pdf_text_dragging and overlay is not None:
            overlay.extend_selection_to(pos)
            return
        overlay = self._overlay_alive()
        if self._transforming and overlay is not None:
            lifted = overlay.lifted
            before = lifted.painted_rect() if lifted is not None else QRectF()
            overlay.update_interaction(pos, modifiers)
            self._repaint_guides(overlay)
            lifted = overlay.lifted
            if lifted is not None:
                self._repaint_scene_rect(before.united(lifted.painted_rect()))
            return
        if not self._lasso_points:
            return
        self._extend_lasso(pos)
        if self._lasso_active:
            self._repaint_lasso()

    def on_release(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        if self._link_press is not None:
            overlay, link, _, _ = self._link_press
            self._link_press = None
            if not is_deleted(overlay):
                overlay.follow_link(link)
            return
        if self._pdf_text_dragging:
            self._pdf_text_dragging = False
            return
        overlay = self._overlay_alive()
        if self._transforming and overlay is not None:
            overlay.end_interaction()
            self._repaint_guides(overlay)
            self._transforming = False
            self._sync_overlay()
            self.settle_gesture()
            return
        if not self._lasso_points:
            self._sync_overlay()
            self.settle_gesture()
            return
        self._extend_lasso(pos)
        tolerance = self._scene_click_tolerance()
        if self._is_click_like(self._lasso_points, tolerance):
            # Use candidate from on_press if it was a pure click
            hit = self._clicked_media_candidate or self._nearest_item_for_click(
                pos, tolerance
            )
            if self._additive and not isinstance(hit, StrokeItem):
                hit = highlight_marks.mark_at(self.scene, pos) or hit
            pickable = isinstance(hit, (StrokeItem, TextBoxItem, MediaGraphicsItem, MarkItem))
            if self._additive:
                if pickable:
                    hit.setSelected(not hit.isSelected())
            else:
                self._clear_selection_visuals()
                if pickable:
                    hit.setSelected(True)
            self._remove_lasso_visual()
            self._lasso_points.clear()
            self._sync_overlay()
            self._clicked_media_candidate = None
            self.settle_gesture()
            return

        self._clicked_media_candidate = None
        select_path = self._selection_path(self._lasso_points)
        if len(self._lasso_points) >= 3:
            select_path.closeSubpath()

        for item in self.scene.items(
            select_path,
            Qt.ItemSelectionMode.IntersectsItemShape,
            Qt.SortOrder.DescendingOrder,
            QTransform(),
        ):
            if type(item).__name__ == "PdfTextOverlayItem":
                item = parent_item(item)
            if isinstance(
                item, (StrokeItem, TextBoxItem, MediaGraphicsItem)
            ) and self._item_matches_area_selection(item, select_path):
                item.setSelected(True)
        for mark in highlight_marks.marks_in(self.scene, select_path):
            mark.setSelected(True)

        # Remove lasso visual
        self._remove_lasso_visual()
        self._lasso_points.clear()
        self._sync_overlay()
        self.settle_gesture()

    def _best_click_item(
        self, pos: QPointF, tolerance: float
    ) -> StrokeItem | TextBoxItem | MediaGraphicsItem | None:
        search_rect = QRectF(
            pos.x() - tolerance,
            pos.y() - tolerance,
            tolerance * 2.0,
            tolerance * 2.0,
        )
        precise_hits: list[StrokeItem | TextBoxItem] = []
        fallback_media: MediaGraphicsItem | None = None

        for item in self.scene.items(
            search_rect,
            Qt.ItemSelectionMode.IntersectsItemShape,
            Qt.SortOrder.DescendingOrder,
            QTransform(),
        ):
            if type(item).__name__ == "PdfTextOverlayItem":
                item = parent_item(item)
            if isinstance(item, (StrokeItem, TextBoxItem)):
                precise_hits.append(item)
            elif isinstance(item, MediaGraphicsItem) and fallback_media is None:
                fallback_media = item

        for item in precise_hits:
            if item.shape().contains(item.mapFromScene(pos)):
                if isinstance(item, TextBoxItem):
                    # Stacking order picked this one; among overlapping boxes
                    # the smaller is the one being pointed at.
                    return text_box_at(self.scene, pos) or item
                return item

        nearest_precise = self._nearest_precise_item_for_click(pos, tolerance)
        if nearest_precise is not None:
            return nearest_precise
        return fallback_media

    def _nearest_item_for_click(
        self, pos: QPointF, tolerance: float
    ) -> StrokeItem | TextBoxItem | MediaGraphicsItem | None:
        hit = self._best_click_item(pos, tolerance)
        if hit is not None:
            return hit
        return self._nearest_precise_item_for_click(pos, tolerance)

    def _nearest_precise_item_for_click(
        self, pos: QPointF, tolerance: float
    ) -> StrokeItem | TextBoxItem | MediaGraphicsItem | None:
        search_rect = QRectF(
            pos.x() - tolerance,
            pos.y() - tolerance,
            tolerance * 2.0,
            tolerance * 2.0,
        )
        for item in self.scene.items(
            search_rect,
            Qt.ItemSelectionMode.IntersectsItemShape,
            Qt.SortOrder.DescendingOrder,
            QTransform(),
        ):
            if type(item).__name__ == "PdfTextOverlayItem":
                item = parent_item(item)
            if isinstance(item, (StrokeItem, TextBoxItem)):
                return item

        nearest: StrokeItem | TextBoxItem | MediaGraphicsItem | None = None
        best_distance = float("inf")
        for item in self.scene.items(search_rect):
            if type(item).__name__ == "PdfTextOverlayItem":
                item = parent_item(item)
            if not isinstance(item, (StrokeItem, TextBoxItem)):
                continue
            center = item.sceneBoundingRect().center()
            distance = math.hypot(center.x() - pos.x(), center.y() - pos.y())
            if distance < best_distance:
                best_distance = distance
                nearest = item
        return nearest

    def _item_matches_area_selection(
        self,
        item: StrokeItem | TextBoxItem | MediaGraphicsItem,
        select_path: QPainterPath,
    ) -> bool:
        if isinstance(item, StrokeItem):
            return self._stroke_matches_area_selection(item, select_path)
        return self._box_item_matches_area_selection(item, select_path)

    def _stroke_matches_area_selection(
        self, item: StrokeItem, select_path: QPainterPath
    ) -> bool:
        points = [
            item.mapToScene(QPointF(point.x, point.y)) for point in item.stroke.points
        ]
        if not points:
            return False

        inside = sum(1 for point in points if select_path.contains(point))
        if inside <= 0:
            return False
        if len(points) <= 3:
            return True
        return (inside / len(points)) >= self._AREA_STROKE_MIN_INSIDE_RATIO

    def _box_item_matches_area_selection(
        self,
        item: TextBoxItem | MediaGraphicsItem,
        select_path: QPainterPath,
    ) -> bool:
        rect = item.boundingRect()
        if rect.isNull() or rect.isEmpty():
            return False

        sample_points = [
            rect.topLeft(),
            QPointF(rect.center().x(), rect.top()),
            rect.topRight(),
            QPointF(rect.right(), rect.center().y()),
            rect.bottomRight(),
            QPointF(rect.center().x(), rect.bottom()),
            rect.bottomLeft(),
            QPointF(rect.left(), rect.center().y()),
            rect.center(),
        ]
        inside = sum(
            1 for point in sample_points if select_path.contains(item.mapToScene(point))
        )
        threshold = (
            self._AREA_MEDIA_MIN_INSIDE_POINTS
            if isinstance(item, MediaGraphicsItem)
            else self._AREA_BOX_MIN_INSIDE_POINTS
        )
        if inside >= threshold:
            return True
        return select_path.contains(item.sceneBoundingRect().center())
