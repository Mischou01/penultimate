"""MainWindow's side of the toolbar's tools.

Which tool is live, and its colour, width and style; the ruler; stylus side-
button holds; typed text's style and size; and restyling what the select tool
is holding, or highlighting typed text. The tools themselves are core/tools.py.
"""

from __future__ import annotations

from contextlib import nullcontext

from PySide6.QtCore import Qt

from ...core import feature_use
from ...core.canvas_scene import CanvasScene
from ...core.glass_dialog import glass_number
from ...core.preferences import get_pref, set_pref
from ...core.restyle import (
    fillable,
    highlight_boxes,
    restyle_strokes,
    set_fill_color,
    set_filled,
    restyle_text_boxes,
    text_box_style,
    text_boxes,
    toggle_highlight,
)
from ...core.highlight_marks import MarkItem
from ...core.stroke_item import StrokeItem, is_theme_ink, picked_ink, theme_ink
from ...core.tools import (
    EraserTool,
    HighlighterTool,
    PenTool,
    SelectTool,
    PartialEraserTool,
    TextTool,
    ToolType,
)
from ...model.page import RulerStyle
from ..toolbar import ToolBar

# The toolbar width slider is shared: stroke tools set a nib width, the eraser
# sets a radius, so the slider is retargeted per tool.
_STROKE_WIDTH_RANGE = (0.5, 15.0)
_ERASER_RADIUS_RANGE = (4.0, 40.0)
# A highlighter covers a line of writing, not draws one: it starts about where
# the pen tops out.
_HIGHLIGHTER_WIDTH_RANGE = (4.0, 48.0)

#: What holding a stylus button can switch to, as ToolType names; "" is nothing.
STYLUS_BUTTON_CHOICES = ("ERASER", "SELECT", "HIGHLIGHTER", "LASER", "PEN", "")


def _hold_tool(name: str) -> ToolType | None:
    return ToolType[name] if name and name in STYLUS_BUTTON_CHOICES else None


class ToolsMixin:
    def _on_tool_changed(self, ttype: ToolType) -> None:
        # An explicit toolbar pick overrides any pending hold-restore.
        self._stylus_hold_prev_tool = None
        self._stylus_kept_selection_from = None
        if ttype != self._current_tool_type:
            feature_use.note("tool_switched")
        self._current_tool_type = ttype
        self._toolbar.sync_active_tool(ttype)
        self._sync_toolbar_for_tool(ttype)
        self._apply_tool()
        self._reposition_dock()

    def _on_stylus_hold_changed(self, channel: str | None) -> None:
        mapped = self._stylus_hold_tools.get(channel) if channel else None
        if mapped is not None:
            if self._stylus_hold_prev_tool is None:
                # A hold begun while a kept selection is still up inherits its
                # way home: the pen is where this started, not the select tool
                # that is only on screen because it caught something.
                self._stylus_hold_prev_tool = (
                    self._stylus_kept_selection_from or self._current_tool_type
                )
                self._stylus_kept_selection_from = None
                feature_use.mark("pen_buttons")
            self._switch_tool(mapped)
        elif self._stylus_hold_prev_tool is not None:
            prev, self._stylus_hold_prev_tool = self._stylus_hold_prev_tool, None
            # A hold that came away holding something is not a hold any more.
            # Springing back here would drop the handles in the same instant
            # they appeared — and the hold ends when the *tip lifts*, not when
            # the button does, so circling something and picking the pen up to
            # go and move it deselected it every time. Selecting nothing still
            # springs back, so a stray button press leaves the pen as it was.
            #
            # The trip home is deferred, not cancelled: putting the selection
            # back down finishes it in _on_selection_emptied.
            tool = self._view.current_tool()
            if isinstance(tool, SelectTool) and tool.has_selection():
                self._stylus_kept_selection_from = prev
                return
            self._switch_tool(prev)

    def _on_selection_emptied(self) -> None:
        """A kept selection has been put down — finish the trip home.

        Only once the hold itself is over. A miss *during* a hold empties the
        selection too, but the button is still down and the user is plainly
        still selecting, so there is nothing to go home from yet.
        """
        prev = self._stylus_kept_selection_from
        if prev is None or not isinstance(self._view.current_tool(), SelectTool):
            return
        self._stylus_kept_selection_from = None
        self._switch_tool(prev)

    def _switch_tool(self, ttype: ToolType) -> None:
        """Switch to a tool via keyboard shortcut."""
        if self._current_tool_type == ttype:
            return
        feature_use.note("tool_switched")
        self._current_tool_type = ttype
        self._toolbar.sync_active_tool(ttype)
        self._sync_toolbar_for_tool(ttype)
        self._apply_tool()
        self._reposition_dock()

    def _sync_history_buttons(self) -> None:
        self._toolbar.set_history(*self._scene.history_labels())

    def _sync_toolbar_for_tool(self, ttype: ToolType) -> None:
        """Point the shared width slider and colour swatch at the active tool."""
        if ttype == ToolType.HIGHLIGHTER:
            self._toolbar.set_current_color(self._highlighter_color)
        else:
            self._toolbar.set_current_color(self._pen_color)
            self._toolbar.set_color_is_auto(self._pen_color_auto)

        if ttype == ToolType.ERASER:
            self._toolbar.set_width_range(*_ERASER_RADIUS_RANGE, label="Size")
            self._toolbar.set_current_width(self._eraser_radius)
            return
        if ttype == ToolType.HIGHLIGHTER:
            self._toolbar.set_width_range(*_HIGHLIGHTER_WIDTH_RANGE)
            self._toolbar.set_current_width(self._highlighter_width)
            return
        self._toolbar.set_width_range(*_STROKE_WIDTH_RANGE)
        if ttype in {ToolType.PEN, ToolType.SELECT, ToolType.TEXT}:
            self._toolbar.set_current_width(self._pen_width)

    def _on_color_changed(self, color: str) -> None:
        if self._restyle_selection(color=color):
            return
        if self._current_tool_type == ToolType.HIGHLIGHTER:
            self._highlighter_color = color
            set_pref("highlighter_color", color)
        else:
            self._pen_color = color
            self._pen_color_auto = False
            set_pref("pen_color", color)
            set_pref("pen_color_auto", False)
        self._apply_tool()

    def _on_pen_color_auto(self) -> None:
        """Return the pen, or the selected ink, to theme-adaptive ink (black
        on light, white on dark)."""
        items = self._selection_held()
        if items:
            # Stored pure black is theme ink; theme_ink() draws it per theme.
            restyle_strokes(self._scene, items, color="#000000")
            self._view.current_tool().refresh_handles()
            self._toolbar.set_color_is_auto(True)
            self._toolbar.set_current_color(theme_ink("#000000", self._theme.dark))
            return
        self._pen_color_auto = True
        self._pen_color = self._default_pen_color(self._theme_is_dark)
        set_pref("pen_color_auto", True)
        set_pref("pen_color", self._pen_color)
        self._toolbar.set_current_color(self._pen_color)
        self._toolbar.set_color_is_auto(True)
        self._apply_tool()

    def _on_width_changed(self, width: float) -> None:
        if self._restyle_selection(width=width):
            return
        if self._current_tool_type == ToolType.ERASER:
            self._on_eraser_radius_changed(width)
            return
        if self._current_tool_type == ToolType.HIGHLIGHTER:
            self._highlighter_width = width
            set_pref("highlighter_width", width)
        else:
            self._pen_width = width
            set_pref("pen_width", width)
        self._apply_tool()

    def _on_pen_style_changed(self, style: str) -> None:
        self._pen_style = style
        set_pref("pen_style", style)
        self._toolbar.set_pen_style(style, ToolType.PEN)
        self._apply_tool()

    def _on_select_style_changed(self, style: str) -> None:
        self._select_style = style
        set_pref("select_style", style)
        self._toolbar.set_select_style(style)
        self._apply_tool()

    def _on_highlighter_snap_changed(self, on: bool) -> None:
        self._highlighter_snap = on
        set_pref("highlighter_snap", on)
        self._toolbar.set_highlighter_snap(on)
        self._apply_tool()

    def _on_eraser_mode_changed(self, mode: str) -> None:
        self._eraser_mode = mode
        set_pref("eraser_mode", mode)
        self._toolbar.set_eraser_mode(mode)
        self._apply_tool()

    def _on_stroke_recognition_mode_changed(self, mode: str) -> None:
        if mode not in {"off", "shift", "auto"}:
            return
        self._stroke_recognition_mode = mode
        set_pref("stroke_recognition_mode", mode)
        if self._settings_window is not None:
            self._settings_window.set_stroke_recognition_mode(mode)
        if self._current_tool_type in {ToolType.PEN, ToolType.HIGHLIGHTER}:
            self._apply_tool()

    def _on_pen_stabilization_changed(self, strength: float) -> None:
        self._pen_stabilization_strength = max(0.0, min(float(strength), 0.85))
        set_pref("pen_stabilization", self._pen_stabilization_strength)
        if self._settings_window is not None:
            self._settings_window.set_pen_stabilization(self._pen_stabilization_strength)
        if self._current_tool_type in {ToolType.PEN, ToolType.HIGHLIGHTER}:
            self._apply_tool()

    def _on_pressure_smoothing_changed(self, strength: float) -> None:
        self._pressure_smoothing_strength = max(0.0, min(float(strength), 0.85))
        set_pref("pressure_smoothing", self._pressure_smoothing_strength)
        if self._settings_window is not None:
            self._settings_window.set_pressure_smoothing(
                self._pressure_smoothing_strength
            )
        if self._current_tool_type in {ToolType.PEN, ToolType.HIGHLIGHTER}:
            self._apply_tool()

    def _load_stylus_buttons(self) -> None:
        self._stylus_buttons = {
            "eraser": get_pref("stylus_eraser_button"),
            "side": get_pref("stylus_side_button"),
        }
        self._map_stylus_buttons()

    def _map_stylus_buttons(self) -> None:
        """Map each hold channel CanvasView reports to the tool it switches to.

        "eraser" is the pen's eraser end, or a button that flips the pointer to
        one; "barrel", "middle" and "right" are the other buttons, which pens
        disagree about how to report, so they share one setting.
        """
        eraser = _hold_tool(self._stylus_buttons["eraser"])
        side = _hold_tool(self._stylus_buttons["side"])
        self._stylus_hold_tools = {
            "eraser": eraser,
            "barrel": side,
            "middle": side,
            "right": side,
        }

    def _on_stylus_button_changed(self, button: str, tool: str) -> None:
        if button not in {"eraser", "side"} or tool not in STYLUS_BUTTON_CHOICES:
            return
        self._stylus_buttons[button] = tool
        set_pref(f"stylus_{button}_button", tool)
        self._map_stylus_buttons()
        if self._settings_window is not None:
            self._settings_window.set_stylus_buttons(**self._stylus_buttons)

    def _on_ignore_touch_while_pen_active_toggled(self, enabled: bool) -> None:
        self._ignore_touch_while_pen_active = bool(enabled)
        set_pref(
            "ignore_touch_while_pen_active", self._ignore_touch_while_pen_active
        )
        if self._settings_window is not None:
            self._settings_window.set_ignore_touch_while_pen_active(
                self._ignore_touch_while_pen_active
            )
        self._refresh_canvas_settings()

    def _on_ruler_style_changed(self, style: RulerStyle) -> None:
        page = self._scene.current_page
        if page is None:
            return

        previous_style = page.ruler_style
        if style == previous_style:
            return
        if style != RulerStyle.OFF:
            feature_use.mark("ruler")

        if previous_style == RulerStyle.OFF and style != RulerStyle.OFF:
            viewport_center = self._view.viewport().rect().center()
            scene_center = self._view.mapToScene(viewport_center)
            scene_center = self._scene.clamp_point_to_page_bounds(scene_center)
            self._scene.set_ruler_center(scene_center)

        page.ruler_style = style
        self._notebook.touch()
        self._toolbar.set_ruler_style(style)
        self._scene.update()

    def _on_ruler_angle_changed(self, angle_deg: float) -> None:
        page = self._scene.current_page
        if page is None:
            return
        if abs(page.ruler_angle_deg - angle_deg) <= 1e-6:
            return
        page.ruler_angle_deg = float(angle_deg)
        self._notebook.touch()
        self._scene.update()

    def _on_ruler_center_changed(self) -> None:
        if self._scene.current_page is None:
            return
        self._notebook.touch()

    def _make_tool(self, tt: ToolType, scene: CanvasScene | None = None):
        """Build a live tool from the window's settings, bound to *scene*.

        Tools take their colour and width at construction, so every change
        means a new one — and they take their *canvas* there too. That is why
        the caller must name it when building the other half's tool: a tool
        holds the scene it edits, so a pane handed one built for its neighbour
        goes on drawing into the neighbour until the tool is next rebuilt.
        """
        if scene is None:
            scene = self._scene
        if tt == ToolType.PEN:
            return PenTool(
                scene,
                (
                    self._pen_color
                    if self._pen_color_auto
                    else picked_ink(self._pen_color)
                ),
                self._pen_width,
                line_style=self._pen_style,
                shape_recognition_mode=self._stroke_recognition_mode,
                stabilization_strength=self._pen_stabilization_strength,
                pressure_smoothing_strength=self._pressure_smoothing_strength,
            )
        if tt == ToolType.HIGHLIGHTER:
            return HighlighterTool(
                scene,
                self._highlighter_color,
                self._highlighter_width,
                line_style="solid",
                shape_recognition_mode=self._stroke_recognition_mode,
                stabilization_strength=self._pen_stabilization_strength,
                pressure_smoothing_strength=self._pressure_smoothing_strength,
                snap_to_text=self._highlighter_snap,
            )
        if tt == ToolType.ERASER:
            if self._eraser_mode == "partial":
                return PartialEraserTool(scene, radius=self._eraser_radius)
            return EraserTool(scene, radius=self._eraser_radius)
        if tt == ToolType.SELECT:
            return SelectTool(scene, select_style=self._select_style)
        if tt == ToolType.TEXT:
            return TextTool(scene)
        if tt == ToolType.LASER:
            from ...core.laser_pointer import LaserPointerTool

            return LaserPointerTool(scene)
        return None

    def _apply_tool(self) -> None:
        if self._presentation.is_authoring():
            # Frame editing owns the canvas tool. A colour or width change must
            # not quietly swap it back to the pen underneath; _current_tool_type
            # still updates, so the pick lands on the way out.
            return
        if self._presentation.is_presenting():
            # Presenting owns the tool too, but its own toolbar drives a
            # separate pick — honour that rather than the docked toolbar's.
            self._apply_presentation_tool()
            return
        tt = self._current_tool_type
        self._toolbar.sync_active_tool(tt)
        for pane in self._panes:
            pane.view.set_ignore_touch_while_pen_active(
                self._ignore_touch_while_pen_active
            )
            # One tool object per view: a tool holds the state of the drag it
            # is in the middle of, and two canvases sharing one would each be
            # halfway through the other's stroke.
            tool = self._make_tool(tt, pane.scene)
            if tool is not None:
                pane.view.set_tool(tool)
        # A new select tool starts empty-handed, whatever the scene's flags say.
        self._selection_sync.start()

    def _apply_presentation_tool(self) -> None:
        tool = self._make_tool(self._presentation_tool_type)
        if tool is not None:
            self._view.set_tool(tool)

    def _on_eraser_radius_changed(self, radius: float) -> None:
        self._eraser_radius = radius
        set_pref("eraser_radius", radius)
        if self._current_tool_type == ToolType.ERASER:
            self._toolbar.set_current_width(radius)
            self._apply_tool()

    def _on_text_style_changed(self, bold: bool, italic: bool, underline: bool) -> None:
        self._scene.apply_text_style(bold=bold, italic=italic, underline=underline)

    def _on_text_size_changed(self, size: int) -> None:
        # Resize the current selection (if any) and make the chosen size the
        # default for text typed into newly created boxes.
        self._text_point_size = int(size)
        set_pref("text_point_size", self._text_point_size)
        self._refresh_canvas_settings()
        self._scene.apply_text_size(size)  # the selection, on this canvas only

    def _on_custom_text_size(self) -> None:
        editing = self._scene.active_text_item()
        if editing is not None and not editing.is_editing():
            editing = None
        with editing.keep_editing() if editing is not None else nullcontext():
            size = glass_number(
                self,
                "Text size",
                value=int(self._text_point_size),
                minimum=ToolBar.TEXT_SIZE_MIN,
                maximum=ToolBar.TEXT_SIZE_MAX,
                compact=True,
                confirm="Set",
            )
        if editing is not None:
            # The prompt took the keyboard; the box gets it back, and with it
            # becomes the scene's focus item again for apply_text_size.
            self._view.setFocus(Qt.FocusReason.OtherFocusReason)
        if size is None:
            return
        self._toolbar.set_text_size(size)
        # Picking a size is a request to type, exactly as the preset rows are.
        if self._current_tool_type != ToolType.TEXT:
            self._switch_tool(ToolType.TEXT)
        self._on_text_size_changed(size)

    def _on_text_color_changed(self, color: str) -> None:
        if self._restyle_selection(text_color=color):
            return
        self._scene.apply_text_color(color)

    # ── Restyling the selection, highlighting text ───────────────────
    def _selection_held(self) -> list:
        """What the select tool is holding, handles and all — else nothing.

        Not the scene's flags alone: items keep those after a tool switch has
        taken the handles away, and a colour picked for the pen then would
        repaint strokes nobody can see are selected.
        """
        tool = self._view.current_tool()
        if isinstance(tool, SelectTool) and tool.has_selection():
            return self._scene.selectedItems()
        return []

    def _restyle_selection(
        self,
        *,
        color: str | None = None,
        width: float | None = None,
        text_color: str | None = None,
        text_size: float | None = None,
    ) -> bool:
        """Apply a toolbar pick to the selection. False when there is none, and
        the pick is the pen's (or the text tool's) instead."""
        items = self._selection_held()
        if not items:
            return False
        if color is not None or width is not None:
            if color is not None:
                color = picked_ink(color)
            restyle_strokes(self._scene, items, color=color, width=width)
        if text_color is not None or text_size is not None:
            restyle_text_boxes(
                self._scene, items, color=text_color, point_size=text_size
            )
            if text_size is not None:
                self._toolbar.set_selection_text_size(text_size)
        self._view.current_tool().refresh_handles()
        return True

    def _sync_toolbar_to_selection(self) -> None:
        items = self._selection_held()
        strokes = [item for item in items if isinstance(item, StrokeItem)]
        marks = [item for item in items if isinstance(item, MarkItem)]
        boxes = text_boxes(items)
        if marks and not strokes:
            self._toolbar.set_color_is_auto(False)
            self._toolbar.set_current_color(marks[0].color)
        if strokes:
            self._toolbar.set_color_is_auto(is_theme_ink(strokes[0].stroke.color))
            # As drawn: default ink is white on a dark page.
            self._toolbar.set_current_color(
                theme_ink(strokes[0].stroke.color, self._theme.dark)
            )
            self._toolbar.set_current_width(strokes[0].stroke.base_width)
            shapes = fillable(strokes)
            self._toolbar.set_selection_fill(
                all(s.stroke.filled for s in shapes) if shapes else None,
                shapes[0].stroke.fill_color if shapes else None,
            )
        if boxes:
            color, size = text_box_style(boxes[0])
            self._toolbar.set_current_text_color(color)
            self._toolbar.set_selection_text_size(size)
        # Highlights take the ink swatch: a colour is all they have to change.
        self._toolbar.set_selection_kinds(bool(strokes or marks), bool(boxes))

    def _on_fill_toggled(self, filled: bool) -> None:
        items = self._selection_held()
        if items and set_filled(self._scene, items, filled):
            self._view.current_tool().refresh_handles()
        self._sync_toolbar_to_selection()

    def _on_fill_color_picked(self, color: str | None) -> None:
        items = self._selection_held()
        if items and set_fill_color(self._scene, items, color):
            self._view.current_tool().refresh_handles()
        self._sync_toolbar_to_selection()

    def _on_selection_custom_text_size(self) -> None:
        boxes = text_boxes(self._selection_held())
        if not boxes:
            return
        size = glass_number(
            self,
            "Text size",
            value=round(text_box_style(boxes[0])[1]),
            minimum=ToolBar.TEXT_SIZE_MIN,
            maximum=ToolBar.TEXT_SIZE_MAX,
            compact=True,
            confirm="Set",
        )
        if size is not None:
            self._restyle_selection(text_size=size)

    def _on_highlight_text(self) -> None:
        """Ctrl+H: highlight what is selected, or get ready to.

        Typing, it toggles the highlight on the selected words — or, with none
        selected, on what is typed next, as Bold does. With whole boxes
        selected it marks them whole, and with PDF text selected it marks
        that. With nothing to mark it picks up the highlighter for text.
        """
        color = self._highlighter_color
        item = self._scene.active_text_item()
        if item is not None and item.mark_math(highlight=color):
            return
        if item is not None and item.is_editing():
            item.close_typing_run()
            cursor = item.textCursor()
            toggle_highlight(cursor, color)
            item.setTextCursor(cursor)
            return
        items = self._selection_held()
        if text_boxes(items):
            highlight_boxes(self._scene, items, color)
            return
        mark_pdf = getattr(self._view.current_tool(), "highlight_pdf_text", None)
        if callable(mark_pdf) and mark_pdf(color):
            return
        if not self._highlighter_snap:
            self._on_highlighter_snap_changed(True)
        self._switch_tool(ToolType.HIGHLIGHTER)
