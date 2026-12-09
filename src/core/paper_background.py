"""The paper under a page: its fill, its sheets, and the ruling printed on them.

Pure painting from a page to a painter. The scene owns one and hands it the
page on every drawBackground; nothing here knows about items, tools or views.
"""

from __future__ import annotations

import math
from collections.abc import Callable

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QPaintEngine,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)

from ..model.page import COLUMN_LAYOUTS, BackgroundStyle, Page
from . import page_bounds

GRID_SPACING = 25.0  # px between grid lines / dots

# Ceiling on a background pattern tile, device px per side. Fractional display
# scaling needs several periods per tile to land on the pixel grid, and at a
# deep zoom several periods is a big pixmap for little gain.
_MAX_TILE_PX = 384

# The ruling a person can turn up or down, and how far, as a multiple of how
# far each stands from the paper in the theme. Mixed rather than made
# translucent: the tiles and the print path both expect opaque colours.
_RULING = ("grid", "dot_grid", "lined", "rule", "music")
_ruling_strength = 1.0


def set_ruling_strength(strength: float) -> None:
    """Applies to papers from their next set_colors (CanvasScene.refresh_paper)."""
    global _ruling_strength
    _ruling_strength = max(0.0, float(strength))


def _strengthened(colors: dict) -> dict:
    if _ruling_strength == 1.0:
        return dict(colors)
    paper = QColor(colors["page_fill"])
    out = dict(colors)
    for key in _RULING:
        line = QColor(colors[key])
        mix = [
            round(min(255.0, max(0.0, a + (b - a) * _ruling_strength)))
            for a, b in zip(paper.getRgb()[:3], line.getRgb()[:3])
        ]
        out[key] = QColor(*mix).name()
    return out


# ── Pattern level-of-detail ──────────────────────────────────────────
# Each pattern element (dot/line) is rasterized individually with
# antialiasing, so cost scales with the *count* of visible elements — not
# the number of draw calls.  When zoomed out far enough that elements fall
# below a few device px apart they read as sub-pixel mush anyway, so the
# spacing is doubled until elements stay at least ~min_px apart on screen.
# This caps the worst case (a whole zoomed-out viewport went 20–50 ms/frame
# → ~5 ms) and leaves normal zooms (≳0.4×) pixel-identical.  Draw calls are
# also batched (one drawPoints/drawLines) to drop per-call Python overhead.


def _lod_spacing(base: float, scale: float, min_px: float) -> float:
    sp = base
    if scale > 1e-6:
        while sp * scale < min_px:
            sp *= 2.0
    return sp


def _device_scale(painter: QPainter) -> float:
    t = painter.transform()
    return math.hypot(t.m11(), t.m12()) or 1.0


# On raster targets (the viewport, PNG exports) periodic patterns are
# painted by tiling one pre-rendered period across the visible rect in
# scene space: one blit instead of thousands of antialiased vector
# elements (~14 ms → ~3 ms for a full dot-grid viewport pass, and it's
# most of every scroll/zoom background repaint).  The tile is rasterized
# at the current device resolution and given a devicePixelRatio that makes
# its logical size exactly one period, so tiling stays mathematically
# anchored to the scene grid at any zoom — no cumulative drift.  Vector
# targets (PDF export) keep the loop-drawn elements: a tiled bitmap would
# print pixelated.
def _is_raster_target(painter: QPainter) -> bool:
    engine = painter.paintEngine()
    return engine is not None and engine.type() == QPaintEngine.Type.Raster


def _target_scale(painter: QPainter) -> float:
    """Device pixels per scene unit — zoom *and* the display's own scaling.

    ``_device_scale`` deliberately stops at logical pixels because that is
    the unit the level-of-detail thresholds are written in.  Rasterizing to
    it is a different question and the tile got it wrong: on a 2x display it
    was drawn at half the resolution it would be shown at and Qt scaled it
    up, which is why the grid read softer there than the loop-drawn version
    it replaced (measured 12-28/255 against it at 2x, worse at 3x).
    """
    device = painter.device()
    dpr = device.devicePixelRatioF() if device is not None else 1.0
    return _device_scale(painter) * (dpr or 1.0)


def _tile_periods(sp: float, scale: float, limit: int = 8) -> int:
    """Periods to bake into one tile so its edge lands on a whole pixel.

    A one-period tile only does when ``sp * scale`` is itself whole, which
    it is at integer display scaling and is not at 1.25x: there a 25-unit
    grid is 31.25 device pixels, the tile rounds to 31, and Qt then resizes
    every repetition by that 0.8% — the pattern comes out soft and each cell
    differently so.  Four periods at 1.25x measure exactly whole, two at
    1.5x, and the tile is drawn 1:1.  An arbitrary zoom has no such period,
    and falls back to the single cell it uses today — as does one zoomed far
    enough in that several periods would be a large pixmap, where the cells
    are big and sparse and there was little to win by tiling anyway.
    """
    period = sp * scale
    for n in range(1, limit + 1):
        if n * period > _MAX_TILE_PX:
            break
        if abs(n * period - round(n * period)) < 1e-6 * max(1.0, n * period):
            return n
    return 1


def _draw_pattern_tiled(
    painter: QPainter,
    rect: QRectF,
    span: float,
    tile: QPixmap,
    off: float,
) -> None:
    # Offset the tiling so each cell's element lands on integer multiples
    # of sp, where the loop-drawn patterns put them.
    left = math.floor(rect.left() / span) * span - off
    top = math.floor(rect.top() / span) * span - off
    target = QRectF(left, top, rect.right() - left + span, rect.bottom() - top + span)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.drawTiledPixmap(target, tile, QPointF(0.0, 0.0))
    painter.restore()


class PaperBackground:
    """Paints pages in one theme's colours, caching what repaints reuse."""

    def __init__(self, colors: dict) -> None:
        # Pre-rendered pattern tiles, keyed by (pattern, spacing, device px,
        # periods) — dropped with the colours they were drawn in.
        self._tiles: dict[tuple, QPixmap] = {}
        self._custom_path: str | None = None
        self._custom: QPixmap | None = None
        self.set_colors(colors)

    def set_colors(self, colors: dict) -> None:
        """Take a scene palette, and pre-build what paint() fills with.

        The palette holds hex strings, so every fill re-parsed one per paint
        and the sheet border pen was rebuilt *inside* the per-sheet loop.
        These are set once per theme change instead. The pattern drawers keep
        parsing their own — pre-building those measured as a no-op.
        """
        self._colors = _strengthened(colors)
        self._paint = {
            "empty": QColor(colors["empty"]),
            "fixed_workspace": QColor(colors["fixed_workspace"]),
            "page_fill": QColor(colors["page_fill"]),
            "template_surround": QColor(colors["template_surround"]),
            "template_strip": QColor(colors["template_strip"]),
            "fixed_border_pen": QPen(QColor(colors["fixed_border"]), 1.2),
            "template_border_pen": QPen(QColor(colors["template_border"]), 1.0),
        }
        self._tiles.clear()

    def paper_regions(
        self, page: Page, rect: QRectF
    ) -> tuple[QColor, list[QRectF], QColor]:
        """For a small picture of *page* over *rect*: the desk's colour, where
        the paper lies on it, and the paper's colour — what paint() fills,
        without the ruling."""
        paint = self._paint
        sheets = page.sheet_rects()
        if page.size_px is not None and sheets:
            return (
                QColor(paint["fixed_workspace"]),
                [QRectF(*sheet) for sheet in sheets],
                QColor(paint["page_fill"]),
            )
        template = page.layout_template_size_px
        if template is not None and page.layout in COLUMN_LAYOUTS:
            strip = QRectF(0.0, rect.top(), float(template[0]), rect.height())
            return (
                QColor(paint["template_surround"]),
                [strip],
                QColor(paint["template_strip"]),
            )
        return QColor(paint["page_fill"]), [], QColor(paint["page_fill"])

    def surround_color(self, page: Page | None) -> QColor:
        """The colour past the page content — what the view fills freshly
        exposed edges with during its zoom-preview blit."""
        if page is None:
            return QColor(self._colors["empty"])
        if page.size_px is not None:
            return QColor(self._colors["fixed_workspace"])
        if (
            page.layout_template_size_px is not None
            and page.layout in COLUMN_LAYOUTS
        ):
            return QColor(self._colors["template_surround"])
        return QColor(self._colors["page_fill"])

    def paint(  # noqa: C901
        self,
        painter: QPainter,
        rect: QRectF,
        page: Page | None,
        scene_rect: Callable[[], QRectF],
    ) -> None:
        """Paint the exposed *rect* of *page*: surround, sheets, ruling.

        *scene_rect* is asked only by a custom image on paper without edges,
        which is stretched over the whole scene.
        """
        paint = self._paint
        if page is None:
            painter.fillRect(rect, paint["empty"])
            return

        page_rect = page_bounds.page_rect(page)
        clip_applied = False
        if page_rect is not None:
            sheets = page.sheet_rects()
            # A viewport sitting entirely inside one sheet — the zoom people
            # write at — is about to have every one of its pixels filled with
            # the opaque page colour. The workspace colour under that, and the
            # sheet's drop shadow, are then a whole viewport of paint each that
            # nothing ever sees.
            #
            # Only the whole-viewport case is worth skipping. Filling just the
            # margin the sheet leaves was measured *slower* than filling
            # everything: a fillRect covering the clip is a memset, and a
            # handful of antialiased bands adding up to less area are not.
            enclosed = any(
                x <= rect.left()
                and y <= rect.top()
                and x + w >= rect.right()
                and y + h >= rect.bottom()
                for x, y, w, h in sheets
            )
            if not enclosed:
                painter.fillRect(rect, paint["fixed_workspace"])

            clip_path = QPainterPath()
            page_fill = paint["page_fill"]
            shadow = self._colors["fixed_shadow"]
            border_pen = paint["fixed_border_pen"]

            for x, y, sheet_w, sheet_h in sheets:
                sheet_rect = QRectF(x, y, sheet_w, sheet_h)
                # A sheet outside the exposed rect can neither be painted nor
                # narrow the clip (the painter is already clipped to rect and
                # every pattern draws inside `visible`), so it is skipped whole
                # — a 30-sheet page was rebuilding a 30-rect path per paint.
                if not rect.intersects(sheet_rect):
                    continue

                if not enclosed:
                    painter.fillRect(sheet_rect.translated(2.0, 3.0), shadow)
                painter.fillRect(sheet_rect, page_fill)

                painter.setPen(border_pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(sheet_rect)

                clip_path.addRect(sheet_rect)

            visible = rect.intersected(page_rect)
            if visible.isEmpty():
                return
            painter.save()
            painter.setClipPath(clip_path)
            clip_applied = True
        else:
            template_size = page.layout_template_size_px
            if template_size is not None and page.layout in COLUMN_LAYOUTS:
                strip_width = float(template_size[0])
                strip_rect = QRectF(0.0, rect.top(), strip_width, rect.height())
                visible = rect.intersected(strip_rect)

                # Only the gutters get the surround colour. Filling the whole
                # exposed rect and then painting the strip back over it meant
                # repainting ~90% of the frame twice at a typical zoom.
                surround = paint["template_surround"]
                left_w = max(0.0, min(rect.right(), 0.0) - rect.left())
                if left_w > 0.0:
                    painter.fillRect(
                        QRectF(rect.left(), rect.top(), left_w, rect.height()), surround
                    )
                right_x = max(rect.left(), strip_width)
                right_w = max(0.0, rect.right() - right_x)
                if right_w > 0.0:
                    painter.fillRect(
                        QRectF(right_x, rect.top(), right_w, rect.height()), surround
                    )
                if not visible.isEmpty():
                    painter.fillRect(visible, paint["template_strip"])

                painter.setPen(paint["template_border_pen"])
                painter.drawLine(
                    QLineF(QPointF(0.0, rect.top()), QPointF(0.0, rect.bottom()))
                )
                painter.drawLine(
                    QLineF(
                        QPointF(strip_width, rect.top()),
                        QPointF(strip_width, rect.bottom()),
                    )
                )

                painter.save()
                painter.setClipRect(strip_rect)
                clip_applied = True
            else:
                painter.fillRect(rect, paint["page_fill"])
                visible = rect

        style = page.background
        if style == BackgroundStyle.GRID:
            self._draw_grid(painter, visible)
        elif style == BackgroundStyle.DOT_GRID:
            self._draw_dot_grid(painter, visible)
        elif style == BackgroundStyle.LINED:
            self._draw_lined(painter, visible)
        elif style == BackgroundStyle.CORNELL:
            self._draw_cornell(painter, visible, page_rect)
        elif style == BackgroundStyle.SQUARES:
            self._draw_squares(painter, visible)
        elif style == BackgroundStyle.MUSIC_LINES:
            self._draw_music_lines(painter, visible)
        elif style == BackgroundStyle.CUSTOM:
            self._draw_custom_background(painter, page, scene_rect)

        if clip_applied:
            painter.restore()

    # ── Periodic patterns ────────────────────────────────────────────

    def _pattern_tile(
        self,
        kind: str,
        sp: float,
        scale: float,
        draw_cells: Callable[[QPainter, float, list[float], float], None],
    ) -> tuple[QPixmap, float, float]:
        """Return (tile, logical offset of the first element, tiling period).

        The first element is drawn at an *integer* pixel coordinate inside the
        tile — the loop-drawn patterns land on integer device positions at the
        common zoom stops, and matching that phase keeps the antialiasing
        character (e.g. a 0.5 px grid line feathering across two pixels)
        identical.  Any further elements sit at the true fractional period after
        it, which is what the loop-drawn pattern would have done too.
        """
        scale = max(scale, 1e-3)
        periods = _tile_periods(sp, scale)
        period_px = sp * scale
        ipx = max(2, round(periods * period_px))
        epx = float(round(period_px) // 2)  # first element, device px
        positions = [epx + i * period_px for i in range(periods)]
        span = periods * sp  # tiling period, scene units
        dpr = ipx / span  # device px per scene unit inside the tile
        key = (kind, round(sp, 3), ipx, periods)
        tile = self._tiles.get(key)
        if tile is None:
            tile = QPixmap(ipx, ipx)
            tile.fill(Qt.GlobalColor.transparent)
            p = QPainter(tile)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            draw_cells(p, float(ipx), positions, dpr)
            p.end()
            tile.setDevicePixelRatio(dpr)
            # Fewer entries than before, because each is now up to a whole
            # display ratio larger per side; a handful are live at any moment.
            if len(self._tiles) > 16:
                self._tiles.clear()
            self._tiles[key] = tile
        return tile, epx / dpr, span

    def _draw_grid(self, painter: QPainter, rect: QRectF) -> None:
        color = QColor(self._colors["grid"])
        scale = _device_scale(painter)
        sp = _lod_spacing(GRID_SPACING, scale, 8.0)

        if _is_raster_target(painter):

            def cells(p: QPainter, size: float, at: list[float], dpr: float) -> None:
                p.setPen(QPen(color, 0.5 * dpr))
                for e in at:
                    p.drawLine(QLineF(e, 0.0, e, size))
                    p.drawLine(QLineF(0.0, e, size, e))

            tile, off, span = self._pattern_tile(
                "grid", sp, _target_scale(painter), cells
            )
            _draw_pattern_tiled(painter, rect, span, tile, off)
            return

        painter.setPen(QPen(color, 0.5))

        left = math.floor(rect.left() / sp) * sp
        top = math.floor(rect.top() / sp) * sp
        right = rect.right()
        bottom = rect.bottom()

        lines: list[QLineF] = []
        x = left
        while x <= right:
            lines.append(QLineF(x, rect.top(), x, rect.bottom()))
            x += sp
        y = top
        while y <= bottom:
            lines.append(QLineF(rect.left(), y, rect.right(), y))
            y += sp
        if lines:
            painter.drawLines(lines)

    def _draw_dot_grid(self, painter: QPainter, rect: QRectF) -> None:
        color = QColor(self._colors["dot_grid"])
        scale = _device_scale(painter)
        sp = _lod_spacing(GRID_SPACING, scale, 9.0)

        if _is_raster_target(painter):

            def cells(p: QPainter, size: float, at: list[float], dpr: float) -> None:
                p.setPen(
                    QPen(
                        color,
                        2.0 * dpr,
                        Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap,
                    )
                )
                for y in at:
                    for x in at:
                        p.drawPoint(QPointF(x, y))

            tile, off, span = self._pattern_tile(
                "dot", sp, _target_scale(painter), cells
            )
            _draw_pattern_tiled(painter, rect, span, tile, off)
            return

        painter.setPen(QPen(color, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))

        left = math.floor(rect.left() / sp) * sp
        top = math.floor(rect.top() / sp) * sp
        right = rect.right()
        bottom = rect.bottom()

        dots = QPolygonF()
        y = top
        while y <= bottom:
            x = left
            while x <= right:
                dots.append(QPointF(x, y))
                x += sp
            y += sp
        if not dots.isEmpty():
            painter.drawPoints(dots)

    def _draw_squares(self, painter: QPainter, rect: QRectF) -> None:
        color = QColor(self._colors["dot_grid"])
        scale = _device_scale(painter)
        sp = _lod_spacing(GRID_SPACING, scale, 9.0)
        square_size = 2.4

        if _is_raster_target(painter):

            def cells(p: QPainter, size: float, at: list[float], dpr: float) -> None:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(color)
                half = square_size * dpr / 2.0
                for y in at:
                    for x in at:
                        p.drawRect(QRectF(x - half, y - half, 2.0 * half, 2.0 * half))

            tile, off, span = self._pattern_tile(
                "squares", sp, _target_scale(painter), cells
            )
            _draw_pattern_tiled(painter, rect, span, tile, off)
            return

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)

        left = math.floor(rect.left() / sp) * sp
        top = math.floor(rect.top() / sp) * sp
        right = rect.right()
        bottom = rect.bottom()

        squares: list[QRectF] = []
        y = top
        while y <= bottom:
            x = left
            while x <= right:
                squares.append(
                    QRectF(
                        x - square_size / 2.0,
                        y - square_size / 2.0,
                        square_size,
                        square_size,
                    )
                )
                x += sp
            y += sp
        if squares:
            painter.drawRects(squares)

    def _draw_lined(self, painter: QPainter, rect: QRectF) -> None:
        color = QColor(self._colors["lined"])
        scale = _device_scale(painter)
        base = GRID_SPACING * 1.2  # slightly wider for lines
        sp = _lod_spacing(base, scale, 6.0)

        if _is_raster_target(painter):

            def cells(p: QPainter, size: float, at: list[float], dpr: float) -> None:
                p.setPen(QPen(color, 0.8 * dpr))
                for y in at:
                    p.drawLine(QLineF(0.0, y, size, y))

            tile, off, span = self._pattern_tile(
                "lined", sp, _target_scale(painter), cells
            )
            _draw_pattern_tiled(painter, rect, span, tile, off)
            return

        painter.setPen(QPen(color, 0.8))

        top = math.floor(rect.top() / sp) * sp
        bottom = rect.bottom()

        lines: list[QLineF] = []
        y = top
        while y <= bottom:
            lines.append(QLineF(rect.left(), y, rect.right(), y))
            y += sp
        if lines:
            painter.drawLines(lines)

    # ── Whole-page layouts ───────────────────────────────────────────

    def _draw_cornell(
        self, painter: QPainter, rect: QRectF, bounds: QRectF | None
    ) -> None:
        title_y = 120.0
        summary_margin = 150.0
        cue_width = 170.0

        if bounds is None:
            bottom_y = max(rect.bottom(), title_y + 1000.0)
            page_left = rect.left()
            page_right = rect.right()
            page_top = rect.top()
        else:
            bottom_y = bounds.bottom() - summary_margin
            page_left = bounds.left()
            page_right = bounds.right()
            page_top = bounds.top()

        rule_pen = QPen(QColor(self._colors["rule"]), 1.2)
        painter.setPen(rule_pen)

        painter.drawLine(
            QLineF(page_left, page_top + title_y, page_right, page_top + title_y)
        )

        if bounds is not None:
            painter.drawLine(QLineF(page_left, bottom_y, page_right, bottom_y))

        painter.drawLine(
            QLineF(
                page_left + cue_width,
                page_top + title_y,
                page_left + cue_width,
                bottom_y,
            )
        )

        notes_rect = QRectF(
            page_left + cue_width,
            page_top + title_y,
            page_right - (page_left + cue_width),
            bottom_y - (page_top + title_y),
        )

        visible_notes_rect = rect.intersected(notes_rect)
        if not visible_notes_rect.isEmpty():
            pen = QPen(QColor(self._colors["lined"]), 0.8)
            painter.setPen(pen)
            sp = GRID_SPACING * 1.2

            top = math.ceil((page_top + title_y) / sp) * sp
            lines: list[QLineF] = []
            y = top
            while y <= bottom_y:
                if visible_notes_rect.top() <= y <= visible_notes_rect.bottom():
                    lines.append(QLineF(notes_rect.left(), y, notes_rect.right(), y))
                y += sp
            if lines:
                painter.drawLines(lines)

    def _draw_music_lines(self, painter: QPainter, rect: QRectF) -> None:
        pen = QPen(QColor(self._colors["music"]), 0.8)
        painter.setPen(pen)
        line_gap = 12.0
        group_gap = 28.0
        group_height = line_gap * 4
        pitch = group_height + group_gap

        start = math.floor(rect.top() / pitch) * pitch
        lines: list[QLineF] = []
        y = start
        while y <= rect.bottom():
            for i in range(5):
                ly = y + i * line_gap
                lines.append(QLineF(rect.left(), ly, rect.right(), ly))
            y += pitch
        if lines:
            painter.drawLines(lines)

    def _draw_custom_background(
        self, painter: QPainter, page: Page, scene_rect: Callable[[], QRectF]
    ) -> None:
        image_path = page.background_image_file()
        if not image_path:
            return

        pix = self._load_custom_background(image_path)
        if pix is None or pix.isNull():
            return

        if page.size_px is not None:
            w, h = page.size_px
            target_rect = QRectF(0, 0, w, h)
        else:
            target_rect = scene_rect()
            template_size = page.layout_template_size_px
            if page.layout in COLUMN_LAYOUTS and template_size is not None:
                target_rect = QRectF(
                    0.0,
                    target_rect.top(),
                    float(template_size[0]),
                    target_rect.height(),
                )

        scaled = pix.scaled(
            target_rect.size().toSize(),
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        painter.drawPixmap(target_rect.toRect(), scaled)

    def _load_custom_background(self, image_path: str) -> QPixmap | None:
        if self._custom_path == image_path:
            return self._custom
        pix = QPixmap(image_path)
        self._custom_path = image_path
        self._custom = pix if not pix.isNull() else None
        return self._custom
