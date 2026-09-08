# Penultimate

A fast, local **infinite-canvas note-taking app** for Linux desktops, built with
PySide6. Pen-and-paper inking, real text and equations on the same page, and a
notebook that is nothing but a folder of small files on your own disk.

> v0.13.0 · actively developed · Linux, X11 / XWayland

**[Highlights](#highlights)** · [Supported systems](#supported-systems) ·
[Installation](#installation) · [Troubleshooting](#troubleshooting) ·
[Usage](#usage-at-a-glance) · [Your notes on disk](#your-notes-on-disk) ·
[Syncing](#syncing-between-devices) · [Assistants](#notes-in-an-assistant-mcp)

```bash
git clone https://github.com/Mischou01/penultimate.git && cd penultimate
./install.sh && source .venv/bin/activate && penultimate
```

---

## Highlights

- **Inking** — pen, highlighter and eraser with pressure, adaptive smoothing,
  and hold-the-pen-still shape snapping.
- **Equations** — type `\` in any text box for a MathQuill-style editor with
  `\command` autocomplete.
- **Graph plotter** — functions, polar and parametric curves (3D surfaces are
  experimental). Trace a curve and it snaps to maxima, minima, roots and
  intersections, reading out coordinates and slope.
- **Linked notes** — `[[wiki-links]]`, `#tags` and a connections row under every
  page title, all mapped as a graph (`Ctrl+G`).
- **Search that reads handwriting** — `Ctrl+F` across the notebook; with the
  optional recogniser switched on it finds handwriting too.
- **Command palette** — `Ctrl+K` reaches every command, notebook action and
  settings page by name.
- **Split view** — `Ctrl+\` puts two pages side by side, both live; drag a
  selection across the seam to move it.
- **Presentation mode** — save views of a page as frames and fly between them
  (`F5`), annotate mid-talk, or replay a frame at the speed it was written.
- **Rich text and media** — per-character formatting, spell-checking, markdown
  autoformat, and images or multi-page PDFs dropped straight onto the page.
- **Publish to the web** — a page, a section or the notebook as a small static
  site, on GitHub Pages in a click. Ink becomes SVG and the text stays real
  text, so it can still be selected and searched.
- **Import** — Xournal++ notes and older `.note` bundles arrive as new sections
  beside what is already there, never over it.
- **Nothing is lost quietly** — Recently Deleted, a version history per page,
  and an autosave that cannot leave a half-written file.
- **Sync** — hand the folder to Syncthing, Dropbox or
  Nextcloud; a page edited in two places keeps both versions.
- **Experimental, and opt-in** — a voice assistant that dictates into the page
  and takes spoken commands, and the plotter's 3D surfaces.

---

## Supported systems

Linux desktop, Python **3.12+**, x86-64 or arm64. `install.sh` knows the Qt
runtime packages for three distro families, and stops rather than guess on
anything else — derivatives are matched by `ID_LIKE`, so Pop!\_OS installs as
Debian and EndeavourOS as Arch.

| Platform | Notes |
| --- | --- |
| Fedora / RHEL / CentOS / Rocky / Alma | `dnf` — developed and used daily on Fedora |
| Debian / Ubuntu / Mint | `apt` |
| Arch / Manjaro / EndeavourOS | `pacman` |
| Other Linux | Install by hand: Qt 6 base and GUI libraries, GLib, libxkbcommon-x11, GTK 3, then the virtualenv steps below. The exact package names per family are in `install.sh` |
| X11 / XWayland | What the app asks for, and where the stylus behaves best |
| Wayland (native) | `PENULTIMATE_QT_PLATFORM=wayland` — usable, weaker pen support |
| macOS / Windows | Not supported. Nothing here is deliberately Linux-only, but neither is tested |

---

## Installation

```bash
git clone https://github.com/Mischou01/penultimate.git
cd penultimate
./install.sh          # detects distro, session and tablet; confirms every step
source .venv/bin/activate
penultimate           # or: python -m src.main, straight from the checkout
```

`--dry-run` prints what it would do and changes nothing, `--yes` answers the
prompts, and `--latest` resolves fresh dependency versions instead of the pinned
set in `requirements.lock` — the versions the app was last actually run against.

By hand instead: a virtualenv, `pip install -r requirements.lock`, then
`pip install -e . --no-deps`. That is PySide6, pypdfium2, matplotlib, numpy and
sympy; `pip install -e .` on its own resolves the newest of each.

**Optional extras.** Each is switched on afterwards under *Settings ▸ Tools*,
and each asks before it fetches its model. Both models run on your machine —
nothing you say or write is sent anywhere.

- `pip install -e ".[voice]"` — dictation and spoken commands (~670 MB model)
- `pip install -e ".[ocr]"` — handwriting search (~77 MB model, then it reads
  the notebook in the background while you are idle, picking up where it left
  off across restarts). The index lives in the notebook folder, so it syncs with
  it and no other machine repeats the work.
- `pip install -e ".[mcp]"` — the assistant server, [below](#notes-in-an-assistant-mcp)

### Updating

Penultimate looks for a new version once a day in the background and offers it
under **Settings › About**, with what it would bring; nothing installs without
being asked, and the check can be switched off there. The app never rewrites its
own files while running — it saves, quits, updates and reopens.

The same job from a terminal is `penultimate update` (`--check` to only report,
`--yes` to skip the prompt, `penultimate version` for what you have). It refuses
a checkout with uncommitted changes.

### Troubleshooting

**`penultimate: command not found`** — the virtualenv is not active. `source
.venv/bin/activate` from the project folder.

**`Could not load the Qt platform plugin "xcb"`** — Qt's own system libraries
are missing. `./install.sh` installs them, and `--dry-run` prints the exact
package command first. On Debian and Ubuntu, check `libxcb-cursor0` first: Qt
6.5 and newer need it and nothing else pulls it in. `QT_DEBUG_PLUGINS=1` names
the library that could not be found.

**A blank or black window.** The app asks for the **xcb** plugin even on a
Wayland session, because that is what gives reliable pressure, side buttons and
tool cursors. A Qt update has regressed that to an all-black window before now;
take the other door with `PENULTIMATE_QT_PLATFORM=wayland penultimate`.

**The stylus draws in the wrong place, or ignores pressure.** The same thing the
other way round — something has put the app on the Wayland plugin, so force
`PENULTIMATE_QT_PLATFORM=xcb`. If the pen works but its side buttons do nothing,
map them under *Settings ▸ Pen & Stylus*; some tablets report a barrel press as
an eraser rather than a button.

**Python is too old.** 3.12+ is required — point the virtualenv at a newer
interpreter, `python3.12 -m venv .venv`.

Settings live in `~/.config/Penultimate/NoteTaking.conf`, and deleting that file
resets the app to a first run without touching a single note. For a visual
fault, `PENULTIMATE_RENDER_BUFFER=0` renders every frame live instead of
blitting a cached one — try that first — and `PENULTIMATE_PAINT_STATS=1` prints
a paint-timing line once a second.

---

## Usage at a glance

| Action | How |
| --- | --- |
| Switch tools | Toolbar — Pen, Highlighter, Eraser, Select, Text, Image, PDF |
| Text size, paper, background | The chevrons and dropdowns beside those tools |
| Start an equation | Text tool, click to place a box, type `\` |
| Snap a shape | Draw it, then hold the pen still — drag to resize before lifting |
| Search the notebook | `Ctrl+F`, then click a result to jump to it |
| Run anything by name | `Ctrl+K` — commands, notebook actions, settings |
| Two pages side by side | `Ctrl+\`, or Ctrl+click a page in the sidebar |
| Add a picture or a PDF | Drag the file onto the page |
| Graph / daily note | `Ctrl+G` / `Ctrl+D` |
| Presentation frames | `Ctrl+Shift+P` to edit them, `F5` to present |
| Zoom / pan | `Ctrl` + wheel or pinch; middle-drag or hold `Space` |
| Fullscreen | `F11`; `F9` or the screen-edge strip brings the sidebar back |
| Print / export | `Ctrl+Alt+P` / `Ctrl+E` |
| Notebook actions and settings | Top-right hamburger |

Every shortcut is rebindable under **Settings ▸ Help ▸ Customize Shortcuts…**.
One belonging to a feature you have switched off is greyed out there, with the
switch to flip named in its tooltip.

---

## Your notes on disk

A workspace is a folder of small files, one per page, and it is the live
notebook:

```
penultimate_workspace/
├── workspace.json     notebook title and section order
├── Maths/ Physics/    one folder per section, <uid>.page inside
├── assets/            images and PDFs, named by content hash
├── .history/          version snapshots
├── .index/            recognised handwriting, if switched on
└── .trash/            deleted pages, kept 30 days
```

A page holds strokes (sampled points with pressure and timing), text boxes (HTML
rich text, equation models included), media items and presentation frames. A
`.note` file is the *export* of all that — one zip with a `notebook.json`
manifest and its `assets/` inside. Older notebooks are migrated on load.

Autosave writes the current page straight into the folder, atomically, and only
when something actually moved, so leaving the app open costs no disk writes at
all. Deleted pages and sections move to `.trash/` and are listed under **Recently
Deleted** at the foot of the sidebar. Alongside that, every page keeps a version
history: snapshots on open, at most every fifteen minutes while you work, before
bulk deletes and on quit — never per autosave. Right-click a page → **Page
History…** for the stored versions with thumbnails; restoring one snapshots the
current state first, so the restore is itself undoable. Intervals, retention,
disk budget and whether history lives outside the notebook folder are all under
**Settings → Saving → Autosave & History…**.

### Printing, export and publishing

**Ctrl+Alt+P** asks whether you mean this page, this section or the notebook,
then previews the sheet as the printer will lay it out. A note page is not
always one piece of paper — sheets stacked with the `+`, a page that just keeps
growing downward, an inserted PDF — so **Sheets → Separate** gives each of those
its own paper while **Together** shrinks the whole page onto one. **Fit** scales
a page to the sheet, **Actual size** prints it as large as it was drawn, and
**Title** decides whether the page heading and its chip row are printed at all.
With no printer set up you still get **Save as PDF**.

**Ctrl+E** exports PDF, PNG, SVG or a web page, the format being the save
dialog's file-type list. A web page is a folder with `index.html` in it: ink
becomes one SVG and the text boxes sit over it as real HTML, so the words stay
selectable and searchable. Right-click a page or section to export just that one.

**Settings → Tools → Publish…** puts that same site on GitHub Pages. It needs
the [GitHub CLI](https://cli.github.com) — run `gh auth login` once and the app
borrows that login, storing no token of its own. **A published site can be read
by anyone with the address**: the *Private repository* switch keeps the files
the site is built from out of view, never the site itself. **Preview…** builds
it and opens it locally so you can see exactly what would become public, and
**Take it down** stops it serving without touching your notebook.

---

## Syncing between devices

There is no account and no server. Put the workspace **folder** — not a `.note`
file, which is an export and would conflict on every save — in Syncthing,
Dropbox, Nextcloud or iCloud Drive, and it syncs. Assets and history snapshots
are named by their content, so those can never conflict however many devices
write them.

Two things to get right when adding a second device:

1. **Let the first sync finish before opening the app there.** The folder picker
   accepts a folder only if it holds a `workspace.json` or is completely empty.
   Aim it at one still filling up and you get *Invalid Workspace*; aim it at an
   empty one and the app makes a second, empty notebook that then collides with
   your real notes as they land behind it.
2. **On Syncthing**, turn on *Watch for Changes* — otherwise edits wait for the
   next scan — and add the ignore pattern `(?d).*.tmp`. Saves are written to a
   temporary file and renamed over the real one; without that pattern those get
   synced as though they were notes.

Nothing is overwritten to make any of this work. A page you are not drawing on
updates itself as the other device's version lands, and pages that appear or
disappear show up in the sidebar with no restart. If the same page changed in
both places, **yours stays where it is** and the other version is kept beside
it: it turns up in that page's history under a **From another device** heading,
with the same thumbnail, so you can look at both before deciding. **Keep this**
replaces the page — snapshotting yours first, so it is still there afterwards —
and the small **✕** throws the copy away. Conflict files that Syncthing, Dropbox
and Nextcloud make on their own are recognised too, and **Copies From Elsewhere**
at the foot of the sidebar takes you to whichever has been waiting longest.

A page is never merged: you keep one version or the other. Titles and ordering
are the exception and *are* merged, field by field, because there is no sensible
way to ask which copy of a section title you meant.

---

## Notes in an assistant (MCP)

The workspace can be handed to any assistant that speaks MCP — Claude Code,
Claude Desktop, Cursor, Zed, your own. It is a separate little program talking
over stdin/stdout: the app need not be running, and nothing leaves the machine.

**Settings → Assistants** is the switch. Until *Allow access* is on, the server
refuses every request with a sentence saying where to turn it on, so nothing can
reach your notes because a config file somewhere still mentions it. That page
also carries a **Read-only** switch, names the notebook that would be served,
says whether an assistant is connected right now, and does the setup for you:
**Add to Claude Code**, **Copy command**, **Copy config**. By hand it is
`pip install -e '.[mcp]'` and then `claude mcp add penultimate -- penultimate-mcp`.

| Tool | |
|---|---|
| `list_sections`, `list_pages`, `recent_pages` | what is in the notebook |
| `read_page`, `search_notes` | a page's text; full-text search with a snippet per hit |
| `create_page`, `create_section`, `append_to_page`, `rename_page` | somewhere to write, and writing |
| `edit_text_box` | change words already written, a quoted run at a time |
| `link_page`, `unlink_page`, `tag_page`, `untag_page` | the connections row under a page title |
| `backlinks`, `tagged_pages` | what points *here*, and what carries a tag |

Nothing there deletes a page or a section, moves anything, or draws — a
notebook is the one thing here you cannot re-derive. Typed text can be changed
as well as added, since a note an assistant cannot correct is one it has to
write twice, but only a run of words quoted back exactly, in one place on the
page, and never over an equation. What the edit does not cover is left as it
was, so a fix inside a heading stays a heading. Only typed text is readable;
handwriting is counted, never transcribed.

Writes go through the same code the app saves with, so one lands exactly like an
edit from another device and an open app picks it up by itself. You need not
stop typing for it either: a note arriving in the page you are working on is
merged into what you have written rather than parked as a conflict copy. What
arrives is marked by a slim bar in the margin beside the new lines — nothing
flashes, nothing moves under your eyes — and it stays until you next edit that
page. Every assistant edit is snapshotted on both sides, so **Page History…**
shows the version it left, labelled *From an assistant*, with the state it
replaced one **Restore** away.

On a machine with no app to switch anything on — a server, a container —
`PENULTIMATE_MCP_ALLOW=1` stands in for the switch.

---

## Project structure

```
src/
  main.py            App entry point
  cli_convert.py     Command-line notebook converter (penultimate-convert)
  mcp_server.py      MCP server over a workspace folder
  ui/                Main window, toolbar, sidebar, settings, command palette,
                     split panes, graph plotter, search, voice orb, presentation
  core/              Canvas scene and view, tools, stroke rendering, equation
                     editor (math_*.py), search, handwriting recognition, PDF
                     pipeline, liquid-glass UI, undo stack, shortcuts
  model/             Notebook / Section / Page / Stroke / Frame data models
  io/                Workspace read and write, importers, trash, version
                     history, sync merge, handwriting index, web publishing
```

---

## License

Penultimate is free software under the **GNU General Public License, version 3
or later**. Use it, read it, change it, pass it on — the one condition is that
anything you pass on stays under the same licence, with its source. The full
text is in [LICENSE](LICENSE).

What travels with it:

- **Qt, via PySide6** — LGPL v3. It is the reason this app can pick its own
  licence rather than inherit one, and the reason it can be built for Android.
- **Penultimate Emoji** (`src/assets/PenultimateEmoji.ttf`) — Noto Color Emoji
  under the SIL Open Font License 1.1, redistributed with only its family name
  changed, which is what that licence asks of a modified copy. Its terms are in
  `src/assets/PenultimateEmoji.LICENSE.txt`.

The speech and handwriting models are downloaded when you switch those features
on, not shipped here, and carry their own terms.
