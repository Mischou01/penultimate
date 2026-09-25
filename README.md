# Penultimate

A fast, local **infinite-canvas note-taking app** for Linux desktops, built with
PySide6. Pen-and-paper inking, real text and equations on the same page, and a
notebook that is nothing but a folder of small files on your own disk.

> v0.14.0 · actively developed · Linux, X11 / XWayland

```bash
git clone https://github.com/Mischou01/penultimate.git && cd penultimate
./install.sh && source .venv/bin/activate && penultimate
```

---

## Highlights

- **Inking** — pen, highlighter and eraser with pressure, adaptive smoothing, and
  hold-the-pen-still shape snapping.
- **Equations** — type `\` in any text box for a MathQuill-style editor with
  `\command` autocomplete.
- **Graph plotter** — functions, polar and parametric curves; trace one and it snaps
  to maxima, minima, roots and intersections. (3D surfaces: experimental.)
- **Linked notes** — `[[wiki-links]]`, `#tags`, a connections row under every page
  title, all mapped as a graph (`Ctrl+G`).
- **As many notebooks as you keep** — every one you have opened hangs off the
  sidebar's title, listed by its own name; sections nest inside sections.
- **Search that reads handwriting** — `Ctrl+F` across the notebook; with the optional
  recogniser on, it finds handwriting too.
- **Command palette** — `Ctrl+K` reaches every command, notebook action and settings
  page by name.
- **Split view** — `Ctrl+\`, both panes live; drag a selection across the seam.
- **Presentation mode** — save views of a page as frames and fly between them (`F5`),
  annotate mid-talk, or replay a frame at the speed it was written. Rehearse (`Ctrl+F5`)
  to time a run-through, frame by frame, and pace the talk by it. With a second screen
  plugged in, the room gets the slide and you keep the pen, with the clock, the next
  slide and your speaker notes beside it.
- **Rich text and media** — per-character formatting, spell-checking, markdown
  autoformat, images and multi-page PDFs dropped onto the page.
- **Publish to the web** — a page, a section or the notebook as a small static site
  on GitHub Pages. Ink becomes SVG, text stays selectable and searchable.
- **Nothing is lost quietly** — Recently Deleted, version history per page, an
  autosave that cannot leave a half-written file, and Xournal++ import that lands
  beside what you have rather than over it.
- **Sync without a server** — hand the folder to Syncthing, Dropbox or Nextcloud; a
  page edited in two places keeps both versions.
- **Your year in ink** — how far your pen travelled, the days and hours you wrote
  at, the busiest page of each month; worked out on this device, for any year with
  ink in it.
- **Experimental, opt-in** — a voice assistant that dictates into the page and takes
  spoken commands, and the plotter's 3D surfaces.

---

## Installation

Linux desktop, Python **3.12+**, x86-64 or arm64.

```bash
git clone https://github.com/Mischou01/penultimate.git
cd penultimate
./install.sh          # detects distro, session and tablet; confirms every step
source .venv/bin/activate
penultimate           # or: python -m src.main, straight from the checkout
```

`install.sh` knows the Qt packages for Fedora/RHEL (`dnf`), Debian/Ubuntu (`apt`) and
Arch (`pacman`), matches derivatives by `ID_LIKE`, and stops rather than guess on
anything else — the names are in the script if you are doing it by hand, which
comes to Qt 6 base and GUI libraries, GLib, libxkbcommon-x11 and GTK 3. `--dry-run`
changes nothing, `--yes` answers the prompts, `--latest` resolves fresh dependency
versions instead of the pinned `requirements.lock`. Manually: a virtualenv,
`pip install -r requirements.lock`, `pip install -e . --no-deps`.

X11/XWayland is what the app asks for and where the stylus behaves best; native
Wayland works with weaker pen support (`PENULTIMATE_QT_PLATFORM=wayland`). macOS and
Windows are untested rather than deliberately excluded.

**Optional extras**, each switched on afterwards under *Settings ▸ Features*, each
asking before it fetches its model. Both models run on your machine — nothing you say
or write is sent anywhere.

- `pip install -e ".[voice]"` — dictation and spoken commands (~670 MB model)
- `pip install -e ".[ocr]"` — handwriting search (~77 MB model, then it reads the
  notebook while you are idle, resuming across restarts). The index lives in the
  notebook folder, so it syncs and no other machine repeats the work.
- `pip install -e ".[mcp]"` — the assistant server, see the
  [manual](MANUAL.md#notes-in-an-assistant-mcp)

**Updating.** The app checks daily in the background and offers the update under
**Settings › Help & About**; nothing installs unasked, and the check can be switched off. It
saves, quits, updates and reopens rather than rewriting itself while running. From a
terminal: `penultimate update` (`--check`, `--yes`, `penultimate version`), which
refuses a checkout with uncommitted changes.

### Troubleshooting

- **`penultimate: command not found`** — `source .venv/bin/activate`.
- **`Could not load the Qt platform plugin "xcb"`** — Qt's system libraries are
  missing; `./install.sh --dry-run` prints the exact command. On Debian/Ubuntu check
  `libxcb-cursor0`: Qt 6.5+ needs it and nothing else pulls it in.
  `QT_DEBUG_PLUGINS=1` names what could not be found.
- **A blank or black window** — the app asks for **xcb** even on Wayland, because that
  is what gives reliable pressure, side buttons and tool cursors. A Qt update has
  regressed that to an all-black window before; take the other door with
  `PENULTIMATE_QT_PLATFORM=wayland penultimate`.
- **The stylus draws in the wrong place, or ignores pressure** — the same thing the
  other way round, so force `PENULTIMATE_QT_PLATFORM=xcb`. What each side
  button does is set under *Settings ▸ Writing ▸ Pen buttons*; some tablets
  report a barrel press as an eraser, so it answers to the Eraser button row.
- **Python is too old** — `python3.12 -m venv .venv`.

Settings live in `~/.config/Penultimate/NoteTaking.conf`; deleting it resets the app
to a first run without touching a note. For a visual fault try
`PENULTIMATE_RENDER_BUFFER=0` first (every frame drawn live rather than blitted from
cache); `PENULTIMATE_PAINT_STATS=1` prints paint timings once a second.

---

## Usage at a glance

| Action | How |
| --- | --- |
| Switch tools | Toolbar — Pen, Highlighter, Eraser, Select, Text, Image, PDF |
| Reorder the toolbar | Hold a tool icon and drag it; right-click → Reset tool order |
| Text size, paper, background | The chevrons and dropdowns beside those tools |
| Start an equation | Text tool, click to place a box, type `\` |
| Snap a shape | Draw it, then hold the pen still — drag to resize before lifting |
| Search the notebook | `Ctrl+F`, then click a result to jump to it |
| Run anything by name | `Ctrl+K` — commands, notebook actions, settings |
| Two pages side by side | `Ctrl+\`, or Ctrl+click a page in the sidebar |
| Add a picture or a PDF | Drag the file onto the page |
| Graph / daily note | `Ctrl+G` / `Ctrl+D` |
| Presentation frames | `Ctrl+Shift+P` to edit them, `F5` to present, `Ctrl+F5` to rehearse |
| Zoom / pan | `Ctrl` + wheel or pinch; middle-drag or hold `Space` |
| Fullscreen | `F11`; `F9` or the screen-edge strip brings the sidebar back |
| Print / export | `Ctrl+Alt+P` / `Ctrl+E` |
| Notebook actions and settings | Top-right hamburger |

Every shortcut is rebindable under **Settings ▸ Help & About ▸ Keyboard shortcuts**. One
belonging to a switched-off feature is greyed out there, with the switch to flip
named in its tooltip.

---

## More

**[MANUAL.md](MANUAL.md)** — where your notes live on disk, printing and publishing,
syncing between devices, handing a notebook to an assistant, and the project's
layout. **[CHANGELOG.md](CHANGELOG.md)** — what each version brought.

---

## License

Penultimate is free software under the **GNU General Public License, version 3 or
later** — use it, read it, change it, pass it on; the one condition is that what you
pass on stays under the same licence, with its source. Full text in
[LICENSE](LICENSE).

Qt arrives via **PySide6** under the LGPL v3, which is what lets this app pick its own
licence rather than inherit one. **Penultimate Emoji**
(`src/assets/PenultimateEmoji.ttf`) is Noto Color Emoji under the SIL Open Font
License 1.1, redistributed with only its family name changed, as that licence asks of
a modified copy; its terms are in `src/assets/PenultimateEmoji.LICENSE.txt`. The
speech and handwriting models are downloaded when you switch those features on, not
shipped here, and carry their own terms.
