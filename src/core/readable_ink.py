"""Typed colours as they are shown, so they stay readable on either paper.

Nothing here changes a file: the text keeps the colour it was given, and is
only *drawn* differently. The phone follows the same rules
(``render/text/Readable.kt``).

- Pure black and white are theme ink, as they are for the pen
  (:func:`stroke_item.theme_ink`): black text picked before "Automatic"
  existed would otherwise vanish on the dark page.
- Any other colour too faint against the paper has its lightness turned
  over, hue kept: a dark red reads as a light red on the dark page, a yellow
  as an ochre on the light one.
- An opaque background the text cannot be read on is drawn as a highlight's
  tint instead. A colour and a background given together that already read
  well on each other are left alone, whatever the paper.
"""

from __future__ import annotations

from PySide6.QtGui import QColor

#: The paper text boxes lie on (``canvas_scene._SCENE_THEME_*["page_fill"]``).
PAPER = {True: QColor("#2a2a27"), False: QColor("#fbfaf4")}
#: WCAG's floor for large text: below it a colour is a guess, not a word.
MIN_CONTRAST = 3.0
#: A text highlight's alpha (``restyle``'s highlight colour).
TINT_ALPHA = 90

_THEME_INK = {0x000000, 0xFFFFFF}


def _channel(value: float) -> float:
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def luminance(color: QColor) -> float:
    return (
        0.2126 * _channel(color.redF())
        + 0.7152 * _channel(color.greenF())
        + 0.0722 * _channel(color.blueF())
    )


def contrast(a: QColor, b: QColor) -> float:
    la, lb = sorted((luminance(a), luminance(b)))
    return (lb + 0.05) / (la + 0.05)


def readable_text(color: QColor, dark: bool, ink: QColor) -> QColor:
    """What text stored as *color* is drawn in on *dark* (or light) paper."""
    if color.rgb() & 0xFFFFFF in _THEME_INK:
        return QColor(ink)
    paper = PAPER[dark]
    if contrast(color, paper) >= MIN_CONTRAST:
        return color
    hue, saturation, lightness = color.hslHueF(), color.hslSaturationF(), color.lightnessF()
    lightness = max(lightness, 1 - lightness) if dark else min(lightness, 1 - lightness)
    step = 0.04 if dark else -0.04
    while 0.0 <= lightness <= 1.0:
        shown = QColor.fromHslF(max(hue, 0.0), saturation, lightness, color.alphaF())
        if contrast(shown, paper) >= MIN_CONTRAST:
            return shown
        lightness += step
    return QColor(ink)


def readable_run(
    foreground: QColor | None, background: QColor | None, dark: bool, ink: QColor
) -> tuple[QColor | None, QColor | None]:
    """(text, background) to draw a run in where they differ from what is
    stored, else None for each. *foreground* None means theme ink."""
    opaque = background is not None and background.alpha() == 255
    if (
        foreground is not None
        and opaque
        and contrast(foreground, background) >= MIN_CONTRAST
    ):
        return None, None
    shown = ink if foreground is None else readable_text(foreground, dark, ink)
    new_text = None if foreground is None or shown == foreground else shown
    new_background = None
    if opaque and contrast(shown, background) < MIN_CONTRAST:
        new_background = QColor(background)
        new_background.setAlpha(TINT_ALPHA)
    return new_text, new_background
