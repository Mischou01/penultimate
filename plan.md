# Work Log / Plan

## Done — Daily notes & theme polish (v0.2.0)

### 1. Daily page background
- New daily pages are created with `BackgroundStyle.DOT_GRID` (was `LINED`).
- Un-annotated existing daily pages are migrated to `DOT_GRID` on open
  (`MainWindow._migrate_daily_page`); annotated pages are never touched.

### 2. Daily text box alignment
- The page heading is centred on the origin (`x=0`) for infinite-canvas pages.
- The template text box left edge now sits under the heading
  (`_DAILY_TEXTBOX_X = -65.0`, derived from the ~125px heading width) instead of
  the old `x=60`, which read as "offset to the right of the heading".
- Unmoved template boxes on existing daily pages are re-aligned during migration.

### 3. No dedicated "Daily" section in the sidebar
- `Section` gains a `hidden` flag (persisted in `section.json` and `to_dict`).
- The daily notes section is created/migrated as `hidden=True`; `Sidebar.refresh()`
  skips hidden sections, so daily pages never clutter the tree.
- The daily page is opened directly via `MainWindow._on_page_selected(...)` because
  a hidden section has no tree item for `select_page` to find.
- Sidebar tree↔model reconciliation already preserves sections/pages absent from
  the tree, so hidden sections survive edits.

### 4. Settings: trimmed Daily Notes panel
- Removed the "From … / Until …" schedule chips; only "Open on launch" remains.
- The schedule defaults (08:00–18:00) still drive the template; the unused
  `set_daily_schedule` / `daily_schedule_changed` wiring is left in place but inert.

### 5. Select tool visible in dark mode
- The lasso/marquee now draws with `selection_outline_color` (the accent colour),
  not the near-invisible `selection_guide_color` fill, in `core/tools.py`.

### 6. Strokes follow the theme
- `StrokeItem.set_theme_mode(dark)` maps default-ink strokes (pure `#000000` /
  `#ffffff`) to the theme ink (white in dark, black in light); explicitly coloured
  strokes are untouched. The stored `stroke.color` is never mutated, so it is
  idempotent and round-trips on save.
- Applied on page load, on paste, and on live theme switch (`CanvasScene`).

### Tests
- `test_header_anchor_position_respects_layout_categories` updated: INFINITE layout
  now centres the heading at `x=0` (consistent with A4/A5/templated layouts).
- Full suite: 143 passing.

## Backlog (from earlier sessions)
- Interactive LaTeX rendering.
- Google Calendar integration for the daily schedule.
