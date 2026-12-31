<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/readme/banner-dark.svg">
  <img src=".github/readme/banner-light.svg" width="100%" alt="Penultimate: handwriting, typed text, equations and PDFs on one page. Free for Linux, Windows and Android. Beside it, a page with a hand-drawn graph, a typed equation and a highlighted PDF.">
</picture>

<p align="center">
  <a href="https://github.com/Mischou01/penultimate/releases/latest"><b>Download</b></a>
  &nbsp;·&nbsp; <a href="#install">Install</a>
  &nbsp;·&nbsp; <a href="https://penultimate.omcconnell.net">Website</a>
  &nbsp;·&nbsp; <a href="MANUAL.md">Manual</a>
  &nbsp;·&nbsp; <a href="CHANGELOG.md">What's new</a>
</p>

Penultimate is a notes app where you can write by hand, type and calculate anywhere on the page. It
works offline, without an account and is fully local!

## Draw and write

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/readme/sketch-dark.webp">
  <img src=".github/readme/sketch-light.webp" width="100%" alt="The arm being drawn by hand. Two rough circles turn into clean ones, then the angles, lengths and notes are written in.">
</picture>

Draw a rough circle, hold the pen still for a moment, and it turns into a clean one. Lines, arrows,
curves, rectangles and triangles work the same way. Pen strokes adapt to pressure, and you can select
whether you erase entire or parts of strokes.

## Equations and calculations

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/readme/maths-dark.webp">
  <img src=".github/readme/maths-light.webp" width="100%" alt="The same page further down: typed equations with matrices, a calculation with its answer suggested in grey, and the plotted curve with handwritten notes beside it.">
</picture>

- Type `\` for an equation, and click the + beside a matrix (or column vector) for another row or column.
- Type `=` after a calculation and the answer appears in grey. <kbd>Tab</kbd> keeps it.
- The graph plotter draws functions, polar and parametric curves, and marks roots, extrema and
  intersections. A finished graph goes onto the page with one click - You can even plot table data.

## PDFs beside your notes

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/readme/split-dark.webp">
  <img src=".github/readme/split-light.webp" width="100%" alt="Split view: the page about the arm on the left, the motor's datasheet on the right with three passages highlighted and “fine enough?” written beside one.">
</picture>

Insert a PDF or image and start writing on it; Open it next to your notes with
<kbd>Ctrl</kbd>+<kbd>\\</kbd>, and type `@` to link to another page.

## On your phone

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/readme/phone-dark.webp">
  <img align="right" width="46%" src=".github/readme/phone-light.webp" alt="The Android app: its home screen with today's to-dos and recent pages, and the page about the arm.">
</picture>

The Android app opens the same notebook, [synced](#where-your-notes-are) with your computer.

- Read, draw and type on any page
- Tick off to-dos and see what's on today
- Scan a worksheet: the photo is pulled flat and put on a page
- Add a photo, a file or a to-do from a home-screen widget

Over kDrive or Google Drive, a page changed on both devices is merged.

<br clear="all">

## Search your handwriting

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/readme/search-dark.webp">
  <img src=".github/readme/search-light.webp" width="100%" alt="Searching for “fine” finds four pages. The second result, “fine enough?”, is marked ink.">
</picture>

Search covers typed text, PDFs and handwriting, with the results being marked accordingly.
Handwriting search is optional: it downloads a small model once and then reads
your pages on your own computer.

## Turn a page into slides

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/readme/present-dark.webp">
  <img src=".github/readme/present-light.webp" width="100%" alt="The end of the page as a full-screen slide: the finished curve, with “it works!!” written beside it.">
</picture>

Draw frames around parts of a page and they become slides. <kbd>F5</kbd> to present them,
with <kbd>Ctrl</kbd>+<kbd>F5</kbd> you can rehearse them with a timer, and your speaker notes can go on a second
screen.

## Your year in ink

<img src=".github/readme/year.webp" width="100%" alt="Year in ink: a red card in falling snow says “713 m of ink, across 107,676 strokes. Stood on end, that is 2.2 Eiffel Towers.”">

In December and January, the Start page offers a look back at your year: your first stroke, drawn
again the way you drew it, how far your pen travelled, and some more fun statistics about your writing habits!

## Where your notes are

In a folder you choose:

```
My notebook/
├── workspace.json      its title and the order of its sections
├── agenda.json         to-dos and schedule
├── Maths/              a section, with one small JSON file per page
├── Travel/
└── assets/             pictures and PDFs
```

- **Sync** it through kDrive or Google Drive, or keep the folder in Syncthing, Dropbox or Nextcloud.
- **Go back** to an earlier version of a page. Versions are kept for a week and deleted pages for 30 days,
  and you can change both.
- **Take it elsewhere** as PDF, PNG, SVG or a web page, or publish it to GitHub Pages.

The [manual](MANUAL.md#your-notes-on-disk) describes the files, and how [syncing](MANUAL.md#syncing-between-devices) works.

## Install

| | |
| --- | --- |
| **Windows** | [`Penultimate-Setup.exe`](https://github.com/Mischou01/penultimate/releases/latest) |
| **Linux** | [AppImage](https://github.com/Mischou01/penultimate/releases/latest), for any distro as new as Ubuntu 22.04, or [from source](MANUAL.md#installing-from-source) |
| **Android** | [`Penultimate-android.apk`](https://github.com/Mischou01/penultimate/releases/latest), for Android 12 or newer |

The Windows and Linux downloads update themselves. macOS is untested.

The notebook in the pictures is in [`examples/robotics`](examples/robotics). To open it, [download this repo](https://github.com/Mischou01/penultimate/archive/refs/heads/master.zip),
unpack it, press <kbd>Ctrl</kbd>+<kbd>O</kbd> in Penultimate and pick that folder.

<details>
<summary><b>Everything else it does</b></summary>
<br>

**On the page**
- Text boxes with formatting, lists, checklists, tables and spell-check. Markdown works as you type.
- Highlighter, laser pointer, ruler, fills for closed shapes, and ready-made figures such as axes and solids.
- LaTeX and TikZ for equations and diagrams.
- Page templates with titles that fill in the date, and that can start by themselves before an event.

**Around the notebook**
- Several notebooks, sections inside sections, `#tags`, and a graph of how your pages are linked.
- A Start page with recent pages, to-dos and a calendar, which can show your other calendars too.
- A Guide (<kbd>F1</kbd>) with a page for trying each feature.
- Import from Xournal++.

**Optional**
- Dictation and spoken commands. The model runs on your computer.
- AI Studio: summaries, explanations, flashcards and quizzes from your notes, with a provider you pick or a local model.
- An [MCP server](MANUAL.md#notes-in-an-assistant-mcp), so an assistant such as Claude can read and add to your notes.

</details>

<details>
<summary><b>Shortcuts</b></summary>
<br>

| | |
| --- | --- |
| `Ctrl+K` | Find any command or setting by name |
| `Ctrl+F` | Search the notebook |
| `Ctrl+D` | Start page |
| `Ctrl+\` | Split view |
| `Ctrl+G` / `Ctrl+Alt+P` | Notebook graph / graph plotter |
| `F5` / `Ctrl+F5` | Present / rehearse |
| `Ctrl` + wheel, pinch | Zoom |
| `Space` + drag, middle-drag | Pan |

You can change them in *Settings ▸ Help & About ▸ Keyboard shortcuts*.

</details>

## License

GPL-3.0-or-later, see [LICENSE](LICENSE). Qt comes from PySide6 (LGPL-3.0). Two bundled fonts are under the SIL Open Font License 1.1: [Adwaita Sans](src/assets/AdwaitaSans.LICENSE.txt), unmodified, and Noto Color Emoji, renamed as that licence requires ([terms](src/assets/PenultimateEmoji.LICENSE.txt)). The speech and handwriting models are downloaded when you turn those features on and carry their own licences.
