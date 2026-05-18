"""Canvas view — the interactive widget that captures input.

Handles:
  • Tablet events (stylus pressure, eraser end detection)
  • Mouse fallback (pressure = 1.0)
  • Pan (middle-click drag or Space+drag)
  • Zoom (Ctrl+scroll or pinch gesture)
  • Forwarding events to the active CanvasTool
"""

from __future__ import annotations

import time
from typing import cast

from PyQt6.QtCore import QEvent, QPointF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QCursor,
    QInputDevice,
    QKeyEvent,
    QMouseEvent,
    QNativeGestureEvent,
    QPainter,
    QPointingDevice,
    QTabletEvent,
    QTouchEvent,
    QWheelEvent,
)
from PyQt6.QtWidgets import QGraphicsView, QScrollBar

from .canvas_scene import CanvasScene
from .page_header_item import PageHeaderItem
from .text_box_item import TextBoxItem
from .stroke_item import StrokeItem
from .media_item_graphics import MediaGraphicsItem
from .tools import CanvasTool, PenTool, TextTool, SelectTool


class CanvasView(QGraphicsView):
    """Main drawing surface."""

    zoom_changed = pyqtSignal(float)

    def __init__(self, scene: CanvasScene, parent=None):
        super().__init__(scene, parent)
        self._scene = scene
        self._tool: CanvasTool = PenTool(scene)

        # View config
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        self.setViewportUpdateMode(
            QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate
        )
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        # Internal state
        self._is_drawing = False
        self._is_panning = False
        self._last_pan_pos = QPointF()
        self._zoom_factor = 1.0
        self._space_held = False
        self._dragging_ruler_center = False
        self._ruler_drag_offset = QPointF()
        self._hovering_ruler_handle = False
        self.grabGesture(Qt.GestureType.PinchGesture)
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents, True)
        self.setMouseTracking(True)

        self._ignore_touch_while_pen_active = True
        self._touch_active = False
        self._touch_last_point_count = 0
        self._touch_last_center_view_pos: QPointF | None = None
        self._touch_prev_pinch_distance: float | None = None
        self._touch_pinch_active = False
        self._touch_block_single_finger_pan = False
        self._gesture_last_scale_factor: float | None = None
        self._tablet_stroke_active = False
        self._last_tablet_activity_ts = 0.0

    _TABLET_MOUSE_SUPPRESS_WINDOW_SEC = 0.14
    _TABLET_TOUCH_SUPPRESS_WINDOW_SEC = 0.38
    _MAX_TOUCH_PINCH_STEP = 1.15
    _MIN_TOUCH_PINCH_STEP = 1 / 1.15
    _TOUCH_PINCH_ACTIVATION_THRESHOLD_PX = 8.0
    _TOUCH_PAN_DEADZONE_PX = 2.5

    def _scene_distance_for_pixels(self, pixels: float) -> float:
        transform = self.transform()
        scale_x = (transform.m11() ** 2 + transform.m12() ** 2) ** 0.5
        scale_y = (transform.m21() ** 2 + transform.m22() ** 2) ** 0.5
        scale = (scale_x + scale_y) * 0.5
        if scale <= 1e-6:
            return pixels
        return pixels / scale

    def _should_start_ruler_center_drag(self, scene_pos: QPointF) -> bool:
        tolerance = self._scene_distance_for_pixels(16.0)
        return self._scene.is_near_ruler_center(scene_pos, tolerance)

    def _update_ruler_handle_hover(self, scene_pos: QPointF | None) -> None:
        if self._dragging_ruler_center or self._is_panning or self._space_held:
            if self._hovering_ruler_handle:
                self._hovering_ruler_handle = False
                self._scene.set_ruler_handle_state(hovered=False)
            return

        hovering = False
        if scene_pos is not None:
            tolerance = self._scene_distance_for_pixels(14.0)
            hovering = self._scene.is_near_ruler_center(scene_pos, tolerance)

        if hovering != self._hovering_ruler_handle:
            self._hovering_ruler_handle = hovering
            self._scene.set_ruler_handle_state(hovered=hovering)

        if hovering:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        elif not self._is_panning and not self._space_held:
            self._apply_tool_cursor()

    # ── Public API ───────────────────────────────────────────────────

    def _apply_tool_cursor(self) -> None:
        if self._is_panning or self._space_held:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            return

        view_pos = self.viewport().mapFromGlobal(QCursor.pos())
        scene_pos = self.mapToScene(view_pos)
        is_on_page = self._scene.is_inside_page_bounds(scene_pos)

        if not is_on_page:
            self.setCursor(Qt.CursorShape.ArrowCursor)
            return

        cursor = self._tool.get_cursor()
        if cursor is not None:
            if isinstance(cursor, Qt.CursorShape):
                self.setCursor(cursor)
            else:
                self.setCursor(cursor)
        else:
            self.unsetCursor()

    def set_tool(self, tool: CanvasTool) -> None:
        if not isinstance(tool, TextTool):
            self._scene.finalize_active_text_item(clear_selection=True)
        self._tool.deactivate()
        self._tool = tool
        if not self._touch_pan_zoom_enabled():
            self._reset_touch_state()
        self._apply_tool_cursor()

    def set_ignore_touch_while_pen_active(self, enabled: bool) -> None:
        self._ignore_touch_while_pen_active = bool(enabled)
        if not self._touch_pan_zoom_enabled():
            self._reset_touch_state()

    def _is_pen_like_tool_active(self) -> bool:
        return isinstance(self._tool, PenTool)

    def _touch_pan_zoom_enabled(self) -> bool:
        return self._is_pen_like_tool_active()

    def _should_suppress_touch_for_tablet_activity(self) -> bool:
        return self._ignore_touch_while_pen_active and self._tablet_recently_active()

    @staticmethod
    def _touch_distance(a: QPointF, b: QPointF) -> float:
        dx = a.x() - b.x()
        dy = a.y() - b.y()
        return (dx * dx + dy * dy) ** 0.5

    def _pan_by_view_delta(self, delta: QPointF) -> None:
        h_scroll = cast(QScrollBar, self.horizontalScrollBar())
        v_scroll = cast(QScrollBar, self.verticalScrollBar())
        h_scroll.setValue(h_scroll.value() - int(delta.x()))
        v_scroll.setValue(v_scroll.value() - int(delta.y()))

    def _mark_tablet_activity(self, stroke_active: bool | None = None) -> None:
        self._last_tablet_activity_ts = time.monotonic()
        if stroke_active is not None:
            self._tablet_stroke_active = stroke_active

    def _clear_tablet_activity_state(self) -> None:
        self._tablet_stroke_active = False
        self._last_tablet_activity_ts = 0.0
        self._is_drawing = False

    def _is_mouse_synthesized(self, event: QMouseEvent) -> bool:
        source_getter = getattr(event, "source", None)
        if callable(source_getter):
            source = source_getter()
            return source != Qt.MouseEventSource.MouseEventNotSynthesized

        device_type_getter = getattr(event, "deviceType", None)
        if callable(device_type_getter):
            device_type = device_type_getter()
            return device_type != QInputDevice.DeviceType.Mouse

        pointing_device_getter = getattr(event, "pointingDevice", None)
        if callable(pointing_device_getter):
            pointing_device = pointing_device_getter()
            if pointing_device is not None:
                pointer_type_getter = getattr(pointing_device, "pointerType", None)
                if callable(pointer_type_getter):
                    pointer_type = pointer_type_getter()
                    return pointer_type in {
                        QPointingDevice.PointerType.Finger,
                        QPointingDevice.PointerType.Pen,
                        QPointingDevice.PointerType.Eraser,
                    }

        return False

    def _suppress_mouse_for_tablet_activity(self, event: QMouseEvent) -> bool:
        if not self._is_mouse_synthesized(event):
            return False
        if self._tablet_stroke_active:
            return True
        return (
            time.monotonic() - self._last_tablet_activity_ts
            <= self._TABLET_MOUSE_SUPPRESS_WINDOW_SEC
        )

    def _reset_touch_state(self) -> None:
        self._touch_active = False
        self._touch_last_point_count = 0
        self._touch_last_center_view_pos = None
        self._touch_prev_pinch_distance = None
        self._touch_pinch_active = False
        self._touch_block_single_finger_pan = False
        self._gesture_last_scale_factor = None

    def _tablet_recently_active(self) -> bool:
        if self._tablet_stroke_active:
            return True
        if self._last_tablet_activity_ts <= 0.0:
            return False
        return (
            time.monotonic() - self._last_tablet_activity_ts
            <= self._TABLET_TOUCH_SUPPRESS_WINDOW_SEC
        )

    def _handle_touch_event(self, event: QTouchEvent) -> bool:
        if not self._touch_pan_zoom_enabled():
            return False

        if self._should_suppress_touch_for_tablet_activity():
            self._reset_touch_state()
            event.accept()
            return True

        points = [
            point
            for point in event.points()
            if point.state() != Qt.TouchPointState.TouchPointReleased
        ]
        event_type = event.type()
        if event_type == QEvent.Type.TouchCancel:
            self._reset_touch_state()
            event.accept()
            return True

        if event_type == QEvent.Type.TouchBegin:
            self._touch_active = True

        if not points:
            self._reset_touch_state()
            event.accept()
            return True

        point_count = len(points)
        if point_count != self._touch_last_point_count:
            self._touch_last_point_count = point_count
            self._touch_last_center_view_pos = None
            self._touch_prev_pinch_distance = None
            event.accept()
            return True

        if point_count >= 2:
            p0 = points[0].position()
            p1 = points[1].position()
            center = QPointF((p0.x() + p1.x()) * 0.5, (p0.y() + p1.y()) * 0.5)
            distance = self._touch_distance(p0, p1)
            prev_distance = self._touch_prev_pinch_distance

            if not self._touch_pinch_active:
                if (
                    prev_distance is not None
                    and abs(distance - prev_distance)
                    >= self._TOUCH_PINCH_ACTIVATION_THRESHOLD_PX
                ):
                    self._touch_pinch_active = True
                    self._touch_block_single_finger_pan = True
                elif self._touch_last_center_view_pos is not None:
                    delta = center - self._touch_last_center_view_pos
                    if (
                        self._touch_distance(QPointF(), delta)
                        >= self._TOUCH_PAN_DEADZONE_PX
                    ):
                        self._pan_by_view_delta(delta)

            if (
                self._touch_pinch_active
                and prev_distance is not None
                and prev_distance > 1e-3
                and distance > 1e-3
            ):
                raw_factor = distance / prev_distance
                if 0.35 <= raw_factor <= 2.8:
                    factor = max(
                        self._MIN_TOUCH_PINCH_STEP,
                        min(raw_factor, self._MAX_TOUCH_PINCH_STEP),
                    )
                    self._apply_zoom_factor(factor, anchor_view_pos=center)

            self._touch_last_center_view_pos = center
            self._touch_prev_pinch_distance = distance
        else:
            pos = points[0].position()
            if (
                not self._touch_block_single_finger_pan
                and self._touch_last_center_view_pos is not None
            ):
                delta = pos - self._touch_last_center_view_pos
                if (
                    self._touch_distance(QPointF(), delta)
                    >= self._TOUCH_PAN_DEADZONE_PX
                ):
                    self._pan_by_view_delta(delta)
            self._touch_last_center_view_pos = pos
            self._touch_prev_pinch_distance = None

        if event_type in {QEvent.Type.TouchEnd, QEvent.Type.TouchCancel}:
            self._reset_touch_state()

        event.accept()
        return True

    @property
    def zoom_level(self) -> float:
        return self._zoom_factor

    def zoom_to(self, factor: float) -> None:
        factor = max(0.1, min(factor, 10.0))
        scale = factor / self._zoom_factor
        self.scale(scale, scale)
        self._zoom_factor = factor
        self.zoom_changed.emit(self._zoom_factor)

    def center_on_page(self) -> None:
        bounds = self._scene.page_bounds_rect()
        if bounds is None or bounds.isEmpty():
            return
        self.zoom_to(1.0)
        self.centerOn(bounds.center())

    # ── Tablet events (stylus) ───────────────────────────────────────

    def tabletEvent(self, a0: QTabletEvent | None) -> None:
        if a0 is None:
            return
        pos = self.mapToScene(a0.position().toPoint())
        pressure = a0.pressure()

        etype = a0.type()
        if etype == QEvent.Type.TabletPress:
            self._mark_tablet_activity(stroke_active=True)
            self._is_drawing = True
            self._tool.on_press(pos, pressure, a0.modifiers())
            a0.accept()
        elif etype == QEvent.Type.TabletMove:
            if self._is_drawing:
                self._mark_tablet_activity(stroke_active=True)
                self._tool.on_move(pos, pressure, a0.modifiers())
            a0.accept()
        elif etype == QEvent.Type.TabletRelease:
            if self._is_drawing:
                self._tool.on_release(pos, pressure, a0.modifiers())
                self._is_drawing = False
            self._mark_tablet_activity(stroke_active=False)
            a0.accept()
        else:
            super().tabletEvent(a0)

    # ── Mouse fallback ───────────────────────────────────────────────

    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        if event is None:
            return
        if self._suppress_mouse_for_tablet_activity(event):
            event.accept()
            return
        if self._touch_active and self._is_mouse_synthesized(event):
            event.accept()
            return
        if self._space_held or event.button() == Qt.MouseButton.MiddleButton:
            self._is_panning = True
            self._last_pan_pos = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self._scene.set_ruler_handle_state(hovered=False, active=False)
            self._hovering_ruler_handle = False
            event.accept()
            return

        if event.button() == Qt.MouseButton.LeftButton:
            pos = self.mapToScene(event.position().toPoint())

            button_rect = self._scene.add_page_button_rect()
            if button_rect is not None and button_rect.contains(pos):
                from PyQt6.QtWidgets import QMenu

                menu = QMenu()

                a4_action = menu.addAction("Add A4 Page")
                a4_action.triggered.connect(
                    lambda checked=False: self._scene.add_page_below_requested.emit(
                        "a4"
                    )
                )

                a5_action = menu.addAction("Add A5 Page")
                a5_action.triggered.connect(
                    lambda checked=False: self._scene.add_page_below_requested.emit(
                        "a5"
                    )
                )

                legal_action = menu.addAction("Add Legal Page")
                legal_action.triggered.connect(
                    lambda checked=False: self._scene.add_page_below_requested.emit(
                        "legal"
                    )
                )

                letter_action = menu.addAction("Add Letter Page")
                letter_action.triggered.connect(
                    lambda checked=False: self._scene.add_page_below_requested.emit(
                        "letter"
                    )
                )

                menu.addSeparator()
                dup_action = menu.addAction("Duplicate Current Format")
                dup_action.triggered.connect(
                    lambda checked=False: self._scene.add_page_below_requested.emit("")
                )

                menu.exec(event.globalPosition().toPoint())
                event.accept()
                return

            if self._should_start_ruler_center_drag(pos):
                center = self._scene.ruler_center_point()
                if center is not None:
                    self._dragging_ruler_center = True
                    self._ruler_drag_offset = pos - center
                    self._scene.set_ruler_handle_state(hovered=True, active=True)
                    self.setCursor(Qt.CursorShape.ClosedHandCursor)
                    event.accept()
                    return
            item = self._scene.itemAt(pos, self.transform())
            if isinstance(item, PageHeaderItem):
                active = self._scene.active_text_item()
                if active is not None:
                    self._scene.finalize_active_text_item(clear_selection=False)
                super().mousePressEvent(event)
                return
            if isinstance(self._tool, TextTool):
                if isinstance(item, TextBoxItem):
                    active = self._scene.active_text_item()
                    if active is not None and active is not item:
                        self._scene.finalize_active_text_item(clear_selection=False)
                    super().mousePressEvent(event)
                    return

            if type(item).__name__ == "PdfTextOverlayItem":
                idx = item._char_index_at_pos(item.mapFromScene(pos))
                if idx != -1:
                    super().mousePressEvent(event)
                    return

            pos = self.mapToScene(event.position().toPoint())
            if self._hovering_ruler_handle:
                self._scene.set_ruler_handle_state(hovered=False, active=False)
                self._hovering_ruler_handle = False
                self._apply_tool_cursor()
            self._is_drawing = True
            self._tool.on_press(pos, 0.5, event.modifiers())
            event.accept()
            return

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent | None) -> None:
        if event is None:
            return
        if self._suppress_mouse_for_tablet_activity(event):
            event.accept()
            return
        if self._touch_active and self._is_mouse_synthesized(event):
            event.accept()
            return
        if self._is_panning:
            delta = event.position() - self._last_pan_pos
            self._last_pan_pos = event.position()
            self._pan_by_view_delta(delta)
            event.accept()
            return

        if self._dragging_ruler_center:
            pos = self.mapToScene(event.position().toPoint())
            self._scene.set_ruler_center(pos - self._ruler_drag_offset)
            event.accept()
            return

        if self._is_drawing:
            pos = self.mapToScene(event.position().toPoint())
            self._tool.on_move(pos, 0.5, event.modifiers())
            event.accept()
            return

        self._update_ruler_handle_hover(self.mapToScene(event.position().toPoint()))
        self._apply_tool_cursor()

        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent | None) -> None:
        if event is None:
            return
        if self._suppress_mouse_for_tablet_activity(event):
            event.accept()
            return
        if self._touch_active and self._is_mouse_synthesized(event):
            event.accept()
            return
        if self._is_panning:
            self._is_panning = False
            self._apply_tool_cursor()
            self._scene.set_ruler_handle_state(active=False)
            self._update_ruler_handle_hover(self.mapToScene(event.position().toPoint()))
            event.accept()
            return

        if self._dragging_ruler_center and event.button() == Qt.MouseButton.LeftButton:
            self._dragging_ruler_center = False
            self._scene.set_ruler_handle_state(active=False)
            self._update_ruler_handle_hover(self.mapToScene(event.position().toPoint()))
            event.accept()
            return

        if self._is_drawing and event.button() == Qt.MouseButton.LeftButton:
            pos = self.mapToScene(event.position().toPoint())
            self._tool.on_release(pos, 0.5, event.modifiers())
            self._is_drawing = False
            event.accept()
            return

        super().mouseReleaseEvent(event)

    # ── Zoom (scroll wheel) ──────────────────────────────────────────

    def wheelEvent(self, event: QWheelEvent | None) -> None:
        if event is None:
            return
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            if delta == 0:
                event.accept()
                return
            factor = 1.15 if delta > 0 else 1 / 1.15
            self.zoom_to(self._zoom_factor * factor)
            event.accept()
        else:
            super().wheelEvent(event)

    def _cursor_anchor_view_pos(self) -> QPointF:
        return QPointF(self.viewport().mapFromGlobal(QCursor.pos()))

    def _best_available_anchor_view_pos(
        self, event: QEvent, gesture=None
    ) -> QPointF | None:
        position_getter = getattr(event, "position", None)
        if callable(position_getter):
            position = position_getter()
            if isinstance(position, QPointF):
                return position

        if gesture is not None:
            for name in ("centerPoint", "lastCenterPoint", "startCenterPoint"):
                getter = getattr(gesture, name, None)
                if callable(getter):
                    value = getter()
                    if isinstance(value, QPointF):
                        return value

        global_position_getter = getattr(event, "globalPosition", None)
        if callable(global_position_getter):
            global_position = global_position_getter()
            if isinstance(global_position, QPointF):
                return QPointF(self.viewport().mapFromGlobal(global_position.toPoint()))

        return self._cursor_anchor_view_pos()

    def event(self, event: QEvent | None) -> bool:
        if event is None:
            return False

        try:
            evt_type = event.type()
        except RecursionError:
            return super().event(event)

        interruption_types = {
            QEvent.Type.FocusOut,
            QEvent.Type.WindowDeactivate,
        }
        tablet_leave_proximity = getattr(QEvent.Type, "TabletLeaveProximity", None)
        if tablet_leave_proximity is not None:
            interruption_types.add(tablet_leave_proximity)
        if evt_type in interruption_types:
            self._clear_tablet_activity_state()
            self._reset_touch_state()

        touch_types = {
            QEvent.Type.TouchBegin,
            QEvent.Type.TouchUpdate,
            QEvent.Type.TouchEnd,
            QEvent.Type.TouchCancel,
        }
        if isinstance(event, QTouchEvent) or evt_type in touch_types:
            touch_event = event if isinstance(event, QTouchEvent) else None
            if touch_event is None and evt_type in touch_types:
                self._reset_touch_state()
                event.accept()
                return True
            if touch_event is not None and self._handle_touch_event(touch_event):
                return True

        if evt_type == QEvent.Type.Gesture:
            if self._touch_active:
                event.accept()
                return True
            gesture_getter = getattr(event, "gesture", None)
            gesture = (
                gesture_getter(Qt.GestureType.PinchGesture)
                if callable(gesture_getter)
                else None
            )
            if gesture is not None:
                scale_factor_getter = getattr(gesture, "scaleFactor", None)
                if callable(scale_factor_getter):
                    scale_factor = scale_factor_getter()
                    if isinstance(scale_factor, int | float):
                        if self._should_suppress_touch_for_tablet_activity():
                            event.accept()
                            return True
                        sf = float(scale_factor)
                        gesture_state_getter = getattr(gesture, "state", None)
                        gesture_state = (
                            gesture_state_getter()
                            if callable(gesture_state_getter)
                            else None
                        )

                        if gesture_state == Qt.GestureState.GestureStarted:
                            prev_scale = 1.0
                        else:
                            prev_scale = self._gesture_last_scale_factor
                            if prev_scale is None:
                                prev_scale = 1.0
                        if prev_scale is None or abs(prev_scale) <= 1e-6:
                            step = 1.0
                        else:
                            step = sf / prev_scale
                        self._gesture_last_scale_factor = sf

                        if gesture_state in {
                            Qt.GestureState.GestureFinished,
                            Qt.GestureState.GestureCanceled,
                        }:
                            self._gesture_last_scale_factor = None

                        anchor_view_pos = self._best_available_anchor_view_pos(
                            event, gesture
                        )
                        self._apply_zoom_factor(step, anchor_view_pos=anchor_view_pos)
                        event.accept()
                        return True

        if isinstance(event, QNativeGestureEvent):
            if event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture:
                if (
                    self._should_suppress_touch_for_tablet_activity()
                    or self._touch_active
                ):
                    event.accept()
                    return True
                anchor_view_pos = self._best_available_anchor_view_pos(event)
                self._apply_zoom_factor(1.0 + event.value(), anchor_view_pos)
                event.accept()
                return True
        return super().event(event)

    def _apply_zoom_factor(
        self, factor: float, anchor_view_pos: QPointF | None = None
    ) -> None:
        if factor <= 0:
            return
        step = self._clamp_zoom_step(factor)
        if step is None:
            return
        anchor_scene_pos = None
        if anchor_view_pos is not None:
            anchor_scene_pos = self.mapToScene(anchor_view_pos.toPoint())
        self.zoom_to(self._zoom_factor * step)
        if anchor_scene_pos is not None and anchor_view_pos is not None:
            current_anchor_view = QPointF(self.mapFromScene(anchor_scene_pos))
            self._pan_by_view_delta(anchor_view_pos - current_anchor_view)

    def _clamp_zoom_step(self, factor: float) -> float | None:
        if factor <= 0:
            return None
        return max(self._MIN_TOUCH_PINCH_STEP, min(factor, self._MAX_TOUCH_PINCH_STEP))

    # ── Keyboard (Space for pan) ─────────────────────────────────────

    def _focused_item_is_active_text_editor(self) -> bool:
        focus_item = self._scene.focusItem()
        if isinstance(focus_item, TextBoxItem):
            return focus_item.is_editing()
        if isinstance(focus_item, PageHeaderItem):
            return focus_item.is_editing()
        return False

    def keyPressEvent(self, event: QKeyEvent | None) -> None:
        if event is None:
            return
        if self._focused_item_is_active_text_editor():
            if self._space_held:
                self._space_held = False
                self._apply_tool_cursor()
            super().keyPressEvent(event)
            return
        if event.key() == Qt.Key.Key_Escape and not event.isAutoRepeat():
            self._scene.finalize_active_text_item(clear_selection=True)
            event.accept()
            return
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_held = True
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self._scene.set_ruler_handle_state(hovered=False, active=False)
            self._hovering_ruler_handle = False
            event.accept()
            return

        if event.key() in (
            Qt.Key.Key_Up,
            Qt.Key.Key_Down,
            Qt.Key.Key_Left,
            Qt.Key.Key_Right,
        ):
            selected = self._scene.selectedItems()
            if selected:
                dx = 0.0
                dy = 0.0
                step = (
                    10.0
                    if event.modifiers() & Qt.KeyboardModifier.ShiftModifier
                    else 1.0
                )
                if event.key() == Qt.Key.Key_Up:
                    dy = -step
                elif event.key() == Qt.Key.Key_Down:
                    dy = step
                elif event.key() == Qt.Key.Key_Left:
                    dx = -step
                elif event.key() == Qt.Key.Key_Right:
                    dx = step

                moved_any = False
                for item in selected:
                    if isinstance(item, StrokeItem):
                        item.replace_points(
                            [QPointF(p.x + dx, p.y + dy) for p in item.stroke.points]
                        )
                        moved_any = True
                    elif isinstance(item, TextBoxItem):
                        item.setPos(item.pos() + QPointF(dx, dy))
                        item.sync_to_model()
                        moved_any = True
                    elif isinstance(item, MediaGraphicsItem):
                        item.setPos(item.pos() + QPointF(dx, dy))
                        item.sync_to_model()
                        moved_any = True

                if moved_any:
                    self._scene.clamp_selection_items_to_page_bounds(selected)
                    if isinstance(self._tool, SelectTool):
                        self._tool._sync_overlay()
                event.accept()
                return

        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent | None) -> None:
        if event is None:
            return
        if self._focused_item_is_active_text_editor():
            if self._space_held and event.key() == Qt.Key.Key_Space:
                self._space_held = False
                self._apply_tool_cursor()
            super().keyReleaseEvent(event)
            return
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_held = False
            self._apply_tool_cursor()
            self._update_ruler_handle_hover(None)
            event.accept()
        else:
            super().keyReleaseEvent(event)

    def leaveEvent(self, event) -> None:
        self._scene.set_ruler_handle_state(hovered=False)
        self._hovering_ruler_handle = False
        if (
            not self._is_panning
            and not self._dragging_ruler_center
            and not self._space_held
        ):
            self._apply_tool_cursor()
        super().leaveEvent(event)
