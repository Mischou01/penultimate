# Penultimate — manual

The parts that do not fit on the [README](README.md).

[Installing from source](#installing-from-source) ·
[Troubleshooting](#troubleshooting) ·
[Your notes on disk](#your-notes-on-disk) ·
[Printing, export and publishing](#printing-export-and-publishing) ·
[Syncing between devices](#syncing-between-devices) ·
[Notes in an assistant](#notes-in-an-assistant-mcp) ·
[Project structure](#project-structure)

---

## Installing from source

Needs Linux, Python 3.12+, x86-64 or arm64.

```bash
git clone https://github.com/Mischou01/penultimate.git
cd penultimate
./install.sh
source .venv/bin/activate
penultimate          # or: python -m src.main
```

`install.sh` installs the Qt system packages on Fedora/RHEL, Debian/Ubuntu and
Arch (and distros based on them) and asks before each step. On anything else it
stops; you need Qt 6 base and GUI libraries, GLib, libxkbcommon-x11 and GTK 3.
`--dry-run` prints what it would do, `--yes` skips the questions, `--latest`
installs current dependency versions instead of `requirements.lock`, and
`--uninstall` removes the app. Without the script: make a virtualenv, then
`pip install -r requirements.lock` and `pip install -e . --no-deps`.

**Optional extras.** Turn each on afterwards under *Settings ▸ Features*. Each
asks before it downloads its model, and the models run locally.

- `pip install -e ".[voice]"`: dictation and spoken commands (~670 MB model)
- `pip install -e ".[ocr]"`: handwriting search (~77 MB model). The index is
  kept in the notebook folder, so it syncs with it.
- `pip install -e ".[mcp]"`: the [assistant server](#notes-in-an-assistant-mcp)

The Windows and AppImage downloads already include all three.

**Updating.** The app checks once a day and offers updates under *Settings ▸
Help & About*; it never installs one without asking, and the check can be turned
off. From a terminal: `penultimate update` (`--check`, `--yes`). It refuses to
update a checkout with uncommitted changes.

**Uninstalling.** *Settings ▸ Help & About ▸ Danger zone* removes the app,
keeping your notebooks or removing them too. It lists every file before anything
goes. A copy run from source keeps its code folder; `./install.sh --uninstall`
removes the virtualenv, the menu entry and saved keys.

## Troubleshooting

- **`penultimate: command not found`**: run `source .venv/bin/activate`.
- **`Could not load the Qt platform plugin "xcb"`**: Qt's system libraries are
  missing; `./install.sh --dry-run` prints the command to install them. On
  Debian/Ubuntu check `libxcb-cursor0`. `QT_DEBUG_PLUGINS=1` shows what is
  missing.
- **Blank or black window**: the app uses X11 (XWayland) even on Wayland,
  because pen pressure, side buttons and cursors work better there. Some Qt
  updates have broken this; start it with
  `PENULTIMATE_QT_PLATFORM=wayland penultimate`.
- **The pen draws in the wrong place or ignores pressure**: the opposite case;
  force `PENULTIMATE_QT_PLATFORM=xcb`. Pen button actions are under *Settings ▸
  Writing ▸ Pen buttons*. Some tablets report the barrel button as an eraser,
  so set it in the Eraser button row.
- **Drawing glitches**: try `PENULTIMATE_RENDER_BUFFER=0`, which draws every
  frame directly. `PENULTIMATE_PAINT_STATS=1` prints paint timings.
- **Reset the settings**: delete `~/.config/Penultimate/NoteTaking.conf`. Your
  notes are not touched.

---

## Your notes on disk

A workspace is a folder of small files, one per page, and it is the live notebook:

```
Penultimate/
├── workspace.json     notebook title and section order
├── Maths/ Physics/    one folder per section, <uid>.page inside
├── assets/            images and PDFs, named by content hash
├── .history/          version snapshots
├── .index/            recognised handwriting, if switched on
└── .trash/            deleted pages, kept 30 days by default
```

A page holds strokes (sampled points with pressure and timing), text boxes (HTML
rich text, equation models included), media items and frames. A `.note` file is the
*export* of all that, one zip with a `notebook.json` manifest inside. Older
notebooks are migrated on load.

Autosave writes the open page atomically and only when something moved, so leaving
the app open costs no disk writes. Deleted pages and sections go to `.trash/`,
listed under **Recently Deleted** in the sidebar. Every page also keeps snapshots:
on open, at most every fifteen minutes while you work (by default), before bulk
deletes and on quit, never per autosave. Open them with the clock button under
the page's title or right-click → **Page History…**; restoring one snapshots the
current state first, so it is itself undoable. The autosave interval, snapshot
interval, retention, disk budget, whether history lives outside the notebook
folder and how long deleted pages are kept are under *Settings ▸ Saving &
Sharing*.

---

## Printing, export and publishing

**Ctrl+P** asks whether you mean this page, this section or the notebook, then
previews the sheet as the printer will lay it out. A note page is not always one
piece of paper — sheets stacked with the `+`, a page that keeps growing downward,
an inserted PDF — so **Sheets → Separate** gives each its own paper and
**Together** shrinks the lot onto one; **Fit** scales to the sheet, **Actual size**
prints it as drawn, **Title** decides whether the heading and the line under it print at
all. With no printer set up you still get **Save as PDF**.

**Ctrl+E** exports PDF, PNG, SVG or a web page, chosen by the save dialog's
file-type list. A web page is a folder with `index.html` in it: ink becomes one SVG
with the text boxes over it as real HTML, so the words stay selectable and
searchable. Right-click a page or section to export just that one.

*Settings ▸ Saving & Sharing ▸ Publishing ▸ Publish…*, or right-click a page or
section → **Publish to Web…**, puts that same site on GitHub Pages via the
[GitHub CLI](https://cli.github.com) — run `gh auth login` once and the app borrows
that login, storing no token of its own. **A published site can be read by anyone
with the address**: *Private repository* keeps the files it is built from out of
view, never the site itself. **Preview…** builds it locally so you can see exactly
what would go public; **Take it down** stops it serving, notebook untouched.

---

## Syncing between devices

There is no Penultimate account or server. A notebook syncs through a drive the
app connects to itself, or through a folder that a sync app keeps up to date.

### kDrive or Google Drive

*Settings ▸ Saving & Sharing ▸ Sync ▸ Connect…* copies the notebook to a
Penultimate folder on the drive and keeps the two the same. On another computer,
**Open a notebook…** in the same place downloads it and keeps that copy in sync
too. Nothing else needs installing.

- **Infomaniak kDrive** asks for the drive's web address and an API token. Make
  the token in the Infomaniak Manager under *Profile → Developer → API tokens*,
  with the *drive* scope.
- **Google Drive** needs an OAuth client of your own: in the Google Cloud
  Console, create one of type *Desktop app*, then paste its client ID and secret
  when the app asks (once). You sign in to Google in your browser, and the app
  can only see the files it put there itself. Set the client's consent screen to
  *In production*, or Google ends the sign-in after 7 days.

*When to sync* offers **Automatically** (every 2 minutes to 1 hour while the
notebook is open, 5 minutes by default), **Opening and closing**, or **Only by
hand** with **Sync now**. Unless you sync only by hand, a change also goes up
half a minute after you make it, or after two minutes if you keep writing. While the app is in the background it syncs at
three times the interval. **Wi-Fi only** holds automatic syncs on a metered
connection, such as a phone's hotspot. **Stop syncing** unlinks the notebook and
leaves both copies where they are.

A page changed on two devices between syncs is merged. What was drawn or typed on
either side stays; a stroke or box changed on one device and erased on the other
stays; and when the same thing was changed differently on both, the newer change
wins. The version that lost is kept in the page's history as **Replaced by
sync**. Page history also shows which device last edited each version. Only
pages that really can't be merged, such as the first sync of two different
copies, are kept side by side, as described below.

The Android app connects to the same drives, or to a folder on the phone that
Syncthing or another sync app keeps up to date (*Settings ▸ Connect a drive or
folder*).

### A synced folder

Put the workspace **folder** in Syncthing, Dropbox, Nextcloud or iCloud Drive.
Not a `.note` file: that's an export, and it would conflict on every save.
Assets and snapshots are named by content, so those never conflict however many
devices write them.

Two things to get right when adding a second device:

1. **Let the first sync finish before opening the app there.** The folder picker
   accepts a folder only if it holds a `workspace.json` or is completely empty. One
   still filling up gives *Invalid Workspace*; an empty one gets a second, empty
   notebook that then collides with your real notes as they land behind it.
2. **On Syncthing**, turn on *Watch for Changes* (otherwise edits wait for the
   next scan) and add the ignore pattern `(?d).*.tmp`, or the temporary files a
   save is written through get synced as though they were notes.

A page you are not drawing on updates itself as the other device's version lands,
and pages appearing or disappearing show up in the sidebar with no restart. A
synced folder doesn't merge pages. If the same page changed in both places,
**yours stays where it is** and the other is kept beside it in that page's history
under **From another device**: **Keep this** swaps them, snapshotting yours first,
and **✕** throws the copy away. The conflict files Syncthing, Dropbox and Nextcloud
make on their own are recognised too, and **Unmerged Copies** in the sidebar takes
you to whichever has waited longest. Titles and section order are merged field by
field either way.

---

## Notes in an assistant (MCP)

The workspace can be handed to any assistant that speaks MCP — Claude Code, Claude
Desktop, Cursor, Zed, your own. It is a separate little program over stdin/stdout:
the app need not be running, and nothing leaves the machine.

*Settings ▸ AI ▸ Assistants over MCP* is the switch. Until *Allow access* is on, the server
refuses every request with a sentence saying where to turn it on, so nothing
reaches your notes because a config file somewhere still mentions it. That page also
carries **Read-only**, names the notebook that would be served, says whether an
assistant is connected, and does the setup for you. By hand:
`pip install -e '.[mcp]'` then `claude mcp add penultimate -- penultimate-mcp`.
Where there is no app to switch anything on — a server, a container —
`PENULTIMATE_MCP_ALLOW=1` stands in for it.

| Tool | |
|---|---|
| `list_sections`, `list_pages`, `recent_pages` | what is in the notebook |
| `read_page`, `search_notes` | a page's text; full-text search with a snippet per hit |
| `create_page`, `create_section`, `append_to_page`, `rename_page` | somewhere to write, and writing |
| `list_templates` | the page templates; a new page starts from its section's, or from one named |
| `edit_text_box` | change words already written, a quoted run at a time |
| `fill_table` | write into the blank cells of a table |
| `link_page`, `unlink_page`, `tag_page`, `untag_page` | the tags and links under a page title |
| `backlinks`, `tagged_pages` | what points *here*, and what carries a tag |
| `add_tikz`, `edit_tikz` | draw a TikZ diagram below the text, or redraw one from new source |
| `add_figure` | place a figure from the + menu below the text: axes, a circle, a cube… |
| `read_agenda` | the Start page's to-do list, and the schedule for a day or several |
| `add_todo`, `update_todo`, `remove_todo` | put to-dos on, tick or reword them, take them off |
| `add_event`, `update_event`, `remove_event` | the schedule; one occurrence of a repeating event can be skipped |

TikZ is compiled by the TeX on your machine (`pdflatex`, plus `pdftocairo` from
poppler-utils). With bubblewrap installed, the compiler runs without your home
folder or the network. A picture that tries to read or write files is refused either
way, and so is a package not on the short list the tool describes. Plain black in a
diagram turns light on a dark page.

Nothing there deletes a page or a section, moves anything, or touches handwriting — a
notebook is the one thing here you cannot re-derive. Only typed text is readable; handwriting is
counted, never transcribed. Writes go through the same code the app saves with, so
one lands like an edit from another device: merged into what you are typing rather
than parked as a conflict copy, marked by a slim bar in the margin until you next
edit that page, and snapshotted on both sides so **Page History…** keeps what it
replaced one **Restore** away.

---

## Project structure

```
src/
  main.py            App entry point
  cli_convert.py     Command-line notebook converter (penultimate-convert)
  mcp_server.py      MCP server over a workspace folder
  ui/                Main window, toolbar, sidebar, settings, command palette,
                     split panes, graph plotter, search, voice orb, presentation
                     and rehearsal, printing, the year-in-ink recap
  core/              Canvas scene and view, tools, stroke rendering, equation
                     editor (math_*.py), search, handwriting recognition, PDF
                     pipeline, liquid-glass UI, undo stack, shortcuts
  model/             Notebook / Section / Page / Stroke / Frame data models
  io/                Workspace read and write, importers, trash, version
                     history, sync merge, kDrive and Google Drive sync,
                     handwriting index, web publishing
```
