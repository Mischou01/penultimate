"""The app's colours, as one object handed to every surface.

A theme follows from two choices, dark or light and the accent: the warm
neutrals below, the accent's four roles from :mod:`core.accent`, and the few
tints the glass cards derive from those. (The material, solid or glass, is the
third choice, but it changes shapes and sheen rather than colours; see
:func:`core.glass_popup.set_transparency`.)

The window builds one on every restyle and passes the same object to every
panel. It used to build a palette dict instead, and every panel kept its own
fallback copy of it plus its own arithmetic for the chip and hover tints, and
the copies had drifted.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache

from PySide6.QtGui import QColor

from .accent import DEFAULT, derive
from .glass_popup import glass_alpha
from .sliding_pill import hover_colors

_NEUTRALS = {
    True: dict(
        window="#1f1e1d",
        toolbar="#262624",
        card="#262624",
        group="#2f2f2d",
        border="#3e3e38",
        control="#30302e",
        control_border="#52514a",
        field="#30302e",
        chip="#30302e",
        hover="#383836",
        # Translucent so the sliding pill still reads through a button it
        # happens to pass under.
        tool_hover="rgba(232, 229, 220, 0.10)",
        slider="#3e3e38",
        text="#e8e5dc",
        muted="#b7b5a9",
        faint="#9a978d",
    ),
    False: dict(
        window="#ece9df",
        toolbar="#f5f4ee",
        card="#faf9f5",
        group="#faf9f5",
        border="#dad9d4",
        control="#fdfcf8",
        control_border="#cbc9bf",
        field="#fdfcf8",
        chip="#f1eee4",
        hover="#eae6db",
        tool_hover="rgba(61, 57, 41, 0.07)",
        slider="#dad9d4",
        text="#3d3929",
        muted="#83827d",
        faint="#8a8678",
    ),
}

#: Label fonts on every glass card.
SANS = "'Segoe UI', 'Inter', sans-serif"


@dataclass(frozen=True)
class Theme:
    dark: bool
    # Surfaces
    window: str  # behind everything, and the canvas surround
    toolbar: str  # the floating islands
    card: str  # the glass cards' tint, before its alpha
    group: str  # toolbar groups and menus
    border: str
    control: str
    control_border: str
    field: str  # a text field on a glass card
    chip: str
    hover: str
    tool_hover: str
    slider: str
    # Text
    text: str
    muted: str
    faint: str  # dimmer than muted: counters, hints, suffixes
    # The accent's roles
    accent: str  # outlines, links, the slider handle, primary buttons
    accent_fill: str  # the checked background
    accent_text: str  # text on the checked background
    selection: str

    @property
    def danger(self) -> str:
        """What can't be taken back. A plain red: a clay one reads as the accent,
        or, under another accent, as a leftover of it."""
        return "#b4474b" if self.dark else "#a93a40"

    # ── Derived tints ────────────────────────────────────────────────
    # New QColors on every read: callers adjust the alpha of what they get.

    @property
    def hover_fill(self) -> QColor:
        return hover_colors(self.dark)[0]

    @property
    def hover_edge(self) -> QColor:
        return hover_colors(self.dark)[1]

    @property
    def chip_fill(self) -> QColor:
        """Chips are thinner pours of the same hover glass the menus use."""
        return _scaled(self.hover_fill, 0.55)

    @property
    def chip_edge(self) -> QColor:
        return _scaled(self.hover_edge, 0.6)

    @property
    def row_fill(self) -> QColor:
        """A list row on a glass card: fainter still than a chip."""
        return _scaled(self.hover_fill, 0.35)

    @property
    def pill_fill(self) -> QColor:
        """The sliding selection pill: a glass lozenge the backdrop reads through."""
        fill = QColor(self.accent_fill)
        fill.setAlpha(165 if self.dark else 150)
        return fill

    @property
    def pill_edge(self) -> QColor:
        return QColor(255, 255, 255, 70 if self.dark else 130)

    def card_tint(self, dark_alpha: int = 208, light_alpha: int = 200) -> QColor:
        """The card colour at a glass card's opacity."""
        tint = QColor(self.card)
        tint.setAlpha(glass_alpha(dark_alpha if self.dark else light_alpha))
        return tint


@cache
def build(dark: bool, accent: str = DEFAULT) -> Theme:
    """The theme for a mode and an accent (a preset id or a hex seed)."""
    roles = derive(accent, dark)
    return Theme(
        dark=dark,
        **_NEUTRALS[dark],
        accent=roles["border"],
        accent_fill=roles["bg"],
        accent_text=roles["text"],
        selection=roles["selection"],
    )


def of(widget) -> Theme:
    """The theme *widget*'s window wears, for a surface it doesn't restyle.

    A window without one (the phone shell has its own theme type) gets the
    default accent in its mode.
    """
    window = widget.window() if widget is not None else None
    theme = getattr(window, "_theme", None)
    if isinstance(theme, Theme):
        return theme
    return build(bool(getattr(window, "_theme_is_dark", True)))


def _scaled(color: QColor, factor: float) -> QColor:
    color.setAlpha(round(color.alpha() * factor))
    return color
