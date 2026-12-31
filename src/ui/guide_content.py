"""What the Guide and the hints say.

Kept apart from the widgets so copy can be reworded without touching them.
Every ``uid`` here is a feature id that ``core.feature_use.mark`` is called
with where the feature happens; a feature nobody marks never leaves "Not tried
yet". Copy style: plain and factual, every menu name checked against the real
menus. A shortcut is written as its id from core/shortcuts.py in braces, since
people change them; :func:`spelled` puts in the key it has now.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from ..core.shortcuts import SHORTCUT_DEFS


@dataclass(frozen=True)
class Feature:
    uid: str
    category: str
    title: str
    body: str
    key: str  # the shortcut, or where it is found
    button: str = ""  # what the button that opens it says, where it has one
    since: str = ""  # the version it arrived in, for Recently added


CATEGORIES: tuple[tuple[str, str], ...] = (
    ("ink", "Pen and shapes"),
    ("text", "Text and maths"),
    ("pages", "Pages and notebooks"),
    ("pdf", "PDFs and images"),
    ("present", "Presenting"),
    ("files", "Saving and sharing"),
    ("extra", "Extras"),
)

USE = "Use it on my page"

FEATURES: tuple[Feature, ...] = (
    # Pen and shapes
    Feature("shape_snap", "ink", "Shape snapping",
            "Keep the pen still at the end of a stroke to replace it with a clean "
            "shape. Drag before lifting to resize it.", "Hold still", USE),
    Feature("figures", "ink", "Figures",
            "+ ▸ Figure has axes, flat shapes such as a circle, a triangle or a "
            "star, and solids: a cube, a cylinder, a cone and a sphere. Tap the "
            "page to place one, or drag to set its size.", "+ menu", "Show me where", "0.36.0"),
    Feature("partial_eraser", "ink", "Erase part of a stroke",
            "Choose Partial in the eraser's menu to erase only the part of a "
            "stroke you touch.", "Eraser menu", USE, "0.24.0"),
    Feature("fill", "ink", "Fill a shape",
            "Select a closed shape: a Fill button appears in the toolbar after "
            "the colour. Its arrow picks a fill colour of its own.",
            "Toolbar", USE, "0.24.0"),
    Feature("pen_buttons", "ink", "Pen buttons",
            "Holding a pen button switches to another tool until you let go. "
            "Settings ▸ Writing sets which tool.", "Settings", "Open Settings"),
    Feature("tool_order", "ink", "Toolbar order",
            "Hold a tool icon for a moment, then drag it to a new place.",
            "Hold and drag", "Show me where"),
    Feature("ruler", "ink", "Ruler and protractor",
            "Strokes started along its edge are drawn straight. Its menu has a "
            "flat ruler, a protractor and a triangle.", "Ruler", USE),
    Feature("undo_list", "ink", "Undo several steps",
            "Hold or right-click the undo button to see the list of steps, and "
            "pick one to go back to it.", "Hold undo", "Show me where"),
    # Text and maths
    Feature("equations", "text", "Equations",
            "Type \\ and a name in a text box: \\frac, \\sqrt, \\sum, \\lim and "
            "many more. Tab moves to the next field.", "\\", USE),
    Feature("matrices", "text", "Matrices and vectors",
            "Type \\matrix or \\vector in an equation. Enter goes to the next row "
            "and & to the next column. The + bars beside and under it add more. "
            "Click a bracket to change the brackets or delete a row or column.",
            "Enter  &", USE, "0.36.0"),
    Feature("calculations", "text", "Calculations",
            "End a calculation with = and the result is shown in grey. Tab "
            "inserts it.", "=  Tab", USE),
    Feature("tables", "text", "Tables",
            "Press Tab twice on an empty line. The + bars under and beside a "
            "table add rows and columns.", "Tab Tab", USE, "0.30.0"),
    Feature("table_numbers", "text", "Number sequences",
            "After three numbers such as 0, 10, 20 in a table, the rest is "
            "suggested. Tab fills it in.", "Tab", USE),
    Feature("equation_colour", "text", "Colour part of an equation",
            "Select part of an equation and pick a text colour. {highlight_text} "
            "highlights it instead.",
            "Select", USE, "0.28.0"),
    Feature("spellcheck", "text", "Spell check",
            "While the text tool is selected, the toolbar has a spell check "
            "button and the language. Right-click an underlined word for "
            "suggestions.", "Text tool", USE),
    # Pages and notebooks
    Feature("sidebar", "pages", "The sidebar",
            "Sections and their pages. Press {toggle_sidebar} or click along the "
            "window's edge to show or hide it.", "{toggle_sidebar}", "Show the sidebar"),
    Feature("command_palette", "pages", "Command palette",
            "Type the name of any command or setting, such as split, export or "
            "dark, and press Enter.", "{command_palette}", "Open the palette"),
    Feature("split_view", "pages", "Split view",
            "{split_view} shows two pages side by side. Middle-click a page in "
            "the sidebar to open it next to the current one.", "{split_view}", "Split the view"),
    Feature("links_tags", "pages", "Links and tags",
            "Type @ in a text box and pick a page to link to it, or add a new "
            "one. Click a link to open its page, right-click it to remove it. "
            "The + under a page title adds links there too, and tags.",
            "@", USE, "0.37.0"),
    Feature("files_links", "pages", "Files and links",
            "The paperclip under a page title lists the page's PDFs, images and "
            "links, and the pages that link to it. Click a file or web link to "
            "go to it on the page. The buttons beside a file open the original "
            "or save a copy.", "Under the title", "Open Files & links", "0.36.0"),
    Feature("graph_view", "pages", "Graph view",
            "Shows all pages and the links between them.", "{graph_view}", "Open the graph"),
    Feature("nest_sections", "pages", "Sections inside sections",
            "Drop a section onto another in the sidebar to nest it.",
            "Drag", "Show the sidebar"),
    Feature("page_history", "pages", "Page history",
            "Right-click a page ▸ Page History… to go back to an earlier "
            "version.", "Right-click", "Open Page History"),
    Feature("templates", "pages", "Templates",
            "The arrow beside + Page starts a page from a template, and + ▸ "
            "Template puts one on the page you are on. All Templates… is where "
            "you edit them, and have one start by itself, such as after "
            "an event or on a day.", "+ Page", "Open All Templates", "0.37.0"),
    Feature("start_page", "pages", "Start page",
            "The last page you wrote on, recent pages, to-dos and the day's "
            "schedule.", "{start_page}", "Open the Start page"),
    Feature("todos", "pages", "To-dos",
            "The Start page keeps a to-do list next to the day's schedule. "
            "Assistants connected over MCP can read and change it too.",
            "{start_page}", "Open the Start page"),
    Feature("search", "pages", "Search",
            "{find} searches all pages and the text in their PDFs. With "
            "handwriting search turned on in Settings ▸ Features, it finds "
            "handwriting too.", "{find}", "Open Search"),
    # PDFs and images
    Feature("paste_image", "pdf", "Pasting images",
            "Ctrl+V pastes a screenshot or a copied file at the pointer. Files "
            "can also be dragged onto the page.", "Ctrl+V", ""),
    Feature("pdf_text", "pdf", "Select PDF text",
            "Choose PDF Text in the select tool's menu.", "Select menu", USE),
    Feature("pdf_highlight", "pdf", "Highlight PDF text",
            "A highlighter stroke started on a PDF's text marks the words.",
            "Highlighter", USE),
    Feature("write_on_pdf", "pdf", "Writing on PDFs",
            "Ink written on a PDF or an image is attached to it and moves "
            "with it.", "Automatic", USE),
    # Presenting
    Feature("frames", "present", "Frames",
            "Saved views of a page that a presentation steps through. With "
            "the frame panel open, drag on the canvas to add one.",
            "{presentation_panel}", "Open the frame panel"),
    Feature("present", "present", "Present",
            "{present_start} presents from the first frame, {present_here} from the current one. M "
            "shows all frames.", "{present_start}", "Open the frame panel"),
    Feature("rehearse", "present", "Rehearse",
            "{present_rehearse} times each frame, so the next run can be paced by it.",
            "{present_rehearse}", "Open the frame panel"),
    Feature("second_screen", "present", "Second screen",
            "While presenting with a second screen, the audience sees the slide "
            "and you see your notes, a clock and the next frame.",
            "Automatic", ""),
    # Saving and sharing
    Feature("sync", "files", "Sync",
            "Connect kDrive or Google Drive in Settings ▸ Saving & Sharing, or "
            "keep the notebook folder in Syncthing, Dropbox or Nextcloud.",
            "Settings", "Open Settings"),
    Feature("export", "files", "Print and export",
            "Export saves a PDF, PNG, SVG or web page.", "{export_pdf}", "Open Export"),
    Feature("publish", "files", "Publish to the web",
            "Right-click a page or section ▸ Publish to Web… puts it on GitHub "
            "Pages.", "Right-click", "Open Settings"),
    Feature("import", "files", "Import from Xournal++",
            "Import notes from another app, in the command palette, brings in "
            "Xournal++ files or another notebook.", "{command_palette}", "Import notes"),
    # Extras
    Feature("plotter", "extra", "Graph plotter",
            "Functions, polar and parametric curves. Insert into page adds the "
            "plot as a figure.", "{graph_plotter}", "Open the plotter"),
    Feature("ai_studio", "extra", "AI Studio",
            "Summaries, explanations and flashcards from your notes. Turned on "
            "in Settings ▸ AI.", "Settings ▸ AI", "Open Settings"),
    Feature("year_in_ink", "extra", "Year in ink",
            "What you wrote this year, one fact at a time. Your year in ink, in "
            "the command palette.", "{command_palette}", "Open Year in ink"),
)

_BY_UID = {f.uid: f for f in FEATURES}


def feature(uid: str) -> Feature | None:
    return _BY_UID.get(uid)


_SHORTCUT = re.compile(r"\{(\w+)\}")
_DEFAULTS = {d.id: d.default for d in SHORTCUT_DEFS}
_LABELS = {d.id: d.label for d in SHORTCUT_DEFS}


def default_key(action: str) -> str:
    return _DEFAULTS.get(action, "")


def spelled(text: str, binding: Callable[[str], str] = default_key) -> str:
    """*text* with each {shortcut} as the key it has now."""
    return _SHORTCUT.sub(
        lambda m: binding(m.group(1)) or f"“{_LABELS[m.group(1)]}” (no key set)", text)


def key_of(found: Feature, binding: Callable[[str], str] = default_key) -> str:
    """What stands beside the title: "" for a shortcut that was taken away."""
    return _SHORTCUT.sub(lambda m: binding(m.group(1)), found.key)


def _minor(version: str) -> tuple[int, int]:
    parts = (version.split(".") + ["0", "0"])[:2]
    try:
        return int(parts[0]), int(parts[1])
    except ValueError:
        return (0, 0)


def recently_added(installed: str, releases: int = 3) -> tuple[Feature, ...]:
    """Features from the last *releases* minor versions up to *installed*."""
    major, minor = _minor(installed)
    return tuple(
        f for f in FEATURES
        if f.since and _minor(f.since)[0] == major
        and minor - releases < _minor(f.since)[1] <= minor
    )


# ── Hints ───────────────────────────────────────────────────────────
#
# Two kinds. A "slow way" hint follows something done the long way round, but
# only where that action is common enough to happen and cheap to spot: undo in
# a burst, ≡ opened again and again, Duplicate Page used as a template. Where
# the slow way would need a tight time window or guesswork about ink to catch
# ("switched pages four times in a minute"), the hint waits for a count
# instead, kept across launches, so it does arrive for someone who would
# benefit. Thresholds live in hints.py next to the code that counts.

SLOW = "slow"
THRESHOLD = "threshold"
LAUNCH = "launch"


@dataclass(frozen=True)
class Hint:
    uid: str
    feature: str  # used already: the hint is never shown
    title: str
    body: str
    why: str
    kind: str
    target: str | None = None  # anchor key; None puts it in the corner
    action: str = "Try it"  # what the button that runs the feature says


HINTS: tuple[Hint, ...] = (
    # The slow way
    Hint("undo_steps", "undo_list", "Undo several steps",
         "Hold or right-click the undo button to see the list of steps, and pick "
         "one to go back to it.",
         "Because you pressed undo several times in a row.", SLOW, "toolbar.history"),
    Hint("page_history", "page_history", "Page history",
         "There is nothing left to undo here, but Page History keeps earlier "
         "versions of the page. Right-click the page in the sidebar ▸ Page "
         "History….",
         "Because you pressed undo with nothing left to undo.", SLOW, "toolbar.history"),
    Hint("equations", "equations", "Equations",
         "In a text box, type \\ and a command such as \\frac or \\sqrt to write an "
         "equation. End a calculation with = to see the result.",
         "Because you typed maths as plain text.", SLOW, "toolbar.tool.text"),
    Hint("tables", "tables", "Tables",
         "Press Tab twice on an empty line to start a table. Tab moves to the next "
         "cell, and the + bars add rows and columns.",
         "Because you lined text up in columns.", SLOW, "toolbar.tool.text"),
    Hint("command_palette", "command_palette", "Command palette",
         "{command_palette} finds any command or setting by name, such as export, split or "
         "dark.",
         "Because you often open the ≡ menu.", SLOW, "toolbar.settings"),
    Hint("paste_image", "paste_image", "Pasting images",
         "Ctrl+V pastes a screenshot or a copied file at the pointer, and files "
         "can be dragged onto the page.",
         "Because you have added several images with the insert button.", SLOW,
         "toolbar.insert"),
    Hint("templates", "templates", "Templates",
         "Right-click a page ▸ Template ▸ Save as Template, then start new pages "
         "from it with the arrow beside + Page. A section can start all its new "
         "pages from one.",
         "Because you have duplicated pages several times.", SLOW, "sidebar.tree"),
    Hint("split_view", "split_view", "Split view",
         "{split_view} shows two pages side by side. Middle-click a page in the sidebar "
         "to open it next to the current one.",
         "Because you went back and forth between the same two pages.", SLOW),
    # A count reached
    Hint("shape_snap", "shape_snap", "Shape snapping",
         "Keep the pen still for a moment at the end of a stroke. It is replaced by "
         "a clean box, circle, line or arrow.",
         "Because you draw a lot by hand.", THRESHOLD, "toolbar.tool.pen"),
    Hint("partial_eraser", "partial_eraser", "Erase part of a stroke",
         "Choose Partial in the eraser's menu to erase only the part of a stroke "
         "you touch.",
         "Because you erase often.", THRESHOLD, "toolbar.tool.eraser"),
    Hint("tool_order", "tool_order", "Toolbar order",
         "Hold a tool icon for a moment, then drag it next to the tools you use "
         "most.",
         "Because you switch tools often.", THRESHOLD, "toolbar.tools"),
    Hint("search", "search", "Search",
         "{find} searches all pages in the notebook and the text in their "
         "PDFs. With handwriting search turned on, it finds handwriting too.",
         "Because your notebook has grown to several pages.", THRESHOLD),
    Hint("graph_view", "graph_view", "Graph view",
         "{graph_view} shows all pages and the links between them.",
         "Because several of your pages link to each other.", THRESHOLD),
    Hint("spellcheck", "spellcheck", "Spell check",
         "While the text tool is selected, the toolbar has a spell check button "
         "and the language. The dictionaries are included.",
         "Because you type long notes.", THRESHOLD, "toolbar.spell"),
    Hint("table_numbers", "table_numbers", "Numbers in tables",
         "After three numbers in a row or column, such as 0, 10, 20, the rest is "
         "suggested in grey and Tab fills it in. Plot Table, in the menu of the "
         "grip left of a row, plots them.",
         "Because you have a table with numbers in it.", THRESHOLD),
    Hint("pdf_text", "pdf_text", "Select PDF text",
         "Choose PDF Text in the select tool's menu to select and copy a PDF's "
         "text. A highlighter stroke on the text marks the words.",
         "Because you often open pages with a PDF on them.", THRESHOLD,
         "toolbar.tool.select"),
    Hint("nest_sections", "nest_sections", "Sections inside sections",
         "Drop a section onto another in the sidebar to nest it.",
         "Because your notebook has many sections.", THRESHOLD, "sidebar.tree"),
    Hint("sidebar", "sidebar", "The sidebar",
         "Your sections and pages are in the sidebar. Click along the window's "
         "edge or press {toggle_sidebar} to show it.",
         "Because the sidebar has not been opened yet.", THRESHOLD),
    Hint("todos", "todos", "To-dos on the Start page",
         "{start_page} opens the Start page, which keeps a to-do list and the day's "
         "schedule next to your recent pages.",
         "Because you write on most days.", THRESHOLD),
    Hint("pen_buttons", "pen_buttons", "Pen buttons",
         "Holding a pen button switches to another tool until you let go. By "
         "default the eraser button erases and the side button selects; "
         "Settings ▸ Writing changes that.",
         "Because you write with a pen.", THRESHOLD),
    Hint("second_screen", "second_screen", "Presenting on a second screen",
         "Press {present_start} to present. The audience sees the slide, and this screen shows "
         "your notes, a clock and the next frame.",
         "Because a second screen is connected and this page has frames.", THRESHOLD),
    # After a few launches, only when nothing else is due
    Hint("plotter", "plotter", "Graph plotter",
         "{graph_plotter} opens a plotter for functions, polar and parametric curves. "
         "Insert into page adds the plot as a figure.",
         "Shown once, after a few days of use.", LAUNCH),
    Hint("present", "frames", "Presenting a page",
         "{presentation_panel} opens the frame panel, where you save views of a page as "
         "frames. {present_start} presents them.",
         "Shown once, after a few days of use.", LAUNCH),
)

_HINTS_BY_UID = {h.uid: h for h in HINTS}


def hint(uid: str) -> Hint | None:
    return _HINTS_BY_UID.get(uid)
