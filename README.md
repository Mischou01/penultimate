<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="icons/Penultimate-icon-dark.png">
    <img src="icons/Penultimate-icon-light.png" width="96" alt="">
  </picture>
</p>

<h1 align="center">Penultimate</h1>

<p align="center">
  Your cross-platform place to take notes — Open source, offline and without account<br>
  <a href="https://penultimate.omcconnell.net">penultimate.omcconnell.net</a>
</p>

<p align="center">
  <a href="https://github.com/Mischou01/penultimate/releases/latest"><img src="https://img.shields.io/github/v/release/Mischou01/penultimate?color=c96442&label=release" alt="Latest release"></a>
  <img src="https://img.shields.io/badge/platforms-Linux%20%C2%B7%20Windows%20%C2%B7%20Android-6b6259" alt="Linux, Windows and Android">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-GPL--3.0--or--later-6b6259" alt="GPL-3.0-or-later"></a>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/screenshots/hero-dark.webp">
  <img src=".github/screenshots/hero-light.webp" alt="A page with equations, a diagram and handwritten notes, next to the notebook's sections">
</picture>

## Download

| | |
| --- | --- |
| **Windows** | [`Penultimate-Setup.exe`](https://github.com/Mischou01/penultimate/releases/latest) |
| **Linux** | [AppImage](https://github.com/Mischou01/penultimate/releases/latest), any distro as new as Ubuntu 22.04. Or [from source](MANUAL.md#installing-from-source). |
| **Android** | [`Penultimate-android.apk`](https://github.com/Mischou01/penultimate/releases/latest), Android 12 or newer. |

The Windows and Linux downloads update themselves. macOS is untested.

## Features

**Writing**
- Pen, highlighter and eraser with pressure. Hold the pen still at the end of a stroke to snap it to a line, arrow, curve, ellipse, rectangle or triangle.
- The eraser takes whole strokes or only the part it touches. Closed shapes can be filled.
- Text boxes with formatting, lists, checklists, tables and spell-check. Markdown shortcuts work as you type.
- Type `\` in a text box for an equation editor. Type `=` after a calculation for its result.
- Images and multi-page PDFs on the page, to write over and highlight.

**Organising**
- Several notebooks, sections inside sections, `#tags` and links between pages, and a graph of how they connect.
- Search across the notebook, including handwriting (optional, runs on your machine).
- `Ctrl+K` finds any command or setting by name.
- Page templates, and a Start page with your recent pages, to-dos, a day and week calendar, and what you wrote this week.

**Working with it**
- Split view: two pages side by side, e.g. a PDF and your notes on it.
- Graph plotter for functions, polar and parametric curves, and the numbers in a table; it marks roots, extrema and intersections.
- Presentation mode: save views of a page as slides, rehearse with a timer, and keep your notes on a second screen.
- AI Studio (optional): summaries, explanations, flashcards and quizzes from your own notes, with any provider or a local model.

**Your files**
- Pages are small JSON files in a folder you choose. Sync it with Syncthing, Dropbox or Nextcloud, or connect it to kDrive or Google Drive, from the desktop and the phone. Changes made to one page on two devices are merged.
- Version history for every page, and a Recently Deleted folder.
- Export to PDF, PNG, SVG or a web page, or publish to GitHub Pages. Import from Xournal++.
- An [MCP server](MANUAL.md#notes-in-an-assistant-mcp) lets an assistant such as Claude read and write your notes.

## Screenshots

<table>
  <tr>
    <td width="50%">
      <picture>
        <source media="(prefers-color-scheme: dark)" srcset=".github/screenshots/split-dark.webp">
        <img src=".github/screenshots/split-light.webp" alt="Split view with notes on the left and a highlighted PDF on the right">
      </picture>
      <p align="center">Split view: notes beside an annotated PDF</p>
    </td>
    <td width="50%">
      <picture>
        <source media="(prefers-color-scheme: dark)" srcset=".github/screenshots/start-dark.webp">
        <img src=".github/screenshots/start-light.webp" alt="The Start page with a recent page, to-dos and today's schedule">
      </picture>
      <p align="center">Start page</p>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <picture>
        <source media="(prefers-color-scheme: dark)" srcset=".github/screenshots/plotter-dark.webp">
        <img src=".github/screenshots/plotter-light.webp" alt="The graph plotter showing a damped cosine and its envelope">
      </picture>
      <p align="center">Graph plotter</p>
    </td>
    <td width="50%">
      <picture>
        <source media="(prefers-color-scheme: dark)" srcset=".github/screenshots/graph-dark.webp">
        <img src=".github/screenshots/graph-light.webp" alt="The notebook graph: pages, sections and tags joined by links">
      </picture>
      <p align="center">Notebook graph</p>
    </td>
  </tr>
</table>

## Shortcuts

| | |
| --- | --- |
| `Ctrl+K` | Command palette |
| `Ctrl+F` | Search the notebook |
| `Ctrl+D` | Start page |
| `Ctrl+\` | Split view |
| `Ctrl+G` / `Ctrl+Alt+P` | Notebook graph / graph plotter |
| `F5` / `Ctrl+F5` | Present / rehearse |
| `Ctrl` + wheel, pinch | Zoom |
| `Space` + drag, middle-drag | Pan |

All shortcuts can be changed in *Settings ▸ Help & About ▸ Keyboard shortcuts*.

## More

- [MANUAL.md](MANUAL.md): installing from source, troubleshooting, the files on disk, printing and publishing, sync, the MCP server.
- [CHANGELOG.md](CHANGELOG.md): what changed in each version.

## License

GPL-3.0-or-later, see [LICENSE](LICENSE). Qt comes from PySide6 (LGPL-3.0). Two bundled fonts are under the SIL Open Font License 1.1: [Adwaita Sans](src/assets/AdwaitaSans.LICENSE.txt), unmodified, and Noto Color Emoji, renamed as that licence requires ([terms](src/assets/PenultimateEmoji.LICENSE.txt)). The speech and handwriting models are downloaded when you turn those features on and carry their own licences.
