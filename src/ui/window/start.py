"""MainWindow's Start page: what the canvas shows while no page is open."""

from __future__ import annotations

import time
from datetime import date, datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, QPointF, QRect, QRectF, QRunnable, QThreadPool, Signal
from PySide6.QtGui import QColor, QKeySequence, QPixmap

from ...core import motion
from ...core import week_stats
from ...core.page_dates import edited_at
from ...core.preferences import get_pref_set
from ...core.page_export import build_export_scene, page_thumbnail
from ...core.recap import season_year
from ...io.sync import file_stamp
from ...ui.start_page import THUMB, StartAction, StartEntry, StartPage

_RECENT = 14  # the sheets in the Start page's stack


class _StatsSignals(QObject):
    done = Signal(object, object)  # the key it was asked for, WeekStats | None


class _StatsTask(QRunnable):
    """This week's writing, read off the GUI thread: every candidate page is parsed."""

    def __init__(self, signals: _StatsSignals, key, pages) -> None:
        super().__init__()
        self._signals, self._key, self._pages = signals, key, pages

    def run(self) -> None:
        # Nothing may escape a pool thread: an exception there aborts the app.
        try:
            result = week_stats.scan(self._pages)
        except Exception as exc:  # noqa: BLE001 - see above
            print(f"Week stats failed: {exc}")
            result = None
        try:
            self._signals.done.emit(self._key, result)
        except RuntimeError:
            pass  # the window closed meanwhile


class StartPageMixin:
    def _build_start_page(self) -> None:
        self._start_page = StartPage(self._view.viewport())
        self._start_page.hide()
        self._start_thumb_scene = None
        self._start_page.page_requested.connect(self._open_from_start)
        self._start_page.action_requested.connect(self._on_start_action)
        self._start_page.notebook_menu_requested.connect(self._open_start_notebook_menu)
        self._stats_signals = _StatsSignals(self)
        self._stats_signals.done.connect(self._on_week_stats)
        self._stats_key = None

    def _sync_start_page(self) -> None:
        """Show the Start page over the active canvas exactly when it has no page."""
        start = self._start_page
        viewport = self._view.viewport()
        if (
            self._scene.current_page is not None
            or self._center_stack.currentWidget() is not self._canvas_split
        ):
            start.hide()
            self._start_thumb_scene = None
            self._sync_toolbar_for_start()
            return
        if start.parent() is not viewport:
            start.setParent(viewport)
        start.setGeometry(viewport.rect())
        start.set_content(
            self._notebook.title,
            str(self.current_workspace_path or "") or None,
            self._start_entries(),
            self._start_actions(),
            self._render_start_thumb,
        )
        self._refresh_start_sync()
        self._refresh_week_stats()
        self._calendars_on_start_shown()
        start.set_season(season_year(date.today()))
        # Under the glass panels, which are its siblings on the viewport.
        start.lower()
        start.show()
        self._check_rules()
        self._sync_toolbar_for_start()

    def _refresh_start_page(self, *, redraw: bool = False) -> None:
        """Pages changed in the folder while the Start page is up: show them as
        they now are. *redraw* when what they show arrived after them."""
        if self._start_page.isVisible():
            if redraw:
                self._start_page.forget_thumbs()
            self._sync_start_page()

    def _refresh_week_stats(self) -> None:
        """Count this week's writing again if a page changed since the last count."""
        since = datetime.combine(week_stats.monday_of(date.today()) - timedelta(days=7), datetime.min.time()).timestamp()
        pages = sorted(
            (section.title, str(page.file_path or ""), stamp)
            for section in self._notebook.sections
            for page in section.pages
            if (stamp := edited_at(page)) >= since
        )
        key = (date.today(), tuple(pages))
        if key == self._stats_key:
            return
        self._stats_key = key
        QThreadPool.globalInstance().start(_StatsTask(self._stats_signals, key, pages))

    def _on_week_stats(self, key, stats) -> None:
        if key == self._stats_key:
            self._start_page.set_stats(stats)

    def _refresh_start_sync(self) -> None:
        """The Start page's line on sync: where to, and when it last went."""
        cloud = getattr(self, "_cloud", None)
        if cloud is None or not cloud.configured:
            self._start_page.set_sync(None)
            return
        if cloud.running:
            status = f"Syncing with {cloud.label}…"
        elif cloud.error:
            status = f"Couldn't sync with {cloud.label}"
        elif cloud.last_sync:
            when = cloud.last_sync
            day = "" if date.fromtimestamp(when) == date.today() else f" on {date.fromtimestamp(when):%-d %b}"
            status = f"Synced with {cloud.label}{day} at {time.strftime('%H:%M', time.localtime(when))}"
        else:
            status = f"Not synced with {cloud.label} yet"
        self._start_page.set_sync(status)

    def _position_start_page(self) -> None:
        if self._start_page.isVisible():
            self._start_page.setGeometry(self._start_page.parentWidget().rect())

    def _start_entries(self) -> list[StartEntry]:
        pages = [
            (edited_at(page), section, page)
            for section in self._notebook.sections
            for page in section.pages
        ]
        pages.sort(key=lambda item: item[0], reverse=True)
        return [
            StartEntry(
                section.uid,
                page.uid,
                page.title or "Untitled",
                section.title,
                stamp,
                str(page.file_path or ""),
                file_stamp(Path(page.file_path)) if page.file_path else None,
            )
            for stamp, section, page in pages[:_RECENT]
        ]

    def _start_actions(self) -> list[StartAction]:
        def keys(action_id: str) -> str:
            binding = self._shortcuts.binding(action_id)
            return QKeySequence(binding).toString(QKeySequence.SequenceFormat.NativeText)

        target = self._new_page_target()
        where = f"in {target.title}" if target is not None else "in a new section"
        return [
            StartAction("new_page", "New page", keys("new_page"), where),
            StartAction("find", "Search", keys("find")),
        ]

    def _render_start_thumb(self, entry: StartEntry, dark: bool):
        if not entry.file or not self.current_workspace_path:
            return None
        if self._start_thumb_scene is None:
            self._start_thumb_scene = build_export_scene(dark=dark, include_header=False)
        return page_thumbnail(
            self._start_thumb_scene, entry.file, str(self.current_workspace_path),
            THUMB, dark, self.devicePixelRatioF(),
        )

    def _open_from_start(self, section_uid: str, page_uid: str) -> None:
        morph = self._begin_start_morph(section_uid, page_uid)
        section = self._notebook.find_section(section_uid)
        if section is not None and section.hidden:
            # A daily page: its section is not in the sidebar's tree to select.
            self._on_page_selected(section_uid, page_uid)
        else:
            self._sidebar.select_page(section_uid, page_uid)
        if morph is not None:
            self._play_start_morph(*morph)

    def _begin_start_morph(self, section_uid: str, page_uid: str):
        """Cover the Start page with its own picture before the page opens
        under it, so the card can grow into the page from where it sat."""
        start = self._start_page
        if not (self.isVisible() and start.isVisible() and motion.factor() > 0.0):
            return None
        card = start.card_rect(section_uid, page_uid)
        if card is None:
            return None
        from ...core.morph_overlay import Layer, MorphOverlay

        viewport = self._view.viewport()
        origin = viewport.mapTo(self._central, QPoint(0, 0))
        area = QRect(origin, viewport.size())
        full = QRectF(area)
        picture = start.grab()
        dpr = picture.devicePixelRatio()
        card_picture = picture.copy(
            QRectF(card.x() * dpr, card.y() * dpr, card.width() * dpr, card.height() * dpr).toAlignedRect()
        )
        card_picture.setDevicePixelRatio(dpr)
        ground = QPixmap(1, 1)
        ground.fill(QColor(start._bg))
        morph = MorphOverlay(self._central, area, response=0.46, damping=0.86)
        # The ground hides the opened page for the whole flight: once the card
        # has landed it is pixel for pixel the page, so lifting it shows nothing.
        morph.add(Layer(ground, full, full))
        morph.add(Layer(picture, full, full, (1.0, 0.0), (0.0, 0.4)))
        return morph, card.translated(QPointF(origin)), card_picture, full

    def _play_start_morph(self, morph, card: QRectF, card_picture: QPixmap, full: QRectF) -> None:
        from ...core.morph_overlay import Layer

        if self._scene.current_page is None or self._start_page.isVisible():
            morph.finish()  # nothing opened to grow into
            return
        page = self._view.viewport().grab()
        morph.add(Layer(page, card, full, (0.0, 1.0), (0.0, 0.3)))
        morph.add(Layer(card_picture, card, full, (1.0, 0.0), (0.05, 0.4)))
        morph.start()

    def _on_start_action(self, action_id: str) -> None:
        if action_id == "new_page":
            self._new_page_from_start()
        elif action_id == "templates":
            self._open_start_templates_menu()
        elif action_id == "sync_now":
            self._cloud.sync_now()
        elif action_id == "year_in_ink":
            self._open_year_in_ink(season_year(date.today()) or 0)
        else:
            self._shortcuts.trigger(action_id)

    def _new_page_target(self):
        """The section a new page goes in: where you last wrote, else the first."""
        examples = get_pref_set("example_sections")
        for entry in self._start_entries():
            section = self._notebook.find_section(entry.section_uid)
            if section is not None and not section.hidden and section.uid not in examples:
                return section
        shown = [s for s in self._notebook.sections if not s.hidden]
        return next((s for s in shown if s.uid not in examples), next(iter(shown), None))

    def _new_page_from_start(self) -> None:
        target = self._new_page_target()
        if target is None:
            self._on_new_section()
            target = self._new_page_target()
            if target is None:
                return
        self._on_new_page(target.uid)

    def _open_start_templates_menu(self) -> None:
        pill = self._start_page.target_rect("action:templates")
        target = self._new_page_target()
        if pill is None:
            return
        at = self._start_page.mapToGlobal(pill.bottomLeft().toPoint() + QPoint(0, 6))
        self._sidebar.open_new_page_menu(at, target.uid if target is not None else "")

    def _open_start_notebook_menu(self, at: QPoint) -> None:
        self._sidebar.open_notebook_menu(at)
