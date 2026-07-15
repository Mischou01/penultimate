import math
import random
import re
from typing import Dict, List, Optional

from PyQt6.QtCore import Qt, QTimer, QPointF, pyqtSignal, QRectF, QLineF, QEvent
from PyQt6.QtGui import (
    QPen, QBrush, QColor, QPainter, QFont, QPainterPath,
    QNativeGestureEvent
)
from PyQt6.QtWidgets import (
    QWidget, QGraphicsView, QGraphicsScene, QGraphicsItem,
    QGraphicsLineItem, QVBoxLayout, QCheckBox, QLabel, QHBoxLayout,
    QPushButton, QGraphicsSceneMouseEvent
)

from src.model.notebook import Notebook

# Physics — tuned for a calm, gentle simulation (DAMPING is the velocity
# retention factor: lower = more energy lost per frame = settles sooner/softer).
REPULSION_CONSTANT = 7000
ATTRACTION_CONSTANT = 0.035
SPRING_LENGTH = 120
GRAVITY = 0.05
DAMPING = 0.30
MAX_SPEED = 7
TIME_STEP_MS = 16

# Zoom
ZOOM_MIN = 0.08
ZOOM_MAX = 6.0
ZOOM_STEP = 1.12

# Node geometry
_NODE_SIZES: Dict[str, int] = {"section": 50, "page": 40, "tag": 44}
_CORNER_RATIO = 0.38  # corner radius as fraction of size

# Accent colors — legible on both dark and light backgrounds
_ACCENTS: Dict[str, QColor] = {
    "section": QColor("#E0A33A"),
    "page":    QColor("#4FA3A0"),
    "tag":     QColor("#B06AB3"),
}


class GraphNode(QGraphicsItem):
    """Squircle node with first-letter initial and a name label below."""

    def __init__(self, uid: str, text: str, node_type: str):
        super().__init__()
        self.uid = uid
        self.text = text
        self.node_type = node_type

        self.velocity = QPointF(0, 0)
        self.force = QPointF(0, 0)
        self.is_dragging = False
        self._hovered = False
        self._dark = True

        self._size = _NODE_SIZES.get(node_type, 40)
        self._corner = self._size * _CORNER_RATIO
        self._accent = _ACCENTS.get(node_type, QColor("#4FA3A0"))
        self._label_color = QColor("#c3c0b6")

        self.setFlags(
            QGraphicsItem.GraphicsItemFlag.ItemIsMovable |
            QGraphicsItem.GraphicsItemFlag.ItemSendsScenePositionChanges |
            QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
        )
        self.setAcceptHoverEvents(True)
        self.setToolTip(f"{node_type.capitalize()}: {text}")

    def boundingRect(self) -> QRectF:
        s = self._size
        return QRectF(-s / 2 - 3, -s / 2 - 3, s + 6, s + 28)

    def paint(self, painter: QPainter, option, widget):
        s = self._size
        r = self._corner
        shape_rect = QRectF(-s / 2, -s / 2, s, s)

        # Soft drop shadow
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 40 if self._dark else 20))
        shadow = QPainterPath()
        shadow.addRoundedRect(shape_rect.adjusted(2, 3, 2, 3), r, r)
        painter.drawPath(shadow)

        # Squircle body
        fill = self._accent.lighter(125) if self._hovered else self._accent
        border = fill.lighter(145) if self._dark else fill.darker(118)
        painter.setBrush(QBrush(fill))
        painter.setPen(QPen(border, 1.5))
        body = QPainterPath()
        body.addRoundedRect(shape_rect, r, r)
        painter.drawPath(body)

        # Initial letter
        painter.setPen(QColor(255, 255, 255, 220))
        letter_size = max(self._size // 3, 11)
        painter.setFont(QFont("Segoe UI", letter_size, QFont.Weight.Bold))
        initial = self.text[0].upper() if self.text else "?"
        painter.drawText(shape_rect, Qt.AlignmentFlag.AlignCenter, initial)

        # Name label below the shape
        display = self.text if len(self.text) <= 14 else self.text[:12] + ".."
        painter.setPen(self._label_color)
        painter.setFont(QFont("Segoe UI", 8))
        label_rect = QRectF(-s / 2 - 10, s / 2 + 3, s + 20, 18)
        painter.drawText(
            label_rect,
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
            display,
        )

    def update_theme(self, dark: bool):
        self._dark = dark
        self._label_color = QColor("#c3c0b6") if dark else QColor("#5c5a52")
        self.update()

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            scene = self.scene()
            if scene and hasattr(scene, "update_edges"):
                scene.update_edges(self)
        return super().itemChange(change, value)

    def hoverEnterEvent(self, event):
        self._hovered = True
        self.update()
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self._hovered = False
        self.update()
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event: QGraphicsSceneMouseEvent):
        self.is_dragging = True
        scene = self.scene()
        if scene and hasattr(scene, "_reheat"):
            scene._reheat()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QGraphicsSceneMouseEvent):
        self.is_dragging = False
        self.velocity = QPointF(0, 0)
        scene = self.scene()
        if scene and hasattr(scene, "_reheat"):
            scene._reheat()
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QGraphicsSceneMouseEvent):
        scene = self.scene()
        if scene is None:
            return
        if self.node_type == "page":
            section_uid = self.data(0)
            if section_uid and hasattr(scene, "node_double_clicked"):
                scene.node_double_clicked.emit(section_uid, self.uid)
        elif self.node_type == "tag":
            if hasattr(scene, "tag_double_clicked"):
                scene.tag_double_clicked.emit(self.text)
        super().mouseDoubleClickEvent(event)


class GraphEdge(QGraphicsLineItem):
    """Connection between two nodes, theme-aware."""

    def __init__(self, source: GraphNode, target: GraphNode, edge_type: str = "hierarchy"):
        super().__init__()
        self.source = source
        self.target = target
        self.edge_type = edge_type
        self._dark = True
        self.setZValue(-1)
        self._apply_pen()
        self.update_position()

    def _apply_pen(self):
        dark_colors = {
            "hierarchy": QColor(120, 150, 200, 70),
            "tag-link":  QColor(168, 85, 247, 90),
            "wikilink":  QColor(59, 130, 246, 90),
        }
        light_colors = {
            "hierarchy": QColor(80, 100, 140, 110),
            "tag-link":  QColor(147, 51, 234, 120),
            "wikilink":  QColor(37, 99, 235, 120),
        }
        styles = {
            "hierarchy": Qt.PenStyle.SolidLine,
            "tag-link":  Qt.PenStyle.DotLine,
            "wikilink":  Qt.PenStyle.DashLine,
        }
        colors = dark_colors if self._dark else light_colors
        color = colors.get(self.edge_type, colors["hierarchy"])
        style = styles.get(self.edge_type, Qt.PenStyle.SolidLine)
        self.setPen(QPen(color, 1.5, style))

    def update_theme(self, dark: bool):
        self._dark = dark
        self._apply_pen()

    def update_position(self):
        self.setLine(QLineF(self.source.scenePos(), self.target.scenePos()))


class GraphScene(QGraphicsScene):
    node_double_clicked = pyqtSignal(str, str)
    tag_double_clicked = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.nodes: List[GraphNode] = []
        self.edges: List[GraphEdge] = []
        self._dark = True
        self._bg = QColor("#1f1e1d")
        self._physics_enabled = True

        self.timer = QTimer()
        self.timer.timeout.connect(self.step_physics)
        self.timer.start(TIME_STEP_MS)

        self.setSceneRect(-2000, -2000, 4000, 4000)

    def drawBackground(self, painter: QPainter, rect: QRectF):
        painter.fillRect(rect, self._bg)

        base = 255 if self._dark else 0
        alpha = 10 if self._dark else 18
        painter.setPen(QPen(QColor(base, base, base, alpha), 1))

        left = int(rect.left()) - (int(rect.left()) % 100)
        top = int(rect.top()) - (int(rect.top()) % 100)
        for x in range(left, int(rect.right()), 100):
            painter.drawLine(x, int(rect.top()), x, int(rect.bottom()))
        for y in range(top, int(rect.bottom()), 100):
            painter.drawLine(int(rect.left()), y, int(rect.right()), y)

    def update_theme(self, dark: bool, bg: QColor):
        self._dark = dark
        self._bg = bg
        for node in self.nodes:
            node.update_theme(dark)
        for edge in self.edges:
            edge.update_theme(dark)
        self.update()

    def add_node(self, node: GraphNode):
        self.addItem(node)
        self.nodes.append(node)

    def add_edge(self, edge: GraphEdge):
        self.addItem(edge)
        self.edges.append(edge)

    def update_edges(self, node: GraphNode):
        for edge in self.edges:
            if edge.source is node or edge.target is node:
                edge.update_position()

    def _reheat(self):
        if self._physics_enabled and not self.timer.isActive():
            self.timer.start(TIME_STEP_MS)

    def step_physics(self):
        moving = [n for n in self.nodes if not n.is_dragging]

        # Repulsion between all node pairs
        for node in moving:
            fx = fy = 0.0
            pos = node.scenePos()
            for other in self.nodes:
                if other is node:
                    continue
                delta = pos - other.scenePos()
                dist = math.sqrt(delta.x() ** 2 + delta.y() ** 2) or 1.0
                mag = REPULSION_CONSTANT / dist
                fx += (delta.x() / dist) * mag
                fy += (delta.y() / dist) * mag
            # Gravity toward center
            fx -= pos.x() * GRAVITY
            fy -= pos.y() * GRAVITY
            node.force = QPointF(fx, fy)

        # Spring forces along edges
        for edge in self.edges:
            if not edge.isVisible():
                continue
            s, t = edge.source, edge.target
            delta = t.scenePos() - s.scenePos()
            dist = math.sqrt(delta.x() ** 2 + delta.y() ** 2)
            if dist == 0:
                continue
            disp = (dist - SPRING_LENGTH) * ATTRACTION_CONSTANT
            fx = (delta.x() / dist) * disp
            fy = (delta.y() / dist) * disp
            if not s.is_dragging:
                s.force += QPointF(fx, fy)
            if not t.is_dragging:
                t.force -= QPointF(fx, fy)

        # Integrate velocities and positions
        all_still = True
        for node in moving:
            node.velocity = (node.velocity + node.force) * DAMPING
            speed = math.sqrt(node.velocity.x() ** 2 + node.velocity.y() ** 2)
            if speed > MAX_SPEED:
                node.velocity *= MAX_SPEED / speed
                all_still = False
            elif speed < 0.05:
                node.velocity = QPointF(0, 0)
            else:
                all_still = False
            node.setPos(node.scenePos() + node.velocity)
            self.update_edges(node)

        if all_still and self._physics_enabled:
            self.timer.stop()


class ZoomableGraphicsView(QGraphicsView):
    def __init__(self, scene, parent=None):
        super().__init__(scene, parent)
        self._zoom_factor = 1.0
        self.grabGesture(Qt.GestureType.PinchGesture)

    def zoom_to(self, factor: float):
        factor = max(ZOOM_MIN, min(factor, ZOOM_MAX))
        self.scale(factor / self._zoom_factor, factor / self._zoom_factor)
        self._zoom_factor = factor

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        factor = ZOOM_STEP if delta > 0 else 1 / ZOOM_STEP
        self.zoom_to(self._zoom_factor * factor)
        event.accept()

    def event(self, event: QEvent | None) -> bool:
        if event is None:
            return False
        try:
            if event.type() == QEvent.Type.Gesture:
                getter = getattr(event, "gesture", None)
                gesture = getter(Qt.GestureType.PinchGesture) if callable(getter) else None
                if gesture is not None:
                    sf_getter = getattr(gesture, "scaleFactor", None)
                    if callable(sf_getter):
                        sf = sf_getter()
                        if isinstance(sf, int | float):
                            self._apply_zoom(float(sf))
                            event.accept()
                            return True
        except RecursionError:
            pass
        if isinstance(event, QNativeGestureEvent):
            if event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture:
                self._apply_zoom(1.0 + event.value())
                event.accept()
                return True
        return super().event(event)

    def _apply_zoom(self, factor: float):
        if factor > 0:
            self.zoom_to(self._zoom_factor * factor)


class GraphWindow(QWidget):
    request_navigation = pyqtSignal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Notebook Graph View")
        self.resize(900, 700)
        self._dark = True
        self._palette: dict = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        # Header row
        header = QWidget()
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)

        self.lbl_title = QLabel("Graph View")
        self.lbl_title.setStyleSheet("font-size: 16px; font-weight: 600;")
        header_layout.addWidget(self.lbl_title)
        header_layout.addStretch()

        self.chk_hierarchy = QCheckBox("Hierarchy")
        self.chk_hierarchy.setChecked(True)
        self.chk_hierarchy.setToolTip("Show sections and page-to-section connections")
        self.chk_hierarchy.stateChanged.connect(self.toggle_hierarchy)
        header_layout.addWidget(self.chk_hierarchy)

        self.chk_physics = QCheckBox("Stable Layout")
        self.chk_physics.setChecked(True)
        self.chk_physics.setToolTip("Enable/Disable physics simulation")
        self.chk_physics.stateChanged.connect(self.toggle_physics)
        header_layout.addWidget(self.chk_physics)

        self.btn_recenter = QPushButton("Recenter")
        self.btn_recenter.setFixedWidth(80)
        self.btn_recenter.clicked.connect(self.recenter_graph)
        header_layout.addWidget(self.btn_recenter)

        self.btn_refresh = QPushButton("Refresh")
        self.btn_refresh.setFixedWidth(80)
        self.btn_refresh.clicked.connect(self.refresh_graph)
        header_layout.addWidget(self.btn_refresh)

        layout.addWidget(header)

        self.lbl_help = QLabel(
            "Scroll to zoom  •  Click+drag to pan  •  Drag nodes to rearrange  •  "
            "Double-click page to open\n"
            "[[Link]] connects pages  •  #tag creates tag nodes"
        )
        self.lbl_help.setStyleSheet("font-size: 11px; margin-bottom: 4px;")
        layout.addWidget(self.lbl_help)

        self.view_container = QWidget()
        container_layout = QVBoxLayout(self.view_container)
        container_layout.setContentsMargins(0, 0, 0, 0)

        self.scene = GraphScene()
        self.scene.node_double_clicked.connect(self.request_navigation)
        self.scene.tag_double_clicked.connect(
            lambda tag: self.request_navigation.emit("tag", tag)
        )

        self.view = ZoomableGraphicsView(self.scene)
        self.view.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.view.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.view.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.view.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        container_layout.addWidget(self.view)
        layout.addWidget(self.view_container, stretch=1)

        self.node_map: Dict[str, GraphNode] = {}
        self.section_nodes: List[GraphNode] = []
        self.hierarchy_edges: List[GraphEdge] = []
        self._notebook: Optional[Notebook] = None

        self._apply_stylesheet()

    # ── Theme ──────────────────────────────────────────────────────────

    def set_theme(self, dark: bool, palette: dict):
        self._dark = dark
        self._palette = palette
        bg = QColor(palette.get("window", "#1f1e1d" if dark else "#ece9df"))
        self.scene.update_theme(dark, bg)
        self._apply_stylesheet()

    def _apply_stylesheet(self):
        dark = self._dark
        p = self._palette
        window_bg = p.get("window", "#1f1e1d" if dark else "#ece9df")
        text      = p.get("text",         "#e8e5dc" if dark else "#3d3929")
        control   = p.get("control",      "#30302e" if dark else "#fdfcf8")
        border    = p.get("group_border", "#3e3e38" if dark else "#dad9d4")
        hover     = p.get("hover",        "#383836" if dark else "#eae6db")
        muted     = p.get("muted_text",   "#b7b5a9" if dark else "#83827d")

        self.setStyleSheet(f"""
            QWidget {{
                background-color: {window_bg};
                color: {text};
                font-family: 'Segoe UI', sans-serif;
            }}
            QCheckBox {{ spacing: 8px; font-size: 13px; }}
            QCheckBox::indicator {{ width: 16px; height: 16px; }}
            QPushButton {{
                background-color: {control};
                color: {text};
                border: 1px solid {border};
                border-radius: 4px;
                padding: 4px 8px;
            }}
            QPushButton:hover {{ background-color: {hover}; }}
        """)
        self.lbl_title.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {text};")
        self.lbl_help.setStyleSheet(f"color: {muted}; font-size: 11px; margin-bottom: 4px;")
        self.view_container.setStyleSheet(
            f"background-color: {window_bg}; border: 1px solid {border}; border-radius: 6px;"
        )

    # ── Graph building ─────────────────────────────────────────────────

    def build_graph(self, notebook: Notebook):
        self._notebook = notebook
        self.scene.clear()
        self.scene.nodes.clear()
        self.scene.edges.clear()
        self.node_map.clear()
        self.section_nodes.clear()
        self.hierarchy_edges.clear()
        self.scene._reheat()

        # Skip storage-only sections (e.g. daily notes) — kept out of the sidebar
        # and likewise out of the graph.
        sections = [s for s in notebook.sections if not getattr(s, "hidden", False)]

        for section in sections:
            node = GraphNode(section.uid, section.title, "section")
            node.update_theme(self._dark)
            node.setPos(random.uniform(-200, 200), random.uniform(-200, 200))
            self.scene.add_node(node)
            self.node_map[section.uid] = node
            self.section_nodes.append(node)

        page_title_map: Dict[str, str] = {}

        for section in sections:
            section_node = self.node_map[section.uid]
            for page in section.pages:
                node = GraphNode(page.uid, page.title, "page")
                node.update_theme(self._dark)
                sx, sy = section_node.scenePos().x(), section_node.scenePos().y()
                node.setPos(sx + random.uniform(-60, 60), sy + random.uniform(-60, 60))
                self.scene.add_node(node)
                self.node_map[page.uid] = node
                page_title_map[page.title] = page.uid
                node.setData(0, section.uid)

                edge = GraphEdge(section_node, node, "hierarchy")
                edge.update_theme(self._dark)
                self.scene.add_edge(edge)
                self.hierarchy_edges.append(edge)

        link_pattern = re.compile(r"\[\[(.*?)\]\]")
        tag_pattern = re.compile(r"#(\w+)")
        tag_nodes: Dict[str, GraphNode] = {}

        for section in sections:
            for page in section.pages:
                source_node = self.node_map.get(page.uid)
                if not source_node:
                    continue

                page_links: set = set()
                page_tags: set = set(getattr(page, "tags", []))

                for tb in page.text_boxes:
                    content = re.sub(r"<[^>]+>", "", tb.html or "")
                    page_links.update(link_pattern.findall(content))
                    page_tags.update(tag_pattern.findall(content))

                for target_title in page_links:
                    target_uid = page_title_map.get(target_title)
                    if (
                        target_uid
                        and target_uid in self.node_map
                        and self.node_map[target_uid] is not source_node
                    ):
                        edge = GraphEdge(source_node, self.node_map[target_uid], "wikilink")
                        edge.update_theme(self._dark)
                        self.scene.add_edge(edge)

                for tag_name in page_tags:
                    if not tag_name:
                        continue
                    tag_node = tag_nodes.get(tag_name)
                    if not tag_node:
                        tag_node = GraphNode(f"tag:{tag_name}", tag_name, "tag")
                        tag_node.update_theme(self._dark)
                        tag_node.setPos(random.uniform(-400, 400), random.uniform(-400, 400))
                        self.scene.add_node(tag_node)
                        tag_nodes[tag_name] = tag_node
                    edge = GraphEdge(source_node, tag_node, "tag-link")
                    edge.update_theme(self._dark)
                    self.scene.add_edge(edge)

        if self.chk_physics.isChecked():
            self.scene.timer.start(TIME_STEP_MS)

    # ── Controls ───────────────────────────────────────────────────────

    def toggle_hierarchy(self, state: int):
        visible = state != 0
        for node in self.section_nodes:
            node.setVisible(visible)
        for edge in self.hierarchy_edges:
            edge.setVisible(visible)

    def toggle_physics(self, state: int):
        self.scene._physics_enabled = state != 0
        if state == 0:
            self.scene.timer.stop()
        else:
            self.scene._reheat()

    def refresh_graph(self):
        if self._notebook:
            self.build_graph(self._notebook)

    def recenter_graph(self):
        if not self.scene.nodes:
            return
        avg_x = sum(n.scenePos().x() for n in self.scene.nodes) / len(self.scene.nodes)
        avg_y = sum(n.scenePos().y() for n in self.scene.nodes) / len(self.scene.nodes)
        for node in self.scene.nodes:
            node.setPos(node.scenePos() - QPointF(avg_x, avg_y))
        self.view.centerOn(QPointF(0, 0))
        self.view.zoom_to(1.0)

    def mouseDoubleClickEvent(self, event):
        super().mouseDoubleClickEvent(event)

    # ── Lifecycle ──────────────────────────────────────────────────────

    def showEvent(self, event):
        # Resume continuous physics whenever the (cached) window is shown.
        if self.scene._physics_enabled:
            self.scene._reheat()
        super().showEvent(event)

    def hideEvent(self, event):
        # Idle the simulation while hidden so it doesn't burn CPU in the background.
        self.scene.timer.stop()
        super().hideEvent(event)
