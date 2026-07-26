# Penultimate

A fast, lightweight, **infinite-canvas note-taking app** for Linux desktops,
built with PyQt6. Penultimate focuses on smooth pen-and-paper-style inking, a
native interactive equation editor, and fully local `.note` files — no account,
no cloud, no telemetry.

> Status: actively developed (v0.7.0). Built and tested on Linux (X11 / XWayland).

---

## Highlights

- **Smooth freehand inking** — pen, highlighter and eraser with adaptive
  smoothing, pressure, and hold-to-snap shape recognition.
- **Native interactive equations** — type `\` in any text box for a
  MathQuill-style editor with `\command` autocomplete: fractions, roots,
  scripts, sums/integrals, matrices, accents, Greek. Select part of a formula
  and copy it out as latex. Vector drawn, so crisp at any zoom.
- **Graph plotter** — functions, polar and parametric curves, and
  (experimental) 3D surfaces, dropped straight onto the page.
- **Linked notes** — `[[wiki-links]]`, `#tags` and a connections row under every
  page title, all mapped as a force-directed graph (`Ctrl+G`). Links are stored
  by id, so renaming a page never breaks them.
- **Full-text search** — `Ctrl+F` across the whole notebook, jumping straight to
  the hit.
- **Presentation mode** — save views of a page as frames (`Ctrl+Shift+P`) and
  present them (`F5`): the view flies between them, a frame can *replay* itself
  at the speed it was written, and you can annotate mid-talk with a laser, pen
  or text. Minimap, presenter pacing bar, and a prompt to keep or drop your
  annotations at the end.
- **Rich text and media** — per-character formatting and spell-checking,
  markdown-style autoformatting, plus images and multi-page PDFs you can move,
  scale, rotate and copy text out of.
- **Daily notes** — an optional planning page (`Ctrl+D`) in a hidden section.
- **Made to sit still with** — light/dark/auto theming with a pickable accent,
  five page backgrounds, fluid zoom and pan, stylus side-button tools, undo
  history that survives page switches, rebindable shortcuts and autosave.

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
| Move around an equation | `Tab` / `Shift+Tab` between slots; arrow keys step in and out |
| Snap a shape | Draw it, then hold the pen still — drag to resize before lifting |
| Search the notebook | `Ctrl+F`, then click a result to jump to it |
| Notebook graph / daily notes | `Ctrl+G` / `Ctrl+D` |
| Edit presentation frames | `Ctrl+Shift+P`, then drag on empty canvas to add one |
| Present | `F5` from the start, `Shift+F5` from the selected frame |
| While presenting | `→` / `←` (or `Space`) to step, `1`–`9` to jump, `m` for the minimap, `Esc` to end |
| Zoom / pan | `Ctrl` + wheel or pinch; middle-mouse drag or hold `Space` |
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

## License

No license has been chosen yet — until one is added, all rights are reserved by
the author.
