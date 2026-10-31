"""Canvas tools, one module per tool.

Each tool is a strategy object that receives input events forwarded from the
CanvasView and manipulates the CanvasScene accordingly. base.py holds the
CanvasTool contract, ToolType and the helpers several tools share. The laser
pointer and the presentation frame tool live in core/laser_pointer.py and
core/frame_tool.py.

Import tools from this package; each module's public names are re-exported
here.
"""

from .base import (
    CanvasTool,
    KeyboardModifiers,
    ToolType,
    place_caret_in_text_box,
    text_click_tolerance,
)
from .eraser import EraserTool, PartialEraserTool
from .highlighter import HighlighterTool
from .pen import AxisGuideItem, HoldChargeItem, PenTool
from .selection import SelectTool
from .selection_overlay import SelectionOverlayItem
from .text import TextTool

__all__ = [
    "AxisGuideItem",
    "CanvasTool",
    "EraserTool",
    "HighlighterTool",
    "HoldChargeItem",
    "KeyboardModifiers",
    "PartialEraserTool",
    "PenTool",
    "SelectTool",
    "SelectionOverlayItem",
    "TextTool",
    "ToolType",
    "place_caret_in_text_box",
    "text_click_tolerance",
]
