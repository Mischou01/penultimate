"""What the tour actually says.

Kept apart from the machinery in tour.py so copy can be reworded without
touching the controller. The core chapter runs once on first launch; the rest
are opt-in from Settings. Tips are the third channel: single nudges toward
features a user can otherwise run for months without noticing.
"""

from __future__ import annotations

from dataclasses import dataclass

from .tour import CENTER, TourChapter, TourStep

CORE = TourChapter(
    uid="core",
    title="Basics",
    chip="Basics",
    summary="The four things worth knowing before you start.",
    core=True,
    steps=(
        TourStep(
            title="The page has no edges",
            body=(
                "Scroll to pan, Ctrl+scroll to zoom. There is always more room "
                "in every direction — and if you'd rather work to a fixed size, "
                "a page can take on a background: grid, lines, dots, or blank."
            ),
            target="canvas",
            placement=CENTER,
        ),
        TourStep(
            title="Your tools",
            body=(
                "Pen, highlighter, eraser, select, text, laser. The pen, the "
                "highlighter and the eraser each remember their own width, so "
                "the slider always shows the tool you're actually holding."
            ),
            target="toolbar.tools",
        ),
        TourStep(
            title="Sections and pages",
            body=(
                "Notes live in sections, sections hold pages. The Pages tab "
                "tracks what you have open this session — Ctrl+Tab and "
                "Shift+Tab step through them without touching the mouse."
            ),
            target="sidebar",
        ),
        TourStep(
            title="Rulers, and taking it back",
            body=(
                "Switch the ruler on and drag it where you want it; strokes "
                "that start on its edge run straight along it. And nothing "
                "here is permanent: Ctrl+Z steps back through everything, "
                "across page switches included."
            ),
            target="toolbar.ruler_history",
            next_label="Start writing",
        ),
    ),
)

WRITING = TourChapter(
    uid="writing",
    title="Writing",
    chip="Writing",
    summary="Text boxes, Markdown shortcuts, and live equations.",
    steps=(
        TourStep(
            title="Type anywhere",
            body=(
                "The text tool drops a box wherever you click, and the box "
                "grows as you write. Drag it later like anything else on the "
                "page."
            ),
            target="toolbar.tools",
        ),
        TourStep(
            title="Markdown, as you type",
            body=(
                "Start a line with # for a heading or - for a bullet and it "
                "formats on the spot. No preview pane, no source mode — what "
                "you typed is what stays."
            ),
            target="toolbar.text",
        ),
        TourStep(
            title="Equations that stay editable",
            body=(
                "Type \\ inside a text box to open the command list: fractions, "
                "roots, matrices, accents. Double-click a finished equation to "
                "open it again — it is stored as maths, not as a picture."
            ),
            target="toolbar.text",
        ),
    ),
)

PEN = TourChapter(
    uid="pen",
    title="Pen tricks",
    chip="Pen",
    summary="Shape snapping, stylus buttons, and tuning the nib.",
    steps=(
        TourStep(
            title="Rough shapes, clean results",
            body=(
                "Draw a shape and hold still at the end instead of lifting — a "
                "ring fills at the nib as it thinks. It snaps: lines, arrows, "
                "curves, circles, even a set of coordinate axes. Keep holding "
                "and drag to size and turn it; rest it near level or upright "
                "and marks appear alongside as it locks on."
            ),
            target="canvas",
            placement=CENTER,
        ),
        TourStep(
            title="The buttons on your pen",
            body=(
                "Hold a side button for a temporary tool — eraser by default — "
                "and let go to drop straight back to what you were drawing "
                "with. If you picked something up with it, it stays selected "
                "and the tool stays put so you can move it — put the selection "
                "down and you are back on your pen. The eraser end of the "
                "stylus works too."
            ),
            target="toolbar.tools",
        ),
        TourStep(
            title="Make the line yours",
            body=(
                "Settings has stabilisation for a shaky hand and pressure "
                "smoothing for how hard you press. The pen's own menu carries "
                "dashed and dotted styles."
            ),
            target="toolbar.settings",
        ),
    ),
)

CONTENT = TourChapter(
    uid="content",
    title="PDFs & media",
    chip="Media",
    summary="Bring documents in, annotate them, present them.",
    steps=(
        TourStep(
            title="Bring things in",
            body=(
                "The Img and PDF buttons put a file on the canvas as a card you "
                "can move and resize. A web address written in a text box turns "
                "into a link you can click straight through to."
            ),
            target="toolbar.insert",
        ),
        TourStep(
            title="Write on top of them",
            body=(
                "Ink goes over a PDF the same as over blank page. A stroke that "
                "lands mostly inside the card attaches to it, so moving the "
                "document takes those notes along."
            ),
            target="toolbar.pdf",
        ),
        TourStep(
            title="Present without leaving",
            body=(
                "Ctrl+Shift+P opens the frame panel, where you save views of "
                "this page as frames; F5 then presents them (Shift+F5 starts "
                "from the frame you're on). The laser pointer is in your hand "
                "from the first frame, and when you stop it asks whether to "
                "keep what you wrote."
            ),
            target="canvas",
            placement=CENTER,
        ),
    ),
)

CUSTOMIZE = TourChapter(
    uid="customize",
    title="Making it yours",
    chip="Custom",
    summary="Themes, autosave, and keybindings.",
    steps=(
        TourStep(
            title="Light, dark, or neither",
            body=(
                "Pick a theme or let it follow your system. Ink you haven't "
                "explicitly coloured flips with it, so black notes don't "
                "vanish on a dark page."
            ),
            target="toolbar.settings",
        ),
        TourStep(
            title="Where your notes live",
            body=(
                "Everything sits in a workspace folder as plain files — no "
                "database, nothing locked in. Autosave runs on whatever "
                "interval you set; the dot beside Settings turns red while "
                "something is waiting to be saved, and fades to green once "
                "it's on disk."
            ),
            target="toolbar.saving",
        ),
        TourStep(
            title="Your keyboard, your rules",
            body=(
                "The shortcuts panel lists every command that has a key — "
                "tools, pages, presenting, the lot — and each one can be "
                "rebound to whatever you'd rather press."
            ),
            target="toolbar.settings",
        ),
    ),
)

OPTIONAL = (WRITING, PEN, CONTENT, CUSTOMIZE)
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
        title="Looking for something?",
        body=(
            "Ctrl+F searches every page in the notebook at once, not just this "
            "one. Results jump you straight to the spot and highlight the result."
        ),
        target="sidebar",
    ),
    "graph": Tip(
        uid="graph",
        title="Your notes are linking up",
        body=(
            "Enough pages now point at each other to be worth seeing as a map. "
            "The graph view lays them out and lets you jump between them."
        ),
        target="toolbar.settings",
    ),
    "spellcheck": Tip(
        uid="spellcheck",
        title="Spell check is right there",
        body=(
            "Now that you're writing longer stretches: the toolbar toggles "
            "spell check, and the dropdown beside it holds a dozen languages "
            "— all installed, none to download."
        ),
        target="toolbar.spell",
    ),
}

SESSION_TIPS = (
    Tip(
        uid="daily",
        title="A page for today, every day",
        body=(
            "Daily pages open on a dated note with room for priorities and a "
            "schedule — a running journal you don't have to file. Settings "
            "turns them on or off."
        ),
        target="sidebar",
        session=2,
    ),
    Tip(
        uid="plotter",
        title="There's a plotter in here",
        body=(
            "Ctrl+P opens a function plotter — cartesian, polar, parametric — "
            "and drops the result onto the page as a figure."
        ),
        target="toolbar.settings",
        session=3,
    ),
    Tip(
        uid="presentation",
        title="Pages can be presentations",
        body=(
            "Any page can be a deck. Ctrl+Shift+P opens the frame panel — save "
            "a frame per view you want — then F5 flies between them with a "
            "laser pointer in hand."
        ),
        target="canvas",
        session=5,
    ),
)


def session_tip_for(session: int) -> Tip | None:
    return next((tip for tip in SESSION_TIPS if tip.session == session), None)
