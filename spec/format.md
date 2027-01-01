# Penultimate notebook format

This is the contract between the desktop app (Python, `src/`) and the Android app
(Kotlin, `android/`). The two share no code; they share this document and the
sample notebooks in `spec/fixtures/`.

The desktop is the reference implementation. When this text and the desktop
disagree, the desktop is right and this text gets fixed.

## 0. How the contract is enforced

- `spec/make_fixtures.py` builds `spec/fixtures/` with the desktop's own model
  and save code, on a fixed clock with fixed ids.
- `spec/test_fixtures.py` (pytest) checks that the desktop:
  - reads every fixture the way `<fixture>.expected.json` records;
  - writes every page back byte for byte;
  - still produces the committed fixtures when they are regenerated.
- The Kotlin `:format` tests load the same fixtures and compare what they read
  with the same `expected.json`.

**Changing the format** means:
1. Change the desktop.
2. Run `spec/make_fixtures.py`.
3. Update this document.
4. Commit all three together.

The Kotlin tests then fail until the phone handles the change.

### The fixtures

| Fixture | What it covers |
|---|---|
| `notebook/` | A notebook as the desktop writes it: nesting, a hidden section, every page layout and paper, ink of every kind, rich text, all 13 equation node types, PDF cards with highlights, an image, a TikZ diagram, frames, tags, links, `agenda.json`, `.index/`, `.templates/`, `.trash/` |
| `edge_cases/` | Files another writer or an older version might leave: missing and malformed fields, unknown keys, pretty-printed pages, exotic number spellings, a renamed folder, a duplicate folder, a folder without `section.json`, a missing parent with a subsection under it, a parent cycle, sync conflict copies |

`<name>.expected.json` holds what the desktop loads from that fixture:
- the notebook's own fields;
- every section in order, each with every page fully loaded (`Page.to_dict()`);
- the agenda as of the fixture's `today`;
- the conflict copies it skipped.

Two values in it are placeholders:
- Media `source_path` is left out: it is wherever one machine found the file.
- An id the reader had to make up appears as `"<new>"`. Any fresh id matches it.

---

## 1. The folder

A notebook is a plain folder of small files. That is what lets any sync tool
(kDrive, Google Drive, Syncthing, Nextcloud) carry it.

```
<notebook>/
├── workspace.json          the notebook: title, section order
├── agenda.json             to-dos and schedule
├── <Section folder>/       one per section, all side by side (nesting is a field)
│   ├── section.json
│   └── <page uid>.page     one per page
├── assets/<sha256>.<ext>   images and PDFs, named by their content
├── .index/<page uid>.json  handwriting the desktop recognised
├── .templates/<uid>.json   page templates
├── .trash/<uid>.json       deleted pages and sections
└── .history/               version history (may live outside the folder; see §12)
```

**Which folders are sections:** every directory except `assets/` and any name
starting with `.`.
- A `.page` file anywhere else is never a page.
- A section folder without a `section.json` is still read; see §4.

---

## 2. JSON conventions

**Encoding:** UTF-8.

**Writers emit ASCII only.** Every non-ASCII character is written as a `\uXXXX`
escape, as Python's `json.dumps` does by default; characters outside the BMP
become surrogate pairs (`"🎉"` for 🎉). Readers accept any valid JSON,
including raw UTF-8.

**Numbers keep their type.**
- Fields documented as floats are always written with a fraction or an exponent:
  `0.0`, not `0`.
- Integers are written without one.
- A float is spelled as Python's `repr()` spells it: the shortest decimal that
  reads back to the same double. Examples: `0.1`, `120.0`, `-0.0`,
  `0.30000000000000004`, `1e-05`, `2.5e-05`, `1e+16`, `123456789.12345679`.
  - The exponent form is used when the decimal exponent is below −4 or 16 and above.
  - The exponent has at least two digits and always a sign.
- JVM `Double.toString` spells some of these differently (`1.0E-5`), so the
  Kotlin writer needs its own formatter. `edge_cases/…/Zahlen` pins the hard cases.

**Spacing per file:**

| File | Spacing |
|---|---|
| `*.page`, `.index/*.json`, `.trash/*.json`, `.templates/*.json` | compact: separators `,` and `:` with no spaces, no newline at the end |
| `workspace.json`, `section.json` | indent 2 (Python `json.dumps(…, indent=2)`), no newline at the end |
| `agenda.json` | indent 1, no newline at the end |

**Atomic writes.** Write to a temporary file in the same folder, then rename it
over the target. The temporary name is `.<name>.<random>.tmp`; it starts with a
dot so that nothing reads it as a page.

**Readers are tolerant.** A field that is missing, of the wrong type or out of
range takes the documented default (the tables below give it). It never fails
the whole file. A file that will not parse at all is skipped.

**Unknown keys:**
- The metadata merge (§13) carries unknown keys in `workspace.json` and
  `section.json` through.
- A page keeps its unknown top-level keys. They are written after `links`,
  before the content keys, so a header-only read still sees them.
- The desktop still **drops** unknown keys inside strokes, text boxes, media
  items and frames.
- The phone keeps unknown keys everywhere and writes them back. But a new key
  only becomes part of the format once the desktop writes it too.

**Ids:**
- Notebook, section, page, stroke, text box, media item and frame ids are
  12 lowercase hex characters (`uuid4().hex[:12]`).
- To-do and event ids are 32 (`uuid4().hex`).
- Readers treat every id as an opaque string.

**Times:**
- `created_at`, `modified_at`, `edited` and friends are Unix seconds as floats.
- `0.0` means unknown: the object predates the field.
- Never replace `0.0` with "now".

---

## 3. `workspace.json`

Written by the three-way metadata merge (§13), indent 2.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `version` | int | — | `4` today. Readers do not branch on it. |
| `uid` | str | `""` | The notebook's id; sync links a cloud folder to it |
| `title` | str | `"Untitled"` | |
| `created_at`, `modified_at` | float | `0.0` | |
| `section_order` | [str] | `[]` | Section uids, in sidebar order, all levels interleaved |

**Key order as written:** `version, uid, title, created_at, modified_at,
section_order`. Unknown keys follow wherever the merge left them.

**Section order on load:**
1. Sections named in `section_order`, in that order (unknown uids ignored).
2. Then the remaining sections, in the order their folders sort by name.

---

## 4. Sections

### 4.1 `section.json`

Indent 2, written by the metadata merge.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `uid` | str | folder name | **Identity.** A section is its uid, never its folder name |
| `title` | str | `"Untitled Section"` | |
| `created_at`, `modified_at` | float | `0.0` | |
| `hidden` | bool | `false` | Storage-only; not shown in the section list |
| `parent_uid` | str \| null | `null` | The section this one is nested in. `""` reads as `null` |
| `default_template` | str | `""` | Template uid for new pages; `"none"` = plain pages; `""` = use the parent's |
| `page_order` | [str] | `[]` | Page uids in display order |

**Key order as written:** `uid, title, created_at, modified_at, hidden,
parent_uid, default_template, page_order`.

**Nesting** is `parent_uid` and nothing else:
- Folders stay flat on disk.
- After every `section.json` is read, broken links are cut where they break
  (`Notebook.normalize_section_parents`):
  - A section whose parent is missing goes to the top level. Sections nested
    inside it stay where they are.
  - In a cycle, the member that comes first in section order goes to the top
    level.
  - Walk each section upwards in section order, cutting at most one link per
    walk; the result does not depend on the order of the files.

### 4.2 Folder names

- **Name rule:** the folder for a new section is its title, NFKD-normalised.
  Control characters and `<>:"/\|?*` are removed, then leading and trailing dots
  and spaces are trimmed. An empty result becomes `Untitled`.
  - NFKD means `Übungen` is written as `U` + combining diaeresis. Compare names
    after normalising; never compare raw bytes against a title.
- **Clashes:** `-2`, `-3`, … are appended when another section's folder has the name.
- **Stable folder:** once a section has a folder, it keeps it across saves. Find
  it by the uid inside `section.json`, not by the name.
- **Renamed elsewhere:** a folder named after an old title (`Maths/` holding the
  section now called `Algebra`) is still that section. A rename on the desktop
  moves the folder; the phone keeps it, so its pages don't sync again. Both
  must cope with either.
- **Duplicate folders:** two folders whose `section.json` carry the same uid are
  one section, with pages from both. A sync can produce this. The folder whose
  name matches the title wins for metadata.
- **Folder without `section.json`:** its pages are still loaded. They go into
  the section whose title matches the folder name (a trailing `-N` removed), or
  else into a recovered section with uid `__recovered__:<folder name>` and the
  folder name as its title.

### 4.3 Which pages a section holds

- **Assigning a page file:**
  1. A page listed in some section's `page_order` belongs to that section.
  2. When several sections list it, it belongs to the one whose folder holds the file.
  3. Otherwise it belongs to the folder it sits in (see §4.2).
- **Order:** the `page_order` entries that have a file come first, in that order.
  Unlisted pages follow, sorted by file name. A uid in `page_order` without a
  file is ignored.
- **Duplicates:** when the same page uid is found twice, the file with the newer
  mtime wins.

---

## 5. Pages: `<page uid>.page`

Compact JSON, one object per page. **Keys are written in exactly this order**,
and the content keys come last:

```
uid, title, layout, background, background_image_path, ruler_style,
ruler_angle_deg, ruler_center_x, ruler_center_y, sheet_count, sheet_layouts,
created_at, modified_at, tags, links, [unknown keys, in file order],
strokes, text_boxes, media_items, frames, presentation_minutes
```

**Header-only reads depend on that order.** Listing a notebook must not parse
ink:
1. Cut the raw bytes at the first `,"strokes":`. It cannot appear inside a
   string, because quotes in strings are escaped.
2. Append `}` and parse the result. That is the page's header.
3. Only do this when the file ends with `}`. A file cut off mid-copy, or one not
   in the compact shape, is read whole instead.

### 5.1 Page fields

| Key | Type | Default when missing or invalid | Notes |
|---|---|---|---|
| `uid` | str | — | Must match the file name |
| `title` | str | `"Untitled"` | |
| `layout` | str | `"infinite"` | §5.2 |
| `background` | str | `"blank"` | §5.3. Unknown values read as `blank` |
| `background_image_path` | str \| null | `null` | Only for `custom`. **Machine-local**: the absolute path of the image on the computer that picked it, so other devices can't open it; draw plain paper then |
| `ruler_style` | str | `"off"` | `off`, `flat`, `protractor`, `triangle`. Desktop-only tool; keep, don't draw |
| `ruler_angle_deg` | float | `0.0` | |
| `ruler_center_x`, `ruler_center_y` | float | `120.0`, `110.0` | |
| `sheet_count` | int | `1` | Fixed layouts: how many sheets are stacked |
| `sheet_layouts` | [str] | `[]` | Format of sheet 2, 3, …; missing entries repeat `layout`; non-strings dropped, unknown strings read as `infinite` |
| `created_at`, `modified_at` | float | `0.0` | Negative or non-numeric reads as `0.0`. `modified_at` is stamped by a **real edit**, never by a save |
| `tags` | [str] | `[]` | `null` reads as `[]` |
| `links` | [{kind, uid}] | `[]` | `kind` is `page` or `section`; any other entry is dropped |
| `edited_on` | {kind, name} \| absent | absent | The device that last edited the page: `kind` is `phone`, `tablet`, `laptop` or `desktop`, `name` what that device is called. Stamped with `modified_at` on a real edit; a page only opened and saved keeps the one it had. Written where unknown keys go (before the content); readers that don't know it carry it as an unknown key |
| `strokes` | [Stroke] | `[]` | §6 |
| `text_boxes` | [TextBox] | `[]` | §7 |
| `media_items` | [MediaItem] | `[]` | §9 |
| `frames` | [Frame] | `[]` | §10 |
| `presentation_minutes` | float | `0.0` | |

### 5.2 Layouts and geometry

**Units.** Scene units are CSS pixels at **96 dpi**: 1 mm = 3.7795275591 px.
- y grows downwards.
- (0, 0) is the top left of the first sheet on fixed layouts, and the spine on
  infinite ones.

| `layout` | Paper |
|---|---|
| `infinite` | Unbounded in every direction; content centred on x = 0 |
| `semi_infinite` | Starts at (0, 0) and grows right and down |
| `a4_infinite`, `a5_infinite` | A column one A4/A5 sheet wide, endless downwards |
| `a4` (210 × 297 mm), `a5` (148 × 210), `letter` (215.9 × 279.4), `legal` (215.9 × 355.6) | Fixed sheets, stacked |

**Stacked sheets** (fixed layouts only):
- Sheet `i` takes its format from `sheet_layouts[i-1]` when present, else `layout`.
- Sheets are stacked top to bottom with a **20 px** gap.
- Each sheet keeps its own size; narrower sheets are centred on the widest one.
- Reference: `Page.sheet_rects()`.

**The title block** sits above every page's content and is not stored in the
file: 34 px margin + 41 px title line + 10 px gap + 22 px connections row +
24 px gap. Content written from outside starts at y = 131 (`Page.content_top_y`).

### 5.3 Backgrounds

| `background` | Paper |
|---|---|
| `blank` | Plain |
| `grid` | Square grid |
| `dot_grid` | Dots at the grid points |
| `lined` | Ruled lines |
| `cornell` | Cornell note layout |
| `squares` | Squares |
| `music_lines` | Music staves |
| `custom` | An image from `background_image_path` |

- The base spacing is **25 px**.
- Exact drawing (colours, Cornell margins, staves, zoom levels) lives in
  `src/core/paper_background.py`, the authority for how each one looks.

### 5.4 Stacking, and items drawn onto media

The desktop draws a page in this order (`CanvasScene.load_page`):
1. Media items, in list order, each with the strokes and text boxes whose
   `parent_uid` names it drawn on top of it.
2. Every other stroke, in list order.
3. Every other text box, in list order.

An item with a `parent_uid` is in its media item's coordinates: move it to the
media item's (`x`, `y`) and turn it by the media item's `rotation`. There is
no scaling and no clipping. A `parent_uid` naming no media item on the page is
ignored, and the item is placed on the page as it is. This is common: a PDF
annotated by hand has every stroke on it parented to the card.

---

## 6. Strokes

| Key | Type | Default | Notes |
|---|---|---|---|
| `uid` | str | required | |
| `color` | str | required | `#rrggbb` |
| `base_width` | float | required | Width at pressure 1 |
| `tool` | str | `"pen"` | `pen` or `highlighter` |
| `line_style` | str | `"solid"` | `solid`, `dashed`, `dotted` |
| `shape` | str \| null | `null` | Set when the stroke was snapped to a shape: `line`, `arrow`, `double_arrow`, `axes`, `triangle`, `rectangle`, `ellipse`, `curve`, `curved_arrow`. Changes how it is drawn (below) |
| `rotation` | float | `0.0` | Total turn already applied to the points. Bookkeeping only; do not rotate again |
| `parent_uid` | str \| null | `null` | The media item it was drawn onto: its points are then in that item's coordinates (§5.4) |
| `created_at` | float | `0.0` | |
| `filled` | bool | `false` | **Written only when true.** The closed centre line's inside is tinted |
| `fill_color` | str | — | **Written only when set.** Tint colour if not the stroke's own |
| `points` | [[x, y, pressure, t]] | required | Always last. `pressure` 0–1 (default `1.0`), `t` seconds since the stroke began (default `0.0`). Two- and three-element points are legal |

**Key order as written:** `uid, color, base_width, tool, line_style, shape,
rotation, parent_uid, created_at, [filled], [fill_color], points`.

**Rendering rules the phone must match** (`src/core/stroke_item.py`; the numbers
for every sample stroke are in `spec/render/strokes.json`, written by
`spec/make_render_golden.py`):
- **Centre line:** centripetal Catmull-Rom (alpha 0.5) through the points, one
  cubic per segment; two points give a straight cubic.
- **Width:** each point paints `base_width × (0.75 + 0.25 × pressure)`, at least
  0.4. That profile is smoothed by a moving average over ±8 points, and the
  line is stroked in overlapping chunks of 18 spans (advancing 14), each at its
  chunk's average width, with round caps and joins.
- **A single point** is a dot of radius `max(max(base_width × pressure, 0.4) / 2, 0.6)`.
- **Snapped shapes** use one width, `base_width × (0.75 + 0.25 × average pressure)`:
  - `line`: first point to last.
  - `arrow` / `double_arrow`: first to last point, with an open V head at the end
    (and the start). Head length `min(max(0.24 × length, 2.4 × width + 6), 0.55 × length, 44)`,
    barbs at 27°.
  - `axes`: points are arm A's tip, the origin, arm B's tip, then the tips of any
    further arms (2D axes have four, 3D axes three). Each arm gets a head, except
    one that carries an earlier arm on past the origin (the dot product of their
    directions is at most -0.9999): that is the axis's negative end.
  - `triangle`, `rectangle`, `ellipse`: a closed polygon through the points.
  - `curve` / `curved_arrow`: a smooth spline at constant width; `curved_arrow`
    adds a head along the last stretch of the curve.
- **Theme ink:** `#000000` and `#ffffff` mean "the default ink" and follow the
  theme (black on light paper, white on dark). A colour deliberately picked as
  black or white is stored as `#010101` or `#fefefe`.
- **Highlighter:** drawn in its colour at alpha **90/255**.
- **Fill:** the tint is alpha **70/255** of `fill_color`, or of the stroke colour.
- **Dashes:** dashed = 6 on, 4 off; dotted = 1.2 on, 3.2 off, in units of pen
  width. The pen is `base_width × average raw pressure` (at least 0.4), drawn
  along the centre line with round caps.
- **Smoothing** is the desktop's adaptive Catmull-Rom with round caps
  (`stroke_item.py`, `_bezier_spans`).

---

## 7. Text boxes

| Key | Type | Default | Notes |
|---|---|---|---|
| `uid` | str | required | |
| `x`, `y`, `width`, `height` | float | `0.0`, `0.0`, `220.0`, `80.0` | Scene units |
| `rotation` | float | `0.0` | Degrees clockwise around (`x`, `y`), the top-left corner. Text starts at (`x`, `y`) with no margin |
| `html` | str | `""` | Qt rich text, §7.1 |
| `parent_uid` | str \| null | `null` | The media item it sits on: `x`, `y` are then in that item's coordinates (§5.4) |
| `auto_width` | bool | **`false` when missing** | True: the box widens to fit its text (cap 520 px) instead of wrapping at `width`. New boxes are written with `true` |
| `created_at`, `modified_at` | float | `0.0` | |
| `equations` | {id: tree} | `{}` | **Written only when non-empty.** §8 |

**Key order as written:** `uid, x, y, width, height, rotation, html, parent_uid,
auto_width, created_at, modified_at, [equations]`.

### 7.1 The HTML dialect

The `html` is what Qt's `QTextDocument.toHtml()` writes, plus one addition (the
equation span below). The file is the full document.

**Document shape:**
- A fixed `<!DOCTYPE…>` and `<head>` with a `<style>` block, which readers ignore.
- The `<body style="…">` names the box's **written font**. The desktop writes
  `font-family:'Adwaita Sans','Penultimate Emoji'; font-size:10pt`. Every size
  is relative to it.

**What a reader must render:**

| Element | Meaning |
|---|---|
| `<p style="…">` | A paragraph. Read `margin-*`, `-qt-block-indent:N` (N indent steps), `text-indent`. `-qt-paragraph-type:empty` marks an empty line |
| `<span style="…">` | `font-size:Npt`, `font-weight:N` (600+ = bold), `font-style:italic`, `text-decoration: underline / line-through`, `color:#rrggbb`, `background-color:#rrggbb` |
| `<ul>` / `<ol>` with `-qt-list-indent:N` | Lists, nesting by `-qt-list-indent`. `<li class="checked">` / `"unchecked"` are checklist items (☒ / ☐) |
| `<table>` | Tables with `border`, `cellspacing`, `cellpadding`, `width="N%"` and `border-collapse:collapse` / `border-color` in `style`; cells hold paragraphs. A `<td width="N%">` (or px) fixes its column's share; the first such cell in a column counts. Missing attributes take Qt's defaults: border 0, cellspacing 2, cellpadding 0, width as the content needs. Columns are sized as Qt's `layoutTable` does |
| `<a href>` | Links (http, https, mailto) |
| `<br />` | Line break inside a paragraph |
| `<img src="eqn:<id>" …/>` | An inline equation from the box's `equations[id]`. `style="vertical-align: middle;"` means centred on the line; without it, baseline. It may be wrapped in a `<span style>` giving the formula's own size or colour |

**Laying it out:**
- Layout happens at **96 dpi**, whatever the screen: 1 pt = 96/72 px.
- Text with no colour of its own is theme ink.
- Fonts: bundle Adwaita Sans and the emoji font, so text wraps at the same widths
  as on the desktop.
- A `<p style="-qt-paragraph-type:empty">` is one empty line: its `<br />` is not
  a second one. Elsewhere a trailing `<br />` does start a new line.
- An empty line directly before a `<table>` takes no room (Qt hangs the table on it).
- Text wraps at spaces, and inside a word when one word is wider than the line,
  so a table column is never narrower than its widest letter.
- Tables (`<table>` above): reference `QTextDocumentLayoutPrivate::layoutTable`.
  Row heights are rounded to whole pixels; a collapsed table's top keeps a whole
  border's width where its sides keep half. `spec/render/tables.json` holds where
  Qt puts the cells of a few tables (`spec/make_table_golden.py`).

**Writing it back:**
- A box the phone did not edit keeps its `html` **byte-identical**.
- An edited box is written in the same dialect, as Qt would write it
  (`QTextHtmlExporter`, Qt 6.11): attributes, css properties and their order,
  lists opened at their first item and closed at their last, a span only where
  the text departs from the body's font. `QtHtmlWriter.kt` is the port.
- **A table is written back from its own source**, whole, with the empty line it
  hangs on. It can be deleted, not changed.
- **Only html that is understood whole is edited.** The reader says so
  (`RichText.complete`); a box with a tag, attribute or property it does not
  know (an ordinary picture, a `-qt-table-type: root` frame) stays read-only
  rather than lose it.
- Equations are dropped from `equations` when the edit removed their marker. An
  entry no marker pointed at before the edit is kept.
- The size is the desktop's: with `auto_width`, the longest unwrapped line + 1,
  from 60 to 520 and no further than 3 short of the paper's right edge; over 40
  lines or with a table, `auto_width` goes false. Height is the text's, at least 24.
- What typing, Return, Backspace, Tab, Markdown marks and the formatting commands
  do is recorded from the desktop's own text box in `fixtures/text_edits.json`
  (`spec/make_text_edit_golden.py`); with `--notebook` it records every box of a
  notebook of yours, for `./gradlew :format:test -Dtext_edits=<file>`.

---

## 8. Equation trees

`equations` maps an 8-hex id to a tree. Every node is an object with a `type`.
A **Row** (`{"type":"row","children":[…]}`) is every slot.

| `type` | Fields | LaTeX |
|---|---|---|
| `row` | `children: [node]` | a run |
| `atom` | `text`, optional `latex` (source token when it differs from the glyph) | `x`, `\alpha` |
| `frac` | `num`, `den` | `\frac{}{}` |
| `root` | `radicand`, optional `index` | `\sqrt[n]{}` |
| `script` | `base`, optional `sup`, optional `sub` | `x^{}_{}` |
| `bigop` | `op` (`\sum`, `\int`, `\prod`, …), optional `lower`, `upper` | `\int_{}^{}` |
| `limit` | `op` (`\lim`, …), `var`, optional `to` | `\lim_{x\to a}` |
| `stack` | `base`, optional `over`, `under` | `\overset{}{}` |
| `brace` | `body`, `over` (bool), optional `label` | `\overbrace{}^{}` |
| `xarrow` | `above`, `left` (bool), optional `below` | `\xrightarrow{}` |
| `wrap` | `kind` (`boxed`, `cancel`, `pmod`, letter styles), `body` | `\boxed{}` |
| `accent` | `kind` (`hat`, `bar`, `vec`, `dot`, `tilde`, `overline`), `nucleus` | `\vec{}` |
| `matrix` | `delim` (`matrix`, `pmatrix`, `bmatrix`, `vmatrix`, `cases`), `rows: [[row]]` | `\begin{pmatrix}` |

- Every field holding a node other than `atom` holds a `row`.
- Layout reference: `src/core/math_layout.py`. `spec/render/math.json` holds the
  box tree it builds for every sample equation (`spec/make_math_golden.py`).
- Tree model and the LaTeX round trip: `src/core/math_model.py`.

An entry in `equations` that no `eqn:` marker uses is legal. Keep it.

---

## 9. Media items

| Key | Type | Default | Notes |
|---|---|---|---|
| `uid` | str | fresh id | |
| `kind` | str | `"image"` | `image` or `pdf`; anything else reads as `image` |
| `x`, `y` | float | `0.0` | |
| `width`, `height` | float | `320.0`, `220.0` | At least `1.0` |
| `rotation` | float | `0.0` | Degrees clockwise around (`x`, `y`), the top-left corner |
| `source_path` | str \| null | `null` | **Machine-local**, where some device last found the file. Ignore it; never write a phone path into it |
| `asset_path` | str \| null | `null` | `assets/<sha256>.<ext>`, relative to the notebook |
| `asset_sha256` | str \| null | `null` | |
| `pdf_source_uid` | str \| null | `null` | Groups the cards cut from one PDF |
| `pdf_page_count` | int | `1` | At least 1. Non-numbers read as 1 |
| `page_index` | int | `0` | The PDF page this card shows, from 0. Non-numbers read as 0 |
| `tikz_source` | str \| null | `null` | TikZ this diagram was drawn from (the asset is its PDF) |
| `created_at`, `modified_at` | float | `0.0` | |
| `highlights` | [Highlight] | `[]` | **Written only when non-empty** |

**Key order as written:** `uid, kind, x, y, width, height, rotation,
source_path, asset_path, asset_sha256, pdf_source_uid, pdf_page_count,
page_index, tikz_source, created_at, modified_at, [highlights]`.

**A PDF card is one page of a PDF**, drawn to fill its rect.
- **Highlight:** `{"page", "color", "start", "end", "rects"}`, marking characters
  `start..end` (inclusive) of that PDF page.
- **Rects:** one per line, `[x, y, w, h]` as fractions of the page from its top left.
- **Drawing:** paint the rects at alpha 90/255. There is no need to read the
  PDF's text.

**Assets:**
- An asset is named by the sha256 of its bytes and the original extension.
- It is written once and never modified, so two devices cannot disagree about one.
- A page may arrive before its asset: draw a placeholder and pick the file up
  when it lands.

---

## 10. Frames (presentations)

**Fields:** `uid, title, x, y, width, height, reveal (instant | replay), notes,
duration`.
- Floats default to `0.0`.
- An unknown `reveal` reads as `instant`.
- A negative `duration` reads as `0.0`.
- A missing uid gets a fresh one.

The phone does not present. It keeps frames and writes them back unchanged.

---

## 11. `agenda.json`

Indent 1.

```json
{"version": 1, "todos": [Todo], "events": [Event]}
```

**Todo:** `text, done_at, uid, edited, rank, created`.
- `done_at` is `0.0` while open.
- `rank` is a float; the list is sorted by it, stably. A new to-do goes on top:
  the lowest rank - 1.
- `created` never changes after the to-do is made. Missing (an older file): it
  is `edited`, and is written so from then on.
- A to-do ticked before today is dropped when the file is written.

**Event:** `day, start, end, title, uid, edited, location, notes, repeat, every, skip`.
- `day` is an ISO date (`YYYY-MM-DD`).
- `start` and `end` are minutes after midnight.
- `repeat` is `""` or `day`, `week`, `month`, `year`, every `every` of them
  from `day`, except the dates in `skip`.
- **Monthly** repeats fall on the same day of the month.
- **Yearly** repeats fall on the same date; 29 February only in leap years.
- **Dropped on write:** past one-off events, and past `skip` dates.
- Reference: `src/io/agenda.py`.

**Merging** when two devices both changed it is per list, by uid:
- A uid present in the base but gone from one side stays deleted.
- A uid on both sides: the later `edited` wins.
- A uid new on either side is kept.
- Order: ours, then theirs' new items.

---

## 12. Derived and side folders

### `.index/<page uid>.json` (compact)

The desktop's handwriting recognition result. The phone reads it for search and
never writes it. What a search finds, in it and in typed text, is the same on
both: `fixtures/search.json` (`spec/make_search_golden.py`).

```json
{"version":1,"page_uid":"…","model":"ppocrv6-…","disk_digest":"<sha256 of the page file>",
 "fingerprint":"…","indexed_at":1795…,"lines":[{"kind":"text","text":"Ableitung",
 "rect":[x,y,w,h],"conf":0.91,"strokes":["<stroke uid>",…]}]}
```

- An entry with any other `version` is ignored.
- If `disk_digest` differs from the page file's current sha256, the entry may be
  stale. Still use it, since the ink may not have changed, but expect the
  desktop to refresh it.

### `.templates/<uid>.json` (compact)

```json
{"name": "…", "includes_content": true, "page": {…page fields…}, "title": "…"}
```

- `page` is a page without its identity keys (`uid, title, created_at,
  modified_at, tags, links`). Without content, it also lacks the content keys.
- `title` is present only when it holds fill-ins.
- Fill-ins in the title and in text box html are replaced when a page is made
  from the template: `{{date}}` → `23 Nov 2026`, `{{weekday}}` → `Monday`,
  `{{section}}` → the section's title, `{{n}}` → the page's number. Month and
  weekday names follow the device's language (the desktop uses the system
  locale through `strftime`).

### `.trash/<uid>.json` (compact)

This is the only copy of what it holds, so it always syncs.
- **Page entry:** `{"version":1,"kind":"page","uid","title","deleted_at",
  "section_uid","section_title","page_index","page":{…}}`.
- **Section entry:** `{"version":1,"kind":"section","uid","title","deleted_at",
  "section":{…section.json…},"pages":[…]}`.
- Entries older than 30 days may be purged.

### `.history/`

Version history, derived and local. It is excluded from sync and may live
outside the folder (`~/.local/share/penultimate/history/`).
- `objects/ab/cdef…` hold zlib-compressed page JSON, addressed by the sha256 of
  the page bytes. Object files are **extension-less** on purpose, so nothing
  reads them as pages.
- `snapshots/<id>.json` are manifests:
  `{"version":1,"created_at","label","workspace":{…},"sections":{uid:{title,hidden,page_order}},"pages":{uid:{hash,size,title,section_uid[,edited_on]}}}`.
  `edited_on` is copied from the page when it has one.
- A snapshot labelled `overruled` holds one page only (empty `workspace` and
  `sections`): a side a page merge settled a clash against (§13). In a run of
  snapshots holding the same bytes, that label wins over the run's first.
- Each device keeps its own history.

---

## 13. Living in a synced folder

**Conflict copies are never pages.** A file is a conflict copy when its name
contains any of:
- `.penultimate-conflict-` (ours)
- `.sync-conflict-` (Syncthing)
- ` (conflicted copy` (Dropbox)
- `_conflict-` (Nextcloud, ownCloud)
- ` (case conflict` (Dropbox)

They keep the `.page` extension. Every walk of a section folder must skip them;
they are offered to the user as conflicts instead.

**Page write guard:**
- **Remember:** the app records each page file's `(mtime_ns, size)` and the
  sha256 of the bytes it last read or wrote.
- **Check before writing:** if the file on disk no longer matches (same bytes
  with new metadata is not a change), another device wrote it.
- **Merge it** (the phone; the desktop doesn't yet): as a page changed on both
  sides, below, over the page last read or written. The version that lost a
  clash goes to the device's history.
- **Park it**, where it isn't or can't be merged: move that copy aside as
  `<uid>.penultimate-conflict-YYYYmmdd-HHMMSS[-n].page`, then write ours under
  the real name.
- **Pages only:** metadata files are never parked; they merge.

**Metadata merge** applies to `workspace.json` and `section.json`, three ways:
- *base* is what the file held when we last read or wrote it, *ours* is what we
  would write, *theirs* is what is on disk now.
- A field we have not changed since *base* takes theirs; a field we changed is ours.
- Lists (`section_order`, `page_order`) are woven rather than replaced: entries
  the other side added land after their nearest neighbour, and entries we
  deleted stay deleted.
- Unknown keys are kept.
- Reference: `src/io/sync.py:merge_metadata`; `agenda.json` merges per to-do
  and event by uid instead (`src/io/agenda.py:merge`). A merged file is written
  `indent=2`, `ensure_ascii=False`.

**Syncing with a cloud folder** (`src/io/cloud_sync.py`): per file, the state
remembers the sha256 and `(mtime_ns, size)` it had here and the revision it had
there when both sides last agreed. Changed on one side → copied over; deleted on
one side and unchanged on the other → deleted; changed on both → identical
bytes are agreed, metadata and agenda merge, a page merges item by item,
assets are taken as equal, anything else is ours.
No memory → nothing is deleted.
A file another device changed after the round listed the cloud folder is left
for the next round, never written over or deleted. So is one renamed or deleted
here meanwhile, or that the drive refuses, and the other files still go.

**A page changed on both sides** (`src/io/page_merge.py:merge_page`) merges
over the copy both last agreed on, kept per device beside the state as
`<state>.bases/<sha256>` (pruned to the digests the state still names):
- `strokes`, `text_boxes`, `media_items`, `frames`: per item by `uid`. Changed,
  added or deleted on one side → that side's; the same on both → agreed. Order:
  if our order of the items all three hold is the base's, theirs is the
  arrangement and ours' new items are woven after their nearest predecessor;
  otherwise the reverse.
- `tags`, `links`: as sets: what either side added or removed.
- `modified_at`: the later one. `edited_on`: the newer page's (by
  `modified_at`, a tie to ours). Any other key: three-way as one value.
- A clash is settled, never parked: an item changed on one side and deleted on
  the other stays, changed (**an edit beats an erase**); an item or value
  changed differently on both goes to the newer edit: the items' own
  `modified_at` when both have one and they differ, else the page with the
  later `modified_at`, a tie to ours. The side that lost is handed to the
  device's history whole, labelled `overruled` (§12), and the round reports
  the page as `overruled`.
- Only items that can't be lined up (one without a uid, or a repeated uid), or
  no kept base → ours under its name and theirs as a conflict copy.
- The merge is written as the apps write a page: compact, `ensure_ascii=True`,
  keys in ours' order with theirs' new ones after, the content keys last. Refused outright: a different notebook uid in
the cloud, workspace.json missing on either side, most known files gone from
one side. `spec/sync_scenarios/scenarios.json` (`spec/make_sync_scenarios.py`)
holds rounds run by the desktop's own engine, with what each side holds after.

**Writer rules the phone keeps:**
1. **A page that was only opened is never written.** Write only after a real
   edit, and stamp `modified_at` only then.
2. Write the keys in the documented order, with the content keys last. Pages are compact.
3. Never modify a file under `assets/`; a new image is a new file.
4. An unedited text box keeps its html byte-identical (§7.1).
5. Keep unknown keys.
6. Don't add keys the desktop doesn't write. `edited_on` (§5.1) is one it writes.
7. Never write a device path into `source_path`.
8. Write atomically (§2).
