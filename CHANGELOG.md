# Changelog

Notable changes to Penultimate. Versions follow [semantic versioning](https://semver.org),
loosely — while the app is pre-1.0, the minor number moves when a release adds
features and the patch number when it only fixes them.

Formal version tracking starts at 0.3.0. Earlier entries are reconstructed from
the git history and are summaries rather than complete lists.

## [0.8.1] — 2026-07-28

### Added
- **Print, and export as PNG or SVG.** Export offered exactly one format, and
  there was no way to reach a printer at all. **Ctrl+Alt+P** — or *Settings →
  Print…*, or *Print Page/Section…* in the sidebar's right-click menu — opens a
  print preview, which matters here because paper almost never matches a note
  page's proportions: each page is scaled to fit the paper and centred, and the
  preview is where you see that before spending ink. Export's save dialog now
  carries a format list rather than a fixed `.pdf`, so the same flow writes PDF,
  PNG (at 2x for crisp ink) or SVG; picking the format and picking the name are
  one step. Neither image format has pages, so exporting several writes
  numbered files beside the name you chose.

- **Emoji render.** Typing one used to leave a blank gap: Qt can only draw
  colour emoji from bitmap or outline fonts, and current distributions ship
  Noto Color Emoji in the COLRv1 format only — which Qt measures, lays out, and
  then paints as nothing. The app now carries its own copy (Noto Color Emoji's
  bitmap build, renamed so it can be named unambiguously next to the system
  one) and names it behind every font it uses, so emoji appear in notes, page
  titles, tags, the sidebar, search results and the panels. Text without emoji
  measures exactly as it did before.

### Changed
- **Selection handles hold their size as you zoom.** They were drawn in canvas
  units, so the corner grips and the rotation handle were specks at 40% and
  slabs covering the ink at 400% — and the ruler's grab dots drifted away from
  the grab radius, which was always measured in screen pixels. Handles, the
  delete button, the ruler dots and the rotation dial are now sized in screen
  pixels at every zoom level, and the dial's protractor stays legible instead
  of scaling off the edge of the window.

- **Version history has its own panel.** Its four settings were four rows of
  chips in the settings popup — a wall of numbers in a menu that is meant to be
  skimmed. **Settings → Version History → History & Backups…** now opens a
  glass card of its own with the snapshot interval, how long versions and
  deleted pages are kept, and the disk budget as sliders, since all four are
  ranges rather than modes. A slider commits when you let go of it, not on
  every step you drag past, so sweeping retention down to 1 day and back no
  longer prunes the store on the way.

### Fixed
- **Shapes got thinner the moment they snapped.** Hold-to-snap replaced your
  ink with a clean shape drawn at `base_width × average pressure`, but freehand
  ink is never painted thinner than 75% of its base width no matter how light
  the pressure. A line held at a normal stylus pressure of 0.35–0.5 therefore
  came back 1.75–2.4x thinner than the stroke it replaced, which reads as the
  shape having shrunk. Snapped shapes now use the same width curve as the ink
  they replace, so only the geometry changes. (The geometry itself was already
  faithful — measured at 1.000x for rectangles and lines and 0.999x for
  ellipses.)
- **PDF pages that stayed on "Loading PDF…".** A card asks for its pixels the
  first time it is painted, but skipped the request on scenes being rendered
  offscreen for an export. The pan render buffer, added in 0.8.0, is flagged
  the same way — and it paints the first frame a card is ever visible in, so
  the one paint that was supposed to place the order never did. The card's
  cached frame then held that placeholder, and only a redraw the buffer could
  not serve — starting a stroke, dragging something — would finally load it.
  Export scenes are now marked as such explicitly, and a card on the canvas
  loads as soon as it is on screen.
- **Panning and zooming a page with PDFs on it.** Each card kept a
  device-resolution copy of itself to make panning cheap, which the render
  buffer has done for the whole viewport since 0.8.0 — leaving the copy to
  claim up to 138 MB across six cards (evicting the stroke caches that do earn
  their keep) and to be rebuilt from scratch every time the zoom settled.
  Beyond about 1.4x zoom Qt gave up caching a card whole and rebuilt part of it
  every single frame. Dropping the per-card copy holds a redraw flat at ~5 ms
  from 1x to 3x zoom, where it used to climb from 5.8 ms to 10.5 ms, and caps
  the worst pan frame at 3.2 ms instead of 10.2 ms.

## [0.8.0] — 2026-07-27

### Added
- **Deleting a page or a section is no longer permanent.** Both used to remove
  the files there and then, and undo did not survive a restart — one misclick
  and a term of notes was gone. Deletions now move into a `.trash/` folder
  inside the notebook, reachable from **Recently Deleted** at the bottom of the
  sidebar, which stays hidden until there is something in it. Restoring a page
  puts it back in its original section *at its original position*, or in a
  section named after where it came from if that one was deleted too; restoring
  a section brings back every page in order. Entries older than 30 days are
  cleared when the notebook opens, and anything can be deleted for good from
  the panel.

- **Every page keeps a history you can go back through.** Deleting was the
  loud way to lose work; quietly editing a page and letting autosave write over
  it was the other, and undo has never survived a restart. The notebook now
  stores snapshots of itself — when it opens, at most every 15 minutes while
  you are actually working, before a bulk delete or an import, and on quit —
  and right-clicking a page offers **Page History…**, a list of its stored
  versions with a thumbnail of each. Restoring one puts that version back on
  the page; the current state is snapshotted first, so a restore you did not
  mean is itself undoable. Versions are kept for a week by default and are
  cheap: pages are stored compressed and shared between snapshots, so a page
  you have not touched costs nothing to keep and a day's editing runs to a few
  hundred kilobytes. **Settings → Version History** carries the interval, how
  long to keep versions, a disk budget with a live reading of what history is
  actually using, and a switch to store it outside the notebook folder so it
  never syncs with it.
- **Export Copy** in the settings zips the entire notebook — pages, assets and
  trash — into a single file you can put on another disk. Version history
  answers "I broke this page"; this answers "I lost the machine".

### Fixed
- **Panning is fast on a display at 125%, 150% or 175% scaling.** The buffer
  that makes a pan cost one copy instead of a full redraw only worked at 100%
  and 200%, and switched itself off at everything in between — which is what
  most laptops actually run. It works at any scaling now: a pan measures 0.33 ms
  a frame at 125% where it used to take 3.4 ms, and the frame it produces is
  identical, pixel for pixel, to one drawn from scratch. The reason it was
  limited is that a rasterized buffer can only be moved by whole screen pixels,
  and at 125% scrolling by one pixel moves the page by one and a quarter; the
  quarter is now accounted for rather than avoided.
- **The page background is sharp on a scaled display.** Grid, dots, squares and
  ruling are drawn by repeating one pre-rendered patch of the pattern, and that
  patch was being rendered at the size the window *reports* rather than the
  size it is actually shown at — so on any display above 100% the system
  stretched it, and the lines came out soft and slightly uneven. Noticeable at
  200%, worse at 125% where the stretch does not divide evenly. Drawing the
  background also got about twice as fast at fractional scaling as a result.
- **Nothing stored inside the notebook folder can masquerade as your notes.**
  Loading a workspace read *every* directory in it looking for pages and kept
  whichever copy was newest, so a stored page could quietly replace the live one
  or bring a deleted page back as a "Recovered" section. Folders beginning with
  a dot are now skipped — the trash above depends on it.
- **A formula copied out of the equation editor pastes as a formula.** Copying
  from inside an equation puts its LaTeX on the clipboard too, so the same
  `Ctrl+C` is worth something in another app — but pasting back into ordinary
  text took that plain text, and a copied matrix landed as
  `\begin{bmatrix} & \\ & \end{bmatrix}` in the middle of a sentence. Such a
  paste now rebuilds the rendered equation, in the same text box or any other.
- The README described autosaves as going to
  `~/.local/share/penultimate/autosave/`. They have never gone there; the
  constant naming that folder was dead code and has been removed, and the README
  now describes the atomic write into the workspace that actually happens.

## [0.7.0] — 2026-07-26

### Added
- **The ruler moves under a pen or a finger.** Its two handles only ever
  answered the mouse — with a stylus in hand the ruler could be turned on but
  not placed, which is most of what a ruler is for. Pen and touch now grab them
  too, with a target sized to the device rather than to a mouse hotspot.
- **Graph View and Presentation open from the settings panel.** Both were
  keyboard-only (`Ctrl+G`, `Ctrl+Shift+P`), so unless you had read the tour you
  had no way of knowing they existed. They sit beside the plotter now.

### Fixed
- **Resizing or rotating a selection no longer deforms the ink.** Keeping a
  selection on the page clamped every stroke *point* to the page edge
  individually: a shape grown past the margin silently stopped growing, and a
  rotated one came back kinked, with points piled up tightly enough that the
  curve through them zigzagged. Ink can only move rigidly, so the whole
  selection is now offered one shift instead — and something too big to fit is
  left overflowing rather than crushed.
- **The same, for the drag after a hold-to-snap.** Resizing a freshly snapped
  shape before lifting the pen ran through the same clamp, which turned an
  oversized square into an arbitrary quadrilateral and a circle into the page
  border itself.
- **Rotating and scaling a selection is smooth.** Both dragged the whole
  stroke's geometry through a per-frame rebuild while the device cache re-rendered
  it — off-screen parts included — at every step: 21 ms a frame for an 800-point
  stroke, 87 ms at 2000. A scale now rides the item's own transform where a
  rotate already did, and the cache steps aside for the drag. Measured 21 → 8.4 ms.
- **Large or rotated strokes no longer tear into fragments.** The guard that
  keeps a stroke's cached pixmap inside what the driver will allocate measured
  the shape before its rotation and ignored the screen's pixel ratio, so on a
  HiDPI display a rotated stroke crossed the real limit at half the size the
  guard was watching for.
- **The OS cursor stops flashing through the pen one.** Hovering re-pushed the
  application cursor on every tablet event — hundreds a second — and each push
  left the stack empty for the instant in between. The eraser also rebuilt its
  cursor pixmap from scratch on every one of those events.

## [0.6.0] — 2026-07-25

### Added
- **Copy and paste part of an equation.** Editing a formula, you could copy the
  whole thing as a block or nothing at all — rebuilding a subscript you already
  had two lines up meant typing it again. Select a run inside a formula with
  `Shift`+arrows, by dragging across it, or with `Ctrl+A` (press it again to
  take in the enclosing fraction/root/script), then cut, copy and paste it: back
  into the same formula, into a different one, or over a selection to replace
  it. Double-clicking selects the box you land in.

  A selection is always a run of side-by-side terms in one box — "half a
  numerator and half a denominator" isn't a thing a formula can hold — so
  reaching across a construct takes the whole construct, and pressing `/` or `^`
  with something selected makes it the numerator or the base.

  A copy also leaves plain latex on the clipboard, so the same `Ctrl+C` is worth
  something in a LaTeX document or a terminal, and latex copied from elsewhere
  parses on the way in.
- **`penultimate update`.** Updating used to mean remembering to pull, and then
  remembering that the dependencies might have moved. The command fetches,
  fast-forwards and reinstalls in one go, shows you the commits it is about to
  take, and refuses to touch a checkout with uncommitted changes.
  `penultimate update --check` reports without changing anything, and
  `penultimate version` says what you are running.
- **The highlighter has its own colour.** Picking a colour for the highlighter
  no longer repaints the pen you were just writing with — each keeps its own,
  alongside the widths they already kept separately. "Automatic" ink stays a
  pen idea rather than offering a black highlighter, and the highlighter has no
  dash-style menu: a dashed highlighter reads as a mistake, not a mark-up.
- **Double-clicking a text box switches to the text tool.** Doing it with the
  select tool already dropped a caret in the box, but the toolbar kept claiming
  "select" while you typed. It now says what the canvas is actually doing.

### Changed
- **The accent colours are swatches, not names.** "Clay", "Sage", "Indigo" set
  an expectation each hue then had to live up to, and took two rows of chips to
  say it. Settings › Accent Colour now shows the colours themselves in one row —
  the selected one wears a ring, the last swatch opens the picker and previews
  whatever custom colour is live. The names are still there as tooltips.

### Fixed
- **The axis marks around a snapped shape line up with it.** The four ticks
  that say a held shape has come onto a canvas axis were hung on the shape's
  rotation pivot — the average of the points you drew, which for anything
  hand-drawn sits wherever the samples happened to bunch up. On a rectangle
  that put them a tenth of its width off-centre, so the thing meant to confirm
  the shape was square looked crooked. They now sit on the shape's own box, an
  equal margin off every edge.
- **The equation `\command` suggestions follow the canvas.** The popup is a
  floating window pinned to a spot on the page, and panning or zooming used to
  leave it parked where the page no longer was.
- **The window can be resized again.** A single row of toolbar controls is
  naturally wider than a 1366-px laptop screen, and Qt turns that into a hard
  minimum for the whole window — so it opened partly off-screen, could not be
  tiled or shrunk, and on Wayland fought the compositor for its size (which
  showed up as pan and zoom "rebounding"). The bar now collapses as it narrows:
  the width readout and zoom percentage go first, then the ruler, insert,
  undo/redo, spell-check and background controls move into a `⋯` menu, so the
  window closes down to about 900 px with nothing unreachable.
- **The window reopens where you left it**, at a size that fits the screen it
  opens on, instead of always at a fixed 1280×800.
- **The app icon shows up on Arch and other distro-packaged setups.** The icon
  was an SVG, which Qt can only draw with its svg plugin — a separate package
  on some distros, and without it the window got the toolkit's blank default.
  It is a PNG now, it is the actual brand icon rather than the placeholder it
  had been since the rebrand, and the installer registers it in the icon theme
  with a `StartupWMClass` so taskbars match the window to it.
- **Losing a text box with a formula open no longer takes the app with it.**
  The caret in an equation blinks on a clock of its own, and that clock kept
  running after the box it was drawn in had gone — the next tick repainted
  something that no longer existed, which Qt answers by closing the app on the
  spot. Switching page, undoing the box away, or quitting mid-equation could
  all do it.
- **A text box is no longer selected and editable at the same time.**
  Double-clicking one with the select tool drops the caret in, as before; a
  click after that used to raise the selection handles while leaving the box
  typeable. Clicking inside now moves the caret (and double-clicking selects a
  word, or re-opens an equation), while clicking away commits the edit and goes
  back to selecting.

## [0.5.0] — 2026-07-22

### Added
- **A connections row under every page title.** Tags and links now live in a
  row of chips below the title, with a `+` that is there even when the row is
  empty — linking two pages no longer means finding somewhere to put a text box
  and typing `[[Brackets]]` into it. The `+` opens a search over every page,
  section and tag in the notebook; type something new to coin a tag. Click a
  chip to follow it, or its `×` to take it off. Links made here are stored by
  id, so renaming a page does not break them, and they show up in the graph
  view alongside the inline ones. Typing `[[links]]` and `#tags` into your notes
  still works exactly as before.
- **Pick the app's accent colour.** Settings offers clay (the original), sage,
  indigo, plum, amber and slate, plus a colour picker for anything else. The
  choice carries through everything that was coral: the active tool, the
  selected page, chips, the width slider, selection outlines and link chips.
  Whatever you pick, its tinted backgrounds and text shades are derived from it,
  so the whole set stays in balance in both light and dark.
- **The sidebar can sit on the right.** Settings › Sidebar Side. The hover strip
  that collapses it moves with it and points the right way.

### Fixed
- **Zooming the graph view no longer drifts sideways.** A wheel gesture eases
  over many small steps, and each one re-measured the point under the cursor
  from an already-rounded scroll position, so the error compounded — ten notches
  slid the graph roughly 260 px off the point being zoomed into. The anchor is
  now fixed once at the start of the gesture and the scroll offsets are rounded
  rather than truncated; the same ten notches now drift under a pixel.
- Quitting with the settings panel still open could crash on the way out.
- **Copy and paste now carries inline equations.** An equation's model lives in
  a per-text-box registry, not in the document, so a plain rich-text copy pasted
  an empty glyph — nothing at all in a different text box. Copy, cut and paste
  now ride the models alongside the text and re-key them on paste, so a pasted
  equation is a fully independent copy (editing it no longer changes the
  original) and survives crossing between text boxes.
- **A way back to theme-adaptive pen ink.** Picking any pen colour turned off
  the ink that follows the light/dark theme, with no way to switch it back on;
  the colour menu now has an **Automatic** entry that restores it (black on
  light, white on dark).

## [0.4.0] — 2026-07-22

### Added
- **Rotation snaps to the canvas.** Rest the rotate handle within a few degrees
  of a quarter turn for half a second and it latches there exactly — 90° is now
  reachable, not just approachable. A protractor around the pivot shows where
  the turn started, where it is, and which axis it is about to take; Shift
  turns in 15° steps instead. The same latch applies while you hold and turn a
  freshly snapped shape.
- **Rotations are remembered.** Turn something upright and it still reads 90°
  the next time you grab it, rather than starting over at 0°.
- **Canvas tick marks while turning a snapped shape**, fading in as it comes
  level or upright and going solid the moment it latches — the difference
  between nearly and exactly, which the eye cannot see on its own. They sit
  clear of the shape rather than crossing it, so nothing is drawn over your ink.

### Fixed
- **Stray dashed selection outlines could be left behind on the canvas.** A
  press whose release never arrived — palm rejection, a stylus button, a tool
  switch mid-drag — started a second lasso and orphaned the first, with nothing
  left owning it to take it back out. Removing any of the transient overlays
  now also repaints the area they occupied, so their pixels cannot survive in
  the viewport buffer either.
- **Hold-to-snap now works with a stylus.** A pen is never perfectly still, and
  every tremor sample both restarted the countdown and piled onto the end of
  the stroke, so the hold often never completed — and when it did, the shape
  was being read with a knot tied in its tail. The countdown now survives small
  movements, the resting samples are trimmed before recognition, and a ring at
  the nib shows how long is left. A hold that finds nothing keeps looking
  instead of going quiet.

### Changed
- **The add-sheet button on fixed page formats now always adds a sheet.**
  Picking a format other than the current one used to create a whole new page
  in the section; it now stacks another sheet onto the page you are on, at that
  format's real size — an A5 sheet under an A4 one is genuinely smaller, and
  narrower sheets sit centred in the stack. Its menu is glass now, too, instead
  of a stock Qt dropdown.

## [0.3.0] — 2026-07-21

### Added
- **Guided tour.** A four-step core chapter runs on first launch (canvas,
  toolbar, sidebar, ruler and undo), with four opt-in chapters — Writing, Pen
  tricks, PDFs & media, and customisation — replayable from Settings. Any step
  or the whole tour can be skipped.
- **Contextual tips.** Single, dismissible nudges toward features that are easy
  to miss. Some wait until they become relevant (notebook search once you have
  a handful of pages, the graph view once pages link to each other, spell check
  once you write at length); the rest surface over the first few sessions.
  One per launch, never during the first, and never while you are typing.
  "Don't show tips" silences all of them.
- **Settings now persist across launches.** Autosave interval, theme, pen and
  highlighter widths, pen colour, pen and selection styles, eraser size, stroke
  recognition, stabilisation, pressure smoothing, palm rejection, text size and
  the rendering options are all remembered. Previously only daily-note and
  equation settings survived a restart.
- Pages record a creation date, groundwork for a local, opt-in recap over your
  own notebook. Pages written before this release read as "unknown" rather
  than being given a fabricated date.

### Fixed
- **Page tags and sheet count were silently lost.** Opening a page from a saved
  workspace and letting autosave run wrote both back as empty — tags gone,
  multi-sheet pages reset to one sheet. Loading a workspace builds lazy page
  stubs, and these two fields were never read back into them.
- Autosave set to "Off" no longer restarts as a zero-interval timer after
  leaving presentation mode, which fired continuously.
- Turning the full-redraw option off now restores the canvas's tuned
  `BoundingRectViewportUpdate` mode instead of downgrading to minimal updates.
- A theme-following pen colour is no longer saved and restored literally, which
  could leave white ink on a light page after a theme switch.

## [0.2.0] — 2026-07

### Added
- Ground-up graph view rework: a numpy-backed force simulation owning node
  positions, a single edge layer, and constant-size screen labels.
- Glass modal dialogs replacing the native message and input boxes.
- Empty-state animation and an icon rebrand.
- Linux installer with local hardware and session detection, plus an opt-in
  desktop launcher entry.
- Presentation mode: per-page frames, laser pointer, minimap, and pacing.
- Model-addressed undo that survives page switches.

### Fixed
- Missing `pyspellchecker` dependency.
- Installer path resolution from the checkout.

## [0.1.0]

Initial development: infinite canvas with sections and pages, pen /
highlighter / eraser / select / text tools, the interactive LaTeX equation
editor, Markdown autoformatting, notebook-wide search, PDF and media import,
the graph plotter, daily pages, rebindable shortcuts, and the glass UI.
