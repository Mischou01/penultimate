"""Notebook graph — a force-directed map of sections, pages, tags and links.

Three things drive the design:

* **The scene owns the layout, not the items.** Positions live in numpy arrays
  and the simulation writes them onto the items once per frame. Driving it the
  other way round (reading ``scenePos()`` inside an O(n²) loop) is what made
  the old version crawl and jitter.
* **Alpha cooling, d3-style.** The sim carries an energy level that decays
  every tick and is re-heated on interaction, so it *settles* into a shape
  instead of twitching forever.
* **One item paints every edge.** Edges are geometry, not widgets — a single
  layer item strokes them all in three passes, which also makes the
  focus/dim highlighting a matter of choosing a pen rather than touching
  hundreds of items.
"""

from __future__ import annotations

import math
import random
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Dict, List, Optional, Set

import numpy as np
from PySide6.QtCore import (
    QEasingCurve,
    QLineF,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QIcon,
    QLinearGradient,
    QNativeGestureEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
    QTransform,
)
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsItem,
    QGraphicsScene,
    QGraphicsSceneMouseEvent,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core import motion
from ..core.emoji_font import with_emoji
from ..core.glass_popup import css_color, css_radius
from ..core.hidpi import blank_pixmap
from ..core.island import paint_island
from ..core.qt_compat import is_deleted
from ..core.theme import Theme, build
from ..model.notebook import Notebook
from ..model.section import Section

# ── layout physics ───────────────────────────────────────────────────
TIME_STEP_MS = 16
REPULSION = 26_000.0
REPULSION_RANGE2 = 720.0**2  # beyond this, nodes stop pushing each other
MIN_DIST2 = 110.0  # softening: keeps close pairs from exploding
CENTER_PULL = 0.013  # keeps orphan nodes from drifting off into the margins
COLLIDE_PAD = 13.0  # breathing room between discs, in px
COLLIDE_K = 0.38
VELOCITY_DECAY = 0.62
MAX_SPEED = 14.0
ALPHA_DECAY = 0.021
ALPHA_MIN = 0.006
REHEAT_ALPHA = 0.55
RECENTER_ABOVE = 0.30  # only re-centre the cloud while it's still unfolding
HOVER_ALPHA = 0.20  # above this, dots still slide past a resting pointer

# Rest length and stiffness per relation. Hierarchy is short and firm so a
# section visibly owns its pages; the semantic links are longer and slacker.
SPRING: Dict[str, tuple[float, float]] = {
    "hierarchy": (86.0, 0.085),
    "wikilink": (145.0, 0.055),
    "tag-link": (130.0, 0.045),
}

# ── geometry ─────────────────────────────────────────────────────────
_BASE_RADIUS = {"section": 11.0, "page": 7.0, "tag": 8.0}
_DEGREE_GAIN = {"section": 2.1, "page": 2.5, "tag": 2.3}
_MAX_RADIUS = 27.0
_SUB_SECTION_SHRINK = 0.72  # per level of nesting, down to two
_LABEL_HALF = 58.0  # half-width of the label box, in item units
_LABEL_MAX_UPSCALE = 1.6

# ── view ─────────────────────────────────────────────────────────────
ZOOM_MIN = 0.06
ZOOM_MAX = 4.0
ZOOM_SMOOTH = 0.30
LABEL_MIN_SCALE = 0.50  # below this zoom, labels would be unreadable anyway
DIM_STRENGTH = 0.80  # how far unrelated nodes fade when something is focused

_FONT_FAMILY = "Segoe UI"


@lru_cache(maxsize=2)
def _label_font(bold: bool) -> QFont:
    font = with_emoji(QFont(_FONT_FAMILY))
    font.setPointSizeF(8.5)
    if bold:
        font.setWeight(QFont.Weight.DemiBold)
    return font


def _elided_label(title: str, bold: bool) -> str:
    """Trim a title to what the label box can actually hold.

    Cutting at a character count is blind to how wide those characters are:
    ``drawText`` clips to its rect, so a title that overruns loses letters off
    *both* ends rather than gaining an ellipsis.
    """
    return QFontMetricsF(_label_font(bold)).elidedText(
        title, Qt.TextElideMode.ElideRight, 2 * _LABEL_HALF - 6.0
    )


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(value, high))


# ── theme ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class GraphTheme:
    dark: bool
    bg: QColor
    ink: QColor
    muted: QColor
    accent: QColor
    node: Dict[str, QColor]
    edge: Dict[str, QColor]


def _alpha(color: QColor, alpha: int) -> QColor:
    out = QColor(color)
    out.setAlpha(alpha)
    return out


def build_theme(theme: Theme) -> GraphTheme:
    """Map the app theme onto the graph's own warm, blue-free ramp."""
    dark = theme.dark
    accent = QColor(theme.accent)
    ink = QColor(theme.text)

    if dark:
        page = QColor("#bcae95")  # warm sand
        tag = QColor("#9aa87f")  # soft sage
    else:
        page = QColor("#a3927a")
        tag = QColor("#7f8f63")

    return GraphTheme(
        dark=dark,
        bg=QColor(theme.window),
        ink=ink,
        muted=QColor(theme.muted),
        accent=accent,
        node={"section": accent, "page": page, "tag": tag},
        edge={
            "hierarchy": _alpha(ink, 46 if dark else 62),
            "wikilink": _alpha(accent, 120 if dark else 130),
            "tag-link": _alpha(tag, 105 if dark else 125),
        },
    )


# ── graph items ──────────────────────────────────────────────────────

# Dots as drawn at the zoom in use, see GraphNode._disc.
_discs: Dict[tuple, QPixmap] = {}


def _blank(width: int, height: int, dpr: float) -> QPixmap:
    pixmap = QPixmap(math.ceil(width * dpr), math.ceil(height * dpr))
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.GlobalColor.transparent)
    return pixmap


class GraphNode(QGraphicsItem):
    """A disc with a label underneath, sized by how connected it is.

    Type is read from shape as much as colour: sections wear a second outer
    ring, tags are hollow with a pip in the middle, pages are plain discs. A
    sub-section is a smaller section disc without the ring.
    """

    def __init__(self, uid: str, title: str, node_type: str, theme: GraphTheme):
        super().__init__()
        self.uid = uid
        self.title = title
        self.node_type = node_type
        self.section_uid: Optional[str] = None  # pages: the section they live in
        self.first_page_uid: Optional[str] = None  # sections: what to open
        self.depth = 0  # sections: how deep they nest
        self.degree = 0
        self.radius = _BASE_RADIUS.get(node_type, 7.0)
        self.sim_index = -1

        self._theme = theme
        self._hovered = False
        self._display = _elided_label(title, node_type == "section")
        self._label_key: Optional[tuple] = None
        self._label_picture = QPixmap()

        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, True)
        self.setAcceptHoverEvents(True)
        self.setZValue(1.0)
        if node_type != "page":  # a page's preview card says it
            hint = "Double-click to open" if node_type != "tag" else "Double-click to isolate"
            self.setToolTip(f"{node_type.capitalize()}: {title}\n{hint}")

    # ── geometry ─────────────────────────────────────────────────
    def set_degree(self, degree: int) -> None:
        self.prepareGeometryChange()
        self.degree = degree
        gain = _DEGREE_GAIN.get(self.node_type, 2.4)
        base = _BASE_RADIUS.get(self.node_type, 7.0)
        shrink = _SUB_SECTION_SHRINK ** min(self.depth, 2)
        self.radius = min(_MAX_RADIUS, base + gain * math.sqrt(degree)) * shrink

    def boundingRect(self) -> QRectF:
        r = self.radius
        half = _LABEL_HALF * _LABEL_MAX_UPSCALE
        below = r + (6.0 + 16.0) * _LABEL_MAX_UPSCALE
        return QRectF(-half, -r - 8.0, 2 * half, below + r + 8.0)

    def shape(self) -> QPainterPath:
        # Hit-testing must follow the disc, not the (very wide) label box —
        # otherwise nodes steal each other's clicks and the pan-drag.
        path = QPainterPath()
        r = self.radius + 2.0
        path.addEllipse(QPointF(0.0, 0.0), r, r)
        return path

    def set_theme(self, theme: GraphTheme) -> None:
        self._theme = theme
        self.update()

    # ── painting ─────────────────────────────────────────────────
    def paint(self, painter: QPainter, option, widget) -> None:
        scene = self.scene()
        lit = self._hovered or (
            isinstance(scene, GraphScene) and scene.is_focus_root(self.uid)
        )
        fade = scene.fade_for(self.uid) if isinstance(scene, GraphScene) else 1.0
        if fade <= 0.02:
            return
        painter.save()
        painter.setOpacity(fade)

        t = self._theme
        r = self.radius
        base = t.node.get(self.node_type, t.accent)
        scale = painter.worldTransform().m11() or 1.0

        if lit:
            glow = QRadialGradient(QPointF(0.0, 0.0), r * 2.9)
            glow.setColorAt(0.0, _alpha(base, 90 if t.dark else 70))
            glow.setColorAt(0.55, _alpha(base, 34 if t.dark else 26))
            glow.setColorAt(1.0, _alpha(base, 0))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(glow))
            painter.drawEllipse(QPointF(0.0, 0.0), r * 2.9, r * 2.9)

        # From here on one unit is one logical pixel, so pictures land 1:1.
        painter.scale(1.0 / scale, 1.0 / scale)
        dpr = painter.device().devicePixelRatioF()
        disc = self._disc(scale, dpr, lit)
        half = disc.deviceIndependentSize().width() / 2.0
        painter.drawPixmap(QPointF(-half, -half), disc)
        if scale >= LABEL_MIN_SCALE or lit:
            # Names hold a constant *screen* size, so the graph stays legible at
            # any zoom instead of turning into either ants or billboards.
            # In steps: redrawing every name as the zoom creeps is slow.
            k = round(_clamp(1.0 / scale, 0.30, _LABEL_MAX_UPSCALE) * scale * 20) / 20
            label = self._label(k, dpr, lit)
            painter.drawPixmap(
                QPointF(-label.deviceIndependentSize().width() / 2.0, (r + 5.0) * scale), label
            )
        painter.restore()

    def _disc(self, scale: float, dpr: float, lit: bool) -> QPixmap:
        """The dot at this zoom. Most dots share a handful of sizes, so it is
        drawn once for all of them."""
        ringed = self.node_type == "section" and self.depth == 0
        t = self._theme
        r = self.radius
        base = t.node.get(self.node_type, t.accent)
        key = (self.node_type, r, ringed, lit, scale, dpr, t.dark, base.rgba(), t.bg.rgba())
        if (disc := _discs.get(key)) is not None:
            return disc
        if len(_discs) >= 256:
            _discs.clear()

        fill = base.lighter(114) if lit else base
        half = math.ceil((r + 5.0) * scale)
        disc = _blank(2 * half, 2 * half, dpr)
        painter = QPainter(disc)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(half, half)
        painter.scale(scale, scale)
        body = QRectF(-r, -r, 2 * r, 2 * r)
        if self.node_type == "tag":
            painter.setBrush(QBrush(t.bg))
            painter.setPen(QPen(fill, 2.2))
            painter.drawEllipse(body)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(fill))
            painter.drawEllipse(QPointF(0.0, 0.0), r * 0.34, r * 0.34)
        else:
            sheen = QLinearGradient(0.0, -r, 0.0, r)
            sheen.setColorAt(0.0, fill.lighter(122))
            sheen.setColorAt(1.0, fill.darker(108))
            painter.setBrush(QBrush(sheen))
            painter.setPen(
                QPen(_alpha(fill.lighter(150) if t.dark else fill.darker(122), 150), 1.0)
            )
            painter.drawEllipse(body)
        if ringed:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(_alpha(fill, 110 if lit else 70), 1.2))
            painter.drawEllipse(QPointF(0.0, 0.0), r + 3.5, r + 3.5)
        painter.end()
        _discs[key] = disc
        return disc

    def _label(self, k: float, dpr: float, lit: bool) -> QPixmap:
        ink = self._theme.ink if lit else self._theme.muted
        key = (k, dpr, ink.rgba())
        if self._label_key != key:
            label = _blank(math.ceil(2 * _LABEL_HALF * k), math.ceil(16.0 * k), dpr)
            painter = QPainter(label)
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            painter.scale(k, k)
            painter.setFont(_label_font(self.node_type == "section"))
            painter.setPen(ink)
            painter.drawText(
                QRectF(0.0, 0.0, 2 * _LABEL_HALF, 16.0),
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                self._display,
            )
            painter.end()
            self._label_key, self._label_picture = key, label
        return self._label_picture

    # ── interaction ──────────────────────────────────────────────
    def hoverEnterEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self._hovered = True
        scene = self.scene()
        if isinstance(scene, GraphScene):
            scene.hover_node(self)
            scene.hovered.emit(self)
        self.update()
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self._hovered = False
        scene = self.scene()
        if isinstance(scene, GraphScene):
            scene.hover_node(None)
            scene.hovered.emit(None)
        self.update()
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        scene = self.scene()
        if isinstance(scene, GraphScene):
            scene.hovered.emit(None)
            scene.begin_drag(self)
            scene.lock_focus(self.uid)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        scene = self.scene()
        if isinstance(scene, GraphScene):
            scene.end_drag(self)
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        scene = self.scene()
        if isinstance(scene, GraphScene):
            scene.activate_node(self)
        super().mouseDoubleClickEvent(event)


@dataclass
class GraphEdge:
    src: GraphNode
    dst: GraphNode
    kind: str

    def active(self) -> bool:
        return self.src.isVisible() and self.dst.isVisible()


class EdgeLayer(QGraphicsItem):
    """Paints every edge in a handful of strokes instead of one item each."""

    def __init__(self, scene_rect: QRectF):
        super().__init__()
        self._rect = scene_rect
        self._theme: Optional[GraphTheme] = None
        self.edges: List[GraphEdge] = []
        self.setZValue(-1.0)

    def set_theme(self, theme: GraphTheme) -> None:
        self._theme = theme
        self.update()

    def boundingRect(self) -> QRectF:
        return self._rect

    def paint(self, painter: QPainter, option, widget) -> None:
        theme = self._theme
        if theme is None or not self.edges:
            return
        scene = self.scene()
        root = scene.focus_root() if isinstance(scene, GraphScene) else None
        dim = scene.dim_amount() if isinstance(scene, GraphScene) else 0.0
        scale = painter.worldTransform().m11() or 1.0

        # Two buckets per relation: the edges that actually touch the focused
        # node, and everything else faded behind them.
        near: Dict[str, List[QLineF]] = {}
        far: Dict[str, List[QLineF]] = {}
        for edge in self.edges:
            if not edge.active():
                continue
            segment = self._segment(edge)
            if segment is None:
                continue
            hot = root is None or root in (edge.src.uid, edge.dst.uid)
            (near if hot else far).setdefault(edge.kind, []).append(segment)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        width = _clamp(1.4 / max(scale, 0.35), 0.9, 3.2)
        # One by one: Qt strokes a path or a drawLines() batch as a single shape
        # as big as the graph, which took most of every frame.
        for kind, lines in far.items():
            painter.setPen(self._pen(theme, kind, width, 1.0 - dim * DIM_STRENGTH))
            for line in lines:
                painter.drawLine(line)
        for kind, lines in near.items():
            boost = 1.0 + 0.6 * dim
            painter.setPen(self._pen(theme, kind, width * (1.0 + 0.25 * dim), boost))
            for line in lines:
                painter.drawLine(line)

    def _pen(self, theme: GraphTheme, kind: str, width: float, gain: float) -> QPen:
        color = QColor(theme.edge.get(kind, theme.edge["hierarchy"]))
        color.setAlpha(int(_clamp(color.alpha() * gain, 0, 255)))
        pen = QPen(color, width)
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)  # round ones double the cost
        if kind == "tag-link":
            pen.setStyle(Qt.PenStyle.DotLine)
        elif kind == "wikilink":
            pen.setStyle(Qt.PenStyle.SolidLine)
        return pen

    @staticmethod
    def _segment(edge: GraphEdge) -> Optional[QLineF]:
        """Trim the line back to each disc's rim so nodes sit *on* their edges
        rather than being underlined by them."""
        a, b = edge.src.pos(), edge.dst.pos()
        dx, dy = b.x() - a.x(), b.y() - a.y()
        dist = math.hypot(dx, dy)
        trim_a = edge.src.radius + 1.5
        trim_b = edge.dst.radius + 1.5
        if dist <= trim_a + trim_b + 2.0:
            return None
        ux, uy = dx / dist, dy / dist
        return QLineF(
            a.x() + ux * trim_a, a.y() + uy * trim_a,
            b.x() - ux * trim_b, b.y() - uy * trim_b,
        )


# ── scene ────────────────────────────────────────────────────────────


class GraphScene(QGraphicsScene):
    node_activated = Signal(str, str)  # section uid, page uid
    hovered = Signal(object)  # GraphNode, or None when the pointer leaves
    stepped = Signal()
    settled = Signal()

    EXTENT = 9000.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSceneRect(-self.EXTENT, -self.EXTENT, 2 * self.EXTENT, 2 * self.EXTENT)
        # Every dot moves on every step: an index would only be rebuilt.
        self.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.NoIndex)

        self.nodes: List[GraphNode] = []
        self.edges: List[GraphEdge] = []  # the currently *shown* subset
        self._all_edges: List[GraphEdge] = []
        self.neighbours: Dict[str, Set[str]] = {}

        self._theme = build_theme(build(dark=True))
        self._edge_layer = EdgeLayer(self.sceneRect())
        self._edge_layer.set_theme(self._theme)
        self.addItem(self._edge_layer)

        self._enabled = True
        self._alpha = 0.0
        self._dragging: Set[GraphNode] = set()

        self._sim: List[GraphNode] = []
        self._pos = np.zeros((0, 2))
        self._vel = np.zeros((0, 2))
        self._rad = np.zeros(0)
        self._ei = np.zeros(0, dtype=int)
        self._ej = np.zeros(0, dtype=int)
        self._elen = np.zeros(0)
        self._ek = np.zeros(0)
        self._bias_i = np.zeros(0)
        self._bias_j = np.zeros(0)

        self._focus_root: Optional[str] = None
        self._paint_root: Optional[str] = None
        self._focus: Optional[Set[str]] = None
        self._locked = False
        self._dim = 0.0
        self._dim_anim = QVariantAnimation(self)
        motion.timed(self._dim_anim, 160)
        self._dim_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._dim_anim.valueChanged.connect(self._on_dim_frame)
        self._dim_anim.finished.connect(self._on_dim_done)

        self._timer = QTimer(self)
        self._timer.setInterval(TIME_STEP_MS)
        self._timer.timeout.connect(self.step)

    # ── theme ────────────────────────────────────────────────────
    def theme(self) -> GraphTheme:
        return self._theme

    def apply_theme(self, theme: GraphTheme) -> None:
        self._theme = theme
        self._edge_layer.set_theme(theme)
        for node in self.nodes:
            node.set_theme(theme)
        self.update()

    # ── background ───────────────────────────────────────────────
    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:  # noqa: N802
        t = self._theme
        # Flat fill only: a radial bloom here bands into visible rings once the
        # view zooms out far enough to show the whole gradient at 8 bits.
        painter.fillRect(rect, t.bg)

        scale = painter.worldTransform().m11() or 1.0
        spacing = 46.0
        while spacing * scale < 24.0:
            spacing *= 2.0
        fade = _clamp((spacing * scale - 24.0) / 18.0, 0.35, 1.0)
        painter.setPen(
            QPen(_alpha(t.ink, int((16 if t.dark else 26) * fade)), 1.6 / scale)
        )

        left = math.floor(rect.left() / spacing) * spacing
        top = math.floor(rect.top() / spacing) * spacing
        points: List[QPointF] = []
        y = top
        while y < rect.bottom() and len(points) < 20_000:
            x = left
            while x < rect.right() and len(points) < 20_000:
                points.append(QPointF(x, y))
                x += spacing
            y += spacing
        if points:
            painter.drawPoints(QPolygonF(points))

    # ── graph contents ───────────────────────────────────────────
    def clear_graph(self) -> None:
        for node in self.nodes:
            self.removeItem(node)
        self.nodes.clear()
        self.edges = []
        self._all_edges = []
        self.neighbours.clear()
        self._edge_layer.edges = self.edges
        self._dragging.clear()
        self._focus = None
        self._focus_root = None
        self._paint_root = None
        self._locked = False
        self._dim = 0.0
        self._alpha = 0.0
        self._rebuild_sim()
        self.update()

    def add_node(self, node: GraphNode) -> None:
        self.addItem(node)
        self.nodes.append(node)
        self.neighbours.setdefault(node.uid, set())

    def add_edge(self, src: GraphNode, dst: GraphNode, kind: str) -> None:
        self.edges.append(GraphEdge(src, dst, kind))
        self.neighbours.setdefault(src.uid, set()).add(dst.uid)
        self.neighbours.setdefault(dst.uid, set()).add(src.uid)
        self._edge_layer.edges = self.edges

    def finalize(self) -> None:
        """Recompute degrees and hand the layout to the simulation."""
        degree: Dict[str, int] = {uid: 0 for uid in self.neighbours}
        for edge in self.edges:
            degree[edge.src.uid] = degree.get(edge.src.uid, 0) + 1
            degree[edge.dst.uid] = degree.get(edge.dst.uid, 0) + 1
        for node in self.nodes:
            node.set_degree(degree.get(node.uid, 0))
        self._rebuild_sim()
        self.reheat(1.0)

    def content_rect(self) -> QRectF:
        visible = [n for n in self.nodes if n.isVisible()]
        if not visible:
            return QRectF()
        xs = [n.pos().x() for n in visible]
        ys = [n.pos().y() for n in visible]
        pad = 46.0
        rect = QRectF(
            min(xs) - pad, min(ys) - pad,
            max(1.0, max(xs) - min(xs)) + 2 * pad,
            max(1.0, max(ys) - min(ys)) + 2 * pad,
        )
        if rect.width() < 420.0 or rect.height() < 320.0:
            centre = rect.center()
            rect = QRectF(0, 0, max(rect.width(), 420.0), max(rect.height(), 320.0))
            rect.moveCenter(centre)
        return rect

    # ── focus / dimming ──────────────────────────────────────────
    def focus_root(self) -> Optional[str]:
        return self._paint_root

    def dim_amount(self) -> float:
        return self._dim

    def is_focus_root(self, uid: str) -> bool:
        return self._paint_root == uid and self._dim > 0.05

    def fade_for(self, uid: str) -> float:
        if self._focus is None or self._dim <= 0.0 or uid in self._focus:
            return 1.0
        return 1.0 - DIM_STRENGTH * self._dim

    def hover_node(self, node: Optional[GraphNode]) -> None:
        # While the cloud is still unfolding, nodes slide out from under the
        # cursor constantly — hover focus would strobe.
        if self._locked or self._alpha > HOVER_ALPHA:
            return
        self._set_focus(node.uid if node is not None else None)

    def lock_focus(self, uid: str) -> None:
        self._locked = True
        self._set_focus(uid)

    def clear_focus(self) -> None:
        self._locked = False
        self._set_focus(None)

    def _set_focus(self, uid: Optional[str]) -> None:
        if uid == self._focus_root:
            return
        self._focus_root = uid
        self._dim_anim.stop()
        self._dim_anim.setStartValue(self._dim)
        if uid is None:
            # ``_paint_root`` outlives the intent: the highlight has to stay
            # coherent all the way through the fade-out.
            self._dim_anim.setEndValue(0.0)
        else:
            self._focus = {uid} | self.neighbours.get(uid, set())
            self._paint_root = uid
            self._dim_anim.setEndValue(1.0)
        self._dim_anim.start()

    def _on_dim_frame(self, value) -> None:
        self._dim = float(value)
        self.update()

    def _on_dim_done(self) -> None:
        if self._focus_root is None:
            self._focus = None
            self._paint_root = None
            self.update()

    def activate_node(self, node: GraphNode) -> None:
        if node.node_type == "page" and node.section_uid:
            self.node_activated.emit(node.section_uid, node.uid)
        elif node.node_type == "section" and node.first_page_uid:
            # Sections have no canvas of their own — open their first page.
            self.node_activated.emit(node.uid, node.first_page_uid)
        else:
            self.lock_focus(node.uid)

    def is_background(self, item) -> bool:
        """True for clicks that landed on empty canvas (or the edge layer)."""
        return item is None or item is self._edge_layer

    def alpha(self) -> float:
        return self._alpha

    # ── simulation ───────────────────────────────────────────────
    def set_physics_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        if enabled:
            # Nodes may have been dragged around while frozen; re-read them or
            # the first tick teleports everything back.
            self._rebuild_sim()
            self.reheat()
        else:
            self._timer.stop()

    def physics_enabled(self) -> bool:
        return self._enabled

    def reheat(self, alpha: float = REHEAT_ALPHA) -> None:
        if not self._enabled or not self._sim:
            return
        self._alpha = max(self._alpha, alpha)
        if not self._timer.isActive():
            self._timer.start()

    def idle(self) -> None:
        self._timer.stop()

    def begin_drag(self, node: GraphNode) -> None:
        self._dragging.add(node)
        self.reheat(0.4)

    def end_drag(self, node: GraphNode) -> None:
        self._dragging.discard(node)
        self.reheat(0.35)

    def _rebuild_sim(self) -> None:
        """Snapshot the visible sub-graph into flat arrays."""
        sim = [n for n in self.nodes if n.isVisible()]
        self._sim = sim
        count = len(sim)
        for index, node in enumerate(sim):
            node.sim_index = index
        for node in self.nodes:
            if not node.isVisible():
                node.sim_index = -1

        self._pos = np.array(
            [[n.pos().x(), n.pos().y()] for n in sim], dtype=float
        ).reshape(count, 2)
        self._vel = np.zeros((count, 2))
        self._rad = np.array([n.radius for n in sim], dtype=float)

        ei: List[int] = []
        ej: List[int] = []
        elen: List[float] = []
        ek: List[float] = []
        bias_i: List[float] = []
        bias_j: List[float] = []
        for edge in self.edges:
            if not edge.active():
                continue
            i, j = edge.src.sim_index, edge.dst.sim_index
            if i < 0 or j < 0 or i == j:
                continue
            length, stiffness = SPRING.get(edge.kind, SPRING["hierarchy"])
            di = max(1, edge.src.degree)
            dj = max(1, edge.dst.degree)
            ei.append(i)
            ej.append(j)
            elen.append(length)
            ek.append(stiffness)
            # The better-connected end is the heavier one and yields less.
            bias_i.append(dj / (di + dj))
            bias_j.append(di / (di + dj))

        self._ei = np.array(ei, dtype=int)
        self._ej = np.array(ej, dtype=int)
        self._elen = np.array(elen, dtype=float)
        self._ek = np.array(ek, dtype=float)
        self._bias_i = np.array(bias_i, dtype=float)
        self._bias_j = np.array(bias_j, dtype=float)

    def step(self) -> None:
        count = len(self._sim)
        if count == 0:
            self._timer.stop()
            return

        pos, vel, rad = self._pos, self._vel, self._rad
        pinned = [n.sim_index for n in self._dragging if n.sim_index >= 0]
        for index in pinned:
            point = self._sim[index].pos()
            pos[index, 0] = point.x()
            pos[index, 1] = point.y()
        if pinned:
            # A drag can outlast the cooling schedule; keep the rest responsive
            # for as long as the user is holding a node.
            self._alpha = max(self._alpha, 0.30)

        force = np.zeros_like(pos)
        self._pair_forces(pos, rad, force)
        self._spring_forces(pos, force)
        force -= pos * CENTER_PULL

        if pinned:
            idx = np.array(pinned, dtype=int)
            force[idx] = 0.0
            vel[idx] = 0.0

        vel += force * self._alpha
        vel *= VELOCITY_DECAY
        speed = np.hypot(vel[:, 0], vel[:, 1])
        hot = speed > MAX_SPEED
        if hot.any():
            vel[hot] *= (MAX_SPEED / speed[hot])[:, None]
        pos += vel

        if self._alpha > RECENTER_ABOVE and not pinned:
            pos -= pos.mean(axis=0)

        for index, node in enumerate(self._sim):
            node.setPos(float(pos[index, 0]), float(pos[index, 1]))
        self._edge_layer.update()

        self._alpha *= 1.0 - ALPHA_DECAY
        self.stepped.emit()
        if self._alpha < ALPHA_MIN and not pinned:
            self._alpha = 0.0
            self._vel[:] = 0.0
            self._timer.stop()
            self.settled.emit()

    def _pair_forces(self, pos, rad, force) -> None:
        """Repulsion and collision separation in one blocked pass.

        Blocking keeps the (n, n, 2) intermediates bounded for big notebooks
        while still letting numpy do the work.
        """
        count = len(pos)
        block = 96
        for start in range(0, count, block):
            stop = min(start + block, count)
            delta = pos[start:stop, None, :] - pos[None, :, :]
            d2 = delta[:, :, 0] ** 2 + delta[:, :, 1] ** 2
            np.fill_diagonal(d2[:, start:stop], np.inf)
            dist = np.sqrt(d2)
            unit = delta / np.maximum(dist, 1e-6)[:, :, None]

            magnitude = np.where(
                d2 < REPULSION_RANGE2, REPULSION / np.maximum(d2, MIN_DIST2), 0.0
            )
            overlap = (rad[start:stop, None] + rad[None, :] + COLLIDE_PAD) - dist
            magnitude += np.where(overlap > 0.0, overlap * COLLIDE_K, 0.0)
            force[start:stop] += np.einsum("ijk,ij->ik", unit, magnitude)

    def _spring_forces(self, pos, force) -> None:
        if self._ei.size == 0:
            return
        delta = pos[self._ej] - pos[self._ei]
        dist = np.maximum(np.hypot(delta[:, 0], delta[:, 1]), 1e-6)
        pull = ((dist - self._elen) * self._ek / dist)[:, None] * delta
        np.add.at(force, self._ei, pull * self._bias_i[:, None])
        np.add.at(force, self._ej, -pull * self._bias_j[:, None])

    # ── visibility filters ───────────────────────────────────────
    def set_visibility(self, sections: bool, tags: bool, links: bool) -> None:
        for node in self.nodes:
            if node.node_type == "section":
                node.setVisible(sections)
            elif node.node_type == "tag":
                node.setVisible(tags)
        keep = {"hierarchy"} if sections else set()
        if tags:
            keep.add("tag-link")
        if links:
            keep.add("wikilink")
        self.edges = [e for e in self._all_edges if e.kind in keep]
        self._edge_layer.edges = self.edges
        self._rebuild_sim()
        self.reheat(0.45)
        self.update()

    def snapshot_edges(self) -> None:
        """Remember the full edge set so filters can be toggled back on."""
        self._all_edges = list(self.edges)


# ── view ─────────────────────────────────────────────────────────────


class GraphView(QGraphicsView):
    """Eased, cursor-anchored zoom over a hand-drag pan."""

    user_moved = Signal()

    def __init__(self, scene: GraphScene, parent=None):
        super().__init__(scene, parent)
        self.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing
        )
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.Shape.NoFrame)

        self.reserved_bottom = 0  # px of viewport the floating controls cover
        self._zoom = 1.0
        self._target = 1.0
        self._anchor = QPointF()
        self._pivot = QPointF()  # scene point latched under the anchor
        self._latched_state: tuple = ()
        self._ease = QTimer(self)
        self._ease.setInterval(12)
        self._ease.timeout.connect(self._ease_step)

    # ── zoom ─────────────────────────────────────────────────────
    def zoom(self) -> float:
        return self._zoom

    def zoom_by(self, factor: float, anchor: Optional[QPointF] = None) -> None:
        if anchor is None:
            anchor = self._viewport_centre()
        if anchor != self._anchor or self._view_state() != self._latched_state:
            self._latch(anchor)
        self._target = _clamp(self._target * factor, ZOOM_MIN, ZOOM_MAX)
        if not self._ease.isActive():
            self._ease.start()

    def _viewport_centre(self) -> QPointF:
        rect = self.viewport().rect()
        return QPointF(rect.width() / 2.0, rect.height() / 2.0)

    def _view_state(self) -> tuple:
        return (
            self.horizontalScrollBar().value(),
            self.verticalScrollBar().value(),
            self._zoom,
        )

    def _latch(self, anchor: QPointF) -> None:
        """Pin the scene point currently under ``anchor``.

        Re-measuring it on every eased step instead would fold each step's
        rounding error into the next one's reference point, which is what
        made a wheel gesture slide the graph sideways. A latch survives until
        the anchor moves or something other than our own zoom scrolls the view.
        """
        self._anchor = anchor
        inverse, ok = self.viewportTransform().inverted()
        self._pivot = inverse.map(anchor) if ok else QPointF(anchor)
        self._latched_state = self._view_state()

    def _ease_step(self) -> None:
        value = self._zoom + (self._target - self._zoom) * ZOOM_SMOOTH
        if abs(self._target - value) < 1e-4:
            value = self._target
            self._ease.stop()
        self._apply_zoom(value)

    def _apply_zoom(self, zoom: float, anchor: Optional[QPointF] = None) -> None:
        if anchor is not None and anchor != self._anchor:
            self._latch(anchor)
        zoom = _clamp(zoom, ZOOM_MIN, ZOOM_MAX)
        if abs(zoom - self._zoom) < 1e-6:
            return
        self._zoom = zoom
        self.setTransform(QTransform().scale(zoom, zoom))
        # Put the latched scene point back exactly under the anchor.
        self._centre_on(self._pivot + (self._viewport_centre() - self._anchor) / zoom)
        self._latched_state = self._view_state()

    def _centre_on(self, scene_point: QPointF) -> None:
        """``centerOn`` truncates the scroll offsets toward zero; across an
        eased zoom that bias accumulates into a visible sideways slide."""
        point = self.transform().map(scene_point)
        self.horizontalScrollBar().setValue(
            round(point.x() - self.viewport().width() / 2.0)
        )
        self.verticalScrollBar().setValue(
            round(point.y() - self.viewport().height() / 2.0)
        )

    def fit(self) -> None:
        scene = self.scene()
        if not isinstance(scene, GraphScene):
            return
        rect = scene.content_rect()
        if rect.isNull() or rect.isEmpty():
            return
        margin = max(50.0, 0.07 * max(rect.width(), rect.height()))
        rect = rect.adjusted(-margin, -margin, margin, margin)

        # Grow the framed rect downward by exactly the strip the controls
        # cover, so fitting never parks a node behind the island.
        height = self.viewport().height()
        reserved = min(self.reserved_bottom, height * 0.3)
        if reserved > 0 and height > reserved:
            rect = rect.adjusted(0, 0, 0, rect.height() * reserved / (height - reserved))

        self.fitInView(rect, Qt.AspectRatioMode.KeepAspectRatio)
        zoom = _clamp(self.transform().m11(), ZOOM_MIN, ZOOM_MAX)
        self._zoom = self._target = zoom
        self._ease.stop()
        self.setTransform(QTransform().scale(zoom, zoom))
        self.centerOn(rect.center())
        self._latch(self._viewport_centre())

    # ── input ────────────────────────────────────────────────────
    def wheelEvent(self, event) -> None:  # noqa: N802 (Qt override)
        delta = event.angleDelta().y()
        if delta == 0:
            delta = event.pixelDelta().y() * 2
        if delta == 0:
            event.ignore()
            return
        self.user_moved.emit()
        self.zoom_by(1.0015**delta, event.position())
        event.accept()

    def event(self, event) -> bool:
        if isinstance(event, QNativeGestureEvent):
            if event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture:
                self.user_moved.emit()
                self.zoom_by(1.0 + event.value(), event.position())
                event.accept()
                return True
        return super().event(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        scene = self.scene()
        if (
            isinstance(scene, GraphScene)
            and event.button() == Qt.MouseButton.LeftButton
            and scene.is_background(self.itemAt(event.position().toPoint()))
        ):
            scene.clear_focus()
            self.user_moved.emit()
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 (Qt override)
        scene = self.scene()
        if isinstance(scene, GraphScene) and scene.is_background(
            self.itemAt(event.position().toPoint())
        ):
            self.fit()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        # Bare keys only — Ctrl+F belongs to notebook search, not to "fit".
        if event.modifiers() != Qt.KeyboardModifier.NoModifier:
            super().keyPressEvent(event)
            return
        key = event.key()
        if key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.user_moved.emit()
            self.zoom_by(1.25)
        elif key == Qt.Key.Key_Minus:
            self.user_moved.emit()
            self.zoom_by(1 / 1.25)
        elif key in (Qt.Key.Key_0, Qt.Key.Key_F):
            self.fit()
        elif key == Qt.Key.Key_Escape:
            scene = self.scene()
            if isinstance(scene, GraphScene):
                scene.clear_focus()
        else:
            super().keyPressEvent(event)


# ── floating controls ────────────────────────────────────────────────


class _GraphControls(QWidget):
    """The glass island of chips that floats over the bottom of the graph."""

    PAD = 12
    RADIUS = 17.0

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("graphControls")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self._tint = QColor(38, 38, 36, 214)
        self._dark = True
        self._dots: Dict[QPushButton, str] = {}

        row = QHBoxLayout(self)
        row.setContentsMargins(self.PAD + 9, self.PAD + 6, self.PAD + 9, self.PAD + 6)
        row.setSpacing(4)

        self.btn_sections = self._chip("Sections", checkable=True, dot="section")
        self.btn_sections.setChecked(True)
        self.btn_tags = self._chip("Tags", checkable=True, dot="tag")
        self.btn_tags.setChecked(True)
        self.btn_links = self._chip("Links", checkable=True, dot="wikilink")
        self.btn_links.setChecked(True)
        for button in (self.btn_sections, self.btn_tags, self.btn_links):
            row.addWidget(button)

        row.addWidget(self._separator())

        self.btn_freeze = self._chip("Freeze", checkable=True)
        self.btn_freeze.setToolTip("Pause the layout simulation")
        self.btn_fit = self._chip("Fit")
        self.btn_fit.setToolTip("Frame the whole graph  (F)")
        self.btn_refresh = self._chip("Refresh")
        self.btn_refresh.setToolTip("Rebuild from the notebook")
        for button in (self.btn_freeze, self.btn_fit, self.btn_refresh):
            row.addWidget(button)

    def _chip(
        self, text: str, *, checkable: bool = False, dot: str | None = None
    ) -> QPushButton:
        button = QPushButton(text, self)
        button.setCheckable(checkable)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFlat(True)
        if dot is not None:
            button.setIconSize(QSize(9, 9))
            self._dots[button] = dot
        return button

    def _separator(self) -> QWidget:
        line = QFrame(self)
        line.setObjectName("graphSep")
        line.setFixedSize(1, 17)
        return line

    def card_rect(self) -> QRect:
        return self.rect().adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)

    def set_theme(self, t: Theme, graph: GraphTheme) -> None:
        self._dark = t.dark
        self._tint = t.card_tint(214, 206)

        r = css_radius
        self.setStyleSheet(f"""
            QWidget#graphControls {{ background: transparent; }}
            QPushButton {{
                background: transparent;
                border: 1px solid transparent;
                border-radius: {r(11)}px;
                color: {t.text};
                padding: 5px 11px;
                font-family: '{_FONT_FAMILY}', sans-serif;
                font-size: 12px;
            }}
            QPushButton:hover {{ background: {t.tool_hover}; }}
            QPushButton:checked {{
                background: {css_color(_alpha(QColor(t.accent_fill), 165))};
                border-color: {css_color(_alpha(graph.accent, 150))};
                color: {t.accent_text};
                font-weight: 600;
            }}
            QFrame#graphSep {{
                background: {css_color(_alpha(QColor(t.text), 55))};
                border: none;
            }}
        """)

        for button, key in self._dots.items():
            color = graph.node.get(key) or graph.edge.get(key) or graph.accent
            button.setIcon(_dot_icon(QColor(color)))
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        painter = QPainter(self)
        card = QRectF(self.card_rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        paint_island(painter, card, self._tint, self._dark, self.RADIUS)
        painter.end()


def _dot_icon(color: QColor) -> QIcon:
    pixmap = blank_pixmap(9)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(_alpha(color, 255)))
    painter.drawEllipse(QPointF(4.5, 4.5), 4.0, 4.0)
    painter.end()
    return QIcon(pixmap)


# ── window ───────────────────────────────────────────────────────────


class _PreviewCard(QWidget):
    """The top of a hovered page, with its title. Never takes the mouse."""

    THUMB = QSize(224, 150)
    PAD = 8

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._theme: Optional[GraphTheme] = None
        self._pixmap: Optional[QPixmap] = None
        self._title = ""
        self.resize(self.THUMB.width() + 2 * self.PAD, self.THUMB.height() + 2 * self.PAD + 40)
        self.hide()

    def set_page(self, title: str, pixmap: Optional[QPixmap], theme: GraphTheme) -> None:
        self._title, self._pixmap, self._theme = title, pixmap, theme
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        t = self._theme
        if t is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        frame = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(_alpha(t.ink, 40), 1.0))
        p.setBrush(t.bg.lighter(112) if t.dark else t.bg.darker(103))
        p.drawRoundedRect(frame, 12, 12)

        shot = QRectF(self.PAD, self.PAD, self.THUMB.width(), self.THUMB.height())
        clip = QPainterPath()
        clip.addRoundedRect(shot, 7, 7)
        p.save()
        p.setClipPath(clip)
        p.fillRect(shot, t.bg)
        if self._pixmap is not None:
            p.drawPixmap(shot.topLeft(), self._pixmap)
        else:
            p.setPen(t.muted)
            p.drawText(shot, Qt.AlignmentFlag.AlignCenter, "No preview")
        p.restore()

        text = QRectF(self.PAD + 2, shot.bottom() + 6, self.THUMB.width() - 4, 18)
        font = QFont(self.font())
        font.setPixelSize(13)
        font.setWeight(QFont.Weight.DemiBold)
        p.setFont(font)
        p.setPen(t.ink)
        title = QFontMetricsF(font).elidedText(self._title or "Untitled", Qt.TextElideMode.ElideRight, text.width())
        p.drawText(text, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title)
        font.setPixelSize(11)
        font.setWeight(QFont.Weight.Normal)
        p.setFont(font)
        p.setPen(t.muted)
        p.drawText(text.translated(0, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Double-click to open")
        p.end()


class GraphWindow(QWidget):
    request_navigation = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("graphRoot")
        self.setWindowTitle("Notebook Graph")
        self.resize(900, 700)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._theme = build_theme(build(dark=True))
        self._notebook: Optional[Notebook] = None
        self._workspace = ""
        self._auto_fit = True
        self._thumbs: Dict[str, Optional[QPixmap]] = {}
        self._thumb_scene = None
        self._rendering = False  # the preview scene holds one page at a time
        self._previewed: Optional[GraphNode] = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.scene = GraphScene(self)
        self.scene.node_activated.connect(self.request_navigation)
        self.scene.hovered.connect(self._on_hovered)
        self.scene.stepped.connect(self._on_step)
        self.scene.settled.connect(self._on_settled)

        self.view = GraphView(self.scene, self)
        self.view.user_moved.connect(self._on_user_moved)
        layout.addWidget(self.view, 1)

        self._empty = QLabel(
            "Nothing to map yet.\nAdd a page — then [[links]] and #tags to wire it up.",
            self,
        )
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._empty.hide()

        self._card = _PreviewCard(self)
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(260)
        self._preview_timer.timeout.connect(self._show_preview)

        self.controls = _GraphControls(self)
        self.controls.btn_sections.toggled.connect(self._on_filters_changed)
        self.controls.btn_tags.toggled.connect(self._on_filters_changed)
        self.controls.btn_links.toggled.connect(self._on_filters_changed)
        self.controls.btn_freeze.toggled.connect(
            lambda frozen: self.scene.set_physics_enabled(not frozen)
        )
        self.controls.btn_fit.clicked.connect(self.view.fit)
        self.controls.btn_refresh.clicked.connect(self.refresh_graph)

        self.set_theme(build(dark=True))

    # ── theme ────────────────────────────────────────────────────
    def set_theme(self, theme: Theme) -> None:
        self._theme = build_theme(theme)
        self.scene.apply_theme(self._theme)
        self.controls.set_theme(theme, self._theme)
        # Scoped, not a blanket QWidget rule: an ancestor sheet would leak into
        # the controls island and flatten its glass.
        self.setStyleSheet(f"QWidget#graphRoot {{ background: {self._theme.bg.name()}; }}")
        self._empty.setStyleSheet(
            f"color: {self._theme.muted.name()}; font-size: 13px; background: transparent;"
        )

    # ── build ────────────────────────────────────────────────────
    def build_graph(self, notebook: Notebook, workspace: str = "") -> None:
        self._notebook = notebook
        self._workspace = workspace or ""
        self._thumbs = {}
        self._hide_preview()
        self.scene.clear_graph()

        # Storage-only sections (daily notes) are hidden from the sidebar, so
        # they stay out of the map too.
        sections = [s for s in notebook.sections if not s.hidden]
        rng = random.Random(0x9E37)  # deterministic: refresh keeps the same shape

        # A sub-section hangs off its parent, as a page hangs off its section;
        # only the top level goes round the ring.
        by_uid = {s.uid: s for s in sections}

        def parent_of(section: Section) -> Optional[Section]:
            return by_uid.get(section.parent_uid or "")

        def depth(section: Section) -> int:
            seen: Set[str] = set()
            while (parent := parent_of(section)) is not None and parent.uid not in seen:
                seen.add(section.uid)
                section = parent
            return len(seen)

        top = sum(1 for s in sections if parent_of(s) is None)
        section_nodes: Dict[str, GraphNode] = {}
        ring = max(180.0, 34.0 * max(1, top))
        slot = 0
        for section in sorted(sections, key=depth):
            node = GraphNode(section.uid, section.title, "section", self._theme)
            # Sections double as their own navigation target: remember the
            # first page so a double-click can open something.
            node.first_page_uid = section.pages[0].uid if section.pages else None
            parent = section_nodes.get(section.parent_uid or "")
            node.depth = 0 if parent is None else parent.depth + 1
            if parent is None:
                angle = 2 * math.pi * slot / max(1, top)
                centre, reach = QPointF(0.0, 0.0), ring
                slot += 1
            else:
                angle = rng.uniform(0.0, 2 * math.pi)
                centre, reach = parent.pos(), 110.0
            node.setPos(
                centre.x() + math.cos(angle) * reach + rng.uniform(-8, 8),
                centre.y() + math.sin(angle) * reach + rng.uniform(-8, 8),
            )
            self.scene.add_node(node)
            section_nodes[section.uid] = node
            if parent is not None:
                self.scene.add_edge(parent, node, "hierarchy")

        page_by_title: Dict[str, str] = {}
        page_nodes: Dict[str, GraphNode] = {}
        for section in sections:
            anchor = section_nodes[section.uid].pos()
            total = max(1, len(section.pages))
            for index, page in enumerate(section.pages):
                angle = 2 * math.pi * index / total
                node = GraphNode(page.uid, page.title, "page", self._theme)
                node.section_uid = section.uid
                node.setPos(
                    anchor.x() + math.cos(angle) * 74.0 + rng.uniform(-6, 6),
                    anchor.y() + math.sin(angle) * 74.0 + rng.uniform(-6, 6),
                )
                self.scene.add_node(node)
                self.scene.add_edge(section_nodes[section.uid], node, "hierarchy")
                page_nodes[page.uid] = node
                page_by_title.setdefault(page.title.strip(), page.uid)

        link_pattern = re.compile(r"\[\[(.*?)\]\]")
        tag_pattern = re.compile(r"#(\w+)")
        tag_nodes: Dict[str, GraphNode] = {}
        tag_ring = ring * 1.9 + 130.0

        for section in sections:
            for page in section.pages:
                source = page_nodes.get(page.uid)
                if source is None:
                    continue
                links: Set[str] = set()
                tags: Set[str] = set(getattr(page, "tags", []) or [])
                for box in page.text_boxes:
                    content = re.sub(r"<[^>]+>", "", box.html or "")
                    links.update(link_pattern.findall(content))
                    tags.update(tag_pattern.findall(content))

                for title in links:
                    target_uid = page_by_title.get(title.strip())
                    target = page_nodes.get(target_uid) if target_uid else None
                    if target is not None and target is not source:
                        self.scene.add_edge(source, target, "wikilink")

                # Structured links from the connections chip row. These carry a
                # uid, so unlike [[Title]] they survive a rename.
                for link in getattr(page, "links", None) or []:
                    pool = section_nodes if link.kind == "section" else page_nodes
                    target = pool.get(link.uid)
                    if target is not None and target is not source:
                        self.scene.add_edge(source, target, "wikilink")

                for name in tags:
                    if not name:
                        continue
                    node = tag_nodes.get(name)
                    if node is None:
                        angle = 2 * math.pi * len(tag_nodes) / 12.0
                        node = GraphNode(f"tag:{name}", name, "tag", self._theme)
                        node.setPos(
                            math.cos(angle) * tag_ring + rng.uniform(-30, 30),
                            math.sin(angle) * tag_ring + rng.uniform(-30, 30),
                        )
                        self.scene.add_node(node)
                        tag_nodes[name] = node
                    self.scene.add_edge(source, node, "tag-link")

        self.scene.snapshot_edges()
        self.scene.finalize()
        self._on_filters_changed()

        self._empty.setVisible(not self.scene.nodes)
        self._auto_fit = True
        QTimer.singleShot(0, self.view.fit)

    def refresh_graph(self) -> None:
        if self._notebook is not None:
            self.build_graph(self._notebook, self._workspace)

    # ── reactions ────────────────────────────────────────────────
    def _on_filters_changed(self, *_args) -> None:
        self.scene.set_visibility(
            self.controls.btn_sections.isChecked(),
            self.controls.btn_tags.isChecked(),
            self.controls.btn_links.isChecked(),
        )

    def _on_user_moved(self) -> None:
        self._auto_fit = False
        self._hide_preview()

    def _on_step(self) -> None:
        # Keep the camera framed while the cloud unfolds, then hand it over.
        if self._auto_fit and self.scene.alpha() > 0.25:
            self.view.fit()
        if self._card.isVisible():
            self._place_preview()

    # ── page preview ─────────────────────────────────────────────
    def _on_hovered(self, node: Optional[GraphNode]) -> None:
        if node is None or node.node_type != "page":
            self._hide_preview()
            return
        self._previewed = node
        self._preview_timer.start()

    def _hide_preview(self) -> None:
        self._preview_timer.stop()
        self._previewed = None
        self._card.hide()

    def _show_preview(self) -> None:
        node = self._previewed
        if node is None or node.scene() is not self.scene:
            return
        if self.scene.alpha() > HOVER_ALPHA:
            self._preview_timer.start()
            return
        if node.uid not in self._thumbs:
            if not self._rendering:
                self._render_thumb(node)
            return  # shown once it is drawn
        self._card.set_page(node.title, self._thumbs[node.uid], self._theme)
        self._place_preview()
        self._card.show()
        self._card.raise_()

    def _place_preview(self) -> None:
        node = self._previewed
        if node is None:
            return
        centre = self.view.mapTo(self, self.view.mapFromScene(node.scenePos()))
        reach = node.radius * self.view.zoom() + 10
        card = self._card.size()
        x = max(8, min(centre.x() - card.width() // 2, self.width() - card.width() - 8))
        y = centre.y() - reach - card.height()
        if y < 8:  # no room above: below the label instead
            y = centre.y() + reach + 22
        self._card.move(int(x), int(min(y, self.height() - card.height() - 8)))

    def _render_thumb(self, node: GraphNode) -> None:
        from ..core.page_export import build_export_scene, page_thumbnail

        thumbs = self._thumbs  # a rebuilt graph starts another

        def done(pixmap: Optional[QPixmap]) -> None:
            if is_deleted(self):
                return
            self._rendering = False
            thumbs[node.uid] = pixmap
            if not self._preview_timer.isActive():
                self._show_preview()

        page = None
        if self._notebook is not None and node.section_uid:
            page = self._notebook.find_page(node.section_uid, node.uid)
        if page is None or not page.file_path or not self._workspace:
            done(None)
            return
        if self._thumb_scene is None:
            self._thumb_scene = build_export_scene(dark=self._theme.dark, include_header=False)
        self._rendering = True
        try:
            page_thumbnail(
                self._thumb_scene, str(page.file_path), self._workspace,
                _PreviewCard.THUMB, self._theme.dark, self.devicePixelRatioF(), then=done,
            )
        except Exception as exc:  # noqa: BLE001 - a preview is never worth a crash
            print(f"Graph preview failed: {exc}")
            done(None)

    def _on_settled(self) -> None:
        if self._auto_fit:
            self.view.fit()

    # ── layout ───────────────────────────────────────────────────
    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(event)
        self._empty.setGeometry(self.rect())
        hint = self.controls.sizeHint()
        self.controls.resize(hint)
        self.controls.move(
            max(0, (self.width() - hint.width()) // 2),
            self.height() - hint.height() - 6,
        )
        self.controls.raise_()
        self.view.reserved_bottom = hint.height() - self.controls.PAD

    # ── lifecycle ────────────────────────────────────────────────
    def showEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().showEvent(event)
        self.scene.reheat(0.25)
        self.view.setFocus()

    def hideEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self.scene.idle()  # don't burn CPU behind the canvas
        self._hide_preview()
        if self._thumb_scene is not None:
            self._thumb_scene.clear_active_page()
            self._thumb_scene.deleteLater()
            self._thumb_scene = None
        super().hideEvent(event)
