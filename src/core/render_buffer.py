"""Off-screen viewport buffer — the canvas paints whole frames, cheaply.

Partial repaints and the scroll-blit both ask the display stack to keep pixels
the app did not just touch.  Qt's xcb backend implements them as a partial
``xcb_shm_put_image`` and an overlapping ``xcb_copy_area`` on the window's X
pixmap; under Xwayland that pixmap is GPU-backed via glamor, so a driver that
mishandles either one replays stale content — trails behind a rotating
selection, torn bands on a pan.  Nothing above the driver can detect it, and no
amount of correct damage tracking in the app prevents it.

So the canvas stopped asking.  Every frame repaints the whole viewport, and
this buffer is what keeps that affordable: it holds the rendered scene for the
viewport plus a margin, so a pan costs a blit plus one freshly exposed band.
The scroll that makes room for that band happens inside a pixmap we own, where
it is a plain memmove rather than an overlapping copy on a shared drawable.

That is the same bargain Xournal++ and the GTK4 note apps strike, and it is why
"redraw everything" is the cheap option for them and used to be the expensive
one here.

Under fractional display scaling the buffer has to satisfy two units at once —
see ``_lattice_step``, which is the whole reason this works at 1.25x.
"""

from __future__ import annotations

import math
import os
from fractions import Fraction

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QPainter, QPixmap, QTransform
from PySide6.QtWidgets import QGraphicsItem

# Per side, as a fraction of the viewport. Each step down is tried in turn when
# the one above would not fit the memory budget; below the last the buffer stays
# disengaged and the view renders live.
_MARGIN_STEPS = (0.25, 0.15, 0.10)

_DEFAULT_BUDGET_MB = 96

# Redrawn along the inner edge of a freshly exposed band, so the join with the
# content the scroll kept is covered by paint rather than by an argument about
# clip-edge rounding.
_BAND_OVERLAP_PX = 1


def _budget_bytes() -> int:
    raw = os.environ.get("PENULTIMATE_RENDER_BUFFER_MB")
    try:
        mb = int(raw) if raw else _DEFAULT_BUDGET_MB
    except ValueError:
        mb = _DEFAULT_BUDGET_MB
    return max(0, mb) * 1024 * 1024


def _whole(px: float) -> int:
    """Nearest whole pixel, rounding halves the same way every time."""
    return math.floor(px + 0.5)


def repaint_cached(item: QGraphicsItem) -> None:
    """Repaint an item whose look changed in place, in every cached copy of it.

    A DeviceCoordinateCache keeps a pixmap per painter — this buffer's
    ``scene.render`` and the view's live frames each get their own — but one
    record of what is dirty, and whichever paints next consumes it.  The other
    copy keeps the old pixels until the cache is rebuilt: a highlight that
    vanished, or recoloured text drawn in its old ink while the eraser rendered
    live.  Dropping the cache makes each painter redraw its copy whole.
    """
    mode = item.cacheMode()
    if mode != QGraphicsItem.CacheMode.NoCache:
        item.setCacheMode(QGraphicsItem.CacheMode.NoCache)
        item.setCacheMode(mode)
    item.update()


def _lattice_step(dpr: float) -> int | None:
    """Logical pixels per step of the grid the buffer may move along.

    Two units govern this buffer and they disagree under fractional scaling.
    Moving the *pixmap* is a memmove, so it happens in whole **device** pixels.
    But Qt rasterizes a cached item (``DeviceCoordinateCache``, which every
    stroke uses) at ``toAlignedRect`` of its position in **logical** pixels — so
    an item re-rendered at an anchor a fractional logical pixel away lands on a
    different pixel than the copy the scroll kept, and the join between them is
    a seam.  Measured at 1.25x/1.5x/1.75x: shifting the anchor by a whole device
    pixel that is a fraction of a logical one changes ~200/255 worth of pixels;
    shifting it by a distance whole in both units changes none.

    So the anchor moves only along the lattice where both units are whole: the
    denominator of the ratio, which is 1 at integer scaling (no constraint at
    all, the old behaviour exactly), 2 at 1.5x, and 4 at 1.25x and 1.75x.  The
    cost is that the margin re-centres to within a few logical pixels rather
    than exactly — against a margin of over a hundred, nothing.

    Returns None for a ratio with no usable lattice, which disengages the
    buffer; no real display scale does that.
    """
    if dpr <= 0.0:
        return None
    step = Fraction(dpr).limit_denominator(64).denominator
    if abs(step * dpr - round(step * dpr)) > 1e-6:
        return None
    return step


# Pixels a merged band may add before two passes are the cheaper choice.
_MERGE_SLACK_PX2 = 64 * 64


def _merge_bands(bands: list[QRect]) -> list[QRect]:
    """*bands*, with any two that cost no more drawn as one drawn as one.

    Each band is a whole pass of ``scene.render`` over every item under it,
    and a keystroke's line, caret and caret-before arrive as separate,
    overlapping bands of the same text box. A tall strip crossing a wide one
    stays two: their union is the box.
    """
    merged: list[QRect] = []
    for band in bands:
        i = 0
        while i < len(merged):
            other = merged[i]
            union = other.united(band)
            spare = union.width() * union.height() - (
                other.width() * other.height() + band.width() * band.height()
            )
            if spare <= _MERGE_SLACK_PX2:
                band = union
                merged.pop(i)
                i = 0
            else:
                i += 1
        merged.append(band)
    return merged


class ViewportRenderBuffer:
    """A viewport-plus-margin pixmap of the rendered scene, owned by one view.

    The view asks it to paint each frame; ``paint`` returning False means "I
    can't serve this one, render live" and is never an error.  Correctness
    never depends on the buffer being warm, engaged, or even allocated.
    """

    def __init__(self, view) -> None:
        self._view = view
        self._pix: QPixmap | None = None
        # scene -> buffer-logical-pixel. Same scale as the view's transform
        # whenever the buffer is valid; that invariant is what makes the blit a
        # pure translation and the offset a constant.
        self._anchor = QTransform()
        self._device = QSize()  # pixmap size, device px
        self._viewport_device = QSize()  # what it has to cover, device px
        self._dpr = 1.0
        self._step = 1  # logical px the anchor may move by; see _lattice_step
        self._margin = _MARGIN_STEPS[0]
        self._dirty = True
        #: Scene rectangles changed since the last blit, while the rest holds.
        self._pending: list[QRectF] = []
        self._bypass: set[str] = set()
        self._enabled = os.environ.get("PENULTIMATE_RENDER_BUFFER") != "0"
        self._budget = _budget_bytes()

    # ── Engagement ───────────────────────────────────────────────────

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if not self._enabled:
            self.discard()

    @property
    def enabled(self) -> bool:
        return self._enabled

    def begin_bypass(self, key: str) -> None:
        """Render live until *key* is released.

        Keyed rather than counted so a gesture whose item is torn down mid-drag
        can only ever leak its own hold.  Used for the gestures that mutate the
        scene every frame — drawing, transform drags, presentation — where
        re-rendering a margin the user never sees is pure waste.
        """
        self._bypass.add(key)

    def end_bypass(self, key: str) -> None:
        self._bypass.discard(key)
        # Whatever changed while we were not looking is not in the pixmap.
        self._dirty = True

    def is_engaged(self) -> bool:
        return self._enabled and not self._bypass

    def invalidate(self, scene_rects=None) -> None:
        """Mark what the scene changed; None means everything.

        A stroke landing used to throw the whole buffer away, and re-rendering
        a viewport and its margins at a phone's pixel density is a hitch of
        tens of milliseconds at every pen lift — exactly where the next stroke
        starts. Redrawing only the rectangles that changed costs the ink.

        An empty list is Qt saying nothing changed, and a whole-scene update
        arrives as the scene rect, which the size rule in _render_pending
        turns back into a full render.
        """
        if scene_rects is None:
            self._dirty = True
        if self._dirty:
            self._pending.clear()
            return
        self._pending.extend(QRectF(rect) for rect in scene_rects)

    def discard(self) -> None:
        self._pix = None
        self._dirty = True
        self._pending.clear()

    # ── Painting ─────────────────────────────────────────────────────

    def paint(self, painter: QPainter) -> bool:
        """Blit the buffer over the whole viewport. False ⇒ caller renders live."""
        if not self.is_engaged():
            return False
        view = self._view
        viewport = view.viewport()
        scene = view.scene()
        if viewport is None or scene is None:
            return False

        vt = view.viewportTransform()
        if not self._is_blittable(vt):
            return False
        if not self._ensure(viewport.size(), viewport.devicePixelRatioF()):
            return False

        if self._dirty or vt.m11() != self._anchor.m11():
            if not self._render_all(vt):
                return False
        else:
            # Before any re-anchor: the rectangles are where the content was
            # when it changed, and a scroll would carry them off.
            if self._pending and not self._render_pending(vt):
                return False
            if not self._covers(self._blit_offset(vt)) and not self._reanchor(vt):
                return False

        pix = self._pix
        if pix is None:
            return False
        offset = self._blit_offset(vt)
        if not self._covers(offset):
            return False  # would leave a gap; live rendering will not
        self._blit(painter, pix, offset)
        return True

    def _blit(self, painter: QPainter, pix: QPixmap, offset: QPoint) -> None:
        """Copy the buffer over the viewport — the frame's one hot operation.

        Qt reaches the raster engine's straight copy only when the destination
        lands on whole pixels of the coordinate system the *painter* counts in,
        which is logical ones.  At a fractional ratio an offset that is whole in
        device pixels is fractional there, and the blit quietly degrades into a
        general transformed draw: measured 3.4x the cost at 1.25x and 1.5x
        (0.98 ms against 0.29 ms for a 1750x1125 copy), for a result no
        different.  So the painter is put into device pixels for the copy and
        the pixmap is reinterpreted to match.  It carries the ratio the rest of
        the time because that is what makes Qt rasterize cached items into it on
        the same grid a live render would use — see _lattice_step.
        """
        painter.save()
        pix.setDevicePixelRatio(1.0)
        try:
            painter.setTransform(QTransform.fromScale(1.0 / self._dpr, 1.0 / self._dpr))
            painter.drawPixmap(QPointF(offset), pix)
        finally:
            pix.setDevicePixelRatio(self._dpr)
            painter.restore()

    @staticmethod
    def _is_blittable(vt: QTransform) -> bool:
        # Rotation or shear would make the blit a resample and the offset no
        # longer a constant; the view never applies either, but a caller might.
        return vt.m12() == 0.0 and vt.m21() == 0.0 and vt.m11() == vt.m22()

    def _blit_offset(self, vt: QTransform) -> QPoint:
        """Where the buffer's top-left sits in the viewport, in whole device px.

        Both transforms are scale-plus-translate at the same scale while the
        buffer is valid, so their difference is the translation and nothing
        else.  That difference is a whole number of device pixels only when the
        display scaling is integral: at 1.25x a one-pixel scroll moves the view
        by 1.25 device pixels, and no arrangement of a rasterized buffer can
        express the quarter.  Rounding it here is what makes the fraction
        harmless — the whole frame lands at most half a device pixel from where
        a live render would put it, uniformly, with the buffer's own pixel grid
        still exactly aligned to the screen's.  Leaving the fraction in instead
        costs a resampled blit and a torn column at the viewport edge, which is
        what fractional scaling used to fall back to live rendering to avoid.
        """
        return QPoint(
            _whole((vt.dx() - self._anchor.dx()) * self._dpr),
            _whole((vt.dy() - self._anchor.dy()) * self._dpr),
        )

    def _covers(self, offset: QPoint) -> bool:
        return (
            offset.x() <= 0
            and offset.y() <= 0
            and offset.x() + self._device.width() >= self._viewport_device.width()
            and offset.y() + self._device.height() >= self._viewport_device.height()
        )

    # ── Allocation ───────────────────────────────────────────────────

    def _ensure(self, size: QSize, dpr: float) -> bool:
        """Allocate (or keep) a pixmap for this viewport size and DPR."""
        step = _lattice_step(dpr)
        if size.isEmpty() or step is None:
            self.discard()
            return False
        # What the viewport's own backing store is: the buffer has to cover
        # every one of those pixels, and at a fractional ratio the logical size
        # times the ratio is not itself whole.
        viewport_device = QSize(_whole(size.width() * dpr), _whole(size.height() * dpr))
        fitted = self._fit(viewport_device)
        if fitted is None:
            self.discard()
            return False
        margin, device = fitted
        if (
            self._pix is not None
            and self._device == device
            and self._viewport_device == viewport_device
            and self._dpr == dpr
            and self._margin == margin
        ):
            return True
        pix = QPixmap(device)
        if pix.isNull():
            self.discard()
            return False
        pix.setDevicePixelRatio(dpr)
        self._pix = pix
        self._device = device
        self._viewport_device = viewport_device
        self._dpr = dpr
        self._step = step
        self._margin = margin
        self._dirty = True
        return True

    def _fit(self, viewport_device: QSize) -> tuple[float, QSize] | None:
        for margin in _MARGIN_STEPS:
            device = QSize(
                math.ceil(viewport_device.width() * (1.0 + 2.0 * margin)),
                math.ceil(viewport_device.height() * (1.0 + 2.0 * margin)),
            )
            if device.width() * device.height() * 4 <= self._budget:
                return margin, device
        return None

    def _margin_device(self) -> QPoint:
        """Half the surplus, in whole device pixels, per side."""
        return QPoint(
            (self._device.width() - self._viewport_device.width()) // 2,
            (self._device.height() - self._viewport_device.height()) // 2,
        )

    # ── Rendering ────────────────────────────────────────────────────

    @staticmethod
    def _shifted(t: QTransform, dx: float, dy: float) -> QTransform:
        return QTransform(
            t.m11(), t.m12(), t.m13(),
            t.m21(), t.m22(), t.m23(),
            t.dx() + dx, t.dy() + dy, t.m33(),
        )

    def _margin_logical(self) -> QPointF:
        margin = self._margin_device()
        return QPointF(margin.x() / self._dpr, margin.y() / self._dpr)

    def _render_all(self, vt: QTransform) -> bool:
        """Re-render the whole buffer, anchored around the viewport.

        The offset from the view's own transform is a whole number of logical
        pixels, which is what makes a buffered frame identical to a live one
        rather than merely close: every cached item lands on the same pixel it
        would have live.  Panning only ever adds whole logical pixels to that
        offset, so the property holds until the next full render.
        """
        if self._pix is None:
            return False
        self._pending.clear()
        margin = self._margin_logical()
        self._anchor = self._shifted(vt, _whole(margin.x()), _whole(margin.y()))
        ok = self._render_rects([QRect(QPoint(0, 0), self._device)])
        self._dirty = not ok
        return ok

    #: Logical px added round a changed rectangle, for the antialiased edge.
    _CHANGE_SLACK_PX = 3

    def _render_pending(self, vt: QTransform) -> bool:
        """Redraw only the rectangles the scene said changed.

        Past half the buffer the bookkeeping buys nothing, so that is a whole
        render instead.
        """
        rects, self._pending = self._pending, []
        scale = self._dpr
        slack = self._CHANGE_SLACK_PX * scale
        whole = QRect(QPoint(0, 0), self._device)
        bands: list[QRect] = []
        area = 0
        for scene_rect in rects:
            logical = self._anchor.mapRect(scene_rect)
            band = (
                QRectF(
                    logical.x() * scale,
                    logical.y() * scale,
                    logical.width() * scale,
                    logical.height() * scale,
                )
                .adjusted(-slack, -slack, slack, slack)
                .toAlignedRect()
                .intersected(whole)
            )
            if not band.isEmpty():
                bands.append(band)
                area += band.width() * band.height()
        if area * 2 > whole.width() * whole.height():
            return self._render_all(vt)
        ok = self._render_rects(_merge_bands(bands))
        self._dirty = not ok
        return ok

    def _reanchor(self, vt: QTransform) -> bool:
        """Shift the buffer back around the viewport, redrawing what that exposes."""
        pix = self._pix
        if pix is None:
            return False

        # Where the margin would be centred again, quantized to the lattice: a
        # whole number of steps is whole in both device pixels (so the pixmap
        # can actually move by it) and logical ones (so the band redrawn at the
        # new anchor joins the scrolled content without a seam).
        step = self._step
        margin = self._margin_logical()
        nx = round((vt.dx() + margin.x() - self._anchor.dx()) / step)
        ny = round((vt.dy() + margin.y() - self._anchor.dy()) / step)
        dx = _whole(nx * step * self._dpr)
        dy = _whole(ny * step * self._dpr)
        w, h = self._device.width(), self._device.height()
        if abs(dx) >= w or abs(dy) >= h:
            return self._render_all(vt)  # nothing worth keeping
        if dx == 0 and dy == 0:
            return True

        pix.scroll(dx, dy, QRect(0, 0, w, h))
        self._anchor = self._shifted(self._anchor, nx * step, ny * step)

        # The two bands the scroll vacated, widened by the overlap. They meet at
        # one corner; drawing that twice is cheaper than reasoning about it.
        pad = _BAND_OVERLAP_PX
        bands = []
        if dx > 0:
            bands.append(QRect(0, 0, min(dx + pad, w), h))
        elif dx < 0:
            bands.append(QRect(max(w + dx - pad, 0), 0, min(-dx + pad, w), h))
        if dy > 0:
            bands.append(QRect(0, 0, w, min(dy + pad, h)))
        elif dy < 0:
            bands.append(QRect(0, max(h + dy - pad, 0), w, min(-dy + pad, h)))

        ok = self._render_rects(bands)
        if not ok:
            self._dirty = True
        return ok

    def _render_rects(self, rects: list[QRect]) -> bool:
        """Redraw the scene into *rects*, given in the pixmap's device pixels."""
        pix = self._pix
        scene = self._view.scene()
        if pix is None or scene is None:
            return False
        if not rects:
            return True
        inverted, ok = self._anchor.inverted()
        if not ok:
            return False

        scale = self._dpr
        painter = QPainter(pix)
        if not painter.isActive():
            return False
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        try:
            # The interactive foreground (pen ring, ruler, add-page button) is
            # painted live over every blit instead, so it stays crisp and does
            # not smear when the buffer is reused across a pan.
            with scene.suppress_foreground():
                for band in rects:
                    # The painter is in the pixmap's logical coordinates; the
                    # band is in its pixels. Whole device pixels in means a clip
                    # edge on a pixel boundary out, at any device pixel ratio.
                    rect = QRectF(
                        band.x() / scale,
                        band.y() / scale,
                        band.width() / scale,
                        band.height() / scale,
                    )
                    painter.setClipRect(rect)
                    # drawBackground can return without filling (no page bounds
                    # yet), which would leave whatever the scroll dragged in.
                    painter.fillRect(rect, scene.surround_color())
                    scene.render(
                        painter,
                        rect,
                        inverted.mapRect(rect),
                        Qt.AspectRatioMode.IgnoreAspectRatio,
                    )
        finally:
            painter.end()
        return True
