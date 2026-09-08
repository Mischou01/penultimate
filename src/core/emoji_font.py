"""Making emoji actually draw.

Qt rasterises a colour-emoji font only in the bitmap formats (CBDT/sbix) or as
plain outlines.  Current distributions ship Noto Color Emoji as *COLRv1* only —
Qt 6.10 parses it, reports full coverage and even lays out correct advances,
then paints nothing.  Typed emoji come out as blank gaps, which is exactly the
failure this module exists to prevent.

So the app brings its own font (``assets/PenultimateEmoji.ttf``, Noto Color
Emoji's CBDT build with its family renamed, see the LICENSE next to it) and
falls back to probing what is installed.  Two things had to be learned the hard
way, and both are load-bearing:

* **Automatic fallback can't be relied on.**  Qt asks fontconfig which family
  covers a missing glyph, and fontconfig answers with the COLRv1 file — the
  blank one.  The emoji family has to be named in the font itself.
* **It may only ever be named after a family that really resolves.**  Qt takes
  metrics from the first family it can match, so ``["Sans Serif", emoji]`` —
  where "Sans Serif" is a fontconfig alias rather than a real family — hands
  the whole UI the emoji font's line height and its 12-pixel space.
  :func:`with_emoji` inserts the resolved family before the emoji one, which
  measured identical to the original font at every size tried.

Coverage is not proof of ink (the COLRv1 font has coverage), so candidates are
probed by rendering one and counting pixels.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QFontInfo,
    QImage,
    QPainter,
    QRawFont,
)

_PROBE = "\U0001f642"  # 🙂 — in every emoji font worth using
_PROBE_PX = 48

_BUNDLED = Path(__file__).resolve().parent.parent / "assets" / "PenultimateEmoji.ttf"

# Tried in order when the bundled font is missing; whatever a given desktop has.
_INSTALLED_CANDIDATES = (
    "Noto Color Emoji",
    "Apple Color Emoji",
    "Segoe UI Emoji",
    "Twemoji Mozilla",
    "JoyPixels",
    "OpenMoji",
    "Noto Emoji",  # monochrome outlines, but visible beats invisible
)


def _draws_emoji(family: str) -> bool:
    """Does *family* put ink on the page for the probe glyph?"""
    font = QFont(family)
    font.setPointSizeF(24.0)
    # No merging: this must test the family itself, not whatever Qt would
    # substitute for it — a fallback box would read as a pass.
    font.setStyleStrategy(QFont.StyleStrategy.NoFontMerging)
    if not QRawFont.fromFont(font).supportsCharacter(ord(_PROBE)):
        return False

    image = QImage(_PROBE_PX, _PROBE_PX, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.white)
    painter = QPainter(image)
    painter.setFont(font)
    painter.drawText(image.rect(), Qt.AlignmentFlag.AlignCenter, _PROBE)
    painter.end()

    blank = QColor(Qt.GlobalColor.white).rgb()
    return any(
        image.pixel(x, y) != blank
        for y in range(_PROBE_PX)
        for x in range(_PROBE_PX)
    )


@lru_cache(maxsize=1)
def emoji_family() -> str | None:
    """The family emoji should be drawn with, or None if this box has none.

    Requires a QGuiApplication, and registers the bundled font on first call.
    """
    if _BUNDLED.exists():
        font_id = QFontDatabase.addApplicationFont(str(_BUNDLED))
        if font_id != -1:
            for family in QFontDatabase.applicationFontFamilies(font_id):
                if _draws_emoji(family):
                    return family

    installed = set(QFontDatabase.families())
    for family in _INSTALLED_CANDIDATES:
        if family in installed and _draws_emoji(family):
            return family
    return None


def with_emoji(font: QFont) -> QFont:
    """*font*, plus emoji — a copy that keeps its own metrics (module docstring)."""
    family = emoji_family()
    if family is None:
        return font

    requested = [name for name in font.families() if name] or [font.family()]
    if family in requested:
        return font

    chain = list(requested)
    resolved = QFontInfo(font).family()
    if resolved and resolved not in chain:
        chain.append(resolved)
    chain.append(family)

    merged = QFont(font)
    merged.setFamilies(chain)
    return merged


@lru_cache(maxsize=16)
def _resolved_css_family(families: str) -> str | None:
    """The concrete family a stylesheet ``font-family`` list actually lands on.

    Asked rather than guessed, because a stylesheet's generics don't resolve
    like their QFont namesakes: here ``sans-serif`` in a rule came out as
    Adwaita Sans while ``QFont("sans-serif")`` reported Noto Sans, and their
    line heights differ by two pixels at the same size.
    """
    from PySide6.QtWidgets import QLabel

    probe = QLabel()
    probe.setStyleSheet(f"font-family: {families};")
    probe.ensurePolished()
    return QFontInfo(probe.font()).family() or None


def font_stack_css(families: str) -> str:
    """*families* with emoji appended, for a stylesheet ``font-family`` value.

    The rule's own resolved family is named in front of the emoji one — a list
    ending on a generic would otherwise take its metrics from the emoji font
    (module docstring, second rule), which shrinks the line box under every
    label the rule covers.
    """
    emoji = emoji_family()
    if emoji is None:
        return families
    resolved = _resolved_css_family(families)
    lead = f", '{resolved}'" if resolved and resolved != emoji else ""
    return f"{families}{lead}, '{emoji}'"
