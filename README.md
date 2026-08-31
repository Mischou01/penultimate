# Penultimate

A fast, lightweight, **infinite-canvas note-taking app** for Linux desktops,
built with PyQt6. Penultimate focuses on smooth pen-and-paper-style inking and is fully local.

> Status: actively developed (v0.13.0). Built and tested on Linux (X11 / XWayland).

**[Highlights](#highlights)** · **[Installation](#installation)** ·
[Troubleshooting](#troubleshooting) · [Running](#running) ·
[Usage at a glance](#usage-at-a-glance) · [File format](#file-format-note) ·
[Syncing](#syncing-between-devices) · [MCP](#notes-in-an-assistant-mcp) ·
[Project structure](#project-structure)

In a hurry: `git clone https://github.com/Mischou01/penultimate.git && cd
penultimate && ./install.sh`, then `source .venv/bin/activate && penultimate`.

---

## Highlights

- **Smooth freehand inking** — pen, highlighter and eraser with adaptive
  smoothing, pressure, and hold-to-snap shape recognition.
- **Native interactive equations** — type `\` in any text box for a
  MathQuill-style editor with `\command` autocomplete: fractions, roots,
  scripts, sums/integrals, matrices, accents, Greek. Select part of a formula
  and copy it out as latex. Vector drawn, so crisp at any zoom.
- **Graph plotter** — functions, polar and parametric curves, and
  (experimental) 3D surfaces, dropped straight onto the page. Pan with a drag or
  a two-finger scroll, zoom by pinching, and hover to trace a curve: maxima,
  minima, roots and intersections are marked, and the tracer snaps to them and
  reads out the coordinates and the slope.
- **Linked notes** — `[[wiki-links]]`, `#tags` and a connections row under every
  page title, all mapped as a force-directed graph (`Ctrl+G`). Links are stored
  by id, so renaming a page never breaks them.
- **Full-text search** — `Ctrl+F` across the whole notebook, jumping straight to
  the hit. It reads your handwriting as well as your typed text once the
  optional recogniser is switched on (see [below](#handwriting-search-optional)),
  in fifty languages and entirely on your machine.
- **Command palette** — `Ctrl+K` opens one field over the canvas that reaches
  everything you can *do*: every command by name, the notebook actions that
  live behind a menu, and every settings page — each with a glyph for the
  family it belongs to. Type what you mean rather than remembering where it
  is. (Pages are deliberately not in it; `Ctrl+F` and the sidebar find those.)
- **Split view** — `Ctrl+\` puts two pages side by side, or Ctrl+click a page
  in the sidebar (right-click → **Open Beside** does the same) to choose what
  lands in the other half. Both halves are real canvases you can write in; the
  one you last pressed in is the one the toolbar drives, and a hairline of
  accent along its top says which that is. A fixed-size sheet is fitted to the
  half it lands in, so you get two whole pages rather than the middle of each.
  Ink, text and pictures move between the halves: select them and drag across
  the seam, or copy in one and paste in the other.
- **Presentation mode** — save views of a page as frames (`Ctrl+Shift+P`) and
  present them (`F5`): the view flies between them, a frame can *replay* itself
  at the speed it was written, and you can annotate mid-talk with a laser, pen
  or text. Import a PDF and the panel offers to frame every page of it, so it
  can be presented as it stands; **Duplicate** reuses a frame's exact size for
  the next slide. Minimap of the whole deck, presenter pacing bar, and a prompt
  to keep or drop your annotations at the end.
- **Rich text and media** — per-character formatting and spell-checking,
  markdown-style autoformatting, plus images and multi-page PDFs you can move,
  scale, rotate and copy text out of. Drop a file straight onto the page from
  your file manager and it lands where you let go.
- **Publish to the web** — export a page, a section or the notebook as a small
  static site, or put it straight on GitHub Pages from *Settings ▸ Tools ▸
  Publish…*. A published page is layered rather than flattened: ink and
  pictures become one SVG and the text boxes sit over it as real HTML, so it
  can still be selected, searched and linked to.
- **Bring your old notes with you** — `Ctrl+K` → *Import notes from another
  app* reads Xournal++ notes, or a `.note` bundle from an older version, one
  file or a whole folder at a time. They arrive as new sections beside what is
  already in the notebook, never over it.
- **Daily notes** — an optional planning page (`Ctrl+D`) in a hidden section.
- **Out of the way by default** — the notebook sidebar starts collapsed behind
  a strip at the window edge; click it to bring the sections and pages in, and
  it stays however you leave it.
- **Made to sit still with** — light/dark/auto theming with a pickable accent,
  five page backgrounds, fluid zoom and pan, stylus side-button tools, undo
  history that survives page switches, rebindable shortcuts and autosave.
- **Nothing is lost quietly** — deleted pages and sections go to a Recently
  Deleted list, and every page keeps a restorable version history.
- **Yours on every device, without an account** — a notebook is a folder of
  small files, so hand it to Syncthing, Dropbox or Nextcloud and it syncs. Edits
  from elsewhere arrive without a restart, and a page changed in two places
  keeps both versions for you to choose between rather than losing one.
- **Experimental, and opt-in** — a voice assistant that dictates into the page
  and takes spoken commands (`Ctrl+Shift+A`), and the plotter's 3D surfaces.
  Both are switched off until you ask for them, under *Settings ▸ Tools ▸
  Experimental*.

---

## Installation

Penultimate targets **Python 3.12+**.

### Recommended: installer script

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
# ./install.sh --latest    # newest dependencies instead of the pinned set
```

Dependencies come from `requirements.lock` — the versions the app was last
actually run against, rather than whatever released this morning. `--latest`
resolves fresh versions instead, which is how you go looking for upgrades.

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

# 3. Install the pinned dependencies, then the app
pip install -r requirements.lock
pip install -e . --no-deps
```

That installs `PyQt6`, `pypdfium2` (PDF rendering), `matplotlib` + `numpy`
(graph plotter) and `sympy` (equation/math support) at their pinned versions.
`pip install -e .` on its own also works and resolves the newest of each — the
libraries it needs are declared in `pyproject.toml` either way.

### The voice assistant (optional)

Dictation needs two more packages — a speech recogniser and a microphone
binding — which are left out of the base install because they are a different
order of download from the six lean entries above. From the project folder,
with your virtual environment active:

```bash
pip install -e ".[voice]"
```

Then switch it on under *Settings ▸ Tools ▸ Experimental*. The first time you
open the orb (`Ctrl+Shift+A`) it asks before fetching the speech model, which
is a further ~670 MB and is what makes transcription work offline — nothing you
say ever leaves the machine. Without the packages the orb says so and offers
you the command above.

### Handwriting search (optional)

Ctrl+F searches typed text. Switching on *Settings ▸ Tools ▸ Experimental ▸
Handwriting search* lets it search your handwriting too. Three more packages:

```bash
pip install -e ".[ocr]"
```

The first time you switch it on, it asks before fetching a ~77 MB recogniser —
after that everything happens on your machine and nothing leaves it. Then it
reads through the notebook a page at a time, in the background, only while you
are not busy. A page of twenty lines takes about a second, so a 300-page
notebook is a few minutes of idle time rather than an afternoon. The Tools page
counts the pages off as it goes, and the work survives quitting: it picks up
where it stopped.

Once a page has been read, `Ctrl+F` finds the words in it and jumps to the line,
and `Ctrl+Shift+C` copies selected handwriting to the clipboard as text.

Two things worth knowing. **Your ink is never touched** — what the recogniser
reads goes into `.index/` beside `.trash/` and `.history/`, and nothing is
written back onto the page. And it is a small model reading handwriting, so it
will get words wrong; searching your ink allows for that — a query still finds
a line the recogniser spelt a letter or two off, and the result says so. That
is why the feature is search rather than transcription. It reads fifty
languages, so a page in French or German is as findable as one in English.
Because the index lives in the notebook
folder, it syncs with it: read a notebook on one machine and every other one
can search the handwriting without repeating the work.

### Updating

Penultimate looks for a new version once a day, in the background. When one is
waiting, a dot appears on the ☰ button and **Settings › About** shows what it
would bring, with a single **Update and restart** button. Nothing is ever
installed without being asked for, and the daily check can be switched off on
that same page.

The app never rewrites its own files while running — it saves, quits, updates,
and reopens itself — so an update always applies to a copy that is not in use.

It runs from the checkout you installed it into, so the same job is one command
in a terminal — fetch, fast-forward, and reinstall in case the dependencies
moved:

```bash
penultimate update           # asks before changing anything
penultimate update --check   # just report whether there is anything new
penultimate update --yes     # no prompt
penultimate version          # what you are running now
```

It refuses to touch a checkout with uncommitted changes, and tells you what to
do instead if the copy did not come from git.

### Troubleshooting

Almost everything that goes wrong on a first run is one of five things.

**`penultimate: command not found`** — the virtual environment is not active.
`source .venv/bin/activate` from the project folder, then try again. From a
source checkout `python -m src.main` works without installing anything.

**`Could not load the Qt platform plugin "xcb"`** — Qt's own system libraries
are missing. `install.sh` installs them for you; if you installed by hand:

```bash
sudo apt install libgl1 libglib2.0-0 libegl1 libxkbcommon-x11-0 \
                 libxcb-cursor0 libdbus-1-3      # Debian / Ubuntu / Mint
sudo dnf install qt6-qtbase-gui libxkbcommon-x11 glib2 gtk3   # Fedora / RHEL
sudo pacman -S --needed qt6-base libxkbcommon glib2 gtk3      # Arch / Manjaro
```

`libxcb-cursor0` is the one to check first on Debian and Ubuntu: Qt 6.5 and
newer need it, and it is not pulled in by anything else. Adding `QT_DEBUG_PLUGINS=1`
to the launch names the exact library that could not be found.

**The window comes up blank or black.** Penultimate asks for the **xcb**
(X11 / XWayland) plugin on a Wayland session, because that is what gives the
most reliable stylus and tablet behaviour — pressure, side buttons, and a
cursor that is the tool you picked. A Qt update has regressed that to an
all-black window before now. If it happens, take the other door:

```bash
PENULTIMATE_QT_PLATFORM=wayland penultimate
```

That variable overrides the choice in either direction, so it is also how you
force xcb if your session ends up somewhere else.

**The stylus draws in the wrong place, or ignores pressure.** Same cause, other
way round: something has put the app on the Wayland plugin. Check with
`PENULTIMATE_QT_PLATFORM=xcb penultimate`. If the pen works but its side
buttons do nothing, map them under *Settings ▸ Pen & Stylus* — some tablets
report a barrel press as an eraser rather than a button, and the mapping there
covers both.

**Python is too old.** Penultimate needs **3.12+**. `python3 --version` tells
you; on a distro that ships something older, install a newer interpreter and
point the virtual environment at it (`python3.12 -m venv .venv`).

#### When something is wrong with the app rather than the install

A handful of environment variables turn parts of the rendering pipeline off, so
a visual fault can be narrowed down without a rebuild:

| Variable | Effect |
| --- | --- |
| `PENULTIMATE_RENDER_BUFFER=0` | Render every frame live instead of blitting a cached one — try this first for stale or torn pixels |
| `PENULTIMATE_PAN_COALESCE=0` | One scroll write per event instead of one per display frame |
| `PENULTIMATE_PAINT_STATS=1` | Print a paint-timing summary line to stdout once a second |
| `PENULTIMATE_WORKSPACE` | The folder `penultimate-mcp` serves, when it is not the last one you opened |

Your settings live in `~/.config/Penultimate/NoteTaking.conf` — deleting it
resets the app to a first run without touching a single note, since notes are
only ever in the workspace folder you chose. Inside that folder, `.trash/`
holds what you deleted, `.history/` the version snapshots, and `.index/` the
handwriting index; all three can be removed if you want the space back, at the
cost of what they hold.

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
| Set the text size | Chevron on the **Text** tool — six sizes, or **Custom size…** to type one |
| Change the page's paper | Paper dropdown on the toolbar, next to the background one |
| Fullscreen | `F11`; the strip on the screen edge (or `F9`) brings the notebook sidebar back |
| Start an equation | Select the **Text** tool, click to place a box, type `\` |
| Accept a `\command` | `Tab` / `Enter` (navigate the popup with `↑` / `↓`, dismiss with `Esc`) |
| Move around an equation | `Tab` / `Shift+Tab` between slots; arrow keys step in and out |
| Snap a shape | Draw it, then hold the pen still — drag to resize before lifting |
| Search the notebook | `Ctrl+F`, then click a result to jump to it |
| Run anything by name | `Ctrl+K`, then type — commands, actions, settings |
| Two pages side by side | `Ctrl+\`, or Ctrl+click a page in the sidebar (right-click → **Open Beside**) |
| Move ink to the other half | Select it, then drag it across the seam — or copy there and paste here |
| Add a picture or a PDF | Drag the file onto the page, or the Image / PDF buttons on the toolbar |
| Notebook graph / daily notes | `Ctrl+G` / `Ctrl+D` |
| Edit presentation frames | `Ctrl+Shift+P`, then drag on empty canvas to add one (or **Frame each page** on an imported PDF) |
| Present | `F5` from the start, `Shift+F5` from the selected frame |
| While presenting | `→` / `←` (or `Space`) to step, `1`–`9` to jump, `m` for the minimap, `Esc` to end |
| Zoom / pan | `Ctrl` + wheel or pinch; middle-mouse drag or hold `Space` |
| Notebook actions | Top-right hamburger — New, Open, Save, Save As, Export, Export Copy, Print |
| Import other notes | `Ctrl+K` → **Import notes from another app** — Xournal++ or `.note`, a file or a folder |
| Settings | Hamburger → **Settings…** — a category rail: Appearance, Page, Pen & Stylus, Canvas, Behaviour, Tools, Saving, Help |

Keyboard shortcuts are rebindable from **Settings ▸ Help ▸ Customize
Shortcuts…**, or straight from the hamburger. A shortcut belonging to a feature
you have switched off is greyed out there, with the switch to flip in its
tooltip.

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
defaulted safely. Autosave writes the current page straight into the workspace
folder, atomically (temp file + replace), so an interrupted save cannot leave a
half-written page behind — and only when something actually moved, so leaving
the app open costs no disk writes at all. How often it runs is a slider in
**Settings → Saving → Autosave & History…**; *Off* saves only when you ask
(Ctrl+S).

Deleted pages and sections are not unlinked — they move to `.trash/` inside the
workspace, listed under **Recently Deleted** at the bottom of the sidebar, and
are removed after 30 days.

Version history covers the other half: editing a page and saving over it.
Snapshots are taken when a notebook opens, at most every 15 minutes while you
are working, before bulk deletes and on quit — never per autosave. They live in
`.history/` as zlib-compressed, content-addressed page bodies, so an unchanged
page costs nothing and a day's editing costs a few hundred KB. Right-click a
page → **Page History…** to see its stored versions with thumbnails and restore
one; the current state is snapshotted first, so a restore is itself undoable.
Interval, retention (7 days by default), disk budget and whether history lives
outside the notebook folder are all in **Settings → Saving → Autosave &
History…**, alongside the autosave interval. **Settings → Notebook → Export
Copy** zips the whole workspace.

### Printing and export

**Ctrl+Alt+P** asks whether you mean this page, this section or the notebook,
then opens the print window (Ctrl+P was already the graph plotter; every
shortcut is rebindable under **Settings → Help**). It previews the sheet as
the printer will lay it out — printer, copies, page range, paper, orientation,
margins, two-sided and greyscale all redraw it — and paper rarely matches a note
page's proportions, so **Fit** scales each page to the sheet while **Actual
size** prints it as large as it was drawn. Set **Margins → None** and an A4 page
comes out A4. **Title** decides whether the page's heading and its tag/link row
are printed at all; a form going to someone else usually wants them hidden, and
the choice carries over to the file exports below. Hiding the title also gives
back the space it took, so the printed sheets start at the first thing actually
on the page rather than a title's height below it.

A note page is not always one piece of paper: sheets stacked with the `+` under
a fixed page, pages that just keep growing downward, and an inserted PDF are all
more. **Sheets → Separate** gives each of those its own paper — a stack comes
out as its sheets, an endless page is cut into bands of its own format, and a
page holding a PDF is cut between its cards so each of its pages gets a sheet —
while **Together** shrinks the whole page onto one. The arrows under the preview
walk through every sheet that will come out, and `+`/`−` (or the scroll wheel,
or a double-click) magnify one to check the ink before spending any; a magnified
sheet is re-rendered rather than blown up, and can be dragged around.

The printer list is whatever CUPS knows about, so a machine with none set up
offers only **Save as PDF**, which writes the file instead of sending it
anywhere; *Look for printers again* at the bottom of the list picks up one that
was switched on after the app started.

**Settings → Notebook → Export…** (Ctrl+E) writes PDF,
PNG, SVG or a web page; the format is the save dialog's file-type list, so
naming the file and choosing the format are one step. PNG renders at 2x so ink
stays crisp when it is zoomed or dropped into a document, and since neither
image format has pages, exporting several writes numbered files beside the name
you picked. Right-click a page or section in the sidebar to export or print
just that one.

**Web page** is a folder rather than a file, so the name you pick names the
folder and `index.html` inside it is the thing to open. Ink becomes vector
graphics, typed words stay real text you can select and search, equations come
along as their own small images, and pictures and PDF pages are written beside
the pages as ordinary image files. Pages keep their sections, so anything
longer than a single page gets a contents page in front of it.

### Publishing to the web

**Settings → Tools → Publish…** puts pages on the internet as that same small
site, hosted on GitHub Pages. It asks whether you mean this page, this section
or the notebook — the whole notebook asks twice, because it is the one that can
publish something you had forgotten was in there.

**A published site can be read by anyone with the address.** GitHub Pages has
no password, and the **Private repository** switch beside the button only keeps
the *files* the site is built from out of public view — never the site itself.
It is worth knowing that turning Pages on for a private repository needs a paid
plan at all. **Preview…** builds the site and opens it in your browser without
publishing anything, which is the way to see exactly what would become public.

Publishing needs the [GitHub CLI](https://cli.github.com); run `gh auth login`
once and the app borrows that login. It never stores a token of its own. Each
publish replaces the site rather than adding to it, so a page you delete stops
being served, and the repository stays the size of one site no matter how many
times you publish. **Take it down** stops the site answering — the branch
holding the built copy goes with it, which is what GitHub needs before it will
switch a site off. Your notebook is untouched; publishing puts the site back.

If your browser breaks lines differently from the app, **Typed words → Part of
the picture** paints the words into the graphics instead. The page is then
pixel-exact and no longer selectable; everything else about the site is
identical.

---

## Syncing between devices

There is no account and no server. A workspace is a folder of small files — one
per page — which is exactly the shape a file-syncing tool is good at, so put the
workspace folder in Syncthing, Dropbox, Nextcloud or iCloud Drive and it works.
Sync the **workspace folder**, not a `.note` file: the folder is the live
notebook, while `.note` is an export, and a single zip would conflict on every
save.

```
penultimate_workspace/          ← this is the folder to share
├── workspace.json              notebook title and section order
├── Maths/  Physics/  Daily/    one folder per section, <uid>.page inside
├── assets/                     images and PDFs, named by content hash
├── .history/                   version snapshots
├── .index/                     recognised handwriting, if switched on
└── .trash/                     deleted pages, kept 30 days
```

Most of the bytes are `assets/`, which makes the *first* sync slow and the rest
cheap. Assets and history snapshots are named by their content, so those can
never conflict no matter how many devices write them. If you would rather not
carry version history across at all, **Settings → Saving → Autosave & History…**
can keep `.history/` outside the notebook folder.

### Setting it up

1. Share the workspace folder from the device that already has your notes.
2. **Let the first sync finish** before opening the app on the second device.
3. Open the app there and point it at the synced folder when it asks where to
   store your notebooks. The path is remembered from then on.

Step 2 is the one that bites, because the folder picker accepts a folder only
if it already contains `workspace.json` or is completely empty. Aim it at one
that is still filling up and you get *Invalid Workspace*, and on first run the
app falls back to making a notebook at `~/Documents/penultimate_workspace`
instead — your notes end up somewhere other than the folder you chose. Aim it
at an empty folder because the sync has not started yet and it is worse: the
app creates a new, empty notebook there, which then collides with your real
notes when they arrive behind it.

With Syncthing, two settings are worth changing on that folder. Turn on **Watch
for Changes**, or edits wait for the next scan instead of arriving in seconds.
And add one ignore pattern:

```
(?d).*.tmp
```

Saves are written to a temporary file and renamed over the real one, so a page
can never be left half-written. Those temp files live and die in the same
folder, and without that pattern they get synced as though they were real.

### When two devices edit the same page

Nothing is overwritten to make syncing work. A page you are not currently
drawing on updates itself as the other device's version lands, and pages that
appear or disappear show up in the sidebar on their own — no restart.

If the same page changed in both places, **yours stays where it is** and the
other version is kept beside it rather than thrown away for arriving second.
It then turns up in that page's history (right-click the page → **Page
History…**), directly under the live page and with the same thumbnail, so you
can look at both before deciding: **Keep this** replaces the page with the copy,
and the small **✕** throws the copy away. Keeping is safe — the page you had is
snapshotted first, so it is still in the history afterwards. Discarding is the
one that is final, which is why it is the small button and asks first.

It is not one of your old versions, and the list does not let it look like one:
it sits under a **From another device** heading, above the **Earlier versions on
this device** that make up the rest, wears the accent colour, and is dated
*Arrived* rather than with a plain time of day.

**Copies From Elsewhere** appears at the foot of the sidebar whenever any are
waiting and takes you to the one that has been waiting longest. Conflict files
that Syncthing, Dropbox and Nextcloud make on their own are recognised too, so
those show up in the same place instead of sitting unnoticed in the folder.

One thing to know: a page is never merged. You keep one version or the other,
never a blend of both.

Titles and ordering are the exception, and they *are* merged, because they
have to be — there is no sensible way to ask you which copy of a section title
you meant. Rename a section on one device while the other reorders it, and both
changes survive; the same goes for reordering pages, hiding a section, and the
notebook's own name. It is done one field at a time, and the rule is that a
field you changed here is yours while one you did not is taken from whatever
arrives — so nothing needs to happen in a particular order, and neither device
has to have been running.

---

## Notes in an assistant (MCP)

The workspace folder can be handed to any assistant that speaks MCP — Claude
Code, Claude Desktop, Cursor, Zed, or your own — so it can look things up in
your notes and write into them. It is a separate little program that talks over
stdin/stdout; the app does not have to be running, and there is no account, no
server and nothing leaving the machine on its own.

**Settings → Assistants** is the switch. Until *Allow access* is on the server
refuses every request with a sentence saying where to turn it on, so nothing
can reach your notes because a config file somewhere still mentions it. The
same page carries a **Read-only** switch, says which notebook would be served,
and does the setup for you: **Add to Claude Code**, **Copy command**, **Copy
config**.

```bash
pip install 'mcp>=1.9'        # or: pip install -e '.[mcp]'
penultimate-mcp               # serves the workspace the app last opened
penultimate-mcp --workspace ~/Documents/penultimate_workspace
```

To do it by hand instead — for Claude Code:

```bash
claude mcp add penultimate -- penultimate-mcp
```

or, in a client that keeps its servers in a JSON file:

```json
{
  "mcpServers": {
    "penultimate": { "command": "penultimate-mcp" }
  }
}
```

That is what **Copy config** puts on your clipboard, with the full path to the
command filled in. Left like that it serves whichever notebook the app last had
open, which is usually what you want; add
`"env": { "PENULTIMATE_WORKSPACE": "/home/you/notes" }` to pin it to one. What
it can do:

| Tool | |
|---|---|
| `list_sections`, `list_pages`, `recent_pages` | what is in the notebook |
| `read_page` | a page's text, tags, links, and what else is on it |
| `search_notes` | full-text search, with a snippet per hit |
| `create_page`, `create_section` | make somewhere new to write |
| `append_to_page` | add paragraphs to the end of a page |
| `rename_page` | retitle a page |
| `link_page`, `unlink_page` | wire a page to another page or a section |
| `tag_page`, `untag_page` | put `#tags` on a page and take them off |
| `backlinks` | which pages point *here* — the chip row cannot show that |
| `tagged_pages` | every page carrying a tag |

The linking tools write the same connections row you add chips to by hand under
a page title, so an assistant asked to tidy up a term's notes can file and
cross-reference them and the result is a graph you can walk in `Ctrl+G`. Links
are one-way and stored by id, exactly as the app stores them.

Nothing there deletes, moves, or draws a page — the write surface is
deliberately additive, since a notebook is the one thing here you cannot
re-derive. Connections are the one exception, and can come off as well as go
on: they are an index over your notes rather than notes, one click restores any
of them, and a linker that cannot correct itself only makes a mess. Only typed
text is readable: handwriting is counted, never transcribed.

Writes go through the same code the app saves with, so one arrives exactly like
an edit from another device: if the app is open it picks the page up by itself.
You need not stop typing for it, either — a note landing in the very page you
are working on is merged into what you have written rather than parked as a
conflict copy, because an assistant only ever adds text and never touches the
words you are in the middle of. If something else about the page has moved
underneath as well — a stroke drawn on another device — the conflict copy
described above still stands in, since that is no longer a change anything here
can safely take on your behalf.

What arrives is marked while you look at it: a slim bar in the margin beside
the new lines, the way a shared document marks a change. Nothing flashes, and
nothing moves under your eyes. There is no timer on the bar either — it stays
as long as it takes you to notice it, and goes when you next edit that page.
**Settings → Assistants** also says whether one is connected right now, and
when the notebook was last used — which outlives any one connection, since
clients restart their servers freely and that says nothing about your notes.

Nothing it writes is anonymous. Every edit is snapshotted on both sides, so
**Page History…** on that page shows the version it left — tinted, and labelled
*From an assistant* — with the state it replaced sitting right underneath,
one **Restore** away. That happens whatever your history interval is set to,
for the same reason the app snapshots before a bulk delete: this is a change
you did not make.

On a machine with no app to switch anything on — a server, a container —
`PENULTIMATE_MCP_ALLOW=1` stands in for the switch.

---

## Project structure

```
src/
  main.py            App entry point
  cli_convert.py     Command-line notebook converter
  mcp_server.py      MCP server over a workspace folder (see above)
  ui/                Main window, toolbar, sidebar, settings menu + window,
                     command palette, split-view panes, graph plotter,
                     search panel, voice orb, presentation panels
                     (presentation_*.py)
  core/              Canvas scene/view, tools, stroke rendering,
                     equation editor (math_*.py), notebook search,
                     handwriting recognition, async PDF pipeline,
                     liquid-glass UI (island / glass menus / glass slider /
                     sliding pill), undo command stack, presentation
                     controller and frame items, shortcuts, smooth scroll
  model/             Notebook / Section / Page / Stroke / Frame data models
  io/                Workspace read/write, importers, trash store,
                     version-history snapshots, sync merge, handwriting
                     index, web publishing
```

---

## License

No license has been chosen yet — until one is added, all rights are reserved by
the author.
