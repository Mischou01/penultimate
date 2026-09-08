"""The app's accent colour — one seed hue, six derived roles.

Every accented surface (active tool, selected page, chips, slider, selection
outline, links) is a function of a single seed colour, so a colourway is one
preference rather than a hand-authored palette. The lightness/saturation
targets below were reverse-engineered from the original clay palette, so
``clay`` still resolves to exactly the colours the app shipped with.

Widgets that build their own stylesheet without going through the main
window's palette read the live values with :func:`accent`.
"""

from __future__ import annotations

from PySide6.QtGui import QColor

# id -> (label, seed). The seed is the *light* mode border colour; every other
# role, in both modes, is derived from its hue and saturation.
PRESETS: dict[str, tuple[str, str]] = {
    "clay": ("Clay", "#c96442"),
    "sage": ("Sage", "#6f8f68"),
    "indigo": ("Indigo", "#6366a1"),
    "plum": ("Plum", "#8f5f86"),
    "amber": ("Amber", "#b8863a"),
    "slate": ("Slate", "#5f7684"),
}
DEFAULT = "clay"

# role -> (saturation factor, absolute lightness) per mode. Saturation scales
# rather than shifts so a muted seed yields a muted family instead of collapsing
# the tinted backgrounds to grey.
_ROLES_DARK = {
    "border": (1.135, 0.596),
    "text": (1.326, 0.776),
    "bg": (0.268, 0.198),
    "selection": (0.383, 0.239),
}
_ROLES_LIGHT = {
    "border": (1.0, 0.524),
    "text": (1.0, 0.388),
    "bg": (1.167, 0.888),
    "selection": (1.167, 0.888),
}

# A near-grey pick would make every accented surface disappear; a neon one would
# fight the warm neutrals. Custom colours get pulled into the band the presets
# already live in — clay's own 0.556 passes through untouched.
_SAT_RANGE = (0.30, 0.75)

_current: dict[str, str] = {}


def seed_for(value: str) -> str:
    """Resolve a preference value — a preset id or a raw hex — to a seed."""
    if value in PRESETS:
        return PRESETS[value][1]
    colour = QColor(value)
    return colour.name() if colour.isValid() else PRESETS[DEFAULT][1]


def derive(value: str, dark: bool) -> dict[str, str]:
    """The four accent roles for ``value`` in the given mode."""
    seed = QColor(seed_for(value))
    # An achromatic pick has no hue to build a family from, and forcing one
    # would hand back a red accent nobody asked for — use the default's instead.
    hue = seed.hslHueF()
    if hue < 0.0:
        hue = QColor(PRESETS[DEFAULT][1]).hslHueF()
    low, high = _SAT_RANGE
    saturation = min(high, max(low, seed.hslSaturationF()))
    roles = _ROLES_DARK if dark else _ROLES_LIGHT
    return {
        role: QColor.fromHslF(hue, min(1.0, saturation * factor), lightness).name()
        for role, (factor, lightness) in roles.items()
    }


def set_accent(value: str, dark: bool) -> dict[str, str]:
    """Publish the accent so :func:`accent` can serve it, and return it."""
    global _current
    _current = derive(value, dark)
    return dict(_current)


def accent(role: str = "border") -> str:
    """Live accent colour for widgets outside the main palette hand-off."""
    if not _current:
        set_accent(DEFAULT, True)
    return _current[role]
