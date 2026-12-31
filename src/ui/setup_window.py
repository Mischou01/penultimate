"""The first launch: a setup window that opens before the app does.

Nothing reaches the disk until its last button: no folder, no settings. Only
then is the notebook made (or opened, or downloaded), the choices saved, and
``last_workspace_path`` written, last of all. That path is what marks setup
as done, so a quit or a crash anywhere before it brings setup back next time.

Signing in to a drive is the one exception: the sign-in is kept as soon as
it succeeds, the way Settings keeps it.
"""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QEventLoop, QPointF, QRectF, QSettings, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QButtonGroup,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..core import accent as accents
from ..core import cloud_sync_controller as cloud
from ..core import platform_paths, recent_notebooks
from ..core.cloud_sync_controller import CloudSync
from ..core.emoji_font import font_stack_css
from ..core.glass_color import glass_color
from ..core.glass_dialog import glass_choose, glass_confirm, glass_warn
from ..core.glass_popup import css_radius
from ..core.preferences import get_pref, set_pref
from ..core.theme import SANS, Theme, build
from ..core.workspace_controller import Opened, WorkspaceController
from ..io.drive import DriveError
from .widgets import Switch
from .window.cloud_sync import CloudSyncMixin, _busy

STEPS = ["Welcome", "Look", "Writing", "Notebook", "Extras", "Ready"]
_THEMES = [("light", "Light"), ("dark", "Dark"), ("auto", "Match the system")]
_PEN_BUTTON = [("ERASER", "Erases"), ("SELECT", "Selects"), ("", "Does nothing")]


def needs_setup() -> bool:
    """True on a first launch: no notebook was ever opened here."""
    last = QSettings("Penultimate", "NoteTaking").value("last_workspace_path", "")
    if last:
        return False
    return not any(recent_notebooks.is_notebook(e["path"]) for e in recent_notebooks.entries())


def run_setup() -> bool:
    """Show setup and wait. True once everything is written; False if closed."""
    window = SetupWindow()
    loop = QEventLoop()
    window.done.connect(loop.quit)
    window.show()
    loop.exec()
    window.deleteLater()
    return window.completed


def _free_folder(parent: Path, name: str) -> Path:
    """parent/name, or "name 2", "name 3"… if that is taken by something else."""
    target, n = parent / name, 2
    while target.exists() and not (
        WorkspaceController.holds_workspace(target) or WorkspaceController.is_empty_enough(target)
    ):
        target, n = parent / f"{name} {n}", n + 1
    return target


def _system_is_dark() -> bool:
    return QApplication.palette().window().color().lightness() < 128


def _squiggle(box: QRectF, big: bool) -> QPainterPath:
    # The logo's stroke, from the design's SVG paths (26×26 and 120×56 boxes).
    if big:
        w, h, pts = 120, 56, [(6, 44), (20, 6), (34, 6), (40, 28), (46, 50), (58, 52),
                              (70, 26), (82, 0), (96, 4), (114, 18)]
    else:
        w, h, pts = 26, 26, [(4, 20), (8, 8), (12, 6), (14, 12), (16, 18), (20, 18), (22, 6)]
    k = min(box.width() / w, box.height() / h)
    p = [QPointF(box.x() + x * k, box.y() + y * k) for x, y in pts]
    path = QPainterPath(p[0])
    for i in range(1, len(p), 3):
        path.cubicTo(p[i], p[i + 1], p[i + 2])
    return path


class _Squiggle(QWidget):
    def __init__(self, w: int, h: int, big: bool, parent: QWidget) -> None:
        super().__init__(parent)
        self.setFixedSize(w, h)
        self._big = big
        self.colour = QColor("#c96442")

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        k = self.width() / (120 if self._big else 26)
        pen = QPen(self.colour, (4 if self._big else 2.6) * k)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawPath(_squiggle(QRectF(self.rect()), self._big))


class _RailItem(QWidget):
    def __init__(self, number: int, label: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setFixedHeight(40)
        self._number, self._label = number, label
        self.state = "todo"  # todo | current | done
        self.theme: Theme | None = None

    def paintEvent(self, _event) -> None:  # noqa: N802
        t = self.theme
        if t is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        if self.state == "current":
            p.setBrush(QColor(t.group))
            p.drawRoundedRect(QRectF(self.rect()), 10, 10)
        lit = self.state != "todo"
        dot = QRectF(10, 9, 22, 22)
        p.setBrush(QColor(t.accent if lit else t.chip))
        p.drawEllipse(dot)
        font = self.font()
        font.setPixelSize(12)
        font.setWeight(font.Weight.DemiBold)
        p.setFont(font)
        p.setPen(QColor("#fffaf6" if lit else t.muted))
        p.drawText(dot, Qt.AlignmentFlag.AlignCenter, "✓" if self.state == "done" else str(self._number))
        font.setPixelSize(14)
        font.setWeight(font.Weight.DemiBold if self.state == "current" else font.Weight.Medium)
        p.setFont(font)
        p.setPen(QColor(t.text if lit else t.muted))
        p.drawText(QRectF(44, 0, self.width() - 44, self.height()),
                   Qt.AlignmentFlag.AlignVCenter, self._label)


class _ThemePreview(QWidget):
    """A thumbnail of a window in the theme: its background, a bar, a sheet."""

    def __init__(self, mode: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setFixedHeight(92)
        self._mode = mode

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        r = QRectF(self.rect())
        halves = [(r, self._mode == "dark")]
        if self._mode == "auto":
            left = QRectF(r.x(), r.y(), r.width() / 2, r.height())
            halves = [(left, False), (left.translated(r.width() / 2, 0), True)]
        clip = QPainterPath()
        clip.addRoundedRect(r, 8, 8)
        p.setClipPath(clip)
        for half, dark in halves:
            t = build(dark)
            p.fillRect(half, QColor(t.window))
        bar = QRectF(r.x() + 10, r.y() + 10, r.width() * 0.7 - 10, 10)
        sheet = QRectF(r.x() + 10, r.y() + 27, r.width() - 20, r.height() - 37)
        for half, dark in halves:
            t = build(dark)
            p.save()
            p.setClipRect(half, Qt.ClipOperation.IntersectClip)
            p.setBrush(QColor(t.toolbar))
            p.drawRoundedRect(bar, 5, 5)
            p.setBrush(QColor(t.control if not dark else t.chip))
            p.drawRoundedRect(sheet, 5, 5)
            p.restore()


class _Swatch(QAbstractButton):
    def __init__(self, hex_colour: str, name: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(44, 44)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(name)
        self.setToolTip(name)
        self.colour = hex_colour  # "" — the custom picker, painted as a spectrum

    def _fill(self, r: QRectF) -> QBrush:
        if self.colour:
            return QBrush(QColor(self.colour))
        gradient = QLinearGradient(r.topLeft(), r.bottomRight())
        seeds = [seed for _name, seed in accents.PRESETS.values()]
        for i, seed in enumerate(seeds):
            gradient.setColorAt(i / (len(seeds) - 1), QColor(seed))
        return QBrush(gradient)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        if self.isChecked():
            p.setPen(QPen(self._fill(r), 3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(r)
            r = r.adjusted(5, 5, -5, -5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._fill(r))
        p.drawEllipse(r)


def _label(text: str, name: str = "", parent: QWidget | None = None, *, wrap: bool = True) -> QLabel:
    label = QLabel(text, parent)
    if name:
        label.setObjectName(name)
    label.setWordWrap(wrap)
    label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    return label


class _Card(QPushButton):
    """A checkable card whose content is an ordinary layout, sized by it."""

    def __init__(self, parent: QWidget, object_name: str) -> None:
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    # QPushButton sizes itself by its text and ignores a layout inside it.
    def sizeHint(self) -> QSize:  # noqa: N802
        return self.layout().sizeHint() if self.layout() else super().sizeHint()

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.layout().minimumSize() if self.layout() else super().minimumSizeHint()

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return self.layout() is not None

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self.layout().totalHeightForWidth(width)


def _choice(parent: QWidget, object_name: str = "choice") -> tuple[QPushButton, QVBoxLayout]:
    button = _Card(parent, object_name)
    button.setCheckable(True)
    inner = QVBoxLayout(button)
    inner.setContentsMargins(18, 14, 18, 14)
    inner.setSpacing(6)
    return button, inner


class SetupWindow(CloudSyncMixin, QWidget):
    """Six steps, a rail beside them that says where you are."""

    done = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("setupWindow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setWindowTitle("Set up Penultimate")
        self.setFixedSize(880, 600)
        self.completed = False
        self._downloading = False
        self._cloud = CloudSync(self)

        # The choices, all in memory until the last button.
        self._mode = str(get_pref("theme_mode"))
        self._accent = str(get_pref("accent"))
        if self._accent not in accents.PRESETS and not QColor(self._accent).isValid():
            self._accent = accents.DEFAULT
        self._write = "pen"
        self._pen_button = str(get_pref("stylus_side_button"))
        self._nb = "new"
        self._new_path = _free_folder(platform_paths.documents_dir(), platform_paths.WORKSPACE_DIR_NAME)
        self._open_path: Path | None = None
        self._remote: dict | None = None  # provider, drive, folder, uid
        self._extras = {
            "updates": bool(get_pref("update_check_on_launch")),
            "apps": self._app_entry_state() == "absent",
            "voice": bool(get_pref("experimental_voice")),
            "handwriting": bool(get_pref("experimental_handwriting_search")),
        }
        self._offer_apps = self._app_entry_state() in ("absent", "other")
        from ..core import handwriting

        # A source install without the OCR extras couldn't use it yet.
        self._offer_handwriting = handwriting.is_installed()
        # A notebook already where an earlier install kept it: open that one.
        for name in (platform_paths.WORKSPACE_DIR_NAME, platform_paths.LEGACY_WORKSPACE_DIR_NAME):
            found = platform_paths.documents_dir() / name
            if WorkspaceController.holds_workspace(found):
                self._nb, self._open_path = "open", found
                break

        self._theme = self._built_theme()
        self._build()
        self._go(0)

    # ── Building ─────────────────────────────────────────────────────
    def _build(self) -> None:
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)

        rail = QFrame(self)
        rail.setObjectName("rail")
        rail.setFixedWidth(230)
        col = QVBoxLayout(rail)
        col.setContentsMargins(24, 36, 24, 36)
        col.setSpacing(6)
        brand = QHBoxLayout()
        brand.setSpacing(10)
        self._logo = _Squiggle(26, 26, False, rail)
        brand.addWidget(self._logo)
        brand.addWidget(_label("Penultimate", "brand", rail, wrap=False))
        brand.addStretch()
        col.addLayout(brand)
        col.addSpacing(28)
        self._rail = [_RailItem(i + 1, name, rail) for i, name in enumerate(STEPS)]
        for item in self._rail:
            col.addWidget(item)
        col.addStretch()
        row.addWidget(rail)

        main = QVBoxLayout()
        main.setContentsMargins(48, 44, 48, 28)
        self._stack = QStackedWidget(self)
        for page in (self._page_welcome(), self._page_look(), self._page_writing(),
                     self._page_notebook(), self._page_extras(), self._page_ready()):
            self._stack.addWidget(page)
        main.addWidget(self._stack, 1)

        nav = QHBoxLayout()
        self._back = QPushButton("Back", self)
        self._back.setObjectName("ghost")
        self._back.clicked.connect(lambda: self._go(self._step - 1))
        self._next = QPushButton(self)
        self._next.setObjectName("primary")
        self._next.clicked.connect(self._on_next)
        for button in (self._back, self._next):
            button.setMinimumHeight(46)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        nav.addWidget(self._back)
        nav.addStretch()
        nav.addWidget(self._next)
        main.addLayout(nav)
        row.addLayout(main, 1)

    def _page(self, title: str = "") -> tuple[QWidget, QVBoxLayout]:
        page = QWidget(self)
        col = QVBoxLayout(page)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(16)
        if title:
            col.addWidget(_label(title, "h2", page))
        return page, col

    def _page_welcome(self) -> QWidget:
        page, col = self._page()
        col.setSpacing(18)
        col.addSpacing(56)
        self._hero = _Squiggle(120, 56, True, page)
        col.addWidget(self._hero)
        col.addWidget(_label("Welcome to Penultimate", "h1", page))
        intro = _label(
            "Handwriting, typed text and maths, on pages that grow as you write. "
            "A few choices first, then you're in.", "lead", page)
        intro.setMaximumWidth(470)
        col.addWidget(intro)
        col.addWidget(_label("Everything here can be changed later in Settings.", "muted", page))
        col.addStretch()
        return page

    def _page_look(self) -> QWidget:
        page, col = self._page("Pick a look")
        col.setSpacing(22)
        grid = QGridLayout()
        grid.setSpacing(14)
        group = QButtonGroup(page)
        for i, (mode, name) in enumerate(_THEMES):
            card, inner = _choice(page, "themeCard")
            inner.setContentsMargins(10, 10, 10, 10)
            inner.setSpacing(10)
            preview = _ThemePreview(mode, card)
            preview.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            inner.addWidget(preview)
            inner.addWidget(_label(name, "cardTitle", card))
            card.setChecked(mode == self._mode)
            card.clicked.connect(lambda _=False, m=mode: self._set_look(mode=m))
            group.addButton(card)
            grid.addWidget(card, 0, i)
        col.addLayout(grid)
        col.addWidget(_label("Accent colour", "cardTitle", page))
        swatches = QHBoxLayout()
        swatches.setSpacing(12)
        group = QButtonGroup(page)
        for key, (name, hex_colour) in accents.PRESETS.items():
            swatch = _Swatch(hex_colour, name, page)
            swatch.setChecked(key == self._accent)
            swatch.clicked.connect(lambda _=False, k=key: self._set_look(accent=k))
            group.addButton(swatch)
            swatches.addWidget(swatch)
        custom = self._accent not in accents.PRESETS
        self._custom = _Swatch(self._accent if custom else "", "Custom colour", page)
        self._custom.setChecked(custom)
        self._custom.clicked.connect(self._pick_custom)
        group.addButton(self._custom)
        swatches.addWidget(self._custom)
        self._swatch_group = group
        swatches.addStretch()
        col.addLayout(swatches)
        self._accent_note = _label("", "small", page)
        col.addWidget(self._accent_note)
        col.addStretch()
        return page

    def _page_writing(self) -> QWidget:
        page, col = self._page("How will you mostly write?")
        col.addWidget(_label(
            "The pen, the mouse and your fingers all work either way. With a pen, "
            "choose what its side button does.", "muted", page))
        group = QButtonGroup(page)
        for key, name, words in (
            ("pen", "With a pen or stylus",
             "The pen draws. Fingers scroll and zoom, so a resting hand leaves no marks."),
            ("mouse", "With a mouse or trackpad",
             "The mouse draws. The wheel scrolls and Ctrl + wheel zooms."),
        ):
            card, inner = _choice(page)
            inner.addWidget(_label(name, "cardTitle", card))
            inner.addWidget(_label(words, "small", card))
            card.setChecked(key == self._write)
            card.clicked.connect(lambda _=False, k=key: self._set_write(k))
            group.addButton(card)
            col.addWidget(card)
        self._pen_row = QWidget(page)
        line = QHBoxLayout(self._pen_row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(10)
        line.addWidget(_label("Pen side button", "body", self._pen_row, wrap=False))
        group = QButtonGroup(self._pen_row)
        for value, name in _PEN_BUTTON:
            pill = QPushButton(name, self._pen_row)
            pill.setObjectName("pill")
            pill.setCheckable(True)
            pill.setCursor(Qt.CursorShape.PointingHandCursor)
            pill.setChecked(value == self._pen_button)
            pill.clicked.connect(lambda _=False, v=value: setattr(self, "_pen_button", v))
            group.addButton(pill)
            line.addWidget(pill)
        line.addStretch()
        col.addWidget(self._pen_row)
        col.addStretch()
        return page

    def _page_notebook(self) -> QWidget:
        page, col = self._page("Where should your notes live?")
        col.setSpacing(12)
        self._nb_cards: dict[str, tuple[QPushButton, QWidget, QLabel, QLabel]] = {}
        group = QButtonGroup(page)
        for key, name, words, action in (
            ("new", "Start a new notebook", "An empty notebook in a folder of your choice.",
             "Change…"),
            ("open", "Open a notebook I already have",
             "Pick the folder of a notebook from another computer, a USB stick or a "
             "synced folder.", "Choose folder…"),
            ("cloud", "Bring it from kDrive or Google Drive",
             "Sign in and pick the notebook. It downloads here and keeps in sync.",
             "Sign in…"),
        ):
            card, inner = _choice(page)
            inner.addWidget(_label(name, "cardTitle", card))
            inner.addWidget(_label(words, "small", card))
            detail = QWidget(card)
            detail.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            line = QHBoxLayout(detail)
            line.setContentsMargins(0, 4, 0, 0)
            line.setSpacing(10)
            path = _label("", "path", detail, wrap=False)
            link = _label(action, "action", detail, wrap=False)
            line.addWidget(path)
            line.addWidget(link)
            line.addStretch()
            inner.addWidget(detail)
            card.clicked.connect(lambda _=False, k=key: self._on_notebook_card(k))
            group.addButton(card)
            col.addWidget(card)
            self._nb_cards[key] = (card, detail, path, link)
        col.addWidget(_label(
            "Nothing is created on your computer until you press Open Penultimate.",
            "small", page))
        col.addStretch()
        return page

    def _page_extras(self) -> QWidget:
        page, col = self._page("A few extras")
        col.setSpacing(12)
        self._switches: dict[str, Switch] = {}
        rows = [
            ("updates", "Check for updates once a day",
             "When a new version is out, a notice offers it. Nothing installs until "
             "you say so."),
            ("apps", "Add Penultimate to your apps",
             "With its icon, so your app launcher and search find it."
             if self._app_entry_state() == "absent" else
             "Your apps already open another copy of Penultimate. Switch them "
             "to this one."),
            ("voice", "Voice typing (experimental)",
             "Dictate into text boxes. Its 670 MB speech model downloads once setup "
             "is done."),
            ("handwriting", "Handwriting search (experimental)",
             "Ctrl+F also finds your handwriting. Its 77 MB model downloads once setup "
             "is done, and your pages are read on this computer."),
        ]
        for key, name, words in rows:
            if (key == "apps" and not self._offer_apps) or (
                key == "handwriting" and not self._offer_handwriting
            ):
                continue
            row = _Card(page, "row")
            line = QHBoxLayout(row)
            line.setContentsMargins(18, 14, 18, 14)
            line.setSpacing(16)
            text = QVBoxLayout()
            text.setSpacing(4)
            text.addWidget(_label(name, "cardTitle", row))
            text.addWidget(_label(words, "small", row))
            line.addLayout(text, 1)
            switch = Switch(row)
            switch.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            switch.setAccessibleName(name)
            switch.setChecked(self._extras[key])
            line.addWidget(switch)
            row.clicked.connect(lambda _=False, k=key: self._flip(k))
            self._switches[key] = switch
            col.addWidget(row)
        col.addStretch()
        return page

    def _page_ready(self) -> QWidget:
        page, col = self._page("Ready when you are")
        col.setSpacing(18)
        box = QFrame(page)
        box.setObjectName("summary")
        self._summary = QGridLayout(box)
        self._summary.setContentsMargins(18, 6, 18, 6)
        self._summary.setVerticalSpacing(0)
        col.addWidget(box)
        self._ready_note = _label("", "muted", page)
        col.addWidget(self._ready_note)
        col.addStretch()
        return page

    # ── Choices ──────────────────────────────────────────────────────
    def _built_theme(self) -> Theme:
        dark = {"dark": True, "light": False}.get(self._mode, _system_is_dark())
        return build(dark, self._accent)

    def _set_look(self, mode: str | None = None, accent: str | None = None) -> None:
        self._mode = mode or self._mode
        self._accent = accent or self._accent
        self._theme = self._built_theme()
        self._restyle()

    def _pick_custom(self) -> None:
        was = self._accent
        chosen = glass_color(self, accents.seed_for(was), title="Accent colour", remember=False)
        if chosen is None:
            for button in self._swatch_group.buttons():  # cancelled: put the check back
                button.setChecked(
                    button is self._custom if was not in accents.PRESETS
                    else button.accessibleName() == accents.PRESETS[was][0])
            return
        self._custom.colour = chosen.name()
        self._custom.update()
        self._set_look(accent=chosen.name())

    def _accent_name(self) -> str:
        return accents.PRESETS[self._accent][0] if self._accent in accents.PRESETS else "Custom"

    def _set_write(self, key: str) -> None:
        self._write = key
        self._pen_row.setVisible(key == "pen")

    def _flip(self, key: str) -> None:
        self._extras[key] = not self._extras[key]
        self._switches[key].setChecked(self._extras[key])

    def _app_entry_state(self) -> str:
        from ..updater import APPIMAGE

        if not APPIMAGE:
            return "current"  # install.sh and the Windows installer made their own
        from ..core import desktop_entry

        return desktop_entry.state(APPIMAGE)

    def _on_notebook_card(self, key: str) -> None:
        was = self._nb
        self._nb = key
        # A second click on the chosen card is its action; the first only picks it.
        if was == key or (key == "open" and self._open_path is None) or (
            key == "cloud" and self._remote is None
        ):
            {"new": self._pick_new, "open": self._pick_open, "cloud": self._pick_remote}[key]()
        self._refresh_notebook()

    def _pick_new(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "Where should the new notebook go?", str(self._new_path.parent))
        if not chosen:
            return
        folder = Path(chosen)
        if WorkspaceController.holds_workspace(folder):
            self._nb, self._open_path = "open", folder
        elif WorkspaceController.is_empty_enough(folder):
            self._new_path = folder
        else:
            self._new_path = _free_folder(folder, "Penultimate")

    def _pick_open(self) -> None:
        start = self._open_path.parent if self._open_path else platform_paths.documents_dir()
        chosen = QFileDialog.getExistingDirectory(self, "Which notebook?", str(start))
        if not chosen:
            return
        if not WorkspaceController.holds_workspace(Path(chosen)):
            glass_warn(self, "No notebook there",
                       "That folder has no notebook in it. Pick the folder that holds "
                       "workspace.json.")
            return
        self._open_path = Path(chosen)

    def _pick_remote(self) -> None:
        provider = glass_choose(self, "Bring a notebook", "From which drive?",
                                [(label, key) for key, label in cloud.LABELS.items()])
        if provider is None:
            return
        account = self._cloud_account(provider)
        if account is None:
            return
        drive, parent = account
        name = cloud.LABELS[provider]
        try:
            with _busy():
                folders = cloud.remote_notebooks(drive, parent["id"])
        except DriveError as exc:
            glass_warn(self, f"Couldn't read {name}", str(exc))
            return
        if not folders:
            glass_warn(self, "Nothing there yet",
                       f"No notebook is in Penultimate on your {name}. Connect one from "
                       "the computer it is on first.")
            return
        folder = glass_choose(self, f"Open from {name}", "Which notebook?",
                              [(item["name"], item) for item in folders])
        if folder is None:
            return
        try:
            with _busy():
                uid = cloud.remote_notebook_uid(drive, folder["id"])
        except DriveError as exc:
            glass_warn(self, f"Couldn't read {name}", str(exc))
            return
        if uid is None:
            glass_warn(self, "Not a notebook", f"“{folder['name']}” has no notebook in it.")
            return
        self._remote = {"provider": provider, "drive": drive, "folder": folder, "uid": uid}

    def _notebook_ready(self) -> bool:
        return {"new": True, "open": self._open_path is not None,
                "cloud": self._remote is not None}[self._nb]

    def _notebook_words(self) -> str:
        if self._nb == "new":
            return f"New, in {self._display(self._new_path)}"
        if self._nb == "open" and self._open_path:
            return self._display(self._open_path)
        if self._nb == "cloud" and self._remote:
            return f"“{self._remote['folder']['name']}” from {cloud.LABELS[self._remote['provider']]}"
        return "Not chosen yet"

    @staticmethod
    def _display(path: Path) -> str:
        home = Path.home()
        try:
            return "~/" + str(path.relative_to(home)) if path != home else "~"
        except ValueError:
            return str(path)

    def _refresh_notebook(self) -> None:
        for key, (card, detail, path, link) in self._nb_cards.items():
            on = key == self._nb
            card.setChecked(on)
            detail.setVisible(on)
            if key == "new":
                path.setText(self._display(self._new_path))
            elif key == "open":
                path.setText(self._display(self._open_path) if self._open_path else "No folder chosen")
            else:
                path.setText(self._notebook_words() if self._remote else "Not signed in")
                link.setText("Pick another…" if self._remote else "Sign in…")
        self._update_nav()

    # ── Moving between steps ─────────────────────────────────────────
    def _go(self, step: int) -> None:
        self._step = max(0, min(step, len(STEPS) - 1))
        self._stack.setCurrentIndex(self._step)
        if self._step == 2:
            self._set_write(self._write)
        if self._step == 3:
            self._refresh_notebook()
        if self._step == 5:
            self._fill_summary()
        for i, item in enumerate(self._rail):
            item.state = "current" if i == self._step else "done" if i < self._step else "todo"
            item.update()
        self._restyle()
        self._update_nav()

    def _update_nav(self) -> None:
        last = self._step == len(STEPS) - 1
        self._back.setVisible(self._step > 0)
        self._back.setEnabled(not self._downloading)
        self._next.setText(
            "Downloading…" if self._downloading
            else "Get started" if self._step == 0
            else "Open Penultimate" if last else "Next")
        self._next.setEnabled(not self._downloading and (self._step != 3 or self._notebook_ready()))

    def _on_next(self) -> None:
        if self._step < len(STEPS) - 1:
            self._go(self._step + 1)
        else:
            self._finish()

    def _fill_summary(self) -> None:
        while self._summary.count():
            self._summary.takeAt(0).widget().deleteLater()
        look = dict(_THEMES)[self._mode] if self._mode in dict(_THEMES) else "Match the system"
        pen = {"ERASER": "erases", "SELECT": "selects", "": "off"}.get(self._pen_button, "selects")
        offered = {"apps": self._offer_apps, "handwriting": self._offer_handwriting}
        extras = [name for key, name in (("updates", "Updates"), ("apps", "In your apps"),
                                         ("voice", "Voice typing"),
                                         ("handwriting", "Handwriting search"))
                  if self._extras[key] and offered.get(key, True)]
        rows = [
            ("Look", f"{look}, {self._accent_name()}"),
            ("Writing", f"Pen (side button {pen})" if self._write == "pen" else "Mouse or trackpad"),
            ("Notebook", self._notebook_words()),
            ("Extras", ", ".join(extras) or "None"),
        ]
        for i, (key, value) in enumerate(rows):
            self._summary.addWidget(_label(key, "summaryKey", wrap=False), i, 0)
            right = _label(value, "summaryValue")
            right.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self._summary.addWidget(right, i, 1)
        first = "F1 opens the Guide to every feature."
        if self._nb == "new":
            first = f"It opens on two example pages to try things on. {first}"
        self._ready_note.setText(
            f"Your notebook downloads first. {first}"
            if self._nb == "cloud" and cloud.local_copy(self._remote["uid"]) is None else first)
        self._restyle()

    # ── The last button ──────────────────────────────────────────────
    def _finish(self) -> None:
        if self._nb == "cloud":
            self._download()
            return
        path = self._new_path if self._nb == "new" else self._open_path
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            glass_warn(self, "Couldn't make the folder", str(exc))
            return
        controller = WorkspaceController()
        result = controller.open(path)
        if not result.ok:
            glass_warn(self, "Couldn't open the notebook",
                       result.error or "That folder holds other files and no notebook.")
            return
        self._commit(path, None if result.outcome is Opened.LOADED else controller)

    def _download(self) -> None:
        remote = self._remote
        existing = cloud.local_copy(remote["uid"])
        if existing is not None:
            self._commit(Path(existing))
            return
        target, state = cloud.prepare_clone(
            platform_paths.documents_dir(), remote["drive"].drive_id, remote["folder"],
            remote["uid"], remote["provider"])
        self._downloading = True
        self._update_nav()

        def progress(root, done: int, total: int) -> None:
            if root == target and total:
                self._ready_note.setText(f"Downloading: {done} of {total} files.")

        def arrived(ok: bool) -> None:
            self._downloading = False
            self._cloud.clone_progress.disconnect(progress)
            if ok:
                self._commit(target)
                return
            from ..io.cloud_sync import SyncState

            glass_warn(self, "Couldn't download the notebook",
                       SyncState.load(state.path).last_error or "The drive stopped answering.",
                       detail=f"What did arrive is in {target}. Open Penultimate again to "
                              "pick up where it stopped.")
            self._update_nav()

        self._cloud.clone_progress.connect(progress)
        self._cloud.clone(target, state, arrived)

    def _commit(self, path: Path, created: WorkspaceController | None = None) -> None:
        """Write the choices, then the notebook's path: the mark that setup is done.

        *created* holds the notebook when it is a new one, which opens on the
        example pages.
        """
        set_pref("writes_with", self._write)
        if created is not None:
            self._add_examples(path, created.notebook)
        set_pref("theme_mode", self._mode)
        set_pref("accent", self._accent)
        set_pref("stylus_side_button", self._pen_button)
        set_pref("update_check_on_launch", self._extras["updates"])
        set_pref("experimental_voice", self._extras["voice"])
        if self._offer_handwriting:
            set_pref("experimental_handwriting_search", self._extras["handwriting"])
        if self._offer_apps:
            set_pref("menu_entry_offered", True)
            if self._extras["apps"]:
                from ..core import desktop_entry
                from ..updater import APPIMAGE

                try:
                    desktop_entry.write(APPIMAGE)
                except OSError as exc:
                    glass_warn(self, "Could not add Penultimate to your apps", str(exc))
        recent_notebooks.remember(path)
        settings = QSettings("Penultimate", "NoteTaking")
        settings.setValue("last_workspace_path", str(path))
        settings.sync()
        self.completed = True
        self.close()

    def _add_examples(self, path: Path, notebook) -> None:
        from ..core import example_tips
        from ..io.example_pages import add_example_pages
        from ..io.file_io import save_workspace

        tips, sections = add_example_pages(
            notebook, pen=self._write == "pen", own=notebook.sections[0].pages[0]
        )
        save_workspace(path, notebook)
        set_pref("example_sections", ",".join(section.uid for section in sections))
        example_tips.save(tips)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._next.isEnabled():
            self._next.click()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._downloading and not self.completed:
            if not glass_confirm(
                self, "Stop the download?",
                "What has arrived stays, and the next launch picks up where it stopped.",
                confirm="Stop and quit", destructive=False,
            ):
                event.ignore()
                return
            # The download thread can't be told to stop, and would hold the
            # process open with no window. Its writes are atomic, and a later
            # clone resumes, so ending here loses nothing.
            QSettings("Penultimate", "NoteTaking").sync()
            os._exit(0)
        super().closeEvent(event)
        self.done.emit()

    # ── Looks ────────────────────────────────────────────────────────
    def _restyle(self) -> None:
        t = self._theme
        r = css_radius
        self._logo.colour = self._hero.colour = QColor(t.accent)
        self._logo.update()
        self._hero.update()
        for item in self._rail:
            item.theme = t
            item.update()
        self._accent_note.setText(
            f"{self._accent_name()} marks selections, the active tool and links."
            if self._accent in accents.PRESETS
            else "Your colour marks selections, the active tool and links.")
        for switch in getattr(self, "_switches", {}).values():
            switch.set_colors(QColor(t.border), QColor(t.accent), QColor("#ffffff"))
        self.setStyleSheet(f"""
            QWidget#setupWindow {{ background: {t.window}; }}
            QWidget {{ font-family: {font_stack_css(SANS)}; color: {t.text}; }}
            QStackedWidget, QStackedWidget > QWidget {{ background: transparent; }}
            QFrame#rail {{ border: none; border-right: 1px solid {t.border}; }}
            QLabel {{ background: transparent; }}
            QLabel#brand {{ font-size: 16px; font-weight: 700; }}
            QLabel#h1 {{ font-size: 34px; font-weight: 700; }}
            QLabel#h2 {{ font-size: 26px; font-weight: 700; }}
            QLabel#lead {{ font-size: 16px; color: {t.muted}; }}
            QLabel#muted {{ font-size: 15px; color: {t.muted}; }}
            QLabel#small {{ font-size: 13px; color: {t.muted}; }}
            QLabel#body {{ font-size: 14px; }}
            QLabel#cardTitle {{ font-size: 15px; font-weight: 600; }}
            QLabel#path {{
                font-family: monospace; font-size: 13px; background: {t.chip};
                border-radius: {r(8)}px; padding: 5px 10px;
            }}
            QLabel#action {{ font-size: 13px; font-weight: 600; color: {t.accent}; }}
            QLabel#summaryKey {{ font-size: 14px; color: {t.muted}; padding: 12px 0; }}
            QLabel#summaryValue {{ font-size: 14px; font-weight: 600; padding: 12px 0; }}
            QFrame#summary {{
                background: {t.card}; border: 1px solid {t.border}; border-radius: {r(14)}px;
            }}
            QPushButton#choice, QPushButton#themeCard, QPushButton#row {{
                background: {t.card}; border: 2px solid {t.border};
                border-radius: {r(14)}px; text-align: left;
            }}
            QPushButton#row {{ border-width: 1px; }}
            QPushButton#choice:checked, QPushButton#themeCard:checked {{ border-color: {t.accent}; }}
            QPushButton#pill {{
                background: {t.card}; border: 1px solid {t.border}; border-radius: {r(16)}px;
                font-size: 13px; font-weight: 500; padding: 7px 14px;
            }}
            QPushButton#pill:checked {{
                background: {t.accent}; border-color: {t.accent}; color: #fffaf6;
            }}
            QPushButton#primary {{
                background: {t.accent}; border: none; color: #fffaf6;
                font-size: 15px; font-weight: 600; padding: 0 24px; border-radius: {r(12)}px;
            }}
            QPushButton#primary:disabled {{
                background: transparent; border: 1px solid {t.border}; color: {t.muted};
            }}
            QPushButton#ghost {{
                background: transparent; border: 1px solid {t.border};
                font-size: 15px; font-weight: 500; padding: 0 18px; border-radius: {r(12)}px;
            }}
        """)
