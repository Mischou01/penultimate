import sys

with open("src/core/tools.py", "r") as f:
    content = f.read()

# 1. SelectionOverlayItem init
old_init = """        self._base_angle = 0.0
        self._current_angle = 0.0
        self._interacting = False"""
new_init = """        self._base_angle = 0.0
        self._current_angle = 0.0
        self._interacting = False
        self._group_base_angle = 0.0
        self._local_pivot = QPointF()"""
content = content.replace(old_init, new_init)

# 2. _rebuild_geometry
old_rebuild = """    def _rebuild_geometry(self) -> None:
        self.prepareGeometryChange()
        if not self._targets:
            self._bounds = QRectF()
            self._handles = {}
            self._rotation_handle = QRectF()
            self._delete_button = QRectF()
            self.setPath(QPainterPath())
            return
        bounds = self._targets[0].sceneBoundingRect()
        for target in self._targets[1:]:
            bounds = bounds.united(target.sceneBoundingRect())
        self._bounds = bounds"""
new_rebuild = """    def _rebuild_geometry(self) -> None:
        self.prepareGeometryChange()
        if not self._targets:
            self.setPos(0, 0)
            self.setRotation(0)
            self.setTransformOriginPoint(0, 0)
            self._bounds = QRectF()
            self._handles = {}
            self._rotation_handle = QRectF()
            self._delete_button = QRectF()
            self.setPath(QPainterPath())
            return

        if len(self._targets) == 1 and isinstance(self._targets[0], (TextBoxItem, MediaGraphicsItem)):
            target = self._targets[0]
            self.setPos(target.pos())
            self.setTransformOriginPoint(target.transformOriginPoint())
            self.setRotation(target.rotation())
            bounds = target.boundingRect()
        else:
            self.setPos(0, 0)
            self.setRotation(0)
            self.setTransformOriginPoint(0, 0)
            bounds = self._targets[0].sceneBoundingRect()
            for target in self._targets[1:]:
                bounds = bounds.united(target.sceneBoundingRect())

        self._bounds = bounds"""
content = content.replace(old_rebuild, new_rebuild)

# 3. start_interaction
old_start = """    def start_interaction(self, pos: QPointF) -> bool:
        self._mode = None
        if self._delete_button.contains(pos):"""
new_start = """    def start_interaction(self, scene_pos: QPointF) -> bool:
        pos = self.mapFromScene(scene_pos)
        self._mode = None
        if self._delete_button.contains(pos):"""
content = content.replace(old_start, new_start)

old_start2 = """        self._start_pos = pos
        self._start_bounds = QRectF(self._bounds)

        # Set pivot to the opposite handle for directional resizing
        if self._mode == "nw":
            self._pivot = self._start_bounds.bottomRight()
        elif self._mode == "n":
            self._pivot = QPointF(
                self._start_bounds.center().x(), self._start_bounds.bottom()
            )
        elif self._mode == "ne":
            self._pivot = self._start_bounds.bottomLeft()
        elif self._mode == "e":
            self._pivot = QPointF(
                self._start_bounds.left(), self._start_bounds.center().y()
            )
        elif self._mode == "se":
            self._pivot = self._start_bounds.topLeft()
        elif self._mode == "s":
            self._pivot = QPointF(
                self._start_bounds.center().x(), self._start_bounds.top()
            )
        elif self._mode == "sw":
            self._pivot = self._start_bounds.topRight()
        elif self._mode == "w":
            self._pivot = QPointF(
                self._start_bounds.right(), self._start_bounds.center().y()
            )
        elif self._mode == "rotate":
            self._pivot = self._start_bounds.center()
        else:
            self._pivot = self._start_bounds.center()

        self._start_data = [
            (item, self._snapshot_points(item)) for item in self._targets
        ]
        self._base_angle = math.atan2(
            pos.y() - self._pivot.y(), pos.x() - self._pivot.x()
        )"""
new_start2 = """        self._start_pos = scene_pos
        self._start_bounds = QRectF(self._bounds)

        # Set pivot to the opposite handle for directional resizing
        if self._mode == "nw":
            self._local_pivot = self._start_bounds.bottomRight()
        elif self._mode == "n":
            self._local_pivot = QPointF(self._start_bounds.center().x(), self._start_bounds.bottom())
        elif self._mode == "ne":
            self._local_pivot = self._start_bounds.bottomLeft()
        elif self._mode == "e":
            self._local_pivot = QPointF(self._start_bounds.left(), self._start_bounds.center().y())
        elif self._mode == "se":
            self._local_pivot = self._start_bounds.topLeft()
        elif self._mode == "s":
            self._local_pivot = QPointF(self._start_bounds.center().x(), self._start_bounds.top())
        elif self._mode == "sw":
            self._local_pivot = self._start_bounds.topRight()
        elif self._mode == "w":
            self._local_pivot = QPointF(self._start_bounds.right(), self._start_bounds.center().y())
        elif self._mode == "rotate":
            self._local_pivot = self._start_bounds.center()
        else:
            self._local_pivot = self._start_bounds.center()

        self._pivot = self.mapToScene(self._local_pivot)

        self._group_base_angle = 0.0
        if len(self._targets) == 1:
            if isinstance(self._targets[0], (TextBoxItem, MediaGraphicsItem)):
                self._group_base_angle = self._targets[0].rotation()

        self._start_data = [
            (item, self._snapshot_points(item)) for item in self._targets
        ]
        self._base_angle = math.atan2(
            scene_pos.y() - self._pivot.y(), scene_pos.x() - self._pivot.x()
        )"""
content = content.replace(old_start2, new_start2)

# 4. update_interaction
old_update = """    def update_interaction(self, pos: QPointF) -> None:
        if not self._interacting or self._mode is None:
            return
        if self._mode == "move":"""
new_update = """    def update_interaction(self, pos: QPointF) -> None:
        if not self._interacting or self._mode is None:
            return
        local_pos = self.mapFromScene(pos)
        if self._mode == "move":"""
content = content.replace(old_update, new_update)

old_update2 = """        if self._mode == "rotate":
            angle = math.atan2(pos.y() - self._pivot.y(), pos.x() - self._pivot.x())
            self._current_angle = angle - self._base_angle

            base_rot = 0.0
            if len(self._start_data) == 1:
                item, data = self._start_data[0]
                if isinstance(data, dict) and "rotation" in data:
                    base_rot = data["rotation"]

            current_total_deg = base_rot + math.degrees(self._current_angle)
            snapped_deg = round(current_total_deg / 90.0) * 90.0
            if abs(current_total_deg - snapped_deg) < 5.0:
                self._current_angle = math.radians(snapped_deg - base_rot)

            self._apply_transform()
            return

        sx, sy = self._scale_factors(pos)
        self._apply_transform(scale_x=sx, scale_y=sy)"""
new_update2 = """        if self._mode == "rotate":
            angle = math.atan2(pos.y() - self._pivot.y(), pos.x() - self._pivot.x())
            self._current_angle = angle - self._base_angle

            base_rot = self._group_base_angle
            current_total_deg = base_rot + math.degrees(self._current_angle)
            snapped_deg = round(current_total_deg / 90.0) * 90.0
            if abs(current_total_deg - snapped_deg) < 3.0:
                self._draw_angle_guide = snapped_deg
            else:
                self._draw_angle_guide = None

            self._apply_transform()
            return

        sx, sy = self._scale_factors(local_pos)
        self._apply_transform(scale_x=sx, scale_y=sy)"""
content = content.replace(old_update2, new_update2)

# 5. end_interaction
old_end = """    def end_interaction(self) -> None:
        self._clamp_targets_to_scene_bounds()
        self._mode = None
        self._start_data = []
        self._interacting = False
        self._rebuild_geometry()"""
new_end = """    def end_interaction(self) -> None:
        self._clamp_targets_to_scene_bounds()
        self._mode = None
        self._start_data = []
        self._interacting = False
        self._draw_angle_guide = None
        self._rebuild_geometry()"""
content = content.replace(old_end, new_end)

# 6. _scale_factors
old_scale = """    def _scale_factors(self, pos: QPointF) -> tuple[float, float]:
        start = self._start_bounds
        px, py = self._pivot.x(), self._pivot.y()
        sx = 1.0
        sy = 1.0
        if "e" in (self._mode or ""):
            denom = start.right() - px
            if abs(denom) > 1e-6:
                sx = (pos.x() - px) / denom
        elif "w" in (self._mode or ""):
            denom = start.left() - px
            if abs(denom) > 1e-6:
                sx = (pos.x() - px) / denom

        if "s" in (self._mode or ""):
            denom = start.bottom() - py
            if abs(denom) > 1e-6:
                sy = (pos.y() - py) / denom
        elif "n" in (self._mode or ""):
            denom = start.top() - py
            if abs(denom) > 1e-6:
                sy = (pos.y() - py) / denom"""
new_scale = """    def _scale_factors(self, local_pos: QPointF) -> tuple[float, float]:
        start = self._start_bounds
        px, py = self._local_pivot.x(), self._local_pivot.y()
        sx = 1.0
        sy = 1.0
        if "e" in (self._mode or ""):
            denom = start.right() - px
            if abs(denom) > 1e-6:
                sx = (local_pos.x() - px) / denom
        elif "w" in (self._mode or ""):
            denom = start.left() - px
            if abs(denom) > 1e-6:
                sx = (local_pos.x() - px) / denom

        if "s" in (self._mode or ""):
            denom = start.bottom() - py
            if abs(denom) > 1e-6:
                sy = (local_pos.y() - py) / denom
        elif "n" in (self._mode or ""):
            denom = start.top() - py
            if abs(denom) > 1e-6:
                sy = (local_pos.y() - py) / denom"""
content = content.replace(old_scale, new_scale)

# 7. _apply_transform
old_apply = """    def _apply_transform(self, scale_x: float = 1.0, scale_y: float = 1.0) -> None:
        c = math.cos(self._current_angle)
        s = math.sin(self._current_angle)

        for item, data in self._start_data:
            if isinstance(item, StrokeItem):
                if not isinstance(data, list):
                    continue
                points: list[QPointF] = []
                for point in data:
                    dx = (point.x() - self._pivot.x()) * scale_x
                    dy = (point.y() - self._pivot.y()) * scale_y
                    x = self._pivot.x() + (dx * c - dy * s)
                    y = self._pivot.y() + (dx * s + dy * c)
                    points.append(QPointF(x, y))
                item.replace_points(points)
            elif isinstance(item, TextBoxItem):
                if not isinstance(data, dict):
                    continue
                orig_rad = math.radians(data["rotation"])
                orig_cos = math.cos(orig_rad)
                orig_sin = math.sin(orig_rad)
                cx_loc = data["width"] / 2.0
                cy_loc = data["height"] / 2.0
                orig_cx = data["x"] + cx_loc * orig_cos - cy_loc * orig_sin
                orig_cy = data["y"] + cx_loc * orig_sin + cy_loc * orig_cos

                dx = (orig_cx - self._pivot.x()) * scale_x
                dy = (orig_cy - self._pivot.y()) * scale_y
                new_cx = self._pivot.x() + (dx * c - dy * s)
                new_cy = self._pivot.y() + (dx * s + dy * c)

                new_width = max(40.0, data["width"] * scale_x)
                new_height = item.text_box.height  # height is content-driven for text
                item.setTextWidth(new_width)

                new_angle_deg = data["rotation"] + math.degrees(self._current_angle)
                new_rad = math.radians(new_angle_deg)
                new_cos = math.cos(new_rad)
                new_sin = math.sin(new_rad)

                new_cx_loc = new_width / 2.0
                new_cy_loc = new_height / 2.0

                new_pos_x = new_cx - (new_cx_loc * new_cos - new_cy_loc * new_sin)
                new_pos_y = new_cy - (new_cx_loc * new_sin + new_cy_loc * new_cos)

                item.setPos(new_pos_x, new_pos_y)
                item.setRotation(new_angle_deg)
                item.sync_to_model()

            elif isinstance(item, MediaGraphicsItem):
                if not isinstance(data, dict):
                    continue
                orig_rad = math.radians(data["rotation"])
                orig_cos = math.cos(orig_rad)
                orig_sin = math.sin(orig_rad)
                cx_loc = data["width"] / 2.0
                cy_loc = data["height"] / 2.0
                orig_cx = data["x"] + cx_loc * orig_cos - cy_loc * orig_sin
                orig_cy = data["y"] + cx_loc * orig_sin + cy_loc * orig_cos

                dx = (orig_cx - self._pivot.x()) * scale_x
                dy = (orig_cy - self._pivot.y()) * scale_y
                new_cx = self._pivot.x() + (dx * c - dy * s)
                new_cy = self._pivot.y() + (dx * s + dy * c)

                new_width = max(40.0, data["width"] * scale_x)
                new_height = max(40.0, data["height"] * scale_y)
                item.media_item.width = new_width
                item.media_item.height = new_height

                new_angle_deg = data["rotation"] + math.degrees(self._current_angle)
                new_rad = math.radians(new_angle_deg)
                new_cos = math.cos(new_rad)
                new_sin = math.sin(new_rad)

                new_cx_loc = new_width / 2.0
                new_cy_loc = new_height / 2.0

                new_pos_x = new_cx - (new_cx_loc * new_cos - new_cy_loc * new_sin)
                new_pos_y = new_cy - (new_cx_loc * new_sin + new_cy_loc * new_cos)

                item.setPos(new_pos_x, new_pos_y)
                item.setRotation(new_angle_deg)
                item.sync_to_model()

        self._clamp_targets_to_scene_bounds()
        self._rebuild_geometry()"""
new_apply = """    def _apply_transform(self, scale_x: float = 1.0, scale_y: float = 1.0) -> None:
        group_rad = math.radians(self._group_base_angle)
        gc = math.cos(group_rad)
        gs = math.sin(group_rad)
        total_angle = group_rad + self._current_angle
        tc = math.cos(total_angle)
        ts = math.sin(total_angle)

        for item, data in self._start_data:
            if isinstance(item, StrokeItem):
                if not isinstance(data, list):
                    continue
                points: list[QPointF] = []
                for point in data:
                    dx = point.x() - self._pivot.x()
                    dy = point.y() - self._pivot.y()
                    
                    local_dx = dx * gc + dy * gs
                    local_dy = -dx * gs + dy * gc
                    
                    scaled_local_dx = local_dx * scale_x
                    scaled_local_dy = local_dy * scale_y
                    
                    x = self._pivot.x() + (scaled_local_dx * tc - scaled_local_dy * ts)
                    y = self._pivot.y() + (scaled_local_dx * ts + scaled_local_dy * tc)
                    points.append(QPointF(x, y))
                item.replace_points(points)
            elif isinstance(item, TextBoxItem):
                if not isinstance(data, dict):
                    continue
                orig_rad = math.radians(data["rotation"])
                orig_cos = math.cos(orig_rad)
                orig_sin = math.sin(orig_rad)
                cx_loc = data["width"] / 2.0
                cy_loc = data["height"] / 2.0
                orig_cx = data["x"] + cx_loc * orig_cos - cy_loc * orig_sin
                orig_cy = data["y"] + cx_loc * orig_sin + cy_loc * orig_cos

                dx = orig_cx - self._pivot.x()
                dy = orig_cy - self._pivot.y()
                
                local_dx = dx * gc + dy * gs
                local_dy = -dx * gs + dy * gc
                
                scaled_local_dx = local_dx * scale_x
                scaled_local_dy = local_dy * scale_y
                
                new_cx = self._pivot.x() + (scaled_local_dx * tc - scaled_local_dy * ts)
                new_cy = self._pivot.y() + (scaled_local_dx * ts + scaled_local_dy * tc)

                new_width = max(40.0, data["width"] * scale_x)
                new_height = item.text_box.height  # height is content-driven for text
                item.setTextWidth(new_width)

                new_angle_deg = data["rotation"] + math.degrees(self._current_angle)
                new_rad = math.radians(new_angle_deg)
                new_cos = math.cos(new_rad)
                new_sin = math.sin(new_rad)

                new_cx_loc = new_width / 2.0
                new_cy_loc = new_height / 2.0

                new_pos_x = new_cx - (new_cx_loc * new_cos - new_cy_loc * new_sin)
                new_pos_y = new_cy - (new_cx_loc * new_sin + new_cy_loc * new_cos)

                item.setPos(new_pos_x, new_pos_y)
                item.setRotation(new_angle_deg)
                item.sync_to_model()

            elif isinstance(item, MediaGraphicsItem):
                if not isinstance(data, dict):
                    continue
                orig_rad = math.radians(data["rotation"])
                orig_cos = math.cos(orig_rad)
                orig_sin = math.sin(orig_rad)
                cx_loc = data["width"] / 2.0
                cy_loc = data["height"] / 2.0
                orig_cx = data["x"] + cx_loc * orig_cos - cy_loc * orig_sin
                orig_cy = data["y"] + cx_loc * orig_sin + cy_loc * orig_cos

                dx = orig_cx - self._pivot.x()
                dy = orig_cy - self._pivot.y()
                
                local_dx = dx * gc + dy * gs
                local_dy = -dx * gs + dy * gc
                
                scaled_local_dx = local_dx * scale_x
                scaled_local_dy = local_dy * scale_y
                
                new_cx = self._pivot.x() + (scaled_local_dx * tc - scaled_local_dy * ts)
                new_cy = self._pivot.y() + (scaled_local_dx * ts + scaled_local_dy * tc)

                new_width = max(40.0, data["width"] * scale_x)
                new_height = max(40.0, data["height"] * scale_y)
                item.media_item.width = new_width
                item.media_item.height = new_height

                new_angle_deg = data["rotation"] + math.degrees(self._current_angle)
                new_rad = math.radians(new_angle_deg)
                new_cos = math.cos(new_rad)
                new_sin = math.sin(new_rad)

                new_cx_loc = new_width / 2.0
                new_cy_loc = new_height / 2.0

                new_pos_x = new_cx - (new_cx_loc * new_cos - new_cy_loc * new_sin)
                new_pos_y = new_cy - (new_cx_loc * new_sin + new_cy_loc * new_cos)

                item.setPos(new_pos_x, new_pos_y)
                item.setRotation(new_angle_deg)
                item.sync_to_model()

        self._clamp_targets_to_scene_bounds()
        self._rebuild_geometry()"""
content = content.replace(old_apply, new_apply)

# 8. paint (guide lines)
old_paint_end = """        painter.drawLine(
            QPointF(self._bounds.center().x(), self._bounds.top()),
            QPointF(self._bounds.center().x(), self._bounds.top() - self._ROTATE_OFFSET),
        )"""
new_paint_end = """        painter.drawLine(
            QPointF(self._bounds.center().x(), self._bounds.top()),
            QPointF(self._bounds.center().x(), self._bounds.top() - self._ROTATE_OFFSET),
        )

        guide_angle = getattr(self, "_draw_angle_guide", None)
        if guide_angle is not None:
            painter.save()
            painter.translate(self._bounds.center())
            painter.rotate(-self.rotation())
            painter.setPen(QPen(QColor(0, 120, 215, 120), 1.5, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(-3000, 0), QPointF(3000, 0))
            painter.drawLine(QPointF(0, -3000), QPointF(0, 3000))
            painter.restore()"""
content = content.replace(old_paint_end, new_paint_end)

with open("src/core/tools.py", "w") as f:
    f.write(content)
