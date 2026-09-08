"""The voice orb's core: threads of light woven behind a glass shell.

Two earlier interiors were tried and rejected, and both failures are worth
keeping because they are about the same thing. Three translucent radial
gradients on a dark disc made **mud** — overlapping soft gradients average, and
averaging cannot produce an edge, so it read as a flat copper marble. Orbiting
metaball charges then made **dots**: charges that orbit spend most of their time
apart, and a lump bounded by one charge's isoline is a circle, so the core kept
resolving into pale round beads floating in a marble.

What is here now is neither a mass nor a set of blobs but a **line**. Three
threads of light run across the sphere on sine paths of their own wavelength,
speed and phase, so they weave, cross and separate without any of them ever
being a shape. Loudness opens their amplitude, which is a swing rather than a
swell — the thing you are watching is what you are saying.

The trick that makes a thread *glow* rather than merely exist is that each one
is drawn twice: a tight gaussian for the filament itself and a wide Lorentzian
for the light coming off it. One curve gives a crisp line or a soft band and
never a line with a halo, which is the whole look.

It is a per-pixel render, which sounds expensive and is not: the core is 44
logical pixels across, so even at a 2× device ratio the field is 88×88 — a
fraction of a millisecond of numpy. Everything that does not depend on time (the
coordinate grid, the sphere normal, the rim and contact terms, both speculars,
the taper, the anti-aliased disc) is computed once per size and cached in
:data:`_GRIDS`, so a frame only pays for the threads and the colour mapping.
The paths are 1-D sines over the x axis broadcast across the grid, never full
grids of their own.

The shell on top is what sells it as an object: the threads are sampled through
a refracting bend so they compress toward the rim, then lit as a sphere, with a
rim light where the glass turns away, a darker contact edge outside that, and a
fixed glint — fixed being the point, so the light reads as moving *under* a
surface rather than as one more moving thing.
"""

from __future__ import annotations

import numpy as np
from PySide6.QtGui import QImage

# The field's resolution, in device pixels. A 42 px core at a 2× ratio wants 84;
# the cap keeps a 3× or 4× screen from quietly quadrupling the per-frame cost
# for detail nobody can resolve at this size.
MAX_PX = 112
MIN_PX = 24

# The threads, as (amplitude, wavelength, speed, offset, brightness, hue shift).
#
# Three, and every number in every row differs from its neighbours on purpose:
# threads sharing a wavelength travel as a bundle and read as one thick stripe,
# which is the failure this shape exists to avoid. The wavelengths are
# deliberately not multiples of one another, so the weave never repeats inside a
# session. A fourth was tried and dropped — it filled the bead rather than
# adding to the weave, and the dark ground is what the threads are seen against.
#
# The `offset` column is load-bearing and easy to under-value: amplitude is what
# loudness opens, so when it is quiet the threads collapse toward their offsets.
# Bunched offsets meant a silent orb showed one fat bar instead of three lines.
_THREADS = (
    (0.28, 2.0, 0.62, -0.22, 1.00, 0.000),
    (0.24, 3.1, -0.45, 0.02, 0.82, 0.030),
    (0.32, 1.5, 0.33, 0.24, 0.62, -0.022),
)

# How wide the filament is, and how far the light coming off it reaches. The
# core is a gaussian (it has to fall away fast, or the thread is a band); the
# halo is a Lorentzian, whose fat tail is what a glow actually looks like and
# which costs a divide instead of a second exp. That tail is also why the halo
# is *tight*: at 0.055 three of them summed to a general orange wash across the
# whole bead, and a thread with nothing dark behind it is not a thread.
_THREAD_CORE = 0.0022
_THREAD_HALO = 0.022
_THREAD_GLOW = 0.22  # how much of the brightness is halo rather than filament

# Clay's own accent saturation, which is the colourway this material was tuned
# against. Every other preset lands at 0.34, and a core pinned near maximum
# saturation turned those into neon: sage came out fluorescent green and slate
# electric blue, both of them far louder than anything else the accent touches.
# The core is now as muted as the rest of its colourway, and clay — at exactly
# the reference — is left as it was.
_REFERENCE_SAT = 0.631
_SAT_FLOOR = 0.34  # never all the way to grey: that is a wire, not a filament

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
    # threads are sampled from further in and appear compressed against the edge.
    bend = 1.0 - 0.38 * (1.0 - nz) ** 2

    rim = np.clip((rc - 0.84) / 0.16, 0.0, 1.0) ** 1.5
    edge = np.clip((rc - 0.93) / 0.07, 0.0, 1.0)

    glint = np.exp(-((x + 0.36) ** 2 + (y + 0.44) ** 2) / 0.026) * 0.62
    sheen = np.exp(-((x + 0.22) ** 2 + (y + 0.30) ** 2) / 0.55) * 0.14

    cached = {
        "axis": axis,
        "bx": x * bend,
        "by": y * bend,
        # Threads fade toward the left and right rim, so they read as lying
        # *inside* a sphere rather than as a pattern clipped to a circle.
        "taper": (np.clip(1.0 - axis * axis, 0.0, 1.0) ** 0.55)[None, :],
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


def turn_rate(speed: float, level: float) -> float:
    """How fast the threads run, given the state's pace and the loudness.

    Loudness used to more than *double* the rate on top of whatever the state
    asked for, which is why "Thinking…" — a state that pins the level at 0.45 —
    reorganised the whole core about three times a second. The level belongs to
    the shape of the weave now (it opens and brightens it); the pace belongs to
    the state. It still answers the microphone, just not by a factor of two.
    """
    return speed * (0.80 + 0.45 * level)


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
    wants the threads to run (idle breathes, working works). *lean* shifts them
    toward the pointer — the glass stays put, so it reads as parallax through
    the surface rather than as the whole core sliding.
    """
    px = max(MIN_PX, min(MAX_PX, int(px)))
    g = _static(px, dark)
    by = g["by"]
    axis = g["axis"]

    # Loudness opens the swing and lifts the brightness; see turn_rate() for why
    # it no longer drives the pace as well.
    turn = turn_rate(speed, level)
    swing = 0.55 + 0.45 * level
    lx, ly = lean

    bright = np.zeros_like(by)
    tint = np.zeros_like(by)
    for amp, wave, rate, offset, weight, hue_shift in _THREADS:
        # The path is a 1-D sine over x, broadcast down the grid — never a full
        # grid of its own. `lx` slides the wave along, `ly` lifts the whole
        # thread, so the pointer shears the weave rather than moving the glass.
        path = amp * swing * np.sin(axis * wave + t * turn * rate + lx * 2.4)
        gap = by - (path + offset + ly)[None, :]
        sq = gap * gap
        # A gaussian filament plus a Lorentzian halo. One curve alone gives
        # either a crisp line or a soft band, and never a line that glows.
        band = (
            np.exp(-sq / _THREAD_CORE) + _THREAD_GLOW / (1.0 + sq / _THREAD_HALO)
        ) * weight * g["taper"]
        bright += band
        tint += band * hue_shift

    np.clip(bright, 0.0, 2.4, out=bright)
    tone = min(1.0, _SAT_FLOOR + (1.0 - _SAT_FLOOR) * saturation / _REFERENCE_SAT)
    # The quadratic term is a soft shoulder: without it the brightest crossings
    # clip to flat white and the threads lose each other where they overlap,
    # which is precisely where the weave has to stay readable.
    light = 0.052 + (0.60 + 0.20 * level) * bright - 0.11 * bright * bright
    # Each thread carries its own hue, weighted by how much of this pixel it
    # owns, so crossings blend instead of one simply winning.
    hue_arr = hue + tint / np.maximum(bright, 1e-6)
    hue_arr = hue_arr + 0.050 * np.clip(bright, 0.0, 1.0) ** 2
    sat = (0.95 - 0.24 * bright) * tone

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
