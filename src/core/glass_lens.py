"""What a glass surface shows of the page behind it: colour lifted, edges bent.

Two things make a frosted panel read as glass rather than tinted plastic: the
colour behind it comes through (vibrancy), and near the edge the page bends
the way it would through a lens — the bevel samples from further in, so ink
crossing the edge curves into it instead of stopping at a seam.

Both depend only on the backdrop snapshot and the panel's size, so they are
baked once into a pixmap and every repaint after that is one blit — a hover
pill animating across a menu costs no more than drawing an image.

The work is done well below device resolution and scaled up after: every
backdrop arrives already blurred, so there is no detail up there to keep.
"""
from __future__ import annotations

import math
from collections import OrderedDict
from functools import lru_cache

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap

LENS_DEPTH = 12.0  # how far in from the edge the bevel reaches, logical px
LENS_PULL = 6.0  # how far inward the very edge samples from, logical px
VIBRANCY = 1.4  # saturation multiplier for what shows through
# Fraction of logical resolution the bake works at. Callers blur their
# backdrops by ~8 logical px, so half resolution loses nothing to see.
WORK_SCALE = 0.5

# Each is a full-resolution copy of a panel's backdrop, which for a large
# panel at 2.6x is ~18 MB: bounded by bytes as well as by count.
_BAKED_MAX = 6
_BAKED_BYTES = 48 * 1024 * 1024
_baked: OrderedDict[tuple, QPixmap] = OrderedDict()


@lru_cache(maxsize=6)
def _bevel(w: int, h: int, radius: float, scale: float):
    """Where each bevel pixel samples from, for a *w* x *h* rounded rect.

    Only a frame around the edge can be in the bevel, so only that frame is
    computed — a large panel's interior is most of its pixels.
    """
    import numpy as np

    depth_max, pull_max = LENS_DEPTH * scale, LENS_PULL * scale
    reach = int(math.ceil(depth_max + radius)) + 1
    if 2 * reach >= min(w, h):
        fy, fx = (g.ravel() for g in np.mgrid[0:h, 0:w])
    else:
        strips = []
        for y0, y1, xs in (
            (0, reach, np.arange(w)),
            (h - reach, h, np.arange(w)),
            (reach, h - reach, np.r_[0:reach, w - reach : w]),
        ):
            gy, gx = np.meshgrid(np.arange(y0, y1), xs, indexing="ij")
            strips.append((gy.ravel(), gx.ravel()))
        fy = np.concatenate([a for a, _ in strips])
        fx = np.concatenate([b for _, b in strips])
    px = fx + 0.5
    py = fy + 0.5
    cx, cy = w / 2, h / 2
    r = min(radius, cx, cy)
    sx = np.sign(px - cx)
    sy = np.sign(py - cy)
    qx = np.abs(px - cx) - (cx - r)
    qy = np.abs(py - cy) - (cy - r)
    corner = (qx > 0) & (qy > 0)
    qlen = np.hypot(np.maximum(qx, 0), np.maximum(qy, 0))
    depth = r - qlen - np.minimum(np.maximum(qx, qy), 0)  # >0 inside
    # Outward normal: radial in the corners, straight off the nearer side
    # elsewhere.
    safe = np.where(qlen > 0, qlen, 1)
    nx = np.where(corner, sx * qx / safe, np.where(qx >= qy, sx, 0))
    ny = np.where(corner, sy * qy / safe, np.where(qx >= qy, 0, sy))
    keep = (depth >= 0) & (depth < depth_max)
    t = 1 - depth[keep] / depth_max
    # A circular profile, so the bend steepens toward the rim like a real
    # bevel and fades to nothing at its inner edge — no seam to see.
    pull = pull_max * (1 - np.sqrt(np.clip(1 - t * t, 0, 1)))
    src_x = np.clip(np.rint(px[keep] - nx[keep] * pull - 0.5), 0, w - 1).astype(np.int32)
    src_y = np.clip(np.rint(py[keep] - ny[keep] * pull - 0.5), 0, h - 1).astype(np.int32)
    return fy[keep].astype(np.int32), fx[keep].astype(np.int32), src_y, src_x


def warm_up() -> None:
    """Import numpy while the app is idle, not on the first menu opened.

    Imported lazily so startup doesn't pay for it; nothing else loads it
    early unless handwriting search is on.
    """
    from .glass_popup import is_plain

    if not is_plain():
        import numpy  # noqa: F401


def _to_array(img: QImage):
    import numpy as np

    img = img.convertToFormat(QImage.Format.Format_RGBA8888)
    w, h = img.width(), img.height()
    rows = np.frombuffer(img.constBits(), np.uint8).reshape(h, img.bytesPerLine())
    return rows[:, : w * 4].reshape(h, w, 4).copy()


def _from_array(a) -> QImage:
    h, w = a.shape[:2]
    return QImage(a.data, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()


def _bytes(pm: QPixmap) -> int:
    return pm.width() * pm.height() * 4


def baked(backdrop: QPixmap, width: float, height: float, radius: float, dpr: float) -> QPixmap:
    """*backdrop* fitted to a *width* x *height* panel, lifted and bent."""
    w, h = max(1, math.ceil(width)), max(1, math.ceil(height))
    key = (backdrop.cacheKey(), w, h, round(radius * 4), round(dpr * 100))
    hit = _baked.get(key)
    if hit is not None:
        _baked.move_to_end(key)
        return hit

    import numpy as np

    ww, wh = max(1, round(w * WORK_SCALE)), max(1, round(h * WORK_SCALE))
    small = backdrop.toImage().scaled(
        ww, wh, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
    )
    a = _to_array(small)
    rgb = a[..., :3].astype(np.float32)
    luma = rgb @ np.array([0.299, 0.587, 0.114], np.float32)
    rgb = luma[..., None] + (rgb - luma[..., None]) * VIBRANCY
    a[..., :3] = np.clip(rgb, 0, 255).astype(np.uint8)
    dy, dx, sy, sx = _bevel(ww, wh, float(radius) * WORK_SCALE, WORK_SCALE)
    a[dy, dx] = a[sy, sx]
    a[..., 3] = 255

    full = _from_array(a).scaled(
        round(w * dpr),
        round(h * dpr),
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    # Opaque, and in the raster engine's own format: left as RGBA8888 every
    # repaint would convert it on the way to the screen.
    out = QPixmap.fromImage(full.convertToFormat(QImage.Format.Format_RGB32))
    out.setDevicePixelRatio(dpr)
    _baked[key] = out
    while len(_baked) > 1 and (
        len(_baked) > _BAKED_MAX
        or sum(_bytes(pm) for pm in _baked.values()) > _BAKED_BYTES
    ):
        _baked.popitem(last=False)
    return out
