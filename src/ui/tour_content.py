"""What the tour actually says.

Kept apart from the machinery in tour.py so copy can be reworded without
touching the controller. The core chapter runs once on first launch; the rest
are opt-in from Settings. Tips are the third channel: single nudges toward
features a user can otherwise run for months without noticing.
"""

from __future__ import annotations

from dataclasses import dataclass

from .tour import TourChapter, TourStep

CORE = TourChapter(
    uid="core",
    title="Basics",
    chip="Basics",
    summary="Paper, tools, the sidebar, undo and the command palette.",
    core=True,
    steps=(
        TourStep(
            title="Paper",
            body=(
                "New pages are A4 wide and get longer as you write. The paper "
                "button sets the format of the current page (an unlimited "
                "canvas, or A4, A5, Letter and Legal sheets) and its "
                "background, such as lines, a grid or dots. Scroll to move "
                "around, and use Ctrl+scroll or two fingers to zoom."
            ),
            target="toolbar.background",
        ),
        TourStep(
            title="Tools",
            body=(
                "Pen, highlighter, eraser, select, text and laser pointer. Each "
                "tool keeps its own width, and the pen and highlighter keep "
                "their own colour. Tools with a small arrow have a menu with "
                "more options. To change the order, hold an icon and drag it."
            ),
            target="toolbar.tools",
        ),
        TourStep(
            title="Sections and pages",
            body=(
                "A notebook is made of sections, and sections hold pages. "
                "Right-click either one for more options. The Pages tab lists "
                "the pages you have open; Ctrl+Tab and Shift+Tab switch between "
                "them. F9 shows or hides the sidebar."
            ),
            target="sidebar",
        ),
        TourStep(
            title="Undo and the ruler",
            body=(
                "Ctrl+Z undoes and Ctrl+Shift+Z redoes, also across pages. The "
                "ruler button places a ruler on the page; its menu has a flat "
                "ruler, a protractor and a triangle. Strokes started on its "
                "edge are drawn straight along it. In a narrow window, these "
                "buttons move into the ⋯ menu."
            ),
            target="toolbar.ruler_history",
        ),
        TourStep(
            title="Commands and settings",
            body=(
                "Ctrl+K opens the command palette, where you can search for "
                "any command or setting by name. Settings and the other parts "
                "of this tour are in the ≡ menu. Click it to finish."
            ),
            target="toolbar.settings",
            click=True,
            next_label="Start writing",
        ),
    ),
)

WRITING = TourChapter(
    uid="writing",
    title="Text and maths",
    chip="Writing",
    summary="Text boxes, Markdown, equations, calculations, tables and spell check.",
    steps=(
        TourStep(
            title="Text boxes",
            body=(
                "With the text tool, click on the page to add a text box. It "
                "grows as you type and can be moved like anything else. While "
                "the text tool is selected, the toolbar has bold, italic, "
                "underline, colour and size. Ctrl+H highlights the selected "
                "text."
            ),
            target="toolbar.tool.text",
        ),
        TourStep(
            title="Markdown and lists",
            body=(
                "Markdown is formatted as you type: #, ## and ### for headings, "
                "- or 1. for lists, [] for a checkbox and > for a quote, as "
                "well as **bold**, *italic*, ~~strikethrough~~ and `code`. "
                "Ctrl+Shift+8, 7 and 9 start a bulleted list, a numbered list "
                "and a checklist."
            ),
        ),
        TourStep(
            title="Equations",
            body=(
                "Type \\ in a text box to start an equation. A list of commands "
                "appears as you type: fractions, roots, sums, matrices, accents "
                "and more. Tab moves to the next field. Equations stay "
                "editable; double-click one to change it."
            ),
        ),
        TourStep(
            title="Calculations",
            body=(
                "Type a calculation followed by = and the result is shown in "
                "grey after it. Press Tab to insert it. This works in plain "
                "text and in equations."
            ),
        ),
        TourStep(
            title="Tables",
            body=(
                "Press Tab twice on an empty line to add a table, or "
                "right-click and choose Insert Table. Tab moves to the next "
                "cell. After three numbers in a row or column, such as 0, 10, "
                "20, the rest is suggested in grey; Tab fills it in. Plot "
                "Table, in the menu of the grip left of a row, opens the "
                "numbers in the graph plotter."
            ),
        ),
        TourStep(
            title="Spell check",
            body=(
                "While the text tool is selected, the toolbar has a spell check "
                "button and, next to it, the language. Right-click an "
                "underlined word for suggestions."
            ),
            target="toolbar.spell",
        ),
    ),
)

PEN = TourChapter(
    uid="pen",
    title="Pen and selection",
    chip="Pen",
    summary="Shape snapping, selecting, line styles and pen settings.",
    steps=(
        TourStep(
            title="Shapes",
            body=(
                "Draw a shape with the pen and keep it still at the end of the "
                "stroke. The stroke is replaced by a clean line, arrow, curve, "
                "rectangle, triangle, ellipse or pair of axes. Before lifting "
                "the pen, drag to resize and rotate it."
            ),
            target="toolbar.tool.pen",
        ),
        TourStep(
            title="Selecting",
            body=(
                "The select tool draws a lasso around what you want. "
                "Shift- or Ctrl-click adds or removes items. "
                "Drag a selection to move it, its corners and edges to resize "
                "it and the handle below it to rotate. Guides appear when it "
                "lines up with nearby items. Ctrl+V pastes at the pointer."
            ),
            target="toolbar.tool.select",
        ),
        TourStep(
            title="Line styles and highlighting",
            body=(
                "The pen's menu has solid, dashed and dotted lines. Start a "
                "highlighter stroke on typed text or a PDF's text and it marks "
                "the words; start it anywhere else and it draws. Snap to text "
                "can be turned off in the highlighter's menu."
            ),
            target="toolbar.pen_highlighter",
        ),
        TourStep(
            title="Pen buttons",
            body=(
                "If your pen has buttons, holding one switches to another tool "
                "until you release it. By default the eraser button erases and "
                "the side button selects; Settings ▸ Writing changes that."
            ),
            stage="settings:writing",
            target="settings/writing/Pen buttons",
        ),
        TourStep(
            title="Ink",
            body=(
                "Stabilization steadies a shaky line, pressure smoothing evens "
                "out its width, and shape snapping sets when a stroke held "
                "still at the end becomes a shape."
            ),
            stage="settings:writing",
            target="settings/writing/Ink",
        ),
    ),
)

CONTENT = TourChapter(
    uid="content",
    title="PDFs and images",
    chip="Media",
    summary="Images, PDFs, the graph plotter and plotting tables.",
    steps=(
        TourStep(
            title="Adding files",
            body=(
                "The insert button adds an image or a PDF: choose the file, "
                "then click where it should go. You can also drag a file onto "
                "the page, or paste a copied image with Ctrl+V. Images and PDFs "
                "can be moved and resized."
            ),
            target="toolbar.insert",
        ),
        TourStep(
            title="Writing on PDFs",
            body=(
                "Ink drawn mostly inside a PDF or an image, and a text box "
                "placed on one, is attached to it and moves with it. To select "
                "text in a PDF, choose PDF Text in "
                "the select tool's menu. Tapping a link in a PDF with the "
                "select tool opens it."
            ),
            target="toolbar.tool.select",
        ),
        TourStep(
            title="Graph plotter",
            body=(
                "Ctrl+P opens the plotter for functions, polar and parametric "
                "curves. When you trace a curve, the cursor snaps to maxima, "
                "minima, roots and intersections. A table's menu has Plot "
                "Table, which shows its numbers here as points. Insert into "
                "page adds the plot to the page as a figure."
            ),
            stage="plotter",
        ),
    ),
)

ORGANIZE = TourChapter(
    uid="organize",
    title="Organising notes",
    chip="Organise",
    summary="Notebooks, templates, links, search, split view and the Start page.",
    steps=(
        TourStep(
            title="Notebooks",
            body=(
                "Click the notebook's name to switch to another notebook you "
                "have opened, or to rename this one. New and Open in the ≡ menu "
                "create or open a notebook folder."
            ),
            target="sidebar.title",
        ),
        TourStep(
            title="Sections and templates",
            body=(
                "Drag pages and sections to move them; dropping a section onto "
                "another nests it. To reuse a page's layout, right-click it and "
                "choose Template ▸ Save as Template. Right-click a section to "
                "set the template its new pages start from."
            ),
            target="sidebar.tree",
        ),
        TourStep(
            title="Links and tags",
            body=(
                "Under each page title is a row for tags and links to other "
                "pages; click + to add one. In a text box, [[Page title]] links "
                "to a page and #word adds a tag. Ctrl+G shows all pages and "
                "their links as a graph."
            ),
            target="page.heading",
        ),
        TourStep(
            title="Search",
            body=(
                "Ctrl+F searches all pages in the notebook. Click a result to "
                "go to it. If handwriting search is turned on in Settings ▸ "
                "Features, handwritten notes are searched too."
            ),
            stage="search",
            target="search",
        ),
        TourStep(
            title="Two pages side by side",
            body=(
                "Ctrl+\\ splits the canvas in two. To open a page next to the "
                "current one, middle-click it in the sidebar, or right-click it "
                "and choose Open Beside. Selections can be dragged from one "
                "side to the other."
            ),
            target="sidebar.tree",
        ),
        TourStep(
            title="Start page",
            body=(
                "Ctrl+D opens the Start page: the page you last wrote on, "
                "recently edited pages, a to-do list and a schedule for the "
                "day. It also opens after a few hours away, which can be turned "
                "off in ≡ ▸ Settings ▸ Features."
            ),
        ),
    ),
)

PRESENT = TourChapter(
    uid="present",
    title="Presenting",
    chip="Present",
    summary="Frames, presenting, rehearsing and a second screen.",
    steps=(
        TourStep(
            title="Frames",
            body=(
                "A presentation is a list of frames, which are saved views of "
                "a page. This is the frame panel (Ctrl+Shift+P); drag on the "
                "canvas to add a frame. Each frame can have a title, speaker "
                "notes and a time, and can replay its writing in the order it "
                "was drawn."
            ),
            stage="frames",
            target="frames",
        ),
        TourStep(
            title="Presenting",
            body=(
                "F5 presents from the first frame, Shift+F5 from the current "
                "one. The arrow keys change frames and M shows all frames. "
                "Tools are at the bottom of the screen, starting with the laser "
                "pointer. If you drew on a slide, you are asked whether to keep "
                "it when you finish."
            ),
            stage="frames",
        ),
        TourStep(
            title="Rehearsing and a second screen",
            body=(
                "Ctrl+F5 starts a rehearsal, which times each frame so the next "
                "run can be paced by it. With a second screen connected, the "
                "audience sees the slide and you see the next one, a clock and "
                "your speaker notes."
            ),
            stage="frames",
        ),
    ),
)

FILES = TourChapter(
    uid="files",
    title="Saving and sharing",
    chip="Files",
    summary="Autosave, history, import, sync, export and publishing.",
    steps=(
        TourStep(
            title="Saving",
            body=(
                "A notebook is a folder of ordinary files, saved automatically. "
                "This dot is red while there are unsaved changes and green once "
                "everything is saved."
            ),
            target="toolbar.saving",
        ),
        TourStep(
            title="History and deleted pages",
            body=(
                "To go back to an earlier version of a page, right-click it and "
                "choose Page History. Deleted pages and sections are kept for "
                "30 days by default; once there are any, Recently Deleted "
                "appears at the bottom of the sidebar."
            ),
            target="sidebar.tree",
        ),
        TourStep(
            title="Importing notes",
            body=(
                "Import notes from another app, in the command palette "
                "(Ctrl+K), brings in Xournal++ files or another Penultimate "
                "notebook. They arrive as new sections, and nothing already in "
                "this notebook is changed."
            ),
        ),
        TourStep(
            title="Sync",
            body=(
                "To use a notebook on several devices, keep its folder in "
                "Syncthing, Dropbox or Nextcloud, or connect kDrive or Google "
                "Drive here, in Settings ▸ Saving & Sharing. If a page was "
                "changed in two places, both versions are kept."
            ),
            stage="settings:saving",
            target="settings/saving/Sync",
        ),
        TourStep(
            title="Print, export and publish",
            body=(
                "Print… (Ctrl+Alt+P) and Export… (Ctrl+E) are in the ≡ menu; "
                "export saves a PDF, PNG, SVG or web page. Publishing puts a "
                "page, a section or the whole notebook on GitHub Pages."
            ),
            stage="settings:saving",
            target="settings/saving/Publishing",
        ),
    ),
)

CUSTOMIZE = TourChapter(
    uid="customize",
    title="Settings",
    chip="Custom",
    summary="Where settings are, appearance, optional features and shortcuts.",
    steps=(
        TourStep(
            title="Settings",
            body=(
                "Settings are in the ≡ menu, next to printing, export and the "
                "keyboard shortcuts. Click ≡ to open them."
            ),
            target="toolbar.settings",
            click=True,
        ),
        TourStep(
            title="Appearance",
            body=(
                "The theme (light, dark or the system's), how see-through "
                "panels are and the accent colour. Changes show at once. Black ink "
                "turns white in the dark theme unless you picked black "
                "yourself. The search field at the top finds any setting by "
                "name."
            ),
            stage="settings:appearance",
            target="settings/appearance/Look",
        ),
        TourStep(
            title="Optional features",
            body=(
                "Some features are off by default: the voice assistant for "
                "dictation and spoken commands, 3D surfaces in the plotter and "
                "handwriting search. The AI Studio, for summaries, explanations and "
                "flashcards, is under AI. Some download a model the first time."
            ),
            stage="settings:features",
            target="settings/features/Experimental",
        ),
        TourStep(
            title="Shortcuts and this tour",
            body=(
                "Help & About lists every keyboard shortcut, and any of them can "
                "be changed. The other parts of this tour are here too."
            ),
            stage="settings:about",
            target="settings/about/Help",
        ),
    ),
)

OPTIONAL = (WRITING, PEN, CONTENT, ORGANIZE, PRESENT, FILES, CUSTOMIZE)
ALL_CHAPTERS = (CORE, *OPTIONAL)


def chapter_by_uid(uid: str) -> TourChapter | None:
    return next((c for c in ALL_CHAPTERS if c.uid == uid), None)


# ── Tips ────────────────────────────────────────────────────────────
#
# Two kinds. A relevance tip waits for the moment its feature would have
# helped — the user has enough pages for search to matter, enough links for
# the graph to show something. A session tip has no such moment (nothing you
# do in a note-taking app signals "I would like a function plotter"), so it
# rides on a launch count instead. One tip per session, never on the first.


@dataclass(frozen=True)
class Tip:
    uid: str
    title: str
    body: str
    target: str | None = None
    session: int = 0  # session-triggered when > 0


RELEVANCE_TIPS = {
    "search": Tip(
        uid="search",
        title="Searching the notebook",
        body=(
            "Ctrl+F searches all pages in the notebook, not only this one. "
            "Click a result to go to it."
        ),
    ),
    "graph": Tip(
        uid="graph",
        title="Graph view",
        body=(
            "Several of your pages now link to each other. Ctrl+G shows the "
            "pages and their links as a graph."
        ),
    ),
    "tables": Tip(
        uid="tables",
        title="Numbers in tables",
        body=(
            "After three numbers in a row or column of a table, such as 0, 10, "
            "20, the rest is suggested in grey and Tab fills it in. Plot Table, "
            "in the menu of the grip left of a row, opens the numbers in the "
            "graph plotter."
        ),
    ),
    "spellcheck": Tip(
        uid="spellcheck",
        title="Spell check",
        body=(
            "While the text tool is selected, the toolbar has a spell check "
            "button and, next to it, the language. The dictionaries are "
            "included, so nothing needs to be downloaded."
        ),
        target="toolbar.spell",
    ),
}

SESSION_TIPS = (
    Tip(
        uid="plotter",
        title="Graph plotter",
        body=(
            "Ctrl+P opens a plotter for functions, polar and parametric curves. "
            "The plot is inserted into the page as a figure."
        ),
        session=3,
    ),
    Tip(
        uid="presentation",
        title="Presenting a page",
        body=(
            "Ctrl+Shift+P opens the frame panel, where you save views of a page "
            "as frames. F5 presents them; the arrow keys change frames and M "
            "shows all of them."
        ),
        session=5,
    ),
)


def session_tip_for(session: int) -> Tip | None:
    return next((tip for tip in SESSION_TIPS if tip.session == session), None)
