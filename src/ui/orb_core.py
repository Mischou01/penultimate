"""The voice orb's core: molten metal turning behind a glass shell.

The core used to be three translucent radial gradients stacked on a dark disc.
Overlapping soft gradients average, and averaging is what makes mud — there was
no defined edge anywhere in it, so it read as a flat copper marble rather than
as a material, and the microphone's level barely showed. This draws it as a
scalar field instead: four charges orbit the centre and their summed potential
is thresholded, so the shapes **merge, pinch and separate** the way liquid does,
with a real edge to catch the light. Loudness drives how hot, how fast and how
violently they meet, which puts the level inside the object rather than only in
the halo around it.

It is a per-pixel render, which sounds expensive and is not: the core is 42
logical pixels across, so even at a 2× device ratio the field is 84×84 — under a
tenth of a millisecond of numpy. Everything that does not depend on time (the
coordinate grid, the sphere normal, the rim and contact terms, both speculars,
the anti-aliased disc) is computed once per size and cached in :data:`_GRIDS`,
so a frame only pays for the four charges and the colour mapping.

The shell on top is what sells it as an object: the liquid is sampled through a
refracting bend so it compresses toward the rim, then lit as a sphere, with a
rim light where the glass turns away, a darker contact edge outside that, and a
fixed glint — fixed being the point, so the liquid reads as moving *under* a
surface rather than as one more moving blob.
"""

from __future__ import annotations

import math

import numpy as np
from PyQt6.QtGui import QImage

# The field's resolution, in device pixels. A 42 px core at a 2× ratio wants 84;
# the cap keeps a 3× or 4× screen from quietly quadrupling the per-frame cost
# for detail nobody can resolve at this size.
MAX_PX = 112
MIN_PX = 24

# The four charges, as (radius, rate, phase, orbit). Four rather than three: with
# three the field spends most of its time as one convex lump, and the pinching —
# the thing that reads as liquid — only happens when a smaller, faster one is
# cutting across the others.
_CHARGES = (
    (0.34, 1.00, 0.00, 0.46),
    (0.30, 0.74, 2.10, 0.40),
    (0.26, 1.35, 4.20, 0.34),
    (0.18, 1.85, 1.10, 0.52),
)

# Where the liquid's surface sits in the field, and how sharply it gets there.
# Lower would swallow the dark well the liquid has to glow out of; higher breaks
# it into disconnected islands that stop reading as one substance.
_SURFACE = 1.05
_SHARPNESS = 2.2

# Clay's own accent saturation, which is the colourway this material was tuned
# against. Every other preset lands at 0.34, and a core pinned near maximum
# saturation turned those into neon: sage came out fluorescent green and slate
# electric blue, both of them far louder than anything else the accent touches.
# The core is now as muted as the rest of its colourway, and clay — at exactly
# the reference — is left as it was.
_REFERENCE_SAT = 0.631
_SAT_FLOOR = 0.34  # never all the way to grey: that is a pebble, not a liquid

_GRIDS: dict[tuple[int, bool], dict] = {}


def _static(px: int, dark: bool) -> dict:
    """Everything about a core of this size that never changes with time."""
    cached = _GRIDS.get((px, dark))
    if cached is not None:
        return cached

    axis = (np.arange(px) + 0.5) / px * 2.0 - 1.0
    x, y = np.meshgrid(axis, axis)
    r = np.hypot(x, y)
    rc = np.clip(r, 0.0, 1.0)
    # The sphere's normal toward the viewer: 1 at the centre, 0 at the edge.
    nz = np.sqrt(np.clip(1.0 - rc * rc, 0.0, 1.0))

    # Refraction. Near the rim a sphere bends what is behind it inward, so the
    # liquid is sampled from further in and appears compressed against the edge.
    bend = 1.0 - 0.38 * (1.0 - nz) ** 2

    rim = np.clip((rc - 0.84) / 0.16, 0.0, 1.0) ** 1.5
    edge = np.clip((rc - 0.93) / 0.07, 0.0, 1.0)

    glint = np.exp(-((x + 0.36) ** 2 + (y + 0.44) ** 2) / 0.026) * 0.62
    sheen = np.exp(-((x + 0.22) ** 2 + (y + 0.30) ** 2) / 0.55) * 0.14

    cached = {
        "bx": x * bend,
        "by": y * bend,
        # Lit from the front, dark where the sphere turns away.
        "shade": 0.55 + 0.60 * nz ** 1.5,
        "ambient": 0.030 * nz + (0.020 if not dark else 0.0),
        "rim_light": 0.26 * rim,
        "rim_desat": 0.30 * rim,
        "contact": 0.16 * edge,
        "spec": (glint + sheen).astype(np.float64),
        # One pixel of feathering at the silhouette, so the disc has a clean
        # edge without the caller needing to clip it to a path.
        "disc": np.clip((1.0 - r) * px * 0.5, 0.0, 1.0),
    }
    if len(_GRIDS) > 8:
        _GRIDS.clear()
    _GRIDS[(px, dark)] = cached
    return cached


def _hsl_to_rgb(h, s, light):
    """Vectorised HSL → RGB over arrays, matching ``QColor.fromHslF``.

    The branchless form, not the six-way sector split: ``np.select`` over six
    conditions broadcasts eighteen full-size arrays and measured as half the
    cost of the entire frame. This is the same function in three clips.
    """
    a = s * np.minimum(light, 1.0 - light)
    h12 = (h % 1.0) * 12.0

    def channel(n: float):
        k = (n + h12) % 12.0
        return light - a * np.clip(np.minimum(k - 3.0, 9.0 - k), -1.0, 1.0)

    return channel(0.0), channel(8.0), channel(4.0)


def core_image(
    px: int,
    hue: float,
    t: float,
    level: float,
    speed: float,
    dark: bool,
    lean: tuple[float, float] = (0.0, 0.0),
    saturation: float = _REFERENCE_SAT,
) -> QImage:
    """Render the core at *px* device pixels square.

    *hue* and *saturation* come from the live accent, *t* is seconds since the
    orb appeared, *level* the loudness 0..1, and *speed* how fast the state
    wants the liquid to turn (idle breathes, working spins). *lean* shifts the
    liquid toward the pointer — the glass stays put, so it reads as parallax
    through the surface rather than as the whole core sliding.
    """
    px = max(MIN_PX, min(MAX_PX, int(px)))
    g = _static(px, dark)
    bx, by = g["bx"], g["by"]

    # Loudness pushes the charges apart and swells them, so a loud syllable both
    # speeds the turn up and makes the shapes collide harder.
    turn = speed * (0.55 + 1.30 * level)
    grow = 1.0 + 0.30 * level
    lx, ly = lean
    field = np.zeros_like(bx)
    for radius, rate, phase, orbit in _CHARGES:
        cx = math.sin(t * turn * rate + phase) * orbit + lx
        cy = math.cos(t * turn * rate * 0.83 + phase * 1.7) * orbit + ly
        rr = radius * grow
        field += (rr * rr) / ((bx - cx) ** 2 + (by - cy) ** 2 + 1e-4)

    # Three readings of the same field. `heat` is continuous on purpose — a
    # thresholded interior clips to a flat pale mass that reads as a fried egg
    # rather than as something molten.
    heat = np.clip(np.log1p(field) / np.log1p(3.6), 0.0, 1.0)
    skin = np.clip((field - _SURFACE) * _SHARPNESS, 0.0, 1.0)
    # Surface tension: a thin bright line exactly on the isoline, which is what
    # gives the liquid an edge to be seen by.
    tension = np.exp(-((field - _SURFACE) ** 2) / 0.030) * skin

    tone = min(1.0, _SAT_FLOOR + (1.0 - _SAT_FLOOR) * saturation / _REFERENCE_SAT)
    light = 0.065 + 0.26 * heat ** 1.7 + 0.22 * skin * heat + 0.20 * tension
    hue_arr = hue + 0.060 * heat ** 2.4 - 0.032 * (1.0 - skin)
    sat = (0.94 - 0.24 * heat ** 2.2) * tone

    # The glass shell.
    light = light * g["shade"] + g["ambient"] + g["rim_light"] - g["contact"]
    sat = sat - g["rim_desat"]

    red, green, blue = _hsl_to_rgb(
        hue_arr, np.clip(sat, 0.0, 1.0), np.clip(light, 0.0, 1.0)
    )
    spec = g["spec"]
    alpha = g["disc"]

    out = np.empty((px, px, 4), dtype=np.uint8)
    for channel, values in ((0, blue), (1, green), (2, red)):
        # Premultiplied, so the feathered silhouette composites correctly.
        np.clip(values + spec, 0.0, 1.0, out=values)
        out[..., channel] = (values * alpha * 255.0).astype(np.uint8)
    out[..., 3] = (alpha * 255.0).astype(np.uint8)

    image = QImage(
        out.data, px, px, px * 4, QImage.Format.Format_ARGB32_Premultiplied
    )
    # QImage does not own the buffer, and `out` dies with this frame — copy so
    # the pixels outlive the call.
    return image.copy()
