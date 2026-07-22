# Changelog

Notable changes to Penultimate. Versions follow [semantic versioning](https://semver.org),
loosely — while the app is pre-1.0, the minor number moves when a release adds
features and the patch number when it only fixes them.

Formal version tracking starts at 0.3.0. Earlier entries are reconstructed from
the git history and are summaries rather than complete lists.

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
