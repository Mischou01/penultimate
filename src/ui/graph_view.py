import math
import random
import re
from typing import Dict, List, Optional, Set

from PyQt6.QtCore import (
    Qt, QTimer, QPointF, pyqtSignal, QRectF, QLineF, QEvent
)
from PyQt6.QtGui import (
    QPen, QBrush, QColor, QPainter, QFont, QPainterPath, QGradient,
    QNativeGestureEvent
)
from PyQt6.QtWidgets import (
    QWidget, QGraphicsView, QGraphicsScene, QGraphicsEllipseItem,
    QGraphicsLineItem, QGraphicsItem, QVBoxLayout, QCheckBox,
    QGraphicsSceneMouseEvent, QLabel, QHBoxLayout
)

from src.model.notebook import Notebook
from src.model.section import Section
from src.model.page import Page
from src.model.text_box import TextBox

# Constants for physics simulation
NODE_RADIUS_PAGE = 25
NODE_RADIUS_SECTION = 35
REPULSION_CONSTANT = 20000
ATTRACTION_CONSTANT = 0.05
SPRING_LENGTH = 150
GRAVITY = 0.05
DAMPING = 0.85
TIME_STEP_MS = 16  # ~60 FPS

# Zoom constants
ZOOM_MIN = 0.1
ZOOM_MAX = 5.0
ZOOM_STEP = 1.1

class GraphNode(QGraphicsEllipseItem):
    """A node in the force-directed graph representing a Page or Section."""

    def __init__(self, uid: str, text: str, node_type: str):
        super().__init__()
        self.uid = uid
        self.text = text
        self.node_type = node_type  # "page" or "section"
        
        # Physics properties
        self.velocity = QPointF(0, 0)
        self.force = QPointF(0, 0)
        self.is_dragging = False
        self._hovered = False

        # Visual setup
        radius = NODE_RADIUS_SECTION if node_type == "section" else NODE_RADIUS_PAGE
        self.setRect(-radius, -radius, radius * 2, radius * 2)
        
        # Modern pastel colors with gradient feel
        if node_type == "section":
            self._base_color = QColor("#F4D03F")  # Gold
            self._hover_color = QColor("#F7DC6F")
        else:
            self._base_color = QColor("#5DADE2")  # Blue
            self._hover_color = QColor("#85C1E9")
            
        self.setBrush(QBrush(self._base_color))
        self.setPen(QPen(QColor("#2C3E50"), 1.5))  # Dark border
        
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsMovable | 
                      QGraphicsItem.GraphicsItemFlag.ItemSendsScenePositionChanges |
                      QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        
        # Tooltip
        self.setToolTip(f"{node_type.capitalize()}: {text}")

    def paint(self, painter: QPainter, option, widget):
        super().paint(painter, option, widget)
        
        # Draw text label centered
        painter.setPen(QColor("#2C3E50"))
        font = QFont("Segoe UI", 9 if self.node_type == "section" else 8, QFont.Weight.Medium)
        painter.setFont(font)
        rect = self.rect()
        
        # Truncate text if too long
        display_text = self.text
        if len(display_text) > 12:
            display_text = display_text[:10] + ".."
        
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, display_text)

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            # Notify scene or edges to update if needed
            if hasattr(self.scene(), "update_edges"):
                self.scene().update_edges(self)
        return super().itemChange(change, value)

    def hoverEnterEvent(self, event):
        self._hovered = True
        self.setBrush(QBrush(self._hover_color))
        self.setPen(QPen(QColor("#1A252F"), 2))
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self._hovered = False
        self.setBrush(QBrush(self._base_color))
        self.setPen(QPen(QColor("#2C3E50"), 1.5))
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event: QGraphicsSceneMouseEvent):
        self.is_dragging = True
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QGraphicsSceneMouseEvent):
        self.is_dragging = False
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QGraphicsSceneMouseEvent):
        if self.node_type == "page":
            section_uid = self.data(0)
            if section_uid and hasattr(self.scene(), "node_double_clicked"):
                self.scene().node_double_clicked.emit(section_uid, self.uid)
        super().mouseDoubleClickEvent(event)


class GraphEdge(QGraphicsLineItem):
    """A connection between two GraphNodes."""

    def __init__(self, source: GraphNode, target: GraphNode, edge_type: str = "hierarchy"):
        super().__init__()
        self.source = source
        self.target = target
        self.edge_type = edge_type  # "hierarchy" or "wikilink"
        
        self.setZValue(-1)  # Draw behind nodes
        
        if edge_type == "hierarchy":
            # Solid, slightly transparent
            self.setPen(QPen(QColor(100, 100, 100, 150), 1.5, Qt.PenStyle.SolidLine))
        else:
            # Dashed, more transparent
            self.setPen(QPen(QColor(150, 150, 150, 100), 1, Qt.PenStyle.DashLine))
            
        self.update_position()

    def update_position(self):
        line = QLineF(self.source.scenePos(), self.target.scenePos())
        self.setLine(line)


class GraphScene(QGraphicsScene):
    """Scene managing the graph nodes and physics simulation."""

    node_double_clicked = pyqtSignal(str, str)  # section_uid, page_uid

    def __init__(self, parent=None):
        super().__init__(parent)
        self.nodes: List[GraphNode] = []
        self.edges: List[GraphEdge] = []
        
        self.timer = QTimer()
        self.timer.timeout.connect(self.step_physics)
        self.timer.start(TIME_STEP_MS)
        
        # Bounds for simulation to keep things somewhat centered initially
        self.setSceneRect(-2000, -2000, 4000, 4000)

    def add_node(self, node: GraphNode):
        self.addItem(node)
        self.nodes.append(node)

    def add_edge(self, edge: GraphEdge):
        self.addItem(edge)
        self.edges.append(edge)

    def update_edges(self, node: GraphNode):
        for edge in self.edges:
            if edge.source == node or edge.target == node:
                edge.update_position()

    def step_physics(self):
        # 1. Calculate forces
        for node in self.nodes:
            if node.is_dragging:
                node.force = QPointF(0, 0)
                continue

            fx = 0.0
            fy = 0.0
            
            pos = node.scenePos()
            
            # Repulsion (Coulomb) between all pairs
            for other in self.nodes:
                if node == other:
                    continue
                
                delta = pos - other.scenePos()
                dist_sq = delta.x()**2 + delta.y()**2
                dist = math.sqrt(dist_sq)
                
                if dist < 1: 
                    dist = 1  # Avoid division by zero
                
                # F = k / d
                force = REPULSION_CONSTANT / dist
                fx += (delta.x() / dist) * force
                fy += (delta.y() / dist) * force

            # Center Gravity (pull towards 0,0)
            dist_center = math.sqrt(pos.x()**2 + pos.y()**2)
            if dist_center > 0:
                fx -= pos.x() * GRAVITY
                fy -= pos.y() * GRAVITY

            node.force = QPointF(fx, fy)

        # 2. Spring forces (Attraction) along edges
        for edge in self.edges:
            if not edge.isVisible():
                continue

            source = edge.source
            target = edge.target
            
            if source.is_dragging and target.is_dragging:
                continue

            pos_s = source.scenePos()
            pos_t = target.scenePos()
            
            delta = pos_t - pos_s
            dist = math.sqrt(delta.x()**2 + delta.y()**2)
            
            if dist == 0:
                continue
                
            # F = k * (current_length - rest_length)
            # We want nodes to be pulled together
            displacement = dist - SPRING_LENGTH
            force_mag = displacement * ATTRACTION_CONSTANT
            
            fx = (delta.x() / dist) * force_mag
            fy = (delta.y() / dist) * force_mag
            
            if not source.is_dragging:
                source.force += QPointF(fx, fy)
            if not target.is_dragging:
                target.force -= QPointF(fx, fy)

        # 3. Update positions
        for node in self.nodes:
            if node.is_dragging:
                node.velocity = QPointF(0, 0)
                continue
                
            # v = v + a (assuming unit mass, F=a)
            node.velocity += node.force
            
            # Apply damping
            node.velocity *= DAMPING
            
            # Limit max velocity to prevent explosions
            speed = math.sqrt(node.velocity.x()**2 + node.velocity.y()**2)
            max_speed = 20.0
            if speed > max_speed:
                node.velocity *= (max_speed / speed)
            
            # Stop if very slow (stabilization)
            if speed < 0.1:
                node.velocity = QPointF(0, 0)
            
            new_pos = node.scenePos() + node.velocity
            node.setPos(new_pos)
            
            # Update edges connected to this node
            self.update_edges(node)


class ZoomableGraphicsView(QGraphicsView):
    def __init__(self, scene, parent=None):
        super().__init__(scene, parent)
        self._zoom_factor = 1.0
        self.grabGesture(Qt.GestureType.PinchGesture)

    def zoom_to(self, factor: float) -> None:
        factor = max(ZOOM_MIN, min(factor, ZOOM_MAX))
        scale = factor / self._zoom_factor
        self.scale(scale, scale)
        self._zoom_factor = factor

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            factor = ZOOM_STEP if delta > 0 else 1 / ZOOM_STEP
            self.zoom_to(self._zoom_factor * factor)
            event.accept()
        else:
            super().wheelEvent(event)

    def event(self, event: QEvent | None) -> bool:
        if event is None:
            return False
        
        try:
            evt_type = event.type()
            if evt_type == QEvent.Type.Gesture:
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
                            self._apply_zoom_factor(float(scale_factor))
                            event.accept()
                            return True
        except RecursionError:
            pass

        if isinstance(event, QNativeGestureEvent):
            if event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture:
                self._apply_zoom_factor(1.0 + event.value())
                event.accept()
                return True
        return super().event(event)

    def _apply_zoom_factor(self, factor: float) -> None:
        if factor <= 0:
            return
        self.zoom_to(self._zoom_factor * factor)


class GraphWindow(QWidget):
    """Main widget containing the graph view and controls."""
    
    request_navigation = pyqtSignal(str, str)  # section_uid, page_uid

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Notebook Graph View")
        self.resize(900, 700)
        
        # Dark theme background
        self.setStyleSheet("""
            QWidget {
                background-color: #1e1e1e;
                color: #e0e0e0;
                font-family: 'Segoe UI', sans-serif;
            }
            QCheckBox {
                spacing: 8px;
                font-size: 13px;
            }
            QCheckBox::indicator {
                width: 16px;
                height: 16px;
            }
            QLabel {
                color: #a0a0a0;
            }
        """)
        
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(12, 12, 12, 12)
        self.layout.setSpacing(8)
        
        # Controls Header
        header = QWidget()
        header.setObjectName("header")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        
        self.lbl_title = QLabel("🕸️ Graph View")
        self.lbl_title.setStyleSheet("font-size: 16px; font-weight: 600; color: #ffffff;")
        header_layout.addWidget(self.lbl_title)
        
        header_layout.addStretch()
        
        self.chk_hierarchy = QCheckBox("Hierarchy")
        self.chk_hierarchy.setChecked(True)
        self.chk_hierarchy.setToolTip("Show sections and page-to-section connections")
        self.chk_hierarchy.stateChanged.connect(self.toggle_hierarchy)
        header_layout.addWidget(self.chk_hierarchy)
        
        self.layout.addWidget(header)
        
        # Help text
        self.lbl_help = QLabel("Drag nodes to rearrange • Scroll+Ctrl or Pinch to Zoom • Double-click page to open")
        self.lbl_help.setStyleSheet("color: #808080; font-size: 11px; margin-bottom: 4px;")
        self.layout.addWidget(self.lbl_help)
        
        # Graphics View Container
        self.view_container = QWidget()
        self.view_container.setStyleSheet("""
            background-color: #252525;
            border: 1px solid #3a3a3a;
            border-radius: 6px;
        """)
        container_layout = QVBoxLayout(self.view_container)
        container_layout.setContentsMargins(0, 0, 0, 0)
        
        self.scene = GraphScene()
        self.scene.setBackgroundBrush(QBrush(QColor("#252525")))
        self.scene.node_double_clicked.connect(self.request_navigation)
        
        self.view = ZoomableGraphicsView(self.scene)
        self.view.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.view.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.view.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.view.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        
        container_layout.addWidget(self.view)
        self.layout.addWidget(self.view_container, stretch=1)

        # State
        self.node_map: Dict[str, GraphNode] = {}
        self.section_nodes: List[GraphNode] = []
        self.hierarchy_edges: List[GraphEdge] = []

    def build_graph(self, notebook: Notebook):
        self.scene.clear()
        self.scene.nodes.clear()
        self.scene.edges.clear()
        self.node_map.clear()
        self.section_nodes.clear()
        self.hierarchy_edges.clear()
        
        # 1. Create nodes for Sections
        for section in notebook.sections:
            node = GraphNode(section.uid, section.title, "section")
            # Random initial position
            node.setPos(random.uniform(-200, 200), random.uniform(-200, 200))
            self.scene.add_node(node)
            self.node_map[section.uid] = node
            self.section_nodes.append(node)
            
            # Connect double click signal
            # Note: QGraphicsItem doesn't have doubleClicked signal directly, 
            # we handle clicks in the scene or item. 
            # For simplicity, let's use the item's mousePress/Release or install event filter.
            # But GraphNode handles dragging. We can add a click handler.
        
        # 2. Create nodes for Pages and hierarchy edges
        page_title_map: Dict[str, str] = {} # title -> uid
        
        for section in notebook.sections:
            section_node = self.node_map[section.uid]
            
            for page in section.pages:
                node = GraphNode(page.uid, page.title, "page")
                # Position near section initially
                sx, sy = section_node.scenePos().x(), section_node.scenePos().y()
                node.setPos(sx + random.uniform(-50, 50), sy + random.uniform(-50, 50))
                
                self.scene.add_node(node)
                self.node_map[page.uid] = node
                page_title_map[page.title] = page.uid
                
                # Hierarchy Edge
                edge = GraphEdge(section_node, node, "hierarchy")
                self.scene.add_edge(edge)
                self.hierarchy_edges.append(edge)
                
                # Store section info in page node for navigation
                node.setData(0, section.uid) # Store parent section UID

        # 3. Scan for Wikilinks and create edges
        # Regex for [[Page Title]]
        link_pattern = re.compile(r"\[\[(.*?)\]\]")
        
        for section in notebook.sections:
            for page in section.pages:
                source_node = self.node_map.get(page.uid)
                if not source_node:
                    continue
                    
                for tb in page.text_boxes:
                    # Simple text extraction, assuming html content
                    # We look for [[...]] in the raw html/text
                    matches = link_pattern.findall(tb.html)
                    for target_title in matches:
                        target_uid = page_title_map.get(target_title)
                        if target_uid and target_uid in self.node_map:
                            target_node = self.node_map[target_uid]
                            if source_node != target_node:
                                # Check if edge already exists to avoid duplicates?
                                # For now, just add it.
                                edge = GraphEdge(source_node, target_node, "wikilink")
                                self.scene.add_edge(edge)

    def toggle_hierarchy(self, state):
        visible = (state != 0) # Qt.CheckState.Checked is 2
        
        for node in self.section_nodes:
            node.setVisible(visible)
            # If we hide a node, we should probably disable its physics participation?
            # The scene loop iterates all nodes. 
            # We can just let them be invisible but still physically present, 
            # or remove them from calculation.
            # Let's keep it simple: just visual toggle. 
            # But edges connected to invisible nodes should be hidden too.
            
        for edge in self.hierarchy_edges:
            edge.setVisible(visible)

    # Handle navigation on node click
    # We can override mouseDoubleClickEvent in GraphNode or handle in Scene
    # Let's add a method to GraphNode that calls back to window
    
    def mouseDoubleClickEvent(self, event):
        # This is for the widget, not the scene items.
        super().mouseDoubleClickEvent(event)

