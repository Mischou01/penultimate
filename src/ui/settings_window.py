"""The settings window: every preference, behind a rail of categories.

These controls used to live in the burger dropdown, all of them at once, one
section header after another down a 380 px column that had to scroll. That
menu was length-budgeted — nine headers, down from nineteen — and the budget
was the problem: every new setting had to earn its line against the ones
already there.

So the dropdown keeps what is genuinely a menu (the notebook actions, and the
doors) and the preferences live here. It used to be a glass card over the
canvas; it is now a place of its own that covers the window, the way the Start
page and the graph view do — a card small enough to float was too small to
read, and the busy page showing through its glass did not help. The
open/close animation and Esc are still :class:`OverlayPanel`'s.
"""

from __future__ import annotations

import html
import re
from collections.abc import Collection
from types import SimpleNamespace

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QRect,
    QRectF,
    QSignalBlocker,
    QSize,
    Qt,
    QTimer,
    QUrl,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QPainterPath,
    QActionGroup,
    QBrush,
    QColor,
    QDesktopServices,
    QFont,
    QFontDatabase,
    QFontInfo,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QScroller,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..core import mcp_presence, motion, notifier, reminders
from .overlay_panel import OverlayPanel
from ..core.accent import DEFAULT, PRESETS, seed_for
from ..core.emoji_font import emoji_family, font_stack_css
from ..core.glass_color import glass_color
from ..core.glass_menu import GlassMenu, popup_below
from ..core.glass_popup import css_color as _css
from ..core.glass_popup import blur_pixmap, css_radius, mean_color, paint_glass, tinted
from ..core.hidpi import blank_pixmap
from ..core.island import paint_shadow
from ..core.morph_overlay import Layer, MorphOverlay, finish_running, hide_painting, restore_painting, snapshot
from ..core.glass_slider import GlassSlider
from ..core.sliding_pill import SlidingPill
from ..core.smooth_scroll import attach_smooth_scrolling, hide_scrollbars
from ..core.preferences import set_pref
from ..core.theme import SANS, Theme, build
from ..io.agenda import parse_clock
from ..model.page import PAGE_LAYOUT_CHOICES, PageLayout
from .handwriting_setup_card import INSTALL_COMMAND as HANDWRITING_INSTALL_COMMAND
from .palette_glyphs import paint_glyph
from .pointer_ring import PointerRing
from .widgets import FlowLayout as _FlowLayout
from .widgets import Switch as _Switch

_QWIDGETSIZE_MAX = (1 << 24) - 1  # not exported by PySide6
_POINT_MS = 7000

# "Every": (label, seconds). The phone offers the same stops.
SYNC_STOPS = [
    ("2 min", 120),
    ("5 min", 300),
    ("10 min", 600),
    ("15 min", 900),
    ("30 min", 1800),
    ("1 hour", 3600),
]
SYNC_MODES = [
    ("Automatically", "auto"),
    ("Opening and closing", "open"),
    ("Only by hand", "hand"),
]
# (label, stored value). "Off"/"Forever" are the zero sentinels the preferences
# already use; they sit at the end of the ramp they belong to.
AUTOSAVE_STOPS = [
    ("Off", 0),
    ("15 sec", 15_000),
    ("30 sec", 30_000),
    ("60 sec", 60_000),
    ("2 min", 120_000),
]
SNAPSHOT_STOPS = [
    ("Off", 0),
    ("5 min", 5),
    ("10 min", 10),
    ("15 min", 15),
    ("30 min", 30),
    ("60 min", 60),
]
RETENTION_STOPS = [
    ("1 day", 1),
    ("3 days", 3),
    ("7 days", 7),
    ("14 days", 14),
    ("30 days", 30),
    ("90 days", 90),
]
BUDGET_STOPS = [
    ("100 MB", 100),
    ("250 MB", 250),
    ("500 MB", 500),
    ("1 GB", 1024),
    ("2 GB", 2048),
]
# Interface transparency: solid, then glass in steps of 5.
TRANSPARENCY_STOPS = [("Solid", 0)] + [(f"{v}%", v) for v in range(5, 101, 5)]
TRASH_STOPS = [
    ("7 days", 7),
    ("14 days", 14),
    ("30 days", 30),
    ("90 days", 90),
    ("Forever", 0),
]
# The drives sync reaches: (provider, name, what happens, what forgetting the
# account is called there).
CLOUD_DRIVES = [
    (
        "kdrive",
        "Infomaniak kDrive",
        "The notebook is copied to a Penultimate folder on your kDrive.",
        "Forget token",
    ),
    (
        "gdrive",
        "Google Drive",
        "The notebook is copied to a Penultimate folder on your Google Drive.",
        "Sign out",
    ),
]
# Drives sync can reach later: (name, what it is). Rows only, for now.
PLANNED_DRIVES = [
    ("Dropbox", "Your Dropbox."),
    ("WebDAV", "Nextcloud, ownCloud, or a server of your own such as a Raspberry Pi."),
]


def _handwriting_message(state: str, done: int, total: int) -> str:
    """One line saying where the handwriting pass has got to.

    Deliberately counts *pages*, not lines or percent: a page is the unit
    somebody can picture, and it is what the walker actually works through.
    """
    if state == "not_installed":
        return (
            "The recogniser is not installed yet. From the Penultimate folder, "
            "with its environment active, run:"
        )
    if state == "needs_model":
        return "Waiting for the handwriting model to finish downloading."
    if state == "failed":
        return "The handwriting model could not be loaded."
    if state == "working":
        if total:
            return f"Reading your pages — {done} of {total} done so far."
        return "Reading your pages…"
    if state == "done":
        if total:
            return f"All {total} pages read. Ctrl+F finds handwriting too."
        return "Nothing to read yet."
    return "Ink is read on this machine; your pages are never changed."


class _AccentSwatch(QAbstractButton):
    """An accent pick shown as the colour itself rather than as a name.

    A name sets an expectation the hue then has to live up to; the dot just
    shows what you get, and the whole colourway fits on one row.
    """

    SIZE = 30
    DOT = 21

    def __init__(self, colour: str, tooltip: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._colour = colour  # "" — the custom picker, painted as a spectrum
        self._ring = QColor(255, 255, 255)
        self.setCheckable(True)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tooltip)
        self.toggled.connect(lambda _checked: self.update())

    def set_colour(self, colour: str) -> None:
        self._colour = colour
        self.update()

    def set_ring_color(self, colour: QColor) -> None:
        self._ring = QColor(colour)
        self.update()

    def enterEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self.update()
        super().leaveEvent(a0)

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        dot = QRectF(0.0, 0.0, float(self.DOT), float(self.DOT))
        dot.moveCenter(QRectF(self.rect()).center())

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._fill(dot))
        painter.drawEllipse(dot)
        # A light seed on a light card would otherwise float without an edge.
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(0, 0, 0, 45), 1.0))
        painter.drawEllipse(dot.adjusted(0.5, 0.5, -0.5, -0.5))

        if self.isChecked() or self.underMouse():
            ring = QColor(self._ring)
            ring.setAlpha(255 if self.isChecked() else 90)
            painter.setPen(QPen(ring, 1.6))
            painter.drawEllipse(QRectF(self.rect()).adjusted(1.2, 1.2, -1.2, -1.2))
        painter.end()

    def _fill(self, dot: QRectF) -> QBrush:
        if self._colour:
            return QBrush(QColor(self._colour))
        gradient = QLinearGradient(dot.topLeft(), dot.bottomRight())
        seeds = [seed for _label, seed in PRESETS.values()]
        for index, seed in enumerate(seeds):
            gradient.setColorAt(index / (len(seeds) - 1), QColor(seed))
        return QBrush(gradient)


# The rail's order, and the one place it is written down — the command
# palette lists these to open a category directly, without building the window
# to ask it what it has. One entry per topic, never per control: a new setting
# joins the page it belongs on.
CATEGORIES: list[tuple[str, str]] = [
    ("appearance", "Appearance"),
    ("writing", "Writing"),
    ("canvas", "Canvas"),
    ("features", "Features"),
    ("ai", "AI"),
    ("saving", "Saving & Sharing"),
    ("about", "Help & About"),
]

#: The line under each page's heading.
CATEGORY_NOTES: dict[str, str] = {
    "appearance": "How the app looks around your notes.",
    "writing": "The pen, touch, and what happens as you type.",
    "canvas": "This page's paper, and how ink is drawn and arranged.",
    "features": "Extras you can switch on, or leave out entirely.",
    "ai": "The AI Studio: which model it asks, and what it may read.",
    "saving": "When the notebook is saved, and where else it goes.",
    "about": "The Guide, shortcuts, and the copy you are running.",
}


class _RailButton(QPushButton):
    """A rail entry wearing its category's palette glyph on a small tile, so
    Ctrl+K and the rail show the same picture for the same place."""

    TILE = 28.0
    TILE_X = 6.0
    GLYPH_BOX = 16.0

    def __init__(self, uid: str, label: str, parent: QWidget) -> None:
        super().__init__(label.replace("&", "&&"), parent)
        self._uid = uid
        self._colour = QColor("white")
        self._checked_colour = QColor("white")
        self._tile = QColor(0, 0, 0, 0)
        self._checked_tile = QColor(0, 0, 0, 0)

    def set_glyph_colors(
        self, colour: QColor, checked: QColor, tile: QColor, checked_tile: QColor
    ) -> None:
        self._colour, self._checked_colour = QColor(colour), QColor(checked)
        self._tile, self._checked_tile = QColor(tile), QColor(checked_tile)
        self.update()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().paintEvent(a0)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        checked = self.isChecked()
        tile = QRectF(
            self.TILE_X, (self.height() - self.TILE) / 2, self.TILE, self.TILE
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._checked_tile if checked else self._tile)
        painter.drawRoundedRect(tile, 8.0, 8.0)
        paint_glyph(
            painter,
            QRectF(
                tile.center().x() - self.GLYPH_BOX / 2,
                0.0,
                self.GLYPH_BOX,
                float(self.height()),
            ),
            self._uid,
            self._checked_colour if checked else self._colour,
        )
        painter.end()


class _Page(QWidget):
    """A settings page: one column, centred once the window is wider than a
    line of settings reads well at."""

    COLUMN = 760

    def __init__(self) -> None:
        super().__init__()
        self.gutter = 48

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        layout = self.layout()
        if layout is not None:
            side = max(self.gutter, (self.width() - self.COLUMN) // 2)
            margins = layout.contentsMargins()
            if margins.left() != side:
                layout.setContentsMargins(side, margins.top(), side, margins.bottom())
        super().resizeEvent(event)


class _LookPreview(QWidget):
    """A small copy of the app showing what Settings cannot show on itself.

    Settings is one flat surface that sits where the sidebar and the page
    would be, so it has no glass panel to see through, no sidebar to move and
    no page map. This draws them: a panel floating over a page (through the
    real glass painter, so Plain, Clear, Frosted and Dense look as they will),
    the sidebar on its side, the page map where it will sit, and the panel
    arriving again at the chosen speed when Motion changes.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(280, 176)
        self._theme = build(dark=True)
        self._side = "left"
        self._map = "auto"
        self._scene: QPixmap | None = None  # everything under the panel
        self._frost: QPixmap | None = None  # the blurred piece behind the panel
        self._frost_mean: QColor | None = None
        self._arrival = 1.0
        self._arrive = QVariantAnimation(self)
        self._arrive.setStartValue(0.0)
        self._arrive.setEndValue(1.0)
        self._arrive.setEasingCurve(QEasingCurve.Type.OutCubic)
        motion.timed(self._arrive, 420)
        self._arrive.valueChanged.connect(self._on_arrival)

    def set_theme(self, theme: Theme) -> None:
        self._theme = theme
        self.refresh()

    def set_layout(self, *, side: str | None = None, page_map: str | None = None) -> None:
        self._side = side or self._side
        self._map = page_map or self._map
        self.refresh()

    def refresh(self) -> None:
        """Redraw from the live glass settings, which are global."""
        self._scene = None
        self.update()

    def replay(self) -> None:
        """Bring the panel in again, at the speed Motion is set to."""
        self._arrive.stop()
        if self._arrive.duration() <= 0:  # Motion is off: it is simply there
            self._arrival = 1.0
            self.update()
            return
        self._arrive.start()

    def _on_arrival(self, value) -> None:
        self._arrival = float(value)
        self.update()

    def _panel_rect(self) -> QRectF:
        paper = self._paper_rect()
        return QRectF(paper.right() - 118, paper.y() + 44, 108, 50).adjusted(0.5, 0.5, -0.5, -0.5)

    def _side_rect(self) -> QRectF:
        x = 10.0 if self._side == "left" else self.width() - 78.0
        return QRectF(x, 40, 68, self.height() - 50)

    def _paper_rect(self) -> QRectF:
        x = 86.0 if self._side == "left" else 10.0
        return QRectF(x, 40, self.width() - 96, self.height() - 50)

    def _paint_scene(self) -> QPixmap:
        t = self._theme
        pix = blank_pixmap(self.width(), self.height())
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        frame = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(t.border), 1.0))
        p.setBrush(QColor(t.window))
        p.drawRoundedRect(frame, 14.0, 14.0)
        p.setPen(Qt.PenStyle.NoPen)

        line = QColor(t.muted)
        line.setAlpha(80)
        bar = QRectF(10, 10, frame.width() - 20, 22)
        p.setBrush(QColor(t.toolbar))
        p.drawRoundedRect(bar, 8, 8)
        p.setBrush(QColor(t.accent_fill))
        p.drawRoundedRect(QRectF(bar.x() + 6, bar.y() + 5, 24, 12), 5, 5)
        p.setBrush(line)
        for i in range(3):
            p.drawRoundedRect(QRectF(bar.x() + 38 + i * 20, bar.y() + 7, 14, 8), 4, 4)

        side = self._side_rect()
        p.setBrush(QColor(t.toolbar))
        p.drawRoundedRect(side, 10, 10)
        p.setBrush(QColor(t.accent_fill))
        p.setPen(QPen(QColor(t.accent), 1.0))
        p.drawRoundedRect(QRectF(side.x() + 7, side.y() + 9, side.width() - 14, 11), 4, 4)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(line)
        for i, w in enumerate((0.8, 0.6, 0.7, 0.5)):
            p.drawRoundedRect(
                QRectF(side.x() + 8, side.y() + 30 + i * 13, (side.width() - 16) * w, 5),
                2.5,
                2.5,
            )

        paper = self._paper_rect()
        p.setBrush(QColor(t.card))
        p.drawRoundedRect(paper, 6, 6)
        font = QFont(SANS)
        font.setPixelSize(10)
        font.setWeight(QFont.Weight.Bold)
        p.setFont(font)
        p.setPen(QColor(t.text))
        p.drawText(QRectF(paper.x() + 12, paper.y() + 8, paper.width(), 14), "Damped oscillator")
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(line)
        for i, w in enumerate((0.85, 0.7)):
            p.drawRoundedRect(QRectF(paper.x() + 12, paper.y() + 30 + i * 10, (paper.width() - 24) * w, 4), 2, 2)
        wave = QPainterPath()
        x0, y0 = paper.x() + 12, paper.y() + 70
        wave.moveTo(x0, y0)
        amp, span = 14.0, (paper.width() - 24) / 6
        for i in range(6):
            sign = -1 if i % 2 == 0 else 1
            wave.quadTo(x0 + span * (i + 0.5), y0 + sign * amp * 2, x0 + span * (i + 1), y0)
            amp *= 0.82
        p.setBrush(Qt.BrushStyle.NoBrush)
        pen = QPen(QColor(t.accent), 2.0)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawPath(wave)

        # Bold marks right where the panel floats: a highlighted word and a
        # line of ink, so how much shows through it can actually be seen.
        under = self._panel_rect()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(t.accent))
        p.drawRoundedRect(QRectF(under.x() + 50, under.y() + 6, 46, 16), 4, 4)
        p.setBrush(QColor(t.text))
        p.drawRoundedRect(QRectF(under.x() + 14, under.bottom() - 15, 70, 6), 3, 3)

        # The page map: in the sidebar, or floating in the page's corner
        # (fainter when it only shows while you move).
        if self._map != "off":
            if self._map == "sidebar":
                spot = QRectF(side.x() + 8, side.bottom() - 34, side.width() - 16, 26)
            else:
                spot = QRectF(paper.right() - 40, paper.bottom() - 30, 32, 22)
            p.setOpacity(0.5 if self._map == "auto" else 1.0)
            p.setPen(QPen(QColor(t.border), 1.0))
            p.setBrush(QColor(t.toolbar))
            p.drawRoundedRect(spot, 4, 4)
            p.setPen(QPen(QColor(t.accent), 1.2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(spot.x() + 5, spot.y() + 4, spot.width() * 0.4, spot.height() * 0.45), 2, 2)
            p.setOpacity(1.0)
        p.end()
        return pix

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        t = self._theme
        if self._scene is None:
            self._scene = self._paint_scene()
            ratio = self._scene.devicePixelRatio()
            rect = self._panel_rect()
            piece = self._scene.copy(
                round(rect.x() * ratio), round(rect.y() * ratio),
                round(rect.width() * ratio), round(rect.height() * ratio),
            )
            piece.setDevicePixelRatio(ratio)
            # A panel this small over a page this small: the app's radius
            # would wash the whole piece out to one colour.
            self._frost = blur_pixmap(piece, radius=3.0)
            self._frost_mean = mean_color(self._frost)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.drawPixmap(0, 0, self._scene)

        # A floating panel, through the same painter the real ones use.
        panel = self._panel_rect()
        k = self._arrival
        p.setOpacity(min(1.0, k * 1.6))
        p.translate(0.0, -(1.0 - k) * 14.0)
        paint_shadow(p, panel, 9.0, t.dark)
        paint_glass(p, panel, 9.0, self._frost, tinted(t.card_tint(), self._frost_mean), t.dark)
        p.setPen(Qt.PenStyle.NoPen)
        ink = QColor(t.text)
        ink.setAlpha(150)
        p.setBrush(ink)
        p.drawRoundedRect(QRectF(panel.x() + 10, panel.y() + 12, 56, 5), 2.5, 2.5)
        ink.setAlpha(80)
        p.setBrush(ink)
        p.drawRoundedRect(QRectF(panel.x() + 10, panel.y() + 24, 80, 4), 2, 2)
        p.drawRoundedRect(QRectF(panel.x() + 10, panel.y() + 33, 46, 4), 2, 2)
        p.end()


# Words people search for that the settings put another way.
SEARCH_SYNONYMS: dict[str, tuple[str, ...]] = {
    "backup": ("snapshot", "history"),
    "backups": ("snapshot", "history"),
    "cloud": ("sync", "drive"),
    "color": ("colour",),
    "colors": ("colour",),
    "dark": ("theme",),
    "light": ("theme",),
    "mode": ("theme",),
    "delete": ("deleted", "trash"),
    "trash": ("deleted",),
    "hotkey": ("shortcut",),
    "keyboard": ("shortcut",),
    "stylus": ("pen",),
    "animation": ("motion",),
}


def _and_list(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _colour_dot(colour: str) -> QPixmap:
    """A calendar's colour, as a dot for its swatch and its menu."""
    dot = blank_pixmap(14)
    paint = QPainter(dot)
    paint.setRenderHint(QPainter.RenderHint.Antialiasing)
    paint.setPen(Qt.PenStyle.NoPen)
    paint.setBrush(QColor(colour))
    paint.drawEllipse(QRectF(1, 1, 12, 12))
    paint.end()
    return dot


def _fold(text: str) -> str:
    """Lower case with "&" read as "and", so either spelling finds the other,
    and hyphenated words also written whole: "wifi" finds "Wi-Fi"."""
    text = text.casefold().replace("&", " and ")
    joined = re.sub(r"(?<=\w)-(?=\w)", "", text)
    return text if joined == text else f"{text} {joined}"


def _search_patterns(text: str) -> list[re.Pattern]:
    """One pattern per word of *text*, each matching the start of a word only:
    "pen" is the pen, not "open" or "happen". Punctuation is not a word, and
    neither is "and": "Saving and Sharing" finds "Saving & Sharing"."""
    patterns = []
    for word in re.findall(r"\w+(?:-\w+)*", text.casefold()):
        if word == "and":
            continue
        options = (word, word.replace("-", ""), *SEARCH_SYNONYMS.get(word, ()))
        patterns.append(re.compile(r"\b(?:" + "|".join(map(re.escape, options)) + ")"))
    return patterns


class _Hit(QFrame):
    """One search result: the setting, and where it lives."""

    clicked = Signal()

    def __init__(self, title: str, where: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("swHit")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 11, 16, 11)
        layout.setSpacing(2)
        name = QLabel(title, self)
        name.setProperty("rowTitle", True)
        layout.addWidget(name)
        place = QLabel(where, self)
        place.setProperty("hint", True)
        place.setWordWrap(True)
        place.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        layout.addWidget(place)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if self.rect().contains(event.position().toPoint()):
            self.clicked.emit()


class _StopsSlider(QWidget):
    """A slider that snaps to named stops, the current one named beside it.

    Reports a stop when let go (or on a key), not on every step of a drag:
    dragging "keep versions for" down to a day would otherwise prune the whole
    store on the way past.
    """

    def __init__(self, stops: list[tuple[str, int]], on_commit) -> None:
        super().__init__()
        self._labels = [label for label, _ in stops]
        self._values = [value for _, value in stops]
        self._on_commit = on_commit
        self._last: int | None = None
        line = QHBoxLayout(self)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(10)
        self._slider = GlassSlider(Qt.Orientation.Horizontal, self)
        self._slider.setRange(0, len(stops) - 1)
        self._slider.setPageStep(1)
        self._slider.setFixedWidth(160)
        self._slider.valueChanged.connect(self._moved)
        self._slider.sliderReleased.connect(self._commit)
        line.addWidget(self._slider)
        self._label = QLabel(self._labels[0], self)
        metrics = QFontMetrics(self._label.font())
        self._label.setMinimumWidth(
            max(metrics.horizontalAdvance(label) for label in self._labels) + 8
        )
        line.addWidget(self._label)

    def set_theme(self, track: QColor, fill: QColor, dark: bool) -> None:
        self._slider.set_theme(track, fill, dark)

    def set_value(self, value: int) -> None:
        if value in self._values:
            index = self._values.index(value)
        else:
            # A value from an older build lands on the nearest real duration;
            # the zero sentinel is a mode, not a neighbour.
            real = [i for i, v in enumerate(self._values) if v > 0]
            index = min(real, key=lambda i: abs(self._values[i] - value))
        with QSignalBlocker(self._slider):
            self._slider.setValue(index)
        self._last = self._values[index]
        self._label.setText(self._labels[index])

    def _moved(self, index: int) -> None:
        self._label.setText(self._labels[index])
        if not self._slider.isSliderDown():
            self._commit()

    def _commit(self) -> None:
        value = self._values[self._slider.value()]
        if value != self._last:
            self._last = value
            self._on_commit(value)


class _Row(QWidget):
    """One setting: its text on the left and its control on the right — or,
    when the card is narrow, a wide control under the text instead."""

    def __init__(self, parent: QWidget, control: QWidget | None) -> None:
        super().__init__(parent)
        self.setObjectName("swRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(20, 14, 20, 14)
        self._grid.setHorizontalSpacing(24)
        self._grid.setVerticalSpacing(8)
        self._grid.setColumnStretch(0, 1)
        self.text = QWidget(self)
        self.text_layout = QVBoxLayout(self.text)
        self.text_layout.setContentsMargins(0, 0, 0, 0)
        self.text_layout.setSpacing(3)
        self._grid.addWidget(self.text, 0, 0)
        self._control = control
        self.rule: QFrame | None = None
        # A switch is small enough to stay beside the text at any width.
        self._always_beside = isinstance(control, _Switch)
        if control is not None:
            control.setParent(self)
        self.set_stacked(False)

    def set_shown(self, shown: bool) -> None:
        """Show or hide the row along with the line above it."""
        self.setVisible(shown)
        if self.rule is not None:
            self.rule.setVisible(shown)

    def set_stacked(self, stacked: bool) -> None:
        control = self._control
        if control is None:
            return
        self._grid.removeWidget(control)
        if stacked and not self._always_beside:
            self._grid.addWidget(control, 1, 0, Qt.AlignmentFlag.AlignLeft)
        else:
            self._grid.addWidget(
                control,
                0,
                1,
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            )


class SettingsWindow(OverlayPanel):
    """Every preference, one category at a time, over the whole window."""


    autosave_interval_changed = Signal(int)  # milliseconds; 0 is off
    snapshot_interval_changed = Signal(int)  # minutes; 0 is off
    history_retention_changed = Signal(int)  # days
    history_budget_changed = Signal(int)  # megabytes
    history_external_toggled = Signal(bool)
    snapshot_now_requested = Signal()
    trash_retention_changed = Signal(int)  # days; 0 keeps forever
    antialiasing_toggled = Signal(bool)
    smooth_images_toggled = Signal(bool)
    dark_pdfs_toggled = Signal(bool)
    alignment_guides_toggled = Signal(bool)
    start_page_on_launch_toggled = Signal(bool)
    template_offer_toggled = Signal(bool)
    event_reminders_toggled = Signal(bool)
    event_reminder_lead_changed = Signal(int)  # minutes; 0 is at the start
    todo_reminders_toggled = Signal(bool)
    conflict_notices_toggled = Signal(bool)
    todo_reminder_time_changed = Signal(int)  # minutes after midnight
    render_mode_changed = Signal(str)  # "buffered" | "compatibility"
    page_layout_changed = Signal(PageLayout)
    theme_mode_changed = Signal(str)
    transparency_changed = Signal(int)  # 0 solid … 100 clearest glass
    accent_changed = Signal(str)  # preset id or "#rrggbb"
    sidebar_side_changed = Signal(str)
    page_map_mode_changed = Signal(str)
    motion_mode_changed = Signal(str)  # a key of core.motion.MODES
    grid_strength_changed = Signal(float)
    note_font_changed = Signal(str)  # a family, or "" for the system font
    stroke_recognition_mode_changed = Signal(str)
    pen_stabilization_changed = Signal(float)
    pressure_smoothing_changed = Signal(float)
    ignore_touch_while_pen_active_toggled = Signal(bool)
    stylus_button_changed = Signal(str, str)  # "eraser" | "side", ToolType name
    graph_plotter_requested = Signal()
    graph_view_requested = Signal()
    presentation_panel_requested = Signal()
    year_in_ink_requested = Signal()
    shortcuts_requested = Signal()
    guide_requested = Signal()
    templates_requested = Signal()
    example_pages_requested = Signal()
    hints_toggled = Signal(bool)
    math_suggestions_toggled = Signal(bool)
    math_source_toggled = Signal(bool)
    table_cell_glow_toggled = Signal(bool)
    voice_assistant_toggled = Signal(bool)
    plots_3d_toggled = Signal(bool)
    handwriting_search_toggled = Signal(bool)
    handwriting_reindex_requested = Signal()
    mcp_access_toggled = Signal(bool)
    ai_studio_toggled = Signal(bool)
    ai_setup_requested = Signal()  # open the Studio on its connect face
    ai_provider_removed = Signal(str)  # provider id
    mcp_read_only_toggled = Signal(bool)
    mcp_add_to_claude_requested = Signal()
    # The three with a str say which drive: "kdrive" or "gdrive".
    cloud_connect_requested = Signal(str)
    cloud_sync_now_requested = Signal()
    cloud_disconnect_requested = Signal()
    cloud_open_requested = Signal(str)
    cloud_forget_requested = Signal(str)
    cloud_interval_changed = Signal(int)  # seconds
    cloud_mode_changed = Signal(str)
    cloud_wifi_only_changed = Signal(bool)
    # Other calendars on the Start page. The str is a calendar's or an account's uid.
    calendar_add_requested = Signal()
    calendar_refresh_requested = Signal()
    calendar_link_requested = Signal(str)  # account
    calendar_remove_requested = Signal(str)  # account
    calendar_rename_requested = Signal(str)  # calendar
    calendar_visible_changed = Signal(str, bool)  # calendar
    calendar_colour_changed = Signal(str, str)  # calendar, "#rrggbb"
    calendar_notebooks_changed = Signal(str, object)  # calendar, tuple of notebook uids (none: all)
    publish_requested = Signal()
    publish_preview_requested = Signal()
    unpublish_requested = Signal()
    publish_status_requested = Signal()
    publish_text_mode_changed = Signal(str)
    publish_private_toggled = Signal(bool)
    update_check_requested = Signal()
    update_apply_requested = Signal()
    #: True: notebooks too (Remove everything); False: Uninstall, keep my notes.
    remove_app_requested = Signal(bool)
    update_check_on_launch_toggled = Signal(bool)

    PAD = 0  # no shadow slack: the surface is the window
    RISE = 8
    RAIL_W = 252
    #: Narrower than this, the rail and a page cannot share the window.
    COMPACT_BELOW = 720
    PILL_RADIUS = 10.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("settingsWindow")
        # The card is a child of the canvas viewport, and the viewport wears the
        # tool cursor — a pen or eraser bitmap. A widget with no cursor of its
        # own inherits its parent's, so without this the pen glyph is painted
        # over the whole card and every chip in it.
        self.setCursor(Qt.CursorShape.ArrowCursor)

        self._pills: list[SlidingPill] = []
        self._switches: list[_Switch] = []
        self._calendar_switches: list[_Switch] = []  # rebuilt with the calendar lines
        self._sliders: list[_StopsSlider] = []
        self._rail_buttons: dict[str, QPushButton] = {}
        self._rail_pages: dict[str, int] = {}
        self._theme_mode_buttons: dict[str, QPushButton] = {}
        self._publish_text_mode_buttons: dict[str, QPushButton] = {}
        self._publish_private_buttons: dict[bool, QPushButton] = {}
        self._rows: list[_Row] = []
        #: (category, title, description, row) for every row, for the search.
        self._index: list[tuple[str, str, str, _Row]] = []
        self._group_text = ""
        self._row_group: dict[_Row, str] = {}
        self._building = ""
        self._rail_labels: dict[int, str] = {}
        self._compact = False
        self._return_to = "Back to notes"
        self._page_index = 0
        self._page_swap: MorphOverlay | None = None
        self._accent_buttons: dict[str, _AccentSwatch] = {}
        self._accent = DEFAULT
        self._sidebar_side_buttons: dict[str, QPushButton] = {}
        self._page_map_buttons: dict[str, QPushButton] = {}
        self._motion_buttons: dict[str, QPushButton] = {}
        self._grid_strength_buttons: dict[float, QPushButton] = {}
        self._font_palette = None
        self._theme_now: Theme | None = None
        self._layout_actions: dict[PageLayout, QAction] = {}
        self._stylus_button_pickers: dict[str, tuple[QPushButton, dict]] = {}
        self._stroke_recognition_mode_buttons: dict[str, QPushButton] = {}
        self._pen_stabilization_buttons: dict[float, QPushButton] = {}
        self._pressure_smoothing_buttons: dict[float, QPushButton] = {}
        self._render_mode_buttons: dict[str, QPushButton] = {}
        # Set before _build_ui: the Assistants page's copy buttons read these,
        # and the host may not have pushed the real ones yet.
        self._mcp_command = ""
        self._mcp_config = ""
        # Only ticks while this window is on screen — see _refresh_mcp_presence.
        self._mcp_presence_timer = QTimer(self)
        self._mcp_presence_timer.setInterval(2000)
        self._mcp_presence_timer.timeout.connect(self._refresh_mcp_presence)
        # Set before _build_ui: showing the About page asks the host for a
        # check, and the page can be selected the moment it is built.
        self._update_status: object | None = None
        self._update_busy = False
        self._update_busy_text = "Checking…"
        self._update_pending_version = ""

        self._build_ui()

        #: The stylesheet currently on the window, so set_theme can tell when
        #: it would be applying the same one twice.
        self._applied_sheet = ""
        self.set_theme(build(dark=True))

    # ── construction ─────────────────────────────────────────────────
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        bar = QFrame(self)
        bar.setObjectName("swTopBar")
        bar.setFixedHeight(52)
        bar_line = QHBoxLayout(bar)
        bar_line.setContentsMargins(14, 0, 14, 0)
        bar_line.setSpacing(14)
        self._return_btn = QPushButton(bar)
        self._return_btn.setObjectName("swReturn")
        self._return_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._return_btn.setFixedHeight(36)
        self._return_btn.clicked.connect(self._on_return)
        bar_line.addWidget(self._return_btn)
        self._return_hint = QLabel("Esc returns to your notes", bar)
        self._return_hint.setProperty("faint", True)
        bar_line.addWidget(self._return_hint)
        bar_line.addStretch()
        root.addWidget(bar)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        root.addLayout(body, stretch=1)

        self._rail = QFrame(self)
        self._rail.setObjectName("swRail")
        self._rail.setFixedWidth(self.RAIL_W)
        rail_layout = QVBoxLayout(self._rail)
        rail_layout.setContentsMargins(14, 26, 14, 16)
        rail_layout.setSpacing(2)
        self._rail_layout = rail_layout
        self._title = QLabel("Settings", self._rail)
        self._title.setObjectName("swTitle")
        self._title.setContentsMargins(8, 0, 0, 0)
        rail_layout.addWidget(self._title)
        rail_layout.addSpacing(14)
        self._search = QLineEdit(self._rail)
        self._search.setObjectName("swSearch")
        self._search.setPlaceholderText("Search settings")
        self._search.setClearButtonEnabled(True)
        self._search.setFixedHeight(38)
        self._search.textChanged.connect(self._on_search)
        self._search.returnPressed.connect(self._open_first_hit)
        rail_layout.addWidget(self._search)
        rail_layout.addSpacing(14)
        self._rail_group = QButtonGroup(self)
        self._rail_group.setExclusive(True)
        body.addWidget(self._rail)

        self._stack = QStackedWidget(self)
        self._stack.setObjectName("swStack")
        body.addWidget(self._stack, stretch=1)

        builders = {
            "appearance": self._build_appearance,
            "writing": self._build_writing,
            "canvas": self._build_canvas,
            "features": self._build_features,
            "ai": self._build_ai,
            "saving": self._build_saving,
            "about": self._build_about,
        }
        for uid, label in CATEGORIES:
            self._add_page(uid, label, builders[uid])
        self._rail_layout.addStretch()
        from ..updater import installed_version

        footer = QLabel(f"Penultimate {installed_version()}", self._rail)
        footer.setObjectName("swFooter")
        rail_layout.addWidget(footer)

        results, self._results = self._scrolling_page()
        self._results_layout = self._results.layout()
        self._results_index = self._stack.addWidget(results)

        self._rail_pill = SlidingPill(
            self._rail, self._checked_rail_rect, radius=self.PILL_RADIUS
        )
        self._rail_group.buttonToggled.connect(
            lambda _button, _checked: self._rail_pill.sync()
        )
        self._set_return_text()
        self.show_category("appearance")

    def _scrolling_page(self) -> tuple[QScrollArea, _Page]:
        page = _Page()
        page.setObjectName("swPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(48, 36, 48, 48)
        layout.setSpacing(8)

        # One scroll area per page, not one around the stack: a stack is as
        # big as its biggest page, so every page scrolled as far down as the
        # tallest one and as far sideways as the widest.
        scroll = QScrollArea(self._stack)
        scroll.setObjectName("swScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        hide_scrollbars(scroll)
        scroll.viewport().setAutoFillBackground(False)
        QScroller.grabGesture(
            scroll.viewport(), QScroller.ScrollerGestureType.TouchGesture
        )
        attach_smooth_scrolling(scroll, px_per_notch=55.0, smoothing=0.25)
        scroll.setWidget(page)
        # A wrapping label's minimum height is its height at 1 px wide, and the
        # scroll area sizes the page to at least that. Its height at the width
        # it is really given is what should decide the scroll.
        page.setMinimumHeight(1)
        return scroll, page

    def _add_page(self, uid: str, label: str, build) -> None:
        scroll, page = self._scrolling_page()
        layout = page.layout()
        heading = QLabel(label, page)
        heading.setProperty("pageTitle", True)
        layout.addWidget(heading)
        note = CATEGORY_NOTES.get(uid, "")
        if note:
            layout.addWidget(self._wrapping(self._hint(page, note)))
        layout.addSpacing(10)
        self._building = uid
        build(page, layout)
        self._building = ""
        layout.addStretch()
        index = self._stack.addWidget(scroll)

        button = _RailButton(uid, label, self._rail)
        button.setProperty("rail", True)
        button.setCheckable(True)
        button.setMinimumHeight(40)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(lambda _checked=False, i=index: self._show_index(i, animate=True))
        self._rail_group.addButton(button)
        self._rail_layout.addWidget(button)
        self._rail_buttons[uid] = button
        self._rail_pages[uid] = index
        self._rail_labels[index] = label

    def _checked_rail_rect(self) -> QRect | None:
        button = self._rail_group.checkedButton()
        return button.geometry() if button is not None else None

    def _show_index(self, index: int, *, animate: bool = False) -> None:
        finish_running(self, "_page_swap")
        stack = self._stack
        animate = (
            animate and not self._compact and stack.isVisible() and stack.currentIndex() != index
        )
        before = snapshot(stack) if animate else None
        if self._search.text():
            with QSignalBlocker(self._search):
                self._search.clear()
        self._page_index = index
        stack.setCurrentIndex(index)
        stack.widget(index).verticalScrollBar().setValue(0)
        if before is not None:
            self._crossfade_pages(before)
        if self._compact:
            self._show_compact_page(True)
        # Arriving at About with nothing to show asks the host for a check. The
        # remembered "something is waiting" is enough to justify a dot, but not
        # enough to offer the button: whether it can be applied depends on what
        # the checkout looks like right now.
        if (
            index == self._rail_pages.get("about")
            and self._update_status is None
            and not self._update_busy
        ):
            self.update_check_requested.emit()
        # Same idea for Publishing: the published address is remembered here
        # but lives on GitHub, where it can be taken away without us. Arriving
        # at the page is the moment to ask whether it is still being served.
        if index == self._rail_pages.get("saving"):
            self.publish_status_requested.emit()

    def _crossfade_pages(self, before) -> None:
        """The old page fades out where it was while the new one fades in,
        painted from stills so the page lays out once."""
        stack = self._stack
        # A hidden stack page keeps whatever size it had when it was last
        # current, and _Page re-centres by changing its margins, which only
        # lays out on a later tick. The still has to be the settled page, or
        # the fade ends with a jump sideways.
        scroll = stack.currentWidget()
        scroll.setGeometry(stack.rect())
        page = scroll.widget()
        page.resize(scroll.viewport().width(), page.height())
        page.layout().activate()
        after = snapshot(stack)
        home = QRectF(stack.geometry())
        hide_painting(stack)

        def done() -> None:
            self._page_swap = None
            restore_painting(stack)

        # No rise: a still drawn at a fractional offset is resampled, so its
        # text goes soft while it moves and snaps sharp when the page returns.
        swap = MorphOverlay(self, stack.geometry(), response=0.3, on_done=done, land_at=0.85)
        swap.add(Layer(before, home, home, (1.0, 0.0), (0.0, 0.6)))
        swap.add(Layer(after, home, home, (0.0, 1.0), (0.1, 0.85)))
        self._page_swap = swap
        swap.start()

    def show_category(self, uid: str) -> None:
        """Select a rail entry by id. Unknown ids leave the selection alone."""
        button = self._rail_buttons.get(uid)
        if button is None:
            return
        button.setChecked(True)
        self._show_index(self._rail_pages[uid])

    def point_at(self, uid: str, title: str) -> None:
        """Open category *uid* at the row called *title*, with a ring around it."""
        self.show_category(uid)
        row = next((r for u, t, _note, r in self._index if (u, t) == (uid, title)), None)
        if row is None:
            return
        scroll = self._stack.currentWidget()

        def target() -> QRect | None:
            if self._stack.currentWidget() is not scroll:
                return None
            port = scroll.viewport()
            seen = port.rect().intersected(QRect(row.mapTo(port, QPoint(0, 0)), row.size()))
            return seen.translated(port.mapTo(self, QPoint(0, 0)))

        ring = PointerRing(self, target)
        ring.set_colour((self._theme_now or build(dark=True)).accent)

        def show() -> None:
            scroll.ensureWidgetVisible(row, 0, 120)
            ring.start()
            QTimer.singleShot(_POINT_MS, ring, ring.deleteLater)

        self.when_settled(show)

    # ── the way back ─────────────────────────────────────────────────
    def set_return_label(self, text: str) -> None:
        """Name what closing goes back to — the page that was open."""
        self._return_to = text or "Back to notes"
        self._set_return_text()

    def _set_return_text(self) -> None:
        on_page = self._compact and not self._stack.isHidden()
        text = "Settings" if on_page else self._return_to
        metrics = QFontMetrics(self._return_btn.font())
        self._return_btn.setText(
            "‹   " + metrics.elidedText(text, Qt.TextElideMode.ElideRight, 260)
        )
        self._return_hint.setVisible(not self._compact)

    def _on_return(self) -> None:
        if self._compact and not self._stack.isHidden():
            self._show_compact_page(False)
        else:
            self.close_animated()

    def keyPressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if a0 is not None and a0.key() == Qt.Key.Key_Escape and self._search.text():
            self._search.clear()
            return
        if (
            a0 is not None
            and a0.key() == Qt.Key.Key_Slash
            and not self._search.hasFocus()
        ):
            self._search.setFocus()
            return
        super().keyPressEvent(a0)

    def contains_global(self, pos) -> bool:
        return self.rect().contains(self.mapFromGlobal(pos))

    def set_backdrop(self, pixmap) -> None:
        """Nothing shows through an opaque surface."""

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        painter = QPainter(self)
        theme = self._theme_now
        painter.fillRect(self.rect(), QColor(theme.window if theme else "#1f1e1d"))
        painter.end()

    # ── search ───────────────────────────────────────────────────────
    def _on_search(self, text: str) -> None:
        patterns = _search_patterns(text)
        if not patterns:
            self._stack.setCurrentIndex(self._page_index)
            self._mark_rail(self._page_index)
            if self._compact:
                self._show_compact_page(False)
            return
        labels = dict(CATEGORIES)

        def matches(haystack: str) -> bool:
            folded = _fold(haystack)
            return all(pattern.search(folded) for pattern in patterns)

        pages = [uid for uid, label in CATEGORIES if matches(label)]
        ranked = []
        for uid, title, note, row in self._index:
            if row.isHidden():
                continue
            group = self._row_group.get(row, "")
            buttons = " ".join(b.text() for b in row.findChildren(QAbstractButton))
            if not matches(f"{title} {note} {group} {labels.get(uid, '')} {buttons}"):
                continue
            # A name that says it all comes before one that only mentions it.
            rank = 0 if matches(title) else 1 if matches(f"{title} {group}") else 2
            ranked.append((rank, (uid, title, note, row)))
        hits = [hit for _rank, hit in sorted(ranked, key=lambda item: item[0])]
        layout = self._results_layout
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        heading = QLabel(
            "Results" if hits or pages else "Nothing matches", self._results
        )
        heading.setProperty("pageTitle", True)
        layout.addWidget(heading)
        layout.addWidget(
            self._wrapping(
                self._hint(
                    self._results,
                    f"{len(hits)} setting{'s' if len(hits) != 1 else ''} "
                    f"for “{html.escape(text.strip())}”. Enter opens the first."
                    if hits or pages
                    else "Try a shorter word, or the name of a category.",
                )
            )
        )
        layout.addSpacing(10)
        self._hits = []
        for uid in pages:
            hit = _Hit(labels[uid], "Page", self._results)
            hit.clicked.connect(lambda u=uid: self._open_hit(u, None))
            layout.addWidget(hit)
            self._hits.append((uid, None))
        for uid, title, note, row in hits[:40]:
            where = labels.get(uid, "") + (f"  ·  {note}" if note else "")
            hit = _Hit(title, where, self._results)
            hit.clicked.connect(lambda u=uid, r=row: self._open_hit(u, r))
            layout.addWidget(hit)
            self._hits.append((uid, row))
        layout.addStretch()
        self._mark_rail(None)
        self._stack.setCurrentIndex(self._results_index)
        if self._compact:
            self._show_compact_page(True)

    def _open_first_hit(self) -> None:
        if self._search.text() and getattr(self, "_hits", None):
            self._open_hit(*self._hits[0])

    def _mark_rail(self, index: int | None) -> None:
        """Light the rail entry for page *index*, or none while searching."""
        group = self._rail_group
        group.setExclusive(False)
        for uid, button in self._rail_buttons.items():
            with QSignalBlocker(button):
                button.setChecked(self._rail_pages[uid] == index)
        group.setExclusive(True)
        self._rail_pill.sync(animate=False)

    def _open_hit(self, uid: str, row: _Row | None) -> None:
        self.show_category(uid)
        if row is None:
            return
        scroll = self._stack.currentWidget()

        def reveal() -> None:
            scroll.ensureWidgetVisible(row, 0, 120)
            row.setProperty("found", True)
            row.style().unpolish(row)
            row.style().polish(row)

            def fade() -> None:
                row.setProperty("found", False)
                row.style().unpolish(row)
                row.style().polish(row)

            QTimer.singleShot(1400, fade)

        QTimer.singleShot(0, reveal)

    # ── compact: the rail becomes a list you drill into ─────────────
    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(event)
        compact = self.width() < self.COMPACT_BELOW
        if compact != self._compact:
            self._set_compact(compact)

    def _set_compact(self, compact: bool) -> None:
        """Below COMPACT_BELOW the rail and a page cannot share the window:
        the rail fills it as a list, and picking an entry swaps in its page,
        the top bar's button stepping back to the list. Rows put wide controls
        under their text for the same reason."""
        self._compact = compact
        if compact:
            self._rail.setMinimumWidth(0)
            self._rail.setMaximumWidth(_QWIDGETSIZE_MAX)
        else:
            self._rail.setFixedWidth(self.RAIL_W)
        for row in self._rows:
            row.set_stacked(compact)
        for i in range(self._stack.count()):
            page = self._stack.widget(i).widget()
            page.gutter = 20 if compact else 48
        self._show_compact_page(False)

    def _show_compact_page(self, page: bool) -> None:
        wide = not self._compact
        self._rail.setVisible(wide or not page)
        self._stack.setVisible(wide or page)
        self._set_return_text()
        self._rail_pill.sync(animate=False)

    # ── shared row helpers ───────────────────────────────────────────
    def _hint(self, parent: QWidget, text: str) -> QLabel:
        label = QLabel(text, parent)
        label.setProperty("hint", True)
        label.setWordWrap(True)
        return label

    def _wrapping(self, label: QLabel) -> QLabel:
        """Let a label take the width it is given instead of asking for one.

        A word-wrapped QLabel still reports a size hint wide enough for its
        whole string, and the page adopts that as its width — with the
        horizontal scrollbar off, a sentence a few pixels too long is simply
        cut off rather than wrapped. Ignoring the hint horizontally makes the
        wrap depend on the card, which is the fixed thing here.
        """
        label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        label.setMinimumWidth(1)
        return label

    def _chip(self, parent: QWidget | None, text: str) -> QPushButton:
        # No chip carries a keyboard mnemonic, so an "&" in a label is always a
        # literal ampersand — left unescaped Qt eats it and underlines the next
        # letter ("History & Backups" → "History _Backups").
        button = QPushButton(text.replace("&", "&&"), parent)
        button.setProperty("chip", True)
        button.setMinimumHeight(30)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        return button

    def _buttons(self, *buttons: QWidget) -> QWidget:
        """A run of buttons that wraps onto a second line rather than widen
        the page."""
        strip = QWidget()
        flow = _FlowLayout(strip)
        for button in buttons:
            flow.addWidget(button)
        return strip

    def _reserve_checked_widths(self) -> None:
        """Size every chip for its *checked* label, not its resting one.

        A checked chip's text is semibold, and Qt sized the button when it was
        regular — so switching a long one on clipped a letter off each end of
        it. Called after the stylesheet lands, since that is what settles the
        font the metrics are read from.
        """
        for chip in self.findChildren(QPushButton):
            if not (chip.property("chip") or chip.property("segment")):
                continue
            font = QFont(chip.font())
            font.setWeight(QFont.Weight.DemiBold)
            width = QFontMetrics(font).horizontalAdvance(chip.text())
            slack = 28 if chip.property("segment") else 32  # QSS padding, border
            chip.setMinimumWidth(width + slack)

    def _group(
        self, page: QWidget, layout: QVBoxLayout, title: str, note: str = ""
    ) -> QVBoxLayout:
        """A titled box of rows. Returns the layout the rows go into."""
        label = QLabel(title, page)
        label.setProperty("group", True)
        layout.addWidget(label)
        if note:
            hint = self._wrapping(self._hint(page, note))
            hint.setContentsMargins(4, 0, 0, 2)
            layout.addWidget(hint)
        box = QFrame(page)
        box.setObjectName("swGroup")
        rows = QVBoxLayout(box)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(0)
        layout.addWidget(box)
        if self._building:
            self._group_text = f"{title} {note}"
        return rows

    def _row(
        self,
        rows: QVBoxLayout,
        title: str,
        description: str = "",
        control: QWidget | None = None,
        below: tuple[QWidget, ...] = (),
    ) -> _Row:
        """Name and a line of why on the left, the control on the right, and
        anything longer — status, a run of buttons — under the text."""
        box = rows.parentWidget()
        rule = None
        if rows.count():
            rule = QFrame(box)
            rule.setObjectName("swRule")
            rule.setFixedHeight(1)
            rows.addWidget(rule)
        row = _Row(box, control)
        row.rule = rule
        text = row.text_layout
        name = QLabel(title, row.text)
        name.setProperty("rowTitle", True)
        text.addWidget(name)
        if description:
            text.addWidget(self._wrapping(self._hint(row.text, description)))
        for widget in below:
            text.addWidget(widget)
        rows.addWidget(row)
        self._rows.append(row)
        if self._building:
            self._index.append((self._building, title, description, row))
            self._row_group[row] = self._group_text
        return row

    def _colour_switch(self, switch: _Switch) -> None:
        t = self._theme_now
        if t is not None:
            off = QColor(t.muted)
            off.setAlpha(110)
            switch.set_colors(off, QColor(t.accent), QColor("white"))

    def _switch(self, signal) -> _Switch:
        switch = _Switch(self)
        switch.toggled.connect(signal.emit)
        self._switches.append(switch)
        return switch

    def _segmented(
        self, options: list[tuple[str, object]], registry: dict, signal
    ) -> QWidget:
        """Mutually exclusive choices in one tray, the pill sliding inside it."""
        tray = QFrame(self)
        tray.setObjectName("swTray")
        line = QHBoxLayout(tray)
        line.setContentsMargins(2, 2, 2, 2)
        line.setSpacing(0)
        group = QButtonGroup(self)
        group.setExclusive(True)
        for text, value in options:
            button = QPushButton(text.replace("&", "&&"), tray)
            button.setProperty("segment", True)
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked, v=value: signal.emit(v))
            group.addButton(button)
            line.addWidget(button)
            registry[value] = button
        self._attach_pill(tray, group)
        return tray

    def _stops_slider(self, stops: list[tuple[str, int]], signal) -> _StopsSlider:
        slider = _StopsSlider(stops, signal.emit)
        self._sliders.append(slider)
        return slider

    def _dropdown(
        self, options: list[tuple[str, object]], on_pick
    ) -> tuple[QPushButton, dict[object, QAction]]:
        """A chip naming the current choice that opens a menu of all of them,
        for more choices than a tray can hold. :meth:`_pick` shows a value."""
        button = self._chip(None, "")
        menu = GlassMenu(button)
        group = QActionGroup(menu)
        group.setExclusive(True)
        actions: dict[object, QAction] = {}
        for label, value in options:
            action = QAction(label, menu)
            action.setCheckable(True)
            action.triggered.connect(lambda _checked=False, v=value: on_pick(v))
            group.addAction(action)
            menu.addAction(action)
            actions[value] = action
        button.clicked.connect(lambda: popup_below(menu, button))
        self._pick(button, actions, options[0][1])
        return button, actions

    @staticmethod
    def _pick(button: QPushButton, actions: dict, value: object) -> None:
        action = actions.get(value)
        if action is None:
            return
        # No QSignalBlocker here, unlike every chip setter: the exclusive
        # QActionGroup unchecks the siblings by *watching* the action, so muting
        # it leaves the old tick in place and the menu grows a second one.
        # setChecked emits toggled, not triggered — nothing round-trips.
        action.setChecked(True)
        button.setText(f"{action.text()}  ▾")

    def _attach_pill(self, parent: QWidget, group: QButtonGroup) -> None:
        """Park the island's sliding selection lozenge behind *group*'s
        checked chip; QSS keeps checked chip backgrounds transparent."""

        def checked_rect() -> QRect | None:
            button = group.checkedButton()
            return button.geometry() if button is not None else None

        pill = SlidingPill(parent, checked_rect, radius=self.PILL_RADIUS)
        group.buttonToggled.connect(lambda _button, _checked: pill.sync())
        self._pills.append(pill)

    # ── the pages ────────────────────────────────────────────────────
    def _build_appearance(self, page: QWidget, layout: QVBoxLayout) -> None:
        showcase = QWidget(page)
        line = QHBoxLayout(showcase)
        line.setContentsMargins(0, 4, 0, 4)
        line.setSpacing(22)
        self._preview = _LookPreview(showcase)
        self.motion_mode_changed.connect(self._replay_preview)
        line.addWidget(self._preview)
        words = QVBoxLayout()
        words.setSpacing(6)
        caption = QLabel("Preview", showcase)
        caption.setProperty("caption", True)
        words.addWidget(caption)
        words.addWidget(
            self._wrapping(
                self._hint(
                    showcase,
                    "What this page can't show on itself: how much shows through "
                    "a panel over your notes, which side the sidebar is on and "
                    "where the page map sits. Changing Motion replays the panel "
                    "arriving at that speed.",
                )
            )
        )
        line.addLayout(words, stretch=1)
        line.setAlignment(words, Qt.AlignmentFlag.AlignVCenter)
        showcase.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        layout.addWidget(showcase)

        look = self._group(page, layout, "Look")
        self._row(
            look,
            "Theme",
            "Auto follows your desktop's light or dark setting.",
            self._segmented(
                [("Light", "light"), ("Dark", "dark"), ("Auto", "auto")],
                self._theme_mode_buttons,
                self.theme_mode_changed,
            ),
        )
        self._dark_pdfs_btn = self._switch(self.dark_pdfs_toggled)
        self._row(
            look,
            "Dark PDFs",
            "On a dark theme PDF pages turn dark too, so what you write over "
            "them stays readable. Colours keep their hue, and photos stay as "
            "they are.",
            self._dark_pdfs_btn,
        )
        self._transparency_slider = self._stops_slider(
            TRANSPARENCY_STOPS, self.transparency_changed
        )
        self._row(
            look,
            "Transparency",
            "How much of your notes shows through panels and menus. Lower is "
            "easier to read over busy pages; Solid swaps the frosted glass for "
            "plain, flat panels.",
            self._transparency_slider,
        )

        self._row(
            look,
            "Motion",
            "How fast panels, menus and the page map move.",
            self._segmented(
                [
                    ("Off", "off"),
                    ("Quick", "quick"),
                    ("Normal", "normal"),
                    ("Relaxed", "relaxed"),
                ],
                self._motion_buttons,
                self.motion_mode_changed,
            ),
        )

        swatches = QWidget()
        row = QHBoxLayout(swatches)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        group = QButtonGroup(self)
        group.setExclusive(True)
        entries = list(PRESETS.items()) + [("custom", ("Custom…", ""))]
        for key, (label, seed) in entries:
            swatch = _AccentSwatch(seed, label, swatches)
            swatch.clicked.connect(lambda _c, k=key: self._on_accent_chip(k))
            group.addButton(swatch)
            row.addWidget(swatch)
            self._accent_buttons[key] = swatch
        self._row(
            look,
            "Accent",
            "Selections, links and highlights.",
            swatches,  # the ring is this group's state — no sliding pill
        )

        placement = self._group(page, layout, "Layout")
        self._row(
            placement,
            "Sidebar",
            "Which edge the notebook sidebar opens from.",
            self._segmented(
                [("Left", "left"), ("Right", "right")],
                self._sidebar_side_buttons,
                self.sidebar_side_changed,
            ),
        )
        self._row(
            placement,
            "Page map",
            "Where the view is on the page. With the sidebar folded it can "
            "float in a corner while you move, or stay there. Drag the "
            "floating map by the handle on its top edge to another corner.",
            self._segmented(
                [
                    ("Off", "off"),
                    ("Sidebar", "sidebar"),
                    ("Moving", "auto"),
                    ("Always", "always"),
                ],
                self._page_map_buttons,
                self.page_map_mode_changed,
            ),
        )

    def _on_accent_chip(self, key: str) -> None:
        if key != "custom":
            self.accent_changed.emit(key)
            return
        # The picker is the one place a colourway is not a preset, so seed it
        # with whatever is live rather than with the default.
        current = QColor(seed_for(self._accent))
        chosen = glass_color(self, current, title="Accent colour")
        if chosen is not None:
            self.accent_changed.emit(chosen.name())
        else:
            self.set_accent(self._accent)  # cancelled — put the check back

    def _build_writing(self, page: QWidget, layout: QVBoxLayout) -> None:
        strengths = [("Off", 0.0), ("Low", 0.2), ("Med", 0.35), ("High", 0.5)]
        ink = self._group(page, layout, "Ink")
        self._row(
            ink,
            "Stabilization",
            "Damps shake in the line as you draw.",
            self._segmented(
                strengths,
                self._pen_stabilization_buttons,
                self.pen_stabilization_changed,
            ),
        )
        self._row(
            ink,
            "Pressure smoothing",
            "Evens out how quickly a stroke changes width.",
            self._segmented(
                strengths,
                self._pressure_smoothing_buttons,
                self.pressure_smoothing_changed,
            ),
        )
        self._row(
            ink,
            "Shape snapping",
            "Hold at the end of a stroke to turn it into a clean line, box, "
            "circle or arrow. Shift snaps only while Shift is held.",
            self._segmented(
                [("Off", "off"), ("Shift", "shift"), ("Auto", "auto")],
                self._stroke_recognition_mode_buttons,
                self.stroke_recognition_mode_changed,
            ),
        )

        buttons = self._group(
            page,
            layout,
            "Pen buttons",
            "Hold a button to use another tool; let go and you're back.",
        )
        choices = [
            ("Eraser", "ERASER"),
            ("Select", "SELECT"),
            ("Highlighter", "HIGHLIGHTER"),
            ("Laser pointer", "LASER"),
            ("Pen", "PEN"),
            ("Nothing", ""),
        ]
        for key, title, description in (
            (
                "eraser",
                "Eraser button",
                "The eraser end, or the button your pen reports as one.",
            ),
            ("side", "Side button", "Any other button on the barrel."),
        ):
            picker = self._dropdown(
                choices,
                lambda tool, k=key: self.stylus_button_changed.emit(k, tool),
            )
            self._stylus_button_pickers[key] = picker
            self._row(buttons, title, description, picker[0])

        touch = self._group(page, layout, "Touch")
        self._ignore_touch_while_pen_active_btn = self._switch(
            self.ignore_touch_while_pen_active_toggled
        )
        self._row(
            touch,
            "Ignore touch while the pen is near",
            "Palm rejection: your hand can rest on the screen while you write.",
            self._ignore_touch_while_pen_active_btn,
        )

        writing = self._group(page, layout, "Typing")
        self._note_font_btn = self._chip(None, "")
        self._note_font_btn.clicked.connect(self._open_font_picker)
        self._row(
            writing,
            "Font",
            "What new text boxes are written in. A box keeps the font it was "
            "written in, and shows in another one where that isn't installed.",
            self._note_font_btn,
        )
        self.set_note_font("")
        self._cell_glow_btn = self._switch(self.table_cell_glow_toggled)
        self._row(
            writing,
            "Highlight table cells",
            "Moving into a table cell lights it up for a moment, so you can "
            "see where the caret landed.",
            self._cell_glow_btn,
        )

        typing = self._group(page, layout, "Equations")
        self._math_suggest_btn = self._switch(self.math_suggestions_toggled)
        self._row(
            typing,
            "Command suggestions",
            "While you type \\… in an equation, list the commands that match "
            "(\\inf → \\infty). Tab or Enter takes one.",
            self._math_suggest_btn,
        )
        self._math_source_btn = self._switch(self.math_source_toggled)
        self._row(
            typing,
            "LaTeX source",
            "Show the LaTeX of the equation you are editing on a strip under it, "
            "with the caret at the same place.",
            self._math_source_btn,
        )

    def _build_canvas(self, page: QWidget, layout: QVBoxLayout) -> None:
        # The paper of the page you are on — a per-page property, so it says
        # so. One dropdown, matching the toolbar's picker next to it.
        this_page = self._group(page, layout, "This page")
        self._layout_btn, self._layout_actions = self._dropdown(
            list(PAGE_LAYOUT_CHOICES), self.page_layout_changed.emit
        )
        self._row(
            this_page,
            "Paper",
            "Size and scrolling of the page you're on. The same picker sits "
            "on the toolbar.",
            self._layout_btn,
        )

        # Both modes repaint the whole viewport every frame, so both are immune
        # to the display-stack artifacts (see CanvasView) — this only picks how
        # the frame is composed. Compatibility exists because the buffer is the
        # part that could go wrong on an unusual display scale.
        drawing = self._group(page, layout, "Drawing")
        self._row(
            drawing,
            "Panning",
            "Compatibility redraws everything each frame. Slower; try it if "
            "panning looks wrong.",
            self._segmented(
                [("Buffered", "buffered"), ("Compatibility", "compatibility")],
                self._render_mode_buttons,
                self.render_mode_changed,
            ),
        )
        self._row(
            drawing,
            "Grid lines",
            "How strongly the grid, dots and lines show on the paper, on "
            "screen and in print.",
            self._segmented(
                [("Faint", 0.5), ("Normal", 1.0), ("Strong", 1.8), ("Bold", 2.6)],
                self._grid_strength_buttons,
                self.grid_strength_changed,
            ),
        )
        self._antialias_btn = self._switch(self.antialiasing_toggled)
        self._row(
            drawing,
            "Antialiasing",
            "Smooth edges on ink and shapes.",
            self._antialias_btn,
        )
        self._smooth_btn = self._switch(self.smooth_images_toggled)
        self._row(
            drawing,
            "Smooth images",
            "Interpolate images and PDFs when they're scaled.",
            self._smooth_btn,
        )

        arranging = self._group(page, layout, "Arranging")
        self._alignment_guides_btn = self._switch(self.alignment_guides_toggled)
        self._row(
            arranging,
            "Alignment guides",
            "A selection you drag lines up with the paper and with nearby text, "
            "images and shapes, and keeps even gaps between them.",
            self._alignment_guides_btn,
        )

    def _build_features(self, page: QWidget, layout: QVBoxLayout) -> None:
        start = self._group(page, layout, "Start page")
        self._start_on_launch_btn = self._switch(self.start_page_on_launch_toggled)
        self._row(
            start,
            "Show Start on launch",
            "After a few hours away, the app opens on the Start page. Off, it "
            "opens the page you were last on.",
            self._start_on_launch_btn,
        )

        remind = self._group(page, layout, "Notifications")
        self._reminders_btn = self._switch(self.event_reminders_toggled)
        can_remind = notifier.available()
        self._reminders_btn.setEnabled(can_remind)
        self._row(
            remind,
            "Remind me of events",
            "A notification before each event in this notebook's schedule, while "
            "Penultimate is open. Events from your other calendars don't get one."
            if can_remind
            else "Needs the notify-send command, which this computer doesn't have. "
            "It comes with libnotify (libnotify-bin on Ubuntu and Debian).",
            self._reminders_btn,
        )
        self._lead = 0
        self._lead_field = QLineEdit(page)
        self._lead_field.setObjectName("swTime")
        self._lead_field.setAccessibleName("How long before")
        self._lead_field.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lead_field.setFixedSize(132, 34)
        self._lead_field.editingFinished.connect(self._on_lead_typed)
        self._row(
            remind,
            "How long before",
            f"Any time up to {reminders.lead_text(reminders.MAX_LEAD)}, such as 45 min, "
            "2 hours or 1 day. 0 is at the start.",
            self._lead_field,
        )
        self._todo_reminders_btn = self._switch(self.todo_reminders_toggled)
        self._todo_reminders_btn.setEnabled(can_remind)
        self._row(
            remind,
            "Remind me of old to-dos",
            "One notification a day while to-dos have been on the list for over a week.",
            self._todo_reminders_btn,
        )
        self._todo_time = 0
        self._todo_time_field = QLineEdit(page)
        self._todo_time_field.setObjectName("swTime")
        self._todo_time_field.setAccessibleName("Time of day")
        self._todo_time_field.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._todo_time_field.setFixedSize(84, 34)
        self._todo_time_field.editingFinished.connect(self._on_todo_time_typed)
        self._row(remind, "Time of day", "Any time, such as 18:30 or 7pm.", self._todo_time_field)
        self._conflict_notices_btn = self._switch(self.conflict_notices_toggled)
        self._conflict_notices_btn.setEnabled(can_remind)
        self._row(
            remind,
            "Pages with two versions",
            "When a page was changed on two devices and sync can't put the changes "
            "together, so you choose which one to keep.",
            self._conflict_notices_btn,
        )

        templates = self._group(page, layout, "Templates")
        templates_btn = self._chip(None, "Open")
        templates_btn.clicked.connect(self.templates_requested.emit)
        self._row(
            templates,
            "Page templates",
            "See and edit them, and choose which sections and events start from "
            "one. The arrow beside + Page opens them too.",
            templates_btn,
        )
        self._template_offer_btn = self._switch(self.template_offer_toggled)
        self._row(
            templates,
            "Offer templates on new pages",
            "In sections that have no template of their own.",
            self._template_offer_btn,
        )

        experimental = self._group(
            page,
            layout,
            "Experimental",
            "Unfinished and heavier than the rest. Off until you turn them on.",
        )
        self._voice_btn = self._switch(self.voice_assistant_toggled)
        self._row(
            experimental,
            "Voice assistant",
            "Dictate into the page and speak commands (Ctrl+Shift+A). Downloads "
            "a speech model the first time.",
            self._voice_btn,
        )
        self._plots_3d_btn = self._switch(self.plots_3d_toggled)
        self._row(
            experimental,
            "3D surfaces",
            "Adds a 3D surface plot type to the graph plotter (Ctrl+Alt+P).",
            self._plots_3d_btn,
        )

        # Handwriting search is the one opt-in with work to report: a model to
        # fetch, then a pass over the notebook that takes a while. Its status
        # sits in its own row, under the description, and is gone entirely
        # while the switch is off.
        self._handwriting_panel = QWidget()
        handwriting = QVBoxLayout(self._handwriting_panel)
        handwriting.setContentsMargins(0, 4, 0, 0)
        handwriting.setSpacing(6)
        self._handwriting_status = self._wrapping(
            self._hint(self._handwriting_panel, "")
        )
        handwriting.addWidget(self._handwriting_status)
        self._handwriting_command = QLabel(
            HANDWRITING_INSTALL_COMMAND, self._handwriting_panel
        )
        self._handwriting_command.setObjectName("setupCommand")
        self._handwriting_command.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._wrapping(self._handwriting_command)
        self._handwriting_command.setWordWrap(True)
        self._handwriting_command.hide()
        handwriting.addWidget(self._handwriting_command)
        self._handwriting_copy_btn = self._chip(None, "Copy command")
        self._handwriting_copy_btn.clicked.connect(self._copy_handwriting_command)
        self._handwriting_copy_btn.hide()
        self._handwriting_reindex_btn = self._chip(None, "Read everything again")
        self._handwriting_reindex_btn.setToolTip(
            "Throw the index away and read every page from scratch. Only worth "
            "it after an upgrade, or if search is missing things it should find."
        )
        self._handwriting_reindex_btn.clicked.connect(
            self.handwriting_reindex_requested.emit
        )
        self._handwriting_reindex_btn.hide()
        handwriting.addWidget(
            self._buttons(self._handwriting_copy_btn, self._handwriting_reindex_btn)
        )
        self._handwriting_panel.hide()

        self._handwriting_btn = self._switch(self.handwriting_search_toggled)
        self._row(
            experimental,
            "Handwriting search",
            "Reads your handwriting so Ctrl+F can find it and Ctrl+Shift+C can "
            "copy it. Downloads a 77 MB model the first time; your ink is "
            "never changed.",
            self._handwriting_btn,
            below=(self._handwriting_panel,),
        )

        # A model stays on disk after its feature is turned off, in case it is
        # turned back on; this is where that space comes back.
        self._model_chips: dict[str, QPushButton] = {}
        for kind in ("speech", "handwriting"):
            chip = self._chip(None, "")
            chip.clicked.connect(lambda _=False, k=kind: self._delete_model(k))
            self._model_chips[kind] = chip
        self._models_row = self._row(
            experimental,
            "Downloaded models",
            "Kept after their feature is turned off. Turning it back on downloads "
            "the model again.",
            below=(self._buttons(*self._model_chips.values()),),
        )
        for switch in (self._voice_btn, self._handwriting_btn):
            switch.toggled.connect(lambda _on: self._refresh_models())

    def _build_ai(self, page: QWidget, layout: QVBoxLayout) -> None:
        studio = self._group(page, layout, "AI Studio")
        self._studio_btn = self._switch(self.ai_studio_toggled)
        self._row(
            studio,
            "AI Studio",
            "Summaries, explanations, flashcards and quizzes from your pages and "
            "annotated PDFs, beside the canvas (Ctrl+J). Nothing is sent until you "
            "ask, and only to the provider you connect.",
            self._studio_btn,
        )

        # Everything else about the Studio is gone while it is off, as a whole.
        self._ai_panel = QWidget(page)
        panel = QVBoxLayout(self._ai_panel)
        panel.setContentsMargins(0, 0, 0, 0)
        panel.setSpacing(layout.spacing())
        providers = self._group(self._ai_panel, panel, "Providers")
        self._ai_providers_box = QWidget(self._ai_panel)
        self._ai_providers_list = QVBoxLayout(self._ai_providers_box)
        self._ai_providers_list.setContentsMargins(0, 4, 0, 0)
        self._ai_providers_list.setSpacing(6)
        connect = self._chip(None, "Connect a provider…")
        connect.clicked.connect(self.ai_setup_requested.emit)
        self._row(
            providers,
            "Connected",
            "OpenRouter, OpenAI, Anthropic, Gemini, Mistral, Groq, DeepSeek, or a "
            "model on this computer with Ollama or LM Studio. Keys live in your "
            "system keyring or an environment variable — or, if you agree to it, a "
            "private file — never in the settings file.",
            below=(self._ai_providers_box, self._buttons(connect)),
        )

        send = self._group(
            self._ai_panel,
            panel,
            "What the Studio may send",
            "Off sends text only: typed words, recognised handwriting and a PDF's own text.",
        )
        self._ai_ink_btn = _Switch(self)
        self._switches.append(self._ai_ink_btn)
        self._ai_ink_btn.toggled.connect(lambda on: set_pref("ai_send_ink_images", on))
        self._row(
            send,
            "Handwriting as screenshots",
            "So the model reads what you wrote by hand, drawings and arrows included.",
            self._ai_ink_btn,
        )
        self._ai_pdf_btn = _Switch(self)
        self._switches.append(self._ai_pdf_btn)
        self._ai_pdf_btn.toggled.connect(lambda on: set_pref("ai_send_pdf_images", on))
        self._row(
            send,
            "Annotated PDF pages as screenshots",
            "Your highlights and margin notes, exactly as they sit on the page. "
            "Pages you haven't marked go as text.",
            self._ai_pdf_btn,
        )

        answers = self._group(self._ai_panel, panel, "Answers")
        self._ai_language_btn, self._ai_language_actions = self._dropdown(
            [
                ("Same as my notes", ""),
                ("English", "English"),
                ("Deutsch", "German"),
                ("Français", "French"),
                ("Español", "Spanish"),
                ("Italiano", "Italian"),
                ("Nederlands", "Dutch"),
                ("Português", "Portuguese"),
                ("Polski", "Polish"),
                ("日本語", "Japanese"),
                ("中文", "Chinese"),
            ],
            self._on_ai_language,
        )
        self._row(answers, "Language", "", self._ai_language_btn)
        layout.addWidget(self._ai_panel)
        self._ai_panel.hide()

        # The server is a separate program a client starts for itself, so
        # there is nothing here to run — what this group decides is whether
        # the notebook answers when one does, and it hands over the setup a
        # client needs rather than sending anyone to the README for it.
        assistants = self._group(
            page,
            layout,
            "Assistants over MCP",
            "For AI apps outside Penultimate, like Claude Code or Claude Desktop.",
        )
        self._mcp_access_btn = _Switch(self)
        self._switches.append(self._mcp_access_btn)
        self._mcp_access_btn.toggled.connect(self._on_mcp_access_chip)
        self._mcp_presence = self._wrapping(self._hint(None, ""))
        self._mcp_presence.setToolTip(
            "Whether a client has the server running on this machine right now"
        )
        self._mcp_workspace_hint = self._wrapping(self._hint(None, ""))
        self._row(
            assistants,
            "Allow access",
            "A local MCP server lets assistants like Claude read and edit this "
            "notebook. Their changes are marked in the history and on the "
            "canvas.",
            self._mcp_access_btn,
            below=(self._mcp_presence, self._mcp_workspace_hint),
        )
        self._mcp_read_only_btn = self._switch(self.mcp_read_only_toggled)
        self._row(
            assistants,
            "Read-only",
            "Let them look things up, but not write anything back.",
            self._mcp_read_only_btn,
        )

        self._mcp_claude_btn = self._chip(None, "Add to Claude Code")
        self._mcp_claude_btn.clicked.connect(self.mcp_add_to_claude_requested.emit)
        self._mcp_command_btn = self._chip(None, "Copy command")
        self._mcp_command_btn.setToolTip(
            "The command a client spawns to talk to this notebook"
        )
        self._mcp_command_btn.clicked.connect(
            lambda: self._copy_mcp(self._mcp_command_btn, self._mcp_command)
        )
        self._mcp_config_btn = self._chip(None, "Copy config")
        self._mcp_config_btn.setToolTip(
            "The mcpServers entry, for a client that keeps its servers in a file"
        )
        self._mcp_config_btn.clicked.connect(
            lambda: self._copy_mcp(self._mcp_config_btn, self._mcp_config)
        )
        self._mcp_message = self._wrapping(self._hint(None, ""))
        self._mcp_message.hide()
        self._row(
            assistants,
            "Set up a client",
            "",
            below=(
                self._buttons(
                    self._mcp_claude_btn, self._mcp_command_btn, self._mcp_config_btn
                ),
                self._mcp_message,
            ),
        )

    def _build_saving(self, page: QWidget, layout: QVBoxLayout) -> None:
        saving = self._group(page, layout, "Saving")
        self._autosave_slider = self._stops_slider(
            AUTOSAVE_STOPS, self.autosave_interval_changed
        )
        self._row(
            saving,
            "Save changes every",
            "How long unsaved work can sit before it is written to the notebook "
            "folder. Off saves only when you ask (Ctrl+S).",
            self._autosave_slider,
        )

        history = self._group(
            page,
            layout,
            "Version history",
            "Snapshots are copies of the whole notebook, taken while you work. "
            "Open a page's history from the sidebar to restore one.",
        )
        self._snapshot_slider = self._stops_slider(
            SNAPSHOT_STOPS, self.snapshot_interval_changed
        )
        self._row(
            history,
            "Snapshot every",
            "The shortest gap between two snapshots while the notebook has "
            "unsaved changes. Off stores nothing.",
            self._snapshot_slider,
        )
        self._retention_slider = self._stops_slider(
            RETENTION_STOPS, self.history_retention_changed
        )
        self._row(history, "Keep versions for", "", self._retention_slider)
        self._budget_slider = self._stops_slider(
            BUDGET_STOPS, self.history_budget_changed
        )
        self._row(
            history,
            "Disk budget",
            "The oldest snapshots are dropped once the store passes this size.",
            self._budget_slider,
        )
        self._history_external_btn = self._switch(self.history_external_toggled)
        self._row(
            history,
            "Store outside the notebook",
            "Keep versions in your data folder instead of the notebook folder, "
            "so they never sync with the notebook.",
            self._history_external_btn,
        )
        snapshot_btn = self._chip(None, "Snapshot now")
        snapshot_btn.clicked.connect(self.snapshot_now_requested.emit)
        self._history_status = self._wrapping(self._hint(None, ""))
        self._row(history, "Stored versions", "", snapshot_btn, below=(self._history_status,))

        deleted = self._group(page, layout, "Recently deleted")
        self._trash_slider = self._stops_slider(TRASH_STOPS, self.trash_retention_changed)
        self._row(
            deleted,
            "Keep deleted pages for",
            "Sections and templates too. After that they are removed for good.",
            self._trash_slider,
        )

        syncing = self._group(
            page,
            layout,
            "Sync",
            "Keep this notebook the same on your other computers and your phone.",
        )
        self._cloud_rows: dict[str, SimpleNamespace] = {}
        for provider, name, what, forget in CLOUD_DRIVES:
            row = SimpleNamespace(
                status=self._wrapping(self._hint(None, "")),
                connect=self._chip(None, "Connect…"),
                sync=self._chip(None, "Sync now"),
                open=self._chip(None, "Open a notebook…"),
                disconnect=self._chip(None, "Stop syncing"),
                forget=self._chip(None, forget),
            )
            row.connect.clicked.connect(lambda _=False, p=provider: self.cloud_connect_requested.emit(p))
            row.sync.clicked.connect(self.cloud_sync_now_requested.emit)
            row.open.setToolTip(
                f"Download a notebook another device put on {name}, and keep it in sync"
            )
            row.open.clicked.connect(lambda _=False, p=provider: self.cloud_open_requested.emit(p))
            row.disconnect.clicked.connect(self.cloud_disconnect_requested.emit)
            row.forget.clicked.connect(lambda _=False, p=provider: self.cloud_forget_requested.emit(p))
            self._row(
                syncing,
                name,
                what,
                below=(
                    row.status,
                    self._buttons(row.connect, row.sync, row.open, row.disconnect, row.forget),
                ),
            )
            self._cloud_rows[provider] = row
        for name, what in PLANNED_DRIVES:
            soon = self._chip(None, "Coming later")
            soon.setEnabled(False)
            self._row(syncing, name, what, soon)
        self._cloud_mode_buttons: dict[str, QPushButton] = {}
        self._cloud_mode_hint = self._wrapping(self._hint(None, ""))
        self._row(
            syncing,
            "When to sync",
            "",
            self._segmented(SYNC_MODES, self._cloud_mode_buttons, self.cloud_mode_changed),
            below=(self._cloud_mode_hint,),
        )
        self._cloud_interval = self._stops_slider(SYNC_STOPS, self.cloud_interval_changed)
        self._cloud_interval_row = self._row(
            syncing,
            "Every",
            "How often your changes go up and other devices' come down while "
            "you're in the app. In the background it's three times as long, "
            "and coming back catches up at once.",
            self._cloud_interval,
        )
        self._cloud_wifi_switch = self._switch(self.cloud_wifi_only_changed)
        self._cloud_wifi_row = self._row(
            syncing,
            "Wi-Fi only",
            "On a metered connection, such as a phone's hotspot, wait. Sync now still works.",
            self._cloud_wifi_switch,
        )

        calendars = self._group(
            page,
            layout,
            "Calendars",
            "Events from your other calendars on the Start page, beside your own. "
            "They're shown, not changed.",
        )
        self._calendars_box = QWidget(page)
        self._calendars_list = QVBoxLayout(self._calendars_box)
        self._calendars_list.setContentsMargins(0, 4, 0, 0)
        self._calendars_list.setSpacing(6)
        self._calendar_add = self._chip(None, "Add calendar…")
        self._calendar_add.clicked.connect(self.calendar_add_requested.emit)
        self._calendar_refresh = self._chip(None, "Refresh now")
        self._calendar_refresh.clicked.connect(self.calendar_refresh_requested.emit)
        self._row(
            calendars,
            "Other calendars",
            "Google, Nextcloud, Infomaniak, iCloud, Outlook, WebUntis and others, by "
            "their iCal link. Each shows in all your notebooks unless you choose some. "
            "The list reaches your other devices with your notebooks; each device "
            "keeps the links itself.",
            below=(self._calendars_box, self._buttons(self._calendar_add, self._calendar_refresh)),
        )

        publishing = self._group(
            page,
            layout,
            "Publishing",
            "A published site can be read by anyone with the address.",
        )
        self._publish_preview_btn = self._chip(None, "Preview…")
        self._publish_preview_btn.setToolTip("Build it and open it, without publishing")
        self._publish_preview_btn.clicked.connect(self.publish_preview_requested.emit)
        self._publish_btn = self._chip(None, "Publish…")
        self._publish_btn.setToolTip("Put pages on the web as a small site")
        self._publish_btn.clicked.connect(self.publish_requested.emit)
        self._unpublish_btn = self._chip(None, "Take it down")
        self._unpublish_btn.setToolTip("Stop serving it; your notebook is untouched")
        self._unpublish_btn.clicked.connect(self.unpublish_requested.emit)
        self._publish_account = self._wrapping(self._hint(None, ""))
        self._publish_url = self._wrapping(self._hint(None, ""))
        self._publish_url.setOpenExternalLinks(True)
        self._publish_message = self._wrapping(self._hint(None, ""))
        self._publish_message.hide()
        self._row(
            publishing,
            "Publish to the web",
            "Pages become a small site on GitHub Pages.",
            below=(
                self._publish_account,
                self._publish_url,
                self._buttons(
                    self._publish_preview_btn,
                    self._publish_btn,
                    self._unpublish_btn,
                ),
                self._publish_message,
            ),
        )
        self._row(
            publishing,
            "Your writing",
            "Real text can be selected and searched on the site. In the picture, "
            "it looks exactly like the page.",
            self._segmented(
                [("Real text", "html"), ("In the picture", "svg")],
                self._publish_text_mode_buttons,
                self.publish_text_mode_changed,
            ),
        )
        self._row(
            publishing,
            "Repository",
            "Where the site's files are kept. The site is public either way; a "
            "private repository usually needs a paid GitHub plan.",
            self._segmented(
                [("Public", False), ("Private", True)],
                self._publish_private_buttons,
                self.publish_private_toggled,
            ),
        )

    def _on_mcp_access_chip(self, enabled: bool) -> None:
        # Read-only says nothing while nothing is being let in at all.
        self._mcp_read_only_btn.setEnabled(enabled)
        self.mcp_access_toggled.emit(enabled)

    def _copy_mcp(self, button: QPushButton, text: str) -> None:
        if not text:
            return
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)
        # Like the voice card's: the button only has to admit it did something,
        # and set_mcp_state puts its name back the next time the page is shown.
        button.setText("Copied")

    def set_mcp_state(
        self,
        *,
        enabled: bool,
        read_only: bool,
        command: str,
        config: str,
        workspace: str,
        installed: bool,
        claude_cli: bool,
    ) -> None:
        self._mcp_command = command
        self._mcp_config = config
        for button, value in (
            (self._mcp_access_btn, enabled),
            (self._mcp_read_only_btn, read_only),
        ):
            blocker = QSignalBlocker(button)
            button.setChecked(value)
            del blocker
        self._mcp_read_only_btn.setEnabled(enabled)
        self._mcp_command_btn.setText("Copy command")
        self._mcp_config_btn.setText("Copy config")
        self._mcp_claude_btn.setEnabled(claude_cli)
        self._mcp_claude_btn.setToolTip(
            "Adds it to Claude Code for every project"
            if claude_cli
            else "The Claude Code CLI was not found on this machine"
        )
        self._mcp_workspace_hint.setText(
            f"Serves whichever notebook is open here — right now {workspace}."
            if workspace
            else "Open a notebook and it is the one that gets served."
        )
        self._refresh_mcp_presence()
        self.set_mcp_message(
            ""
            if installed
            else "The MCP extras are not installed yet — run "
            "pip install -e '.[mcp]' in the app's folder."
        )

    def _refresh_mcp_presence(self) -> None:
        """Who is connected, read off disk — see core.mcp_presence.

        Polled rather than pushed: the servers are other processes that come
        and go without telling anyone, and there is nothing here worth a
        watcher when the answer is one directory listing.
        """
        active, text = mcp_presence.describe(mcp_presence.sessions())
        self._mcp_presence.setText(f"{'●' if active else '○'}  {text}")

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._refresh_models()
        self._refresh_menu_entry()
        self._refresh_mcp_presence()
        self._mcp_presence_timer.start()
        # Reopening on the page it was left on is not a rail click, so ask
        # here too — otherwise the address is only ever re-measured by people
        # who navigate away and back.
        if self._stack.currentIndex() == self._rail_pages.get("saving"):
            self.publish_status_requested.emit()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        finish_running(self, "_page_swap")
        self._mcp_presence_timer.stop()

    def set_mcp_message(self, text: str) -> None:
        """Say how the last setup attempt went, or what is still missing."""
        self._mcp_message.setText(text)
        self._mcp_message.setVisible(bool(text))

    def set_history_options(
        self,
        *,
        autosave_ms: int,
        interval_min: int,
        retention_days: int,
        budget_mb: int,
        external: bool,
        trash_retention_days: int,
    ) -> None:
        self._autosave_slider.set_value(autosave_ms)
        self._snapshot_slider.set_value(interval_min)
        self._retention_slider.set_value(retention_days)
        self._budget_slider.set_value(budget_mb)
        self._trash_slider.set_value(trash_retention_days)
        with QSignalBlocker(self._history_external_btn):
            self._history_external_btn.setChecked(external)

    def set_history_status(self, text: str) -> None:
        """The live "what history is costing you" line."""
        self._history_status.setText(text)

    def set_cloud_state(
        self,
        status: str,
        *,
        provider: str,
        running: bool,
        signed_in: Collection[str],
        interval_s: int,
        mode: str = "auto",
        wifi_only: bool = False,
        can_tell_metered: bool = True,
    ) -> None:
        """Push the sync's status; nothing here is remembered.

        *provider* is the drive the open notebook syncs with ("" when none),
        *signed_in* the drives this computer holds an account for.
        """
        self._cloud_interval.set_value(interval_s)
        for value, button in self._cloud_mode_buttons.items():
            with QSignalBlocker(button):
                button.setChecked(value == mode)
        self._cloud_mode_hint.setText({
            "auto": "On opening, at the interval below (three times as long while "
            "the app is in the background), on coming back once that has passed, "
            "half a minute after a change, and on closing.",
            "open": "When the notebook opens, half a minute after a change, and when the app closes.",
            "hand": "Only when you press Sync now.",
        }.get(mode, ""))
        self._cloud_interval_row.set_shown(mode == "auto")
        with QSignalBlocker(self._cloud_wifi_switch):
            self._cloud_wifi_switch.setChecked(wifi_only)
        self._cloud_wifi_row.set_shown(mode != "hand" and can_tell_metered)
        for name, row in self._cloud_rows.items():
            linked = name == provider
            row.status.setText(status if linked else "")
            row.status.setVisible(linked)
            # A notebook syncs with one drive at a time. Without an account
            # its link can't sync either: Connect asks for one and picks the
            # same folder up again.
            row.connect.setVisible(not provider or (linked and name not in signed_in))
            row.sync.setVisible(linked)
            row.sync.setEnabled(not running)
            row.disconnect.setVisible(linked)
            row.forget.setVisible(name in signed_in)

    def set_publish_state(
        self,
        *,
        account: str | None,
        gh_installed: bool,
        text_mode: str,
        last_url: str,
        busy: bool,
        private: bool = False,
        checking: bool = False,
    ) -> None:
        """Push what the host measured; nothing here is remembered."""
        for value, button in self._publish_text_mode_buttons.items():
            blocker = QSignalBlocker(button)
            button.setChecked(value == text_mode)
            del blocker

        for is_private, button in self._publish_private_buttons.items():
            blocker = QSignalBlocker(button)
            button.setChecked(is_private == private)
            del blocker

        ready = gh_installed and account is not None and not busy
        self._publish_btn.setEnabled(ready)
        self._unpublish_btn.setEnabled(ready and bool(last_url))
        self._publish_preview_btn.setEnabled(not busy)
        for button in self._publish_private_buttons.values():
            button.setEnabled(not busy)

        if not gh_installed:
            self._publish_account.setText("○  Needs the GitHub CLI (cli.github.com).")
        elif account is not None:
            self._publish_account.setText(f"●  Signed in as {account}")
        elif checking:
            # The account is looked up off the GUI thread, so for the moment
            # before it lands, say so rather than accusing them of being
            # signed out.
            self._publish_account.setText("○  Checking who is signed in…")
        else:
            self._publish_account.setText("○  Not signed in — run `gh auth login`.")

        self._publish_last_url = last_url
        self._refresh_publish_url()

    def _refresh_publish_url(self) -> None:
        """Draw the published address in the accent rather than Qt's link blue."""
        label = getattr(self, "_publish_url", None)
        if label is None:
            return
        url = getattr(self, "_publish_last_url", "")
        if url:
            colour = getattr(self, "_link_colour", "")
            style = f' style="color:{colour}"' if colour else ""
            label.setText(f'<a href="{url}"{style}>{url}</a>')
        label.setVisible(bool(url))

    def set_publish_message(self, text: str) -> None:
        """Say what the running publish is doing, or how the last one went."""
        self._publish_message.setText(text)
        self._publish_message.setVisible(bool(text))

    def _build_about(self, page: QWidget, layout: QVBoxLayout) -> None:
        """The "show me how" doors, and what you are running.

        The update check is automatic (hourly at most, on a background thread);
        applying is not, and deliberately reads as an action with a consequence
        — the app closes and comes back. See :mod:`src.updater` for why it
        cannot just swap the files underneath itself.
        """
        from ..updater import (
            APPIMAGE,
            FROZEN,
            PROJECT_URL,
            SELF_UPDATING,
            install_location,
            installed_version,
        )
        help_rows = self._group(page, layout, "Help")
        shortcuts_btn = self._chip(None, "Customize…")
        shortcuts_btn.clicked.connect(self.shortcuts_requested.emit)
        self._row(
            help_rows,
            "Keyboard shortcuts",
            "Rebind any of them. Ctrl+K finds every command by name.",
            shortcuts_btn,
        )

        guide_btn = self._chip(None, "Open")
        guide_btn.clicked.connect(self.guide_requested.emit)
        self._row(
            help_rows,
            "Guide",
            "Every feature by topic, and the ones you have not tried yet. F1 "
            "opens it from anywhere.",
            guide_btn,
        )
        self._hints_switch = self._switch(self.hints_toggled)
        self._row(
            help_rows,
            "Hints",
            "Now and then, a short card about a feature you have not used yet, "
            "at most one a launch.",
            self._hints_switch,
        )
        examples_btn = self._chip(None, "Add")
        examples_btn.clicked.connect(self.example_pages_requested.emit)
        self._row(
            help_rows,
            "Example pages",
            "Adds Basics and More, the two sections a new notebook starts with, "
            "to this one.",
            examples_btn,
        )

        links = []
        for label, url, tip in (
            ("Source on GitHub", PROJECT_URL, "The code this copy was built from"),
            ("Report an issue", f"{PROJECT_URL}/issues", "Say what went wrong"),
        ):
            chip = self._chip(None, label)
            chip.setToolTip(tip)
            chip.clicked.connect(
                lambda _checked=False, target=url: QDesktopServices.openUrl(
                    QUrl(target)
                )
            )
            links.append(chip)
        address = self._wrapping(self._hint(None, PROJECT_URL))
        address.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._row(
            help_rows,
            "Project",
            "",
            below=(address, self._buttons(*links)),
        )

        about = self._group(page, layout, "This copy")
        location = self._wrapping(self._hint(None, str(install_location())))
        location.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._row(about, f"Penultimate {installed_version()}", below=(location,))

        self._menu_entry_btn = None
        if APPIMAGE:
            self._menu_entry_btn = self._chip(None, "")
            self._menu_entry_btn.clicked.connect(self._toggle_menu_entry)
            self._row(
                about,
                "In your apps",
                "Gives Penultimate its icon and a place in search and the "
                "applications menu. Remove it before deleting this file, or "
                "your apps keep an entry that opens nothing.",
                self._menu_entry_btn,
            )

        self._update_status_label = self._wrapping(self._hint(None, ""))
        self._update_check_btn = self._chip(None, "Check for updates")
        self._update_check_btn.clicked.connect(self.update_check_requested.emit)
        self._update_apply_btn = self._chip(
            None, "Download…" if FROZEN and not SELF_UPDATING else "Update and restart"
        )
        self._update_apply_btn.setToolTip(
            "Saves your work, closes Penultimate, updates it, and opens it again."
        )
        self._update_apply_btn.clicked.connect(self.update_apply_requested.emit)
        self._update_news_caption = QLabel("What's new")
        self._update_news_caption.setProperty("subhead", True)
        self._update_news = self._wrapping(self._hint(None, ""))
        self._row(
            about,
            "Updates",
            below=(
                self._update_status_label,
                self._update_news_caption,
                self._update_news,
                self._buttons(self._update_check_btn, self._update_apply_btn),
                self._wrapping(
                    self._hint(
                        None,
                        "Your notebooks live outside the app folder, so "
                        "updating never touches them.",
                    )
                ),
            ),
        )
        self._update_launch_btn = self._switch(self.update_check_on_launch_toggled)
        self._row(
            about,
            "Check automatically",
            "Look for a new version in the background, and mark ≡ with a dot "
            "when there is one. Nothing is ever installed without asking.",
            self._update_launch_btn,
        )
        self._render_update_state()
        self._build_danger_zone(page, layout)

    def _build_danger_zone(self, page: QWidget, layout: QVBoxLayout) -> None:
        """Uninstalling, with or without the notebooks, behind a Show button.

        Hidden so neither is clicked on the way to something else, but the row
        that hides them says plainly what is behind it, and search finds it.
        """
        rows = self._group(page, layout, "Danger zone")
        reveal = self._chip(None, "Show")
        self._row(
            rows,
            "Uninstall or remove everything",
            "Takes Penultimate off this computer, keeping your notebooks or "
            "deleting them too. Hidden so they aren't clicked by accident.",
            reveal,
        )
        uninstall = self._chip(None, "Uninstall…")
        uninstall.setProperty("danger", True)
        uninstall.clicked.connect(lambda: self.remove_app_requested.emit(False))
        keep_row = self._row(
            rows,
            "Uninstall, keep my notes",
            "Removes the app, its settings, saved sign-ins and downloaded "
            "models. Your notebooks and their history stay where they are.",
            uninstall,
        )
        everything = self._chip(None, "Remove everything…")
        everything.setProperty("danger", True)
        everything.clicked.connect(lambda: self.remove_app_requested.emit(True))
        all_row = self._row(
            rows,
            "Remove everything",
            "The same, and every notebook on this computer with it. Copies on "
            "kDrive or Google Drive are not touched.",
            everything,
        )
        hidden = [keep_row, all_row]
        for row in hidden:
            row.set_shown(False)

        def toggle() -> None:
            shown = keep_row.isHidden()
            for row in hidden:
                row.set_shown(shown)
            reveal.setText("Hide" if shown else "Show")

        reveal.clicked.connect(toggle)

    # ── contents ─────────────────────────────────────────────────────
    def set_theme_mode(self, mode: str) -> None:
        button = self._theme_mode_buttons.get(mode)
        if button is not None:
            blocker = QSignalBlocker(button)
            button.setChecked(True)
            del blocker

    def set_transparency(self, value: int) -> None:
        self._transparency_slider.set_value(value)
        self._preview.refresh()

    def set_accent(self, value: str) -> None:
        self._accent = value
        custom = self._accent_buttons.get("custom")
        if custom is not None:
            # The picker doubles as a preview of whatever non-preset is live.
            custom.set_colour("" if value in PRESETS else seed_for(value))
        button = self._accent_buttons.get(value if value in PRESETS else "custom")
        if button is not None:
            blocker = QSignalBlocker(button)
            button.setChecked(True)
            del blocker

    @staticmethod
    def _check(registry: dict, value: object) -> None:
        button = registry.get(value)
        if button is not None:
            with QSignalBlocker(button):
                button.setChecked(True)

    def set_motion_mode(self, mode: str) -> None:
        self._check(self._motion_buttons, mode)

    def _replay_preview(self) -> None:
        # A tick on, once the host has taken the new speed.
        QTimer.singleShot(0, self._preview.replay)

    def set_grid_strength(self, strength: float) -> None:
        nearest = min(self._grid_strength_buttons, key=lambda s: abs(s - strength))
        self._check(self._grid_strength_buttons, nearest)

    def set_note_font(self, family: str) -> None:
        self._note_font_btn.setText(f"{family or 'System font'}  ▾")
        font = QFont(self._note_font_btn.font())
        if family:
            font.setFamilies([family])
        self._note_font_btn.setFont(font)

    def _open_font_picker(self) -> None:
        from .command_palette import Command, CommandPalette

        if self._font_palette is None:
            self._font_palette = CommandPalette(self)
            self._font_palette.set_placeholder("Find a font…")
            self._font_palette.max_rows = 1000
            self._font_palette.chosen.connect(
                lambda _kind, family: self.note_font_changed.emit(family)
            )
        if self._theme_now is not None:
            self._font_palette.set_theme(self._theme_now)
        emoji = emoji_family()
        families = sorted(
            {
                family.split(" [")[0]  # one row per face, not per foundry
                for family in QFontDatabase.families()
                if family != emoji and not QFontDatabase.isPrivateFamily(family)
            },
            key=str.casefold,
        )
        system = QFontInfo(QGuiApplication.font()).family()
        rows = [Command("font", "", "System font", note=system, glyph="tool_text")]
        rows += [Command("font", f, f, glyph="tool_text") for f in families]
        self._font_palette.open_over(self, rows)

    def set_page_map_mode(self, mode: str) -> None:
        button = self._page_map_buttons.get(mode)
        if button is not None:
            blocker = QSignalBlocker(button)
            button.setChecked(True)
            del blocker
        self._preview.set_layout(page_map=mode)

    def set_sidebar_side(self, side: str) -> None:
        button = self._sidebar_side_buttons.get(side)
        if button is not None:
            blocker = QSignalBlocker(button)
            button.setChecked(True)
            del blocker
        self._preview.set_layout(side=side)

    def set_dark_pdfs(self, on: bool) -> None:
        blocker = QSignalBlocker(self._dark_pdfs_btn)
        self._dark_pdfs_btn.setChecked(on)
        del blocker

    def set_render_options(self, antialiasing: bool, smooth_images: bool) -> None:
        blocker_aa = QSignalBlocker(self._antialias_btn)
        blocker_smooth = QSignalBlocker(self._smooth_btn)
        self._antialias_btn.setChecked(antialiasing)
        self._smooth_btn.setChecked(smooth_images)
        del blocker_aa
        del blocker_smooth

    def set_render_mode(self, mode: str) -> None:
        button = self._render_mode_buttons.get(
            mode, self._render_mode_buttons["buffered"]
        )
        blocker = QSignalBlocker(button)
        button.setChecked(True)
        del blocker

    def set_page_layout(self, layout: PageLayout) -> None:
        self._pick(self._layout_btn, self._layout_actions, layout)

    def set_stroke_recognition_mode(self, mode: str) -> None:
        button = self._stroke_recognition_mode_buttons.get(mode)
        if button is not None:
            blocker = QSignalBlocker(button)
            button.setChecked(True)
            del blocker

    def set_pen_stabilization(self, strength: float) -> None:
        self._check_nearest(self._pen_stabilization_buttons, strength)

    def set_pressure_smoothing(self, strength: float) -> None:
        self._check_nearest(self._pressure_smoothing_buttons, strength)

    def _check_nearest(self, registry: dict[float, QPushButton], value: float) -> None:
        values = sorted(registry.keys(), key=lambda stop: abs(stop - value))
        if not values:
            return
        button = registry[values[0]]
        blocker = QSignalBlocker(button)
        button.setChecked(True)
        del blocker

    def set_alignment_guides_enabled(self, enabled: bool) -> None:
        blocker = QSignalBlocker(self._alignment_guides_btn)
        self._alignment_guides_btn.setChecked(enabled)
        del blocker

    def set_start_page_on_launch(self, enabled: bool) -> None:
        blocker = QSignalBlocker(self._start_on_launch_btn)
        self._start_on_launch_btn.setChecked(enabled)
        del blocker

    def set_template_offer(self, enabled: bool) -> None:
        blocker = QSignalBlocker(self._template_offer_btn)
        self._template_offer_btn.setChecked(enabled)
        del blocker

    def set_event_reminders(self, enabled: bool, lead: int) -> None:
        blocker = QSignalBlocker(self._reminders_btn)
        self._reminders_btn.setChecked(enabled)
        del blocker
        self._lead = lead
        self._lead_field.setText(reminders.lead_text(lead))

    def _on_lead_typed(self) -> None:
        lead = reminders.parse_lead(self._lead_field.text())
        if lead is not None and lead != self._lead:
            self._lead = lead
            self.event_reminder_lead_changed.emit(lead)
        self._lead_field.setText(reminders.lead_text(self._lead))

    def _on_todo_time_typed(self) -> None:
        minute = parse_clock(self._todo_time_field.text())
        if minute is not None and minute % (24 * 60) != self._todo_time:
            self._todo_time = minute % (24 * 60)
            self.todo_reminder_time_changed.emit(self._todo_time)
        self._todo_time_field.setText(reminders.clock(self._todo_time))

    def set_todo_reminders(self, enabled: bool, minute: int) -> None:
        blocker = QSignalBlocker(self._todo_reminders_btn)
        self._todo_reminders_btn.setChecked(enabled)
        del blocker
        self._todo_time = minute
        self._todo_time_field.setText(reminders.clock(minute))

    def set_conflict_notices(self, enabled: bool) -> None:
        blocker = QSignalBlocker(self._conflict_notices_btn)
        self._conflict_notices_btn.setChecked(enabled)
        del blocker

    def set_table_cell_glow(self, enabled: bool) -> None:
        blocker = QSignalBlocker(self._cell_glow_btn)
        self._cell_glow_btn.setChecked(enabled)
        del blocker

    def set_math_source_enabled(self, enabled: bool) -> None:
        blocker = QSignalBlocker(self._math_source_btn)
        self._math_source_btn.setChecked(enabled)
        del blocker

    def set_hints_enabled(self, enabled: bool) -> None:
        blocker = QSignalBlocker(self._hints_switch)
        self._hints_switch.setChecked(enabled)
        del blocker

    def set_math_suggestions_enabled(self, enabled: bool) -> None:
        blocker = QSignalBlocker(self._math_suggest_btn)
        self._math_suggest_btn.setChecked(enabled)
        del blocker

    def set_ai_state(
        self,
        *,
        enabled: bool,
        providers: list[tuple[str, str, str]],
        ink_images: bool,
        pdf_images: bool,
        language: str,
    ) -> None:
        """The AI page: the switch, and while it is on, who is connected.

        *providers* is ``(id, label, status)`` per connected provider.
        """
        for button, value in (
            (self._studio_btn, enabled),
            (self._ai_ink_btn, ink_images),
            (self._ai_pdf_btn, pdf_images),
        ):
            blocker = QSignalBlocker(button)
            button.setChecked(value)
            del blocker
        self._pick(self._ai_language_btn, self._ai_language_actions, language)
        self._ai_panel.setVisible(enabled)
        rows = self._ai_providers_list
        while rows.count():
            widget = rows.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        if not providers:
            rows.addWidget(self._wrapping(self._hint(self._ai_providers_box, "None yet.")))
        for pid, label, status in providers:
            line = QWidget(self._ai_providers_box)
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 0, 0, 0)
            text = self._wrapping(
                self._hint(line, f"<b>{html.escape(label)}</b> — {html.escape(status)}")
            )
            text.setTextFormat(Qt.TextFormat.RichText)
            remove = self._chip(line, "Remove")
            remove.setToolTip("Forget this provider and the key saved for it")
            remove.clicked.connect(lambda _=False, b=remove, p=pid: self._confirm_remove(b, p))
            row.addWidget(text, 1)
            row.addWidget(remove)
            rows.addWidget(line)

    def set_calendars(self, calendars: list[dict], notebooks: list[tuple[str, str]] = ()) -> None:
        """One line per calendar: ``account``, ``uid``, ``name``, ``colour``,
        ``visible``, ``linked``, ``status`` and ``notebooks`` (the uids it is
        limited to). *notebooks* are the ones to choose from, as (uid, title)."""
        from ..io.calendars import COLOURS

        rows = self._calendars_list
        self._calendar_switches.clear()
        while rows.count():
            widget = rows.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        self._calendar_refresh.setVisible(any(c["linked"] for c in calendars))
        if not calendars:
            rows.addWidget(self._wrapping(self._hint(self._calendars_box, "None yet.")))
        for cal in calendars:
            line = QWidget(self._calendars_box)
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            swatch = QPushButton(line)
            swatch.setFlat(True)
            swatch.setFixedSize(20, 20)
            swatch.setIconSize(QSize(14, 14))
            swatch.setIcon(QIcon(_colour_dot(cal["colour"])))
            swatch.setStyleSheet("QPushButton { background: transparent; border: none; padding: 0; }")
            swatch.setCursor(Qt.CursorShape.PointingHandCursor)
            swatch.setToolTip("Colour")
            menu = GlassMenu(swatch)
            for colour, colour_name in COLOURS.items():
                action = menu.addAction(QIcon(_colour_dot(colour)), colour_name)
                action.setCheckable(True)
                action.setChecked(colour == cal["colour"])
                action.triggered.connect(lambda _=False, u=cal["uid"], c=colour: self.calendar_colour_changed.emit(u, c))
            swatch.clicked.connect(lambda _=False, m=menu, b=swatch: popup_below(m, b))
            titles = dict(notebooks)
            only = [titles.get(uid, "a notebook not opened here") for uid in cal["notebooks"]]
            where = f"<br>Only in {html.escape(_and_list(only))}." if only else ""
            text = self._wrapping(self._hint(
                line, f"<b>{html.escape(cal['name'])}</b> — {html.escape(cal['status'])}{where}"
            ))
            text.setTextFormat(Qt.TextFormat.RichText)
            row.addWidget(swatch)
            row.addWidget(text, 1)
            if not cal["linked"]:
                paste = self._chip(line, "Paste link…")
                paste.clicked.connect(lambda _=False, a=cal["account"]: self.calendar_link_requested.emit(a))
                row.addWidget(paste)
            show_in = self._chip(line, "Show in…")
            show_in.setToolTip("The notebooks whose Start page shows this calendar")
            places = GlassMenu(show_in)
            every = places.addAction("All notebooks")
            every.setCheckable(True)
            every.setChecked(not cal["notebooks"])
            every.triggered.connect(lambda _=False, u=cal["uid"]: self.calendar_notebooks_changed.emit(u, ()))
            places.addSeparator()
            for uid, title in notebooks:
                action = places.addAction(title)
                action.setCheckable(True)
                action.setChecked(uid in cal["notebooks"])
                chosen = tuple(n for n in cal["notebooks"] if n != uid) if uid in cal["notebooks"] else (*cal["notebooks"], uid)
                action.triggered.connect(lambda _=False, u=cal["uid"], c=chosen: self.calendar_notebooks_changed.emit(u, c))
            show_in.clicked.connect(lambda _=False, m=places, b=show_in: popup_below(m, b))
            row.addWidget(show_in)
            rename = self._chip(line, "Rename…")
            rename.clicked.connect(lambda _=False, u=cal["uid"]: self.calendar_rename_requested.emit(u))
            remove = self._chip(line, "Remove")
            remove.clicked.connect(lambda _=False, a=cal["account"]: self.calendar_remove_requested.emit(a))
            shown = _Switch(line)
            self._colour_switch(shown)
            self._calendar_switches.append(shown)
            shown.setToolTip("Show on this computer's Start page")
            shown.setChecked(cal["visible"])
            shown.toggled.connect(lambda on, u=cal["uid"]: self.calendar_visible_changed.emit(u, on))
            for widget in (rename, remove, shown):
                row.addWidget(widget)
            rows.addWidget(line)

    def _confirm_remove(self, button: QPushButton, provider_id: str) -> None:
        if not button.property("armed"):
            button.setProperty("armed", True)
            button.setText("Remove?")
            return
        self.ai_provider_removed.emit(provider_id)

    def _refresh_models(self) -> None:
        """Offer each downloaded model whose feature is off for deleting."""
        from ..core.app_files import model_bytes, model_repos

        repos = model_repos()
        on = {
            "speech": self._voice_btn.isChecked(),
            "handwriting": self._handwriting_btn.isChecked(),
        }
        shown = False
        for kind, chip in self._model_chips.items():
            size = 0 if on[kind] else model_bytes(repos[kind])
            chip.setProperty("armed", False)
            chip.setText(f"Delete the {kind} model ({size / 1e6:.0f} MB)")
            chip.setVisible(size > 0)
            shown = shown or size > 0
        self._models_row.set_shown(shown)

    def _delete_model(self, kind: str) -> None:
        chip = self._model_chips[kind]
        if not chip.property("armed"):
            chip.setProperty("armed", True)
            chip.setText("Delete?")
            return
        from ..core.app_files import model_repos, remove_model

        remove_model(model_repos()[kind])
        self._refresh_models()

    def _refresh_menu_entry(self) -> None:
        if self._menu_entry_btn is None:
            return
        from ..core import desktop_entry
        from ..updater import APPIMAGE

        found = desktop_entry.state(APPIMAGE)
        self._menu_entry_btn.setText(
            {"absent": "Add to apps", "other": "Use this copy"}.get(found, "Remove")
        )

    def _toggle_menu_entry(self) -> None:
        from ..core import desktop_entry
        from ..core.glass_dialog import glass_warn
        from ..updater import APPIMAGE

        try:
            if desktop_entry.state(APPIMAGE) in ("absent", "other"):
                desktop_entry.write(APPIMAGE)
            else:
                desktop_entry.remove(APPIMAGE)
                # Removed on purpose: no offer to add it back at the next launch.
                set_pref("menu_entry_offered", True)
        except OSError as exc:
            glass_warn(self, "Could not change Penultimate in your apps", str(exc))
        self._refresh_menu_entry()

    def _on_ai_language(self, value: str) -> None:
        set_pref("ai_answer_language", value)
        self._pick(self._ai_language_btn, self._ai_language_actions, value)

    def set_experimental(
        self, voice: bool, plots_3d: bool, handwriting: bool = False
    ) -> None:
        for button, value in (
            (self._voice_btn, voice),
            (self._plots_3d_btn, plots_3d),
            (self._handwriting_btn, handwriting),
        ):
            blocker = QSignalBlocker(button)
            button.setChecked(value)
            del blocker
        if self.isVisible():
            self._refresh_models()

    def set_handwriting_state(
        self,
        *,
        enabled: bool,
        state: str,
        done: int = 0,
        total: int = 0,
    ) -> None:
        """What handwriting search is doing, in one line under its chip.

        *state* is :class:`~src.core.ink_indexer.InkIndexer`'s: "off",
        "not_installed", "needs_model", "working", "done" or "failed".
        """
        needs_install = enabled and state == "not_installed"
        self._handwriting_command.setVisible(needs_install)
        self._handwriting_copy_btn.setVisible(needs_install)
        self._handwriting_copy_btn.setText("Copy command")
        self._handwriting_reindex_btn.setVisible(
            enabled and state in {"working", "done"}
        )
        self._handwriting_status.setVisible(enabled)
        self._handwriting_panel.setVisible(enabled)
        if not enabled:
            return
        self._handwriting_status.setText(
            _handwriting_message(state, done, total)
        )

    def _copy_handwriting_command(self) -> None:
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(HANDWRITING_INSTALL_COMMAND)
        self._handwriting_copy_btn.setText("Copied")

    def set_stylus_buttons(self, eraser: str, side: str) -> None:
        for key, tool in (("eraser", eraser), ("side", side)):
            button, actions = self._stylus_button_pickers[key]
            self._pick(button, actions, tool)

    def set_ignore_touch_while_pen_active(self, enabled: bool) -> None:
        blocker = QSignalBlocker(self._ignore_touch_while_pen_active_btn)
        self._ignore_touch_while_pen_active_btn.setChecked(enabled)
        del blocker

    # ── updates ──────────────────────────────────────────────────────
    def set_update_status(
        self,
        status: object | None,
        busy: bool = False,
        pending_version: str = "",
        busy_text: str = "Checking…",
    ) -> None:
        """Show the result of a check — ``status`` is an UpdateStatus or None.

        ``pending_version`` is what a *previous* session found and nobody has
        installed yet; it names the waiting version before this session's own
        check has answered.
        """
        self._update_status = status
        self._update_busy = busy
        self._update_busy_text = busy_text
        self._update_pending_version = pending_version
        self._render_update_state()

    def set_update_check_on_launch(self, enabled: bool) -> None:
        blocker = QSignalBlocker(self._update_launch_btn)
        self._update_launch_btn.setChecked(enabled)
        del blocker

    def _render_update_state(self) -> None:
        status = self._update_status
        news: list[str] = []
        can_check = True
        can_apply = False

        if self._update_busy:
            text = self._update_busy_text
        elif status is None:
            text = (
                f"Version {self._update_pending_version} is waiting."
                if self._update_pending_version
                else "Not checked yet."
            )
        elif status.state == "current":
            text = "You are running the latest version."
        elif status.state == "available":
            plural = "s" if status.behind != 1 else ""
            text = f"Version {status.remote_version} is available" + (
                f" — {status.behind} new commit{plural}." if status.behind else "."
            )
            # A fast-forward cannot run over local edits, and discovering that
            # only after the app has quit to apply it would be a silent no-op.
            if status.dirty:
                text += (
                    " The checkout has uncommitted changes, so it cannot be "
                    "fast-forwarded — commit or stash them first."
                )
            can_apply = status.can_apply
            news = list(status.commits[:6])
        elif status.state == "not-git":
            text = status.message
            can_check = False
        else:
            text = status.message

        self._update_status_label.setText(text)
        self._update_check_btn.setEnabled(can_check and not self._update_busy)
        self._update_apply_btn.setEnabled(can_apply)
        self._update_news_caption.setVisible(bool(news))
        self._update_news.setVisible(bool(news))
        self._update_news.setText("\n".join(f"•  {subject}" for subject in news))

    # ── theming / painting ───────────────────────────────────────────
    def set_theme(self, theme: Theme) -> None:
        super().set_theme(theme)
        self._theme_now = theme
        t = theme
        danger = t.danger
        self._link_colour = t.accent
        self._refresh_publish_url()

        # Checked chips in exclusive groups wear the sliding pill instead.
        for pill in (*self._pills, self._rail_pill):
            pill.set_colors(t.pill_fill, t.pill_edge)

        tile = QColor(t.hover_fill)
        for button in self._rail_buttons.values():
            button.set_glyph_colors(
                QColor(t.muted), QColor(t.accent_text), tile, QColor(t.accent_fill)
            )
        for swatch in self._accent_buttons.values():
            swatch.set_ring_color(QColor(t.text))
        for slider in self._sliders:
            slider.set_theme(QColor(t.slider), QColor(t.accent), t.dark)
        for switch in (*self._switches, *self._calendar_switches):
            self._colour_switch(switch)
        if hasattr(self, "_preview"):
            self._preview.set_theme(t)

        # The rail is a shade between the window and the cards on it.
        rail = QColor(t.window)
        card = QColor(t.card)
        rail = QColor(
            (rail.red() * 3 + card.red()) // 4,
            (rail.green() * 3 + card.green()) // 4,
            (rail.blue() * 3 + card.blue()) // 4,
        )
        found = QColor(t.accent_fill)
        found.setAlpha(120)

        r = css_radius
        sheet = f"""
            QWidget#settingsWindow, QWidget#swStack, QWidget#swPage {{
                background: transparent;
            }}
            QFrame#swTopBar {{
                background: {t.toolbar};
                border: none;
                border-bottom: 1px solid {t.border};
            }}
            QPushButton#swReturn {{
                background: {t.control};
                border: 1px solid {t.border};
                border-radius: {r(10)}px;
                color: {t.text};
                font-family: {font_stack_css(SANS)};
                font-size: 13px;
                padding: 0 16px 0 12px;
            }}
            QPushButton#swReturn:hover {{
                background: {t.hover};
                border-color: {t.control_border};
            }}
            QFrame#swRail {{
                background: {rail.name()};
                border: none;
                border-right: 1px solid {t.border};
            }}
            QLabel {{
                color: {t.text};
                font-family: {font_stack_css(SANS)};
                font-size: 13px;
                background: transparent;
            }}
            QLabel#swTitle {{ font-size: 26px; font-weight: bold; }}
            QLabel#swFooter {{ color: {t.faint}; font-size: 12px; padding: 0 8px; }}
            QLabel[pageTitle="true"] {{ font-size: 30px; font-weight: bold; }}
            QLabel[rowTitle="true"] {{ font-size: 14px; font-weight: 500; }}
            QLabel[group="true"] {{
                font-size: 18px;
                font-weight: 700;
                margin: 28px 0 4px 4px;
            }}
            QLabel[caption="true"] {{ font-size: 14px; font-weight: 600; }}
            QLabel[subhead="true"] {{ font-size: 12px; font-weight: 600; }}
            QLabel[hint="true"] {{ color: {t.muted}; font-size: 13px; }}
            QLabel[faint="true"] {{ color: {t.faint}; font-size: 12px; }}
            QLineEdit#swSearch, QLineEdit#swTime {{
                background: {t.control};
                border: 1px solid {t.border};
                border-radius: {r(10)}px;
                color: {t.text};
                font-family: {font_stack_css(SANS)};
                font-size: 13px;
                padding: 0 10px;
                selection-background-color: {t.accent_fill};
                selection-color: {t.accent_text};
            }}
            QLineEdit#swTime {{ font-size: 14px; }}
            QLineEdit#swSearch:focus, QLineEdit#swTime:focus {{ border-color: {t.accent}; }}
            QPushButton[rail="true"] {{
                background: transparent;
                border: 1px solid transparent;
                border-radius: {r(10)}px;
                color: {t.text};
                font-family: {font_stack_css(SANS)};
                font-size: 14px;
                padding: 6px 10px 6px 44px;
                text-align: left;
            }}
            QPushButton[rail="true"]:hover {{
                background: {_css(t.chip_fill)};
                border-color: {_css(t.chip_edge)};
            }}
            QPushButton[rail="true"]:checked {{
                background: transparent;
                border-color: transparent;
                color: {t.accent_text};
                font-weight: 600;
            }}
            QPushButton[chip="true"] {{
                background-color: {t.control};
                border: 1px solid {t.control_border};
                border-radius: {r(9)}px;
                color: {t.text};
                padding: 7px 14px;
                font-size: 13px;
            }}
            QPushButton[chip="true"]:hover {{
                background-color: {t.hover};
            }}
            QPushButton[chip="true"]:disabled {{ color: {t.muted}; }}
            QPushButton[chip="true"][danger="true"] {{
                color: {danger};
                border-color: {danger};
            }}
            QPushButton[chip="true"][danger="true"]:hover {{
                background-color: {danger};
                color: #fff6f2;
            }}
            QPushButton[chip="true"]:checked {{
                background-color: transparent;
                border-color: transparent;
                color: {t.accent_text};
                font-weight: 600;
            }}
            QLabel#setupCommand {{
                background: {t.window};
                border-radius: {r(8)}px;
                padding: 8px 10px;
                font-family: 'JetBrains Mono', 'DejaVu Sans Mono', monospace;
                font-size: 12px;
            }}
            QFrame#swGroup {{
                background: {t.card};
                border: 1px solid {t.border};
                border-radius: {r(14)}px;
            }}
            QWidget#swRow {{ background: transparent; border-radius: {r(14)}px; }}
            QWidget#swRow[found="true"] {{ background: {_css(found)}; }}
            QFrame#swRule {{
                background: {t.border};
                border: none;
                margin: 0 20px;
            }}
            QFrame#swHit {{
                background: {t.card};
                border: 1px solid {t.border};
                border-radius: {r(12)}px;
            }}
            QFrame#swHit:hover {{ border-color: {t.accent}; }}
            QFrame#swTray {{
                background: {t.window};
                border: 1px solid {t.border};
                border-radius: {r(10)}px;
            }}
            QPushButton[segment="true"] {{
                background: transparent;
                border: none;
                color: {t.muted};
                font-size: 13px;
                padding: 6px 13px;
                min-height: 20px;
            }}
            QPushButton[segment="true"]:hover {{ color: {t.text}; }}
            QPushButton[segment="true"]:checked {{
                color: {t.accent_text};
                font-weight: 600;
            }}
            QScrollArea {{ border: none; background: transparent; }}
        """
        # Re-applying an identical sheet still repolishes every widget on all
        # ten pages, and this runs on every opening of the window. The string
        # is the whole input — palette, radius, style — so comparing it is
        # enough to know nothing would move.
        if sheet == self._applied_sheet:
            return
        self._applied_sheet = sheet
        self.setStyleSheet(sheet)
        self._reserve_checked_widths()
        self.update()
