"""MainWindow's part in onboarding: the Guide (F1), the First steps card on
the first launch, and hints from the second one on.

Copy is in ui/guide_content.py, the hint rules in ui/hints.py, the record of
what has been used in core/feature_use.py.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QGuiApplication

from ...core import feature_use
from ...core.morph_overlay import Layer, MorphOverlay, snapshot
from ...core.preferences import get_pref, get_pref_set, set_pref
from ...core.tools import ToolType
from .. import gesture_demo
from ..guide_content import FIRST_STEPS, GUIDE_HANDOFF

_STEP_UIDS = frozenset(step.uid for step in FIRST_STEPS)
# Try it picks up a tool for these, and a tool needs a page in front of it.
_ON_A_PAGE = frozenset({
    "write", "shape_snap", "partial_eraser", "fill", "equations", "calculations",
    "tables", "table_numbers", "equation_colour", "spellcheck", "pdf_text",
    "pdf_highlight", "split_view", "frames", "present", "rehearse", "ruler",
    "files_links",
})
CORNER = 16


class GuideMixin:
    # ── What Try it does ─────────────────────────────────────────────

    def _guide_actions(self) -> dict[str, Callable[[], None]]:
        """Try it, per feature: pick up the tool or open the place it lives.
        A feature missing here has no button: there is nothing to open."""
        tool = lambda kind: lambda: self._switch_tool(kind)  # noqa: E731
        settings = lambda page: lambda: self._open_settings_window(page)  # noqa: E731

        def sidebar() -> None:
            if not self._sidebar.isVisible():
                self._set_sidebar_visible(True, animate=True)

        # Each one sets the mode its card names, or Try it would hand over
        # a tool that does something else.
        def shape_snap() -> None:
            if self._stroke_recognition_mode == "off":
                self._on_stroke_recognition_mode_changed("auto")
            self._switch_tool(ToolType.PEN)

        def partial_eraser() -> None:
            if self._eraser_mode != "partial":
                self._on_eraser_mode_changed("partial")
            self._switch_tool(ToolType.ERASER)

        def pdf_text() -> None:
            if self._select_style != "text":
                self._on_select_style_changed("text")
            self._switch_tool(ToolType.SELECT)

        def pdf_highlight() -> None:
            if not self._highlighter_snap:
                self._on_highlighter_snap_changed(True)
            self._switch_tool(ToolType.HIGHLIGHTER)

        return {
            "write": tool(ToolType.PEN),
            "shape_snap": shape_snap,
            "partial_eraser": partial_eraser,
            "fill": tool(ToolType.SELECT),
            "ruler": self._toolbar.show_ruler,
            "pen_buttons": settings("writing"),
            "equations": tool(ToolType.TEXT),
            "calculations": tool(ToolType.TEXT),
            "tables": tool(ToolType.TEXT),
            "table_numbers": tool(ToolType.TEXT),
            "equation_colour": tool(ToolType.TEXT),
            "spellcheck": tool(ToolType.TEXT),
            "sidebar": sidebar,
            "nest_sections": sidebar,
            "templates": sidebar,
            "command_palette": self._open_command_palette,
            "split_view": self._toggle_split_view,
            "graph_view": self._open_graph_view,
            "page_history": self._open_current_page_history,
            "files_links": self._open_contents_panel,
            "start_page": self._go_to_start_page,
            "todos": self._go_to_start_page,
            "search": self._open_search,
            "pdf_text": pdf_text,
            "pdf_highlight": pdf_highlight,
            "frames": self._open_presentation_panel,
            "present": self._open_presentation_panel,
            "rehearse": self._open_presentation_panel,
            "sync": settings("saving"),
            "publish": settings("saving"),
            "export": self._export_pdf,
            "import": self._on_import_notes,
            "plotter": self._open_graph_plotter,
            "ai_studio": settings("ai"),
            "year_in_ink": self._open_year_in_ink,
            "guide": self._open_guide,
        }

    def _guide_try(self, uid: str) -> None:
        action = self._guide_actions().get(uid)
        if self._guide_panel is not None and self._guide_panel.is_open():
            self._guide_panel.close_animated()
        if uid in _ON_A_PAGE and self._scene.current_page is None:
            # A tool needs paper: leave the Start page for the last page written on.
            entry = next(iter(self._start_entries()), None)
            if entry is not None:
                self._open_from_start(entry.section_uid, entry.page_uid)
        demo = gesture_demo.demo_for(uid)
        if demo is not None and demo.kind == "keys":
            # The keys first: what the action opens would cover them.
            self._play_demo(uid, demo, then=action)
            return
        # After the panel's close has been asked for, so a surface the action
        # opens is not closed with it.
        if action is not None:
            QTimer.singleShot(0, action)
        if demo is not None:
            QTimer.singleShot(0, lambda: self._play_demo(uid, demo))

    def _play_demo(self, uid: str, demo, then=None) -> None:
        if self._gesture_demo is None:
            self._gesture_demo = gesture_demo.GestureDemo(self)
            self._gesture_demo.set_theme(self._theme)
        viewport = self._view.viewport()
        centre = viewport.mapTo(self, viewport.rect().center())
        steps = self._first_steps
        if steps is not None and steps.isVisible():
            # Beside the card that asked for it, not under it.
            half = self._gesture_demo.width() // 2
            centre.setX(max(half, min(centre.x(), steps.card_geometry().left() - half)))
        self._gesture_demo.play(demo, gesture_demo.title_for(uid), centre, then)

    # ── The Guide ────────────────────────────────────────────────────

    def _open_guide(self) -> None:
        self._hide_settings_popup()
        if self._settings_window is not None and self._settings_window.is_open():
            self._settings_window.close_animated()
        self._show_canvas()
        if self._guide_panel is None:
            from ...updater import installed_version
            from ..guide_panel import GuidePanel

            panel = GuidePanel(
                installed_version(), set(self._guide_actions()), self._view.viewport()
            )
            panel.hide()
            panel.closed.connect(self._on_guide_closed)
            panel.try_requested.connect(self._guide_try)
            self._guide_panel = panel
        self._guide_panel.set_theme(self._theme)
        if self._first_steps is not None:
            self._first_steps.hide()  # it lists the same things, on top
        self._present_overlay(self._guide_panel, self._position_guide_panel)

    def _position_guide_panel(self) -> None:
        panel = self._guide_panel
        if panel is None or not panel.isVisible():
            return
        viewport = panel.parentWidget()
        width = max(520, min(panel.CARD_W, viewport.width() - 48))
        self._center_card(panel, 420, height=min(700, viewport.height() - 48), width=width)

    def _on_guide_closed(self) -> None:
        self._release_overlay_filter()
        self._return_focus_to_canvas()
        if self._first_steps is not None and get_pref("first_steps") == "open":
            self._place_first_steps()
            self._first_steps.show()

    # ── First steps ──────────────────────────────────────────────────

    def _restore_first_steps(self) -> None:
        """Bring back what was showing last time: the card, or only its ring."""
        state = get_pref("first_steps")
        if state == "open":
            self._show_first_steps()
        elif state == "folded":
            self._sync_first_steps_ring()

    def _start_first_steps(self) -> None:
        set_pref("first_steps", "open")
        self._show_first_steps()

    def _show_first_steps(self) -> None:
        set_pref("first_steps", "open")
        card = self._first_steps
        if card is None:
            from ..guide_cards import FirstStepsCard

            card = FirstStepsCard(self)
            card.set_theme(self._theme)
            card.fold_requested.connect(self._fold_first_steps)
            card.close_requested.connect(self._close_first_steps)
            card.guide_requested.connect(self._open_guide)
            card.show_me.connect(self._guide_try)
            card.content_resized.connect(self._place_first_steps)
            self._first_steps = card
        card.set_done(set(feature_use.used()) & _STEP_UIDS)
        self._place_first_steps()
        card.fade_in()
        self._sync_first_steps_ring()

    def _show_first_steps_from_settings(self) -> None:
        if self._settings_window is not None and self._settings_window.is_open():
            self._settings_window.close_animated()
        self._show_first_steps()

    def _place_first_steps(self) -> None:
        card = self._first_steps
        if card is None:
            return
        size = card.card_size()
        card.move_card(
            self.width() - size.width() - CORNER, self.height() - size.height() - CORNER
        )

    def _fold_first_steps(self) -> None:
        set_pref("first_steps", "folded")
        if self._first_steps is not None:
            self._first_steps.fade_out()
        self._sync_first_steps_ring()

    def _close_first_steps(self) -> None:
        set_pref("first_steps", "closed")
        self._hand_off_to_guide()
        self._sync_first_steps_ring()

    def _sync_first_steps_ring(self) -> None:
        state = get_pref("first_steps")
        done = len(set(feature_use.used()) & _STEP_UIDS)
        self._toolbar.set_first_steps_ring(state == "folded", done, len(FIRST_STEPS))

    def _on_first_step_done(self, uid: str) -> None:
        if uid not in _STEP_UIDS or get_pref("first_steps") not in ("open", "folded"):
            return
        done = set(feature_use.used()) & _STEP_UIDS
        if self._first_steps is not None:
            self._first_steps.set_done(done)
            self._place_first_steps()
        if done == _STEP_UIDS:
            set_pref("first_steps", "done")
            # Long enough to see the last tick land.
            QTimer.singleShot(2500, self._finish_first_steps)
        self._sync_first_steps_ring()

    def _finish_first_steps(self) -> None:
        self._hand_off_to_guide()
        self._sync_first_steps_ring()

    def _hand_off_to_guide(self) -> None:
        """First steps goes for good: once, it shrinks into ≡, where the
        Guide lives, and a card there says so. Its own link to the Guide was
        the only door a new user had seen."""
        card = self._first_steps
        if card is None or not card.isVisible():
            return
        door = self._toolbar.hint_targets().get("toolbar.settings")
        if (
            GUIDE_HANDOFF.uid in get_pref_set("hints_seen")
            or not get_pref("hints_enabled")
            or door is None
            or not door.isVisible()
        ):
            card.fade_out()
            return
        start = QRectF(card.geometry())
        centre = QPointF(door.mapTo(self, door.rect().center()))
        scale = 28 / start.width()
        end = QRectF(0, 0, start.width() * scale, start.height() * scale)
        end.moveCenter(centre)
        picture = snapshot(card)
        card.hide()
        hints = self._ensure_hints()
        MorphOverlay(
            self, response=0.5, on_done=lambda: hints.show(GUIDE_HANDOFF)
        ).add(Layer(picture, start, end, fade=(1.0, 0.0), span=(0.35, 1.0))).start()

    # ── Hints ────────────────────────────────────────────────────────

    def _ensure_hints(self):
        if self._hints is None:
            from ..hints import HintEngine

            def resolve(key: str):
                targets = {**self._toolbar.hint_targets(), **self._sidebar.hint_targets()}
                return targets.get(key)

            self._hints = HintEngine(
                self,
                resolve=resolve,
                busy=self._hint_busy,
                notebook=lambda: self._notebook,
                try_it=self._guide_try,
                session=int(get_pref("sessions_started")),
            )
            self._hints.set_theme(self._theme)
            QGuiApplication.instance().screenAdded.connect(self._on_screen_added)
        return self._hints

    def _on_screen_added(self, _screen) -> None:
        page = self._scene.current_page
        if page is not None and getattr(page, "frames", None):
            feature_use.note("second_screen")

    def _hint_busy(self) -> bool:
        """Anything a hint would interrupt or land on top of."""
        if QGuiApplication.mouseButtons() != Qt.MouseButton.NoButton:
            return True
        if self._scene.current_page is None or self._scene.is_text_editing_active():
            return True
        if self._first_steps is not None and self._first_steps.isVisible():
            return True
        if self._gesture_demo is not None and self._gesture_demo.is_playing():
            return True
        if self._presentation.is_presenting() or self._open_overlays():
            return True
        for panel in (self._settings_window, self._presentation_panel):
            if panel is not None and panel.isVisible():
                return True
        if self._center_stack.currentWidget() is not self._canvas_split:
            return True
        recap = self._recap
        return recap is not None and recap.is_open()

    def _on_feature_event(self, event: str, value: object) -> None:
        if event == "used":
            self._on_first_step_done(str(value))

    def _relayout_guide(self) -> None:
        self._place_first_steps()
        if self._hints is not None:
            self._hints.relayout()

    def _theme_guide(self, theme) -> None:
        for surface in (self._guide_panel, self._first_steps, self._hints, self._gesture_demo):
            if surface is not None:
                surface.set_theme(theme)
        self._toolbar.set_first_steps_theme(theme)
