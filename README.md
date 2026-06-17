# penultimate

## Overview
penultimate is a lightweight PyQt6 desktop app for freehand ink notes on an infinite or fixed-size page canvas. It currently focuses on fast inking, simple page management, and local `.note` file persistence.

## Current Features
- Pen, highlighter, eraser, lasso select, and text box tools.
- Drawn toolbar icons for Pen/Highlighter/Eraser (replacing emoji-style labels).
- Pen stroke styles: solid, dashed, dotted (saved in notebook files).
- Select styles: lasso, rectangle, ellipse.
- Rich text boxes with per-character formatting:
  - bold, italic, underline
  - text color
  - text size
  - minimal LaTeX insertion helper
- Notebook hierarchy: sections with nested pages.
- Sidebar section/page rename (inline edit) and drag/drop move:
  - sections reorder at top level
  - pages reorder inside a section or move across sections
- Background styles: dot grid, lines, squares, music lines, blank, and custom image.
- Zoom and pan:
  - Ctrl+wheel zoom
  - touchscreen pinch zoom gesture
  - native trackpad zoom gesture (when supported by platform/Qt)
  - middle mouse or Space+drag pan
- Top-right settings hamburger with autosave interval options.
- Theme mode options in settings: Light, Dark, Auto (Auto follows system/app palette brightness).
  - Default-ink strokes (drawn with the default pen colour) automatically follow the theme — black in light mode, white in dark mode — so saved notes stay legible when the theme changes. Explicitly coloured strokes keep their colour.
- Daily notes: an optional planning page (Priorities / Schedule / To-do / Notes) that opens on launch (toggle in settings, or `Ctrl+D`). Daily pages are stored in a hidden section, so they never clutter the sidebar.
- Select tool transform overlay supports moving selected strokes/text, resizing from edge/corner handles, and rotating via a rotate handle.
- Open/save `.note` notebooks.
- Periodic autosave (default 30 seconds, configurable or off).
- Shift-assisted shape cleanup for pen strokes on release (line, rectangle, ellipse).
- Image and PDF insertion onto pages (movable/selectable; stored inside `.note`).
- Rounded dropdown menus and combo popups with smooth, genuinely transparent corners (no faint square outline), via translucent compositing.

## Tech Stack
- Python 3.12+
- PyQt6
- Built-in dataclass-based model layer (`Notebook`, `Section`, `Page`, `Stroke`)
- Zip + JSON file storage for notebook documents

## Project Structure
- `src/main.py` — app entry point.
- `src/ui/` — window, toolbar, sidebar widgets.
- `src/core/` — canvas scene/view, tools, stroke rendering, `rounded_menu.py` (square-free rounded menus).
- `src/model/` — notebook/section/page/stroke data models and serialization.
- `src/io/file_io.py` — `.note` read/write and autosave path helpers.

## Data Model and File Format (.note)
- `.note` is a zip bundle.
- Main manifest: `notebook.json`.
- Current serialized model:
  - Notebook: `version`, metadata, `sections`.
  - Section: `uid`, `title`, timestamps, `pages`.
- Page: layout, background, optional background image path, strokes, text boxes, media items.
- TextBox: position/size/rotation, HTML rich text content, timestamps.
- Stroke: `uid`, style (`color`, `base_width`, `tool`, `line_style`), optional `shape`, sampled `points`.
- MediaItem: `uid`, `kind` (`image`/`pdf`), position/size/rotation, optional `source_path`, bundled `asset_path`, and `page_index` for PDFs.
- Stroke points are stored as tuples: `(x, y, pressure, timestamp)`.
- Format version is now `3`.
- Backward compatibility:
  - Legacy v1 notebooks with top-level `pages` are auto-migrated on load.
  - Migrated pages are placed into a default `Section 1`.
- Missing optional fields (for example `shape`, `line_style`, text box `rotation`) are defaulted safely on load.
- Media assets are stored under `assets/` inside the `.note` zip and linked from page `media_items`.

## Sidebar Behavior
- Sections are top-level tree items.
- Pages are child items under each section.
- Selecting a page loads it into the canvas.
- Selecting a section (without selecting a page) clears the active canvas page.
- `+ Section` adds a new section.
- `+ Page` adds a page to the selected section (or the selected page's parent section; falls back to the first section).
- Double-click or use edit key to rename sections/pages inline.
- Drag/drop supports section reordering and page moves across sections.

## Running the App
1. Create/activate a Python virtual environment.
2. Install project dependencies (`PyQt6`) from `pyproject.toml`.
3. Run via either:
   - `python -m src.main`
   - installed script entrypoint: `penultimate`

## Autosave
- Autosave default is every 30 seconds.
- Interval can be changed from the toolbar hamburger settings menu: Off, 15s, 30s, 60s, 120s.
- Location: `~/.local/share/penultimate/autosave/`.
- Files are keyed by notebook UID and saved as `.note`.
- Autosave errors are printed to stdout.

## Text Boxes and Minimal LaTeX
- Select the **Text** tool and click on the canvas to insert a text box.
- Use toolbar controls to apply bold/italic/underline, text color, and text size.
- Use the LaTeX field (`fx`) to insert minimal converted symbols into the active text box.
- Supported examples include Greek tokens like `\alpha`, `\beta`, `\gamma`, and simple superscript/subscript patterns like `^2`, `_2`, `^{10}`, `_{10}`.

## Inserting Images and PDFs
- Use the toolbar **Img** button to insert an image file (`.png`, `.jpg`, `.jpeg`, `.bmp`, `.gif`, `.webp`).
- Use the toolbar **PDF** button to insert a PDF.
  - You can insert all pages as a linked vertical stack, or just the first page.
  - Multi-page insertion keeps pages grouped by source for quick navigation/cleanup.
- Right-click a PDF card for actions:
  - `Go to PDF Page...` (jumps selection to that page card)
  - `Copy Page Text` (extract/copy selectable text from the current PDF page)
  - `Open Text Selector` (opens a readable text panel with copy support)
  - `Delete This PDF Page` / `Delete Entire PDF`
- Inserted media lands near the current viewport center and can be selected/moved/scaled/rotated with the existing selection overlay.
- Saving writes media into the `.note` bundle under `assets/`, so notes are portable across machines.

## Shape Recognition Tuning
- Recognition logic lives in `src/core/tools.py` inside `PenTool._recognize_shape`.
- For circles/squares, tune these values first:
  - `circle_radius_error` threshold (radius consistency)
  - `circle_error` threshold (fit-to-circle quality)
  - `square_corner_ratio` threshold (how corner-heavy a stroke is)
  - `square_edge_ratio` / `edge_ratio` checks (edge-likeness)
- Workflow for tuning:
  1. Draw a few circles and squares in-app with recognition set to **Auto**.
  2. Adjust one threshold at a time in `PenTool._recognize_shape`.
  3. Re-run `python -m unittest tests.test_shape_recognition -v`.
  4. Keep the tests green while improving your real-world feel.

## Known Limitations
- LaTeX support is intentionally minimal and does not render full math layout.
- Rich text editing currently targets active/selected text boxes only.
- Custom background images are loaded from local file paths; missing files are ignored gracefully.
- Selection transforms are practical but not mathematically exact for all mixed multi-select combinations; text resize is width-driven and preserves readable minimum width.
- PDF rendering currently uses page previews per inserted card (good quality but not a live embedded PDF viewer).

## Current Gaps
- No audio objects yet.
- No OCR, search indexing, tags, or rich page templates.
- No cloud sync, collaboration, account model, or conflict handling.
- Undo/redo is currently simple item-level, not full command history.
- No explicit recovery UI for autosave snapshots.


### Phase 1 — Core Ink Stability
- Tune shape recognition thresholds and add basic tests. (In progress; thresholds/tests now present, still tunable)
- Improve undo/redo consistency across all editing operations. (In progress)
- Add visible autosave/recovery feedback. (Pending)

### Phase 2 — Content Types
- Improve text box transform precision and richer formatting workflows.
- Add image insertion and transform controls. (Initial support shipped: image/PDF insert + transform)
- Expand page/background/template options.

### Phase 3 — Productivity Features
- Search across notebook content.
- Better organization (page ordering, richer metadata).
- Export/interop improvements (PDF/image quality, compatibility).

### Phase 4 — Sync and Collaboration
- Optional cloud sync backend.
- Multi-device state + conflict resolution.
- Shared notebooks and real-time collaboration.
