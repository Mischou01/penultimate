# Penultimate

A fast, lightweight, **infinite-canvas note-taking app** for Linux desktops,
built with PyQt6. Penultimate focuses on smooth pen-and-paper-style inking, a
native interactive equation editor, and fully local `.note` files — no account,
no cloud, no telemetry.

> Status: actively developed (v0.6.0). Built and tested on Linux (X11 / XWayland).

---

## Highlights

- **Smooth freehand inking** — pen, highlighter, and eraser with
  adaptive curve smoothing and shape recognition. The pen and the highlighter
  each keep their own colour and width, and the pen its own dash style.
- **Native interactive equations** — a built-in MathQuill/OneNote-style editor.
  Type `\` anywhere in a text box to start an equation, then build it with
  `\command` autocomplete and a suggestion popup
  (fractions, roots, sub/superscripts, sums/integrals/products, matrices,
  accents/vectors, Greek, blackboard-bold sets, and more). Select part of a
  formula with `Shift`+arrows or by dragging across it, and cut/copy/paste it
  like text — within the formula, into another one, or out to any other app as
  latex. Equations are vector drawn, so they stay crisp at any zoom and re-open
  for editing on double-click.
- **Graph plotter** — plot functions, polar and parametric curves, and (experimental) 3D
  surfaces from the settings panel, then drop the result onto the page.
- **Markdown-style autoformatting** in text boxes, plus `[[wiki-links]]` between
  pages, `#tags`, and clickable web links that open in your browser.
- **Connections row** — a row of tag and link chips under every page title, with
  a `+` that searches every page, section and tag in the notebook. Chips are
  clickable, links are stored by id so renaming a page never breaks them, and
  everything shows up in the graph view.
- **Notebook graph** — `Ctrl+G` maps sections, pages, tags and `[[links]]` as a
  force-directed graph. Hover to isolate a neighbourhood, double-click to open
  the page.
- **Full-text search** — `Ctrl+F` searches every page in the notebook and jumps
  straight to a hit, flashing the match in place.
- **Daily notes** — an optional planning page (Priorities / Schedule / To-do /
  Notes) that can open on launch (`Ctrl+D`), stored in a hidden section so it
  never clutters the sidebar.
- **Notebook hierarchy** — sections containing pages, with inline rename and
  drag-and-drop reordering / moving across sections.
- **Rich text boxes** — per-character bold / italic / underline, colour, and
  size; spell-checking.
- **Images & PDFs** — drop image files or multi-page PDFs onto a page; move,
  scale, and rotate them; extract/copy selectable PDF text. Large multi-page
  PDFs render lazily off the UI thread, so pages stay responsive.
- **Backgrounds** — dot grid, lines, squares, music staves, blank, or a custom
  image.
- **Theme aware** — Light, Dark, or Auto (follows the system palette). Default
  ink follows the theme so saved notes stay legible. Pick the accent colour from
  six presets or any colour you like, and put the sidebar on either side.
- **Fluid navigation** — Ctrl+wheel and pinch/trackpad zoom, space-drag / middle
  -mouse pan, and globally eased smooth scrolling.
- **Stylus side buttons** — hold a pen barrel button to switch to a temporary
  eraser (or other mapped tool) and release to snap back to the previous one.
- **Presentation mode** — draw frames on the page (`Ctrl+Shift+P`) and present
  them in order (`F5`). The view flies between frames, everything outside the
  current one dims, and a frame can either appear at once or *replay* — redrawn
  at the speed it was originally written. Annotate mid-talk with a pen, eraser,
  text or laser from an edge-summoned toolbar, press `m` for a minimap of the
  whole deck, and budget minutes per frame to get a pacing bar that shows
  whether you are running ahead or late. When the talk ends you choose whether
  to keep what you drew.
- **Full undo/redo history** — the stack survives switching pages and sections,
  so a step taken on one page can still be undone after visiting another.
  Rapid edits of the same kind collapse into one step.
- **Rebindable keyboard shortcuts** and periodic autosave.

---

## Installation

Penultimate targets **Python 3.12+**.

### Recommended: installer script (Ubuntu, Mint, Arch, Fedora)

`install.sh` detects your distro, hardware, session (X11/Wayland), and
stylus/tablet locally, then installs the system Qt runtime libraries and the app
into a per-project `.venv`. It asks before installing anything and shows the
exact commands.

```bash
git clone https://github.com/Mischou01/penultimate.git
cd penultimate
./install.sh            # interactive; confirms before each step
# ./install.sh --dry-run   # detect + print actions, change nothing
# ./install.sh --yes       # non-interactive (sudo still prompts)
```

After it finishes:

```bash
source .venv/bin/activate
penultimate
```

### Manual install

```bash
# 1. Clone
git clone https://github.com/Mischou01/penultimate.git
cd penultimate

# 2. Create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate

# 3. Install the app and its dependencies
pip install -e .
```

This pulls in the runtime dependencies declared in `pyproject.toml`:
`PyQt6`, `pypdfium2` (PDF rendering), `matplotlib` + `numpy` (graph plotter),
and `sympy` (equation/math support).

### Updating

Penultimate runs from the checkout you installed it into, so updating is one
command — it fetches, fast-forwards, and reinstalls in case the dependencies
moved:

```bash
penultimate update           # asks before changing anything
penultimate update --check   # just report whether there is anything new
penultimate update --yes     # no prompt
penultimate version          # what you are running now
```

It refuses to touch a checkout with uncommitted changes, and tells you what to
do instead if the copy did not come from git.

### Linux display notes

Penultimate runs on the **xcb** (X11 / XWayland) platform plugin, which gives
the most reliable stylus and tablet behaviour. If you are on Wayland and run
into input quirks, launch with:

```bash
QT_QPA_PLATFORM=xcb penultimate
```

---

## Running

After installation, start the app with either:

```bash
penultimate          # installed console script
# or
python -m src.main   # straight from a source checkout
```

A second console script, `penultimate-convert`, is available for command-line
notebook conversion.

---

## Usage at a glance

| Action | How |
| --- | --- |
| Switch tools | Toolbar (Pen / Highlighter / Eraser / Select / Text / Image / PDF) |
| Start an equation | Select the **Text** tool, click to place a box, type `\` |
| Accept a `\command` | `Tab` / `Enter` (navigate the popup with `↑` / `↓`, dismiss with `Esc`) |
| Move between equation slots | `Tab` / `Shift+Tab`; arrow keys step in/out |
| Select part of an equation | `Shift`+`←`/`→`, drag across it, or `Ctrl+A` (again to take the enclosing construct) |
| Copy/cut/paste inside an equation | `Ctrl+C` / `Ctrl+X` / `Ctrl+V` — copies also leave latex on the clipboard |
| Open daily notes | `Ctrl+D` |
| Search the notebook | `Ctrl+F`, then click a result to jump to it |
| Undo / redo | `Ctrl+Z` / `Ctrl+Shift+Z` |
| Edit presentation frames | `Ctrl+Shift+P`, then drag on empty canvas to add one |
| Present | `F5` from the start, `Shift+F5` from the selected frame |
| While presenting | `→` / `←` (or `Space`) to step, `1`–`9` to jump, `m` for the minimap, `Esc` to end |
| Zoom | `Ctrl` + scroll wheel, or pinch / trackpad gesture |
| Pan | Middle-mouse drag, or hold `Space` and drag |
| Settings | Top-right hamburger (theme, autosave, equation popup, plotter, shortcuts) |

Keyboard shortcuts are rebindable from **Settings → Shortcuts**.

---

## File format (`.note`)

A `.note` file is a zip bundle containing a `notebook.json` manifest plus any
embedded media under `assets/`. The model is a straightforward dataclass tree:

- **Notebook** → `version`, metadata, `sections`
- **Section** → `uid`, `title`, timestamps, `pages`
- **Page** → layout, background, strokes, text boxes, media items,
  presentation `frames`, `presentation_minutes`
- **Stroke** → style (`color`, `base_width`, `tool`, `line_style`), optional
  recognised `shape`, and sampled `(x, y, pressure, timestamp)` points
- **TextBox** → position / size / rotation and HTML rich-text content (with any
  embedded equation models)
- **MediaItem** → `image` or `pdf`, geometry, and the bundled asset path
- **Frame** → a presentation stop: geometry, `title`, `reveal` mode, presenter
  `notes`, and a `duration` in minutes (`0` = share the leftover time)

Older notebooks are migrated automatically on load; missing optional fields are
defaulted safely. Autosaves are written to
`~/.local/share/penultimate/autosave/`.

---

## Project structure

```
src/
  main.py            App entry point
  cli_convert.py     Command-line notebook converter
  ui/                Main window, toolbar, sidebar, settings popup,
                     graph plotter, search panel, presentation panels
                     (presentation_*.py)
  core/              Canvas scene/view, tools, stroke rendering,
                     equation editor (math_*.py), notebook search,
                     async PDF pipeline, liquid-glass UI (island /
                     glass menus / glass slider / sliding pill),
                     undo command stack, presentation controller and
                     frame items, shortcuts, smooth scroll
  model/             Notebook / Section / Page / Stroke / Frame data models
  io/                .note read/write and autosave helpers
```

---

## Roadmap

- **Ink & editing** — visible autosave / recovery feedback.
- **Equations** — cases / piecewise constructs; insertion entry from the
  toolbar.
- **Presentation** — a presenter view for the notes each frame already stores;
  exporting a deck to PDF.
- **Productivity** — richer page metadata and templates; export / interop
  improvements.
- **Sync** — optional cloud backend and multi-device state (longer term).

---

## License

No license has been chosen yet — until one is added, all rights are reserved by
the author.
