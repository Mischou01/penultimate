"""App-level user preferences, persisted across launches.

Settings-popup choices belong to the user, not to a notebook, so they live in
QSettings alongside the workspace path and the shortcut overrides rather than
in workspace.json.
"""

from __future__ import annotations

from PySide6.QtCore import QSettings

_ORG = "Penultimate"
_APP = "NoteTaking"

# key -> (default, type). QSettings stores everything as text on some backends,
# so the type is what it gets coerced back to on read.
_SPEC: dict[str, tuple[object, type]] = {
    # File handling
    "autosave_interval_ms": (30_000, int),
    # Days a deleted page or section stays in .trash/. 0 keeps them forever.
    "trash_retention_days": (30, int),
    # The folder the last inserted image or PDF came from, so the next insert
    # opens there. Empty means Qt's own default.
    "media_dialog_dir": ("", str),
    # Version history. The interval is the *floor* between snapshots while the
    # notebook is dirty, not a timer — 0 turns history off entirely. Retention
    # is short on purpose: this is an undo that survives restarts, not an
    # archive. The size cap is a backstop that should never fire.
    "history_interval_min": (15, int),
    "history_retention_days": (7, int),
    "history_max_mb": (500, int),
    # Keep .history/ out of the notebook folder (and so out of its sync).
    "history_external": (False, bool),
    # Printing & export. The page title and its tag/link row are page content,
    # not chrome, so they ship by default — but a form handed to someone else
    # rarely wants them, and the print dialog is where that gets decided.
    "export_page_header": (True, bool),
    # "min" (the printer's own minimum), "none" (edge to edge), or a width in mm.
    "print_margins": ("min", str),
    "print_fit_to_page": (True, bool),
    # Give each sheet of a multi-sheet (or endless) page its own piece of paper,
    # rather than shrinking the whole page onto one.
    "print_split_sheets": (True, bool),
    # Appearance
    "theme_mode": ("auto", str),
    # How see-through panels are, 0–100. 0 is solid (opaque surfaces, a
    # hairline edge, tighter corners): the same palette and layout with the
    # vibrancy taken out, for people who find it loud and for hardware that
    # would rather not blur a backdrop per frame. Above 0 is frosted glass.
    "interface_transparency": (50, int),
    # What the setting above replaced: "glass" | "plain", and for glass
    # "clear" | "frosted" | "dense". Read only to carry an older choice over.
    "ui_style": ("glass", str),
    "glass_density": ("frosted", str),
    # A preset id from core.accent.PRESETS, or a raw "#rrggbb" from the picker.
    "accent": ("clay", str),
    "sidebar_side": ("left", str),
    # The notebook tree is a navigation aid, not the workspace, so it starts
    # folded away behind its hover strip and remembers what you last chose.
    "sidebar_collapsed": (True, bool),
    # Page map: "off", "sidebar" (only there), "auto" (also floats over the
    # canvas while it moves, with the sidebar folded), "always" (floats, pinned).
    "page_map": ("auto", str),
    # The floating map's corner: "tl", "tr", "bl", "br", or "" for the bottom
    # corner on the sidebar's side until it is dragged somewhere.
    "page_map_corner": ("", str),
    # How fast panels, menus and the page map move: a key of core.motion.MODES.
    "motion": ("normal", str),
    # How dark the grid, dots and lines on the paper are against it: 1.0 is the
    # theme's own, below it fainter, above it stronger.
    "grid_strength": (1.0, float),
    "antialiasing": (True, bool),
    "smooth_images": (True, bool),
    # PDF pages turn dark on a dark theme, as the paper round them does.
    "dark_pdfs": (True, bool),
    # "buffered" | "compatibility". Both repaint the whole viewport every frame
    # — see CanvasView; this only picks whether the render buffer composes it.
    # Supersedes the older three-way ladder and "full_redraw", which is still
    # written so a downgrade to a build without the buffer starts up sane.
    "render_mode": ("buffered", str),
    "full_redraw": (False, bool),
    # Tools
    "pen_color": ("#000000", str),
    "pen_color_auto": (True, bool),
    "pen_width": (2.5, float),
    # The highlighter keeps its own colour and width: reaching for it to mark
    # up what the pen just wrote should not repaint the pen.
    "highlighter_color": ("#ffdd00", str),
    "highlighter_width": (14.0, float),
    "eraser_radius": (12.0, float),
    "pen_style": ("solid", str),
    "select_style": ("lasso", str),
    # A dragged selection lines up with the paper and with nearby boxes,
    # images and shapes, showing a guide where it does.
    "alignment_guides": (True, bool),
    # A launch after a long break opens on the Start page; off, it opens the
    # page you were last on.
    "start_page_on_launch": (True, bool),
    # A new page in a section with no template of its own offers them.
    "template_offer": (True, bool),
    # A notification before each event of the schedule, this many minutes ahead;
    # and the ones that came (their keys, a line each), so a restart doesn't repeat them.
    "event_reminders": (False, bool),
    "event_reminder_lead": (10, int),
    "event_reminders_told": ("", str),
    # One a day, at this minute of the day, about to-dos over a week old; and the last day
    # it came, so a restart doesn't bring it again.
    "todo_reminders": (False, bool),
    "todo_reminder_time": (18 * 60, int),
    "todo_reminder_day": ("", str),
    # A notification when a page waits for a choice between two versions, and
    # the copies already told about (file names, a line each).
    "conflict_notices": (True, bool),
    "conflict_notices_told": ("", str),
    # The Start page's calendar: "day" or "week".
    "start_calendar_view": ("day", str),
    # A highlighter stroke started on typed words marks them instead of inking.
    "highlighter_snap": (True, bool),
    # Colours picked in the colour picker, newest first, comma-joined.
    "recent_colors": ("", str),
    # "erase" removes every stroke it touches; "partial" only the bits under it.
    "eraser_mode": ("erase", str),
    # The order of the icons in the toolbar's tool group, comma-joined ToolType
    # names. Empty means the order they ship in. A stored name the build no
    # longer has is dropped and a tool it does not mention is appended, so this
    # stays a preference rather than the list of what tools exist.
    "tool_order": ("", str),
    "stroke_recognition_mode": ("auto", str),
    "pen_stabilization": (0.35, float),
    "pressure_smoothing": (0.35, float),
    "ignore_touch_while_pen_active": (True, bool),
    # What holding a stylus button switches to, as a ToolType name, or "" for
    # nothing. The eraser button is the pen's eraser end, or the button the pen
    # reports as one; the side button is every other button on the barrel.
    "stylus_eraser_button": ("ERASER", str),
    "stylus_side_button": ("SELECT", str),
    "text_point_size": (16, int),
    # The family a new text box is written in; empty is the system's own font.
    # A box keeps the font it was saved with, so changing this moves no notes.
    "note_font": ("", str),
    "spell_language": ("en", str),
    # Comma-joined words the user added to their personal dictionary.
    "custom_dictionary": ("", str),
    # Notes
    "math_suggestions": (True, bool),
    # The latex of the formula being edited, on a strip under it.
    "math_source": (True, bool),
    # Entering a table cell lights it up for a moment.
    "table_cell_glow": (False, bool),
    # Onboarding. Set-valued keys are comma-joined rather than real QSettings
    # lists: a one-element list reads back as a bare str (see
    # Sidebar._load_open_pages), and that trap is not worth re-litigating.
    "sessions_started": (0, int),
    # core/feature_use: features used at least once, and the running counts
    # some hints wait on (a JSON object of name -> int).
    "features_used": ("", str),
    "feature_counts": ("{}", str),
    # What setup was told about writing, "pen" or "mouse": only for the words the
    # example pages use. Nothing draws differently for it.
    "writes_with": ("pen", str),
    # The labels still showing on the example pages (core/example_tips), as JSON.
    "example_tips": ("", str),
    # Their sections, by uid: a new page from the Start page goes elsewhere.
    "example_sections": ("", str),
    "hints_enabled": (True, bool),
    "hints_seen": ("", str),
    # Hints that faded unanswered: uid -> the day (ordinal) they may come back.
    "hints_snoozed": ("{}", str),
    # The last finished year the recap was offered for, so the January nudge
    # comes once per year and never again after it was seen.
    "recap_offered_year": (0, int),
    # "Later" on the offer: no offer before this ISO date, and how many times
    # it was put off this season (the third Later ends it).
    "recap_offer_snoozed_until": ("", str),
    "recap_offer_laters": (0, int),
    # Experimental. Both default to **off**, and off has to mean absent rather
    # than merely hidden: the assistant holds the microphone and wants a 670 MB
    # model, and 3D surfaces are a beta with a heavier render path than
    # anything else in a notes app. Neither should arrive unasked.
    "experimental_voice": (False, bool),
    "experimental_3d_plots": (False, bool),
    # Reading the handwriting on every page so Ctrl+F can find it. Off for the
    # same two reasons as the others: it wants an extra installed and a 77 MB
    # model fetched, and it spends CPU in the background for a while after it
    # is switched on. What it never does is change the ink — see io/ink_index.
    "experimental_handwriting_search": (False, bool),
    # Assistant access over MCP (src/mcp_server.py). Off until asked for: the
    # server is a door into the whole notebook, and the process reads these on
    # every call rather than at startup, so switching access off reaches a
    # client that is already connected.
    "mcp_enabled": (False, bool),
    "mcp_read_only": (False, bool),
    # The AI Studio (src/core/ai, src/ui/studio). Off until asked for, and off
    # means absent: it sends notes to a third party, so nothing of it should
    # arrive unasked. The provider list is JSON and never holds a key — those
    # live in the system keyring, a private file or the environment
    # (core/ai/secrets).
    "experimental_ai_studio": (False, bool),
    "ai_providers": ("", str),
    # "provider id/model id" — split on the FIRST slash, since OpenRouter's
    # model ids carry one of their own.
    "ai_model": ("", str),
    "ai_send_ink_images": (True, bool),
    "ai_send_pdf_images": (True, bool),
    # "" answers in the language of the notes.
    "ai_answer_language": ("", str),
    "studio_open": (False, bool),
    "studio_width": (440, int),
    # Remembered per action as "action:key=value,…;…", so Summarize keeps
    # being Cornell once it was asked for.
    "studio_action_options": ("", str),
    # Publishing a notebook as a small website. A published site is public —
    # GitHub Pages has no access control below Enterprise — so nothing here is
    # remembered that would let a publish happen without being asked for. The
    # text mode decides whether words are laid over the ink as real HTML or
    # painted into it; "svg" is the pixel-exact fallback when a browser's line
    # breaking does not agree with Qt's.
    "publish_text_mode": ("html", str),
    "publish_repo": ("", str),
    "publish_branch": ("gh-pages", str),
    # Whether the repository holding the built site is private. It is about the
    # *source*, never the site: Pages serves the built pages to anyone with the
    # address either way, and it will only serve them from a private repository
    # on a paid plan.
    "publish_private": (False, bool),
    "publish_last_url": ("", str),
    # The kDrive a notebook was last connected to, offered again for the next
    # one. Which notebook syncs where is per device and lives with the sync
    # state (core/cloud_sync_controller); the token is in the keyring.
    "kdrive_drive_id": (0, int),
    # When rounds run, as on the phone: "auto" (every interval while open),
    # "open" (opening and closing) or "hand".
    "cloud_sync_mode": ("auto", str),
    "cloud_sync_interval_s": (300, int),
    "cloud_sync_wifi_only": (False, bool),
    # Other calendars (core/calendar_feeds): the list is in the notebook; which
    # are hidden on this computer, and which keyring entries hold their links,
    # are this computer's own. The folder of fetched copies is written down
    # for the MCP server, which has no Qt to ask.
    "calendars_hidden": ("", str),
    "calendar_secrets": ("", str),
    "calendar_cache_dir": ("", str),
    # Updates. The check is a `git fetch` on a background thread, at most once
    # a day; applying one is always a deliberate click. The pending version is
    # remembered so the dot on the burger button is there the moment the window
    # opens, rather than a few seconds later when the network answers.
    "update_check_on_launch": (True, bool),
    "update_last_check": (0, int),
    "update_pending_version": ("", str),
    # The AppImage asks once whether to add itself to the applications menu.
    "menu_entry_offered": (False, bool),
    # The notebooks that have been open, most recent first, as JSON — see
    # core/recent_notebooks. A list rather than a set, and paths can hold a
    # comma, so neither of the shapes above them fits.
    "recent_notebooks": ("", str),
}


def get_pref_set(key: str) -> set[str]:
    """Read a comma-joined preference as a set of ids."""
    return {part for part in str(get_pref(key)).split(",") if part}


def add_to_pref_set(key: str, value: str) -> None:
    ids = get_pref_set(key)
    if value not in ids:
        set_pref(key, ",".join(sorted(ids | {value})))


_store: QSettings | None = None


def _settings() -> QSettings:
    """The shared QSettings, built on first use.

    main_window alone reads ~67 preferences on the launch path, and a fresh
    QSettings per read costs ~1 ms of that launch for no benefit.

    Built lazily and *never* at import time: QSettings resolves its file when
    it is constructed, and tests redirect that file (``QSettings.setPath``)
    before touching preferences. Anything that moves the settings root after
    the fact must call :func:`reset_settings` — nothing in the app does, but
    every test that isolates its config must.
    """
    global _store
    if _store is None:
        _store = QSettings(_ORG, _APP)
    return _store


def reset_settings() -> None:
    """Drop the cached QSettings so the next read re-resolves its location."""
    global _store
    _store = None


#: What an ini file can hold in place of ``True``/``False``. Qt writes the
#: first of each pair; the rest are what a hand-edited file may say instead.
_TRUE = frozenset({"true", "1", "yes", "on"})
_FALSE = frozenset({"false", "0", "no", "off"})


def get_pref(key: str):
    """Read a preference, falling back to its default if unset or corrupt.

    Converted here rather than by ``QSettings.value(..., type=...)``: handed a
    string it cannot convert, that answers with a zero of the type asked for
    rather than refusing, and a corrupt ``pen_width`` would come back as 0.0 —
    an invisible pen — instead of the default one.
    """
    default, kind = _SPEC[key]
    raw = _settings().value(key, None)
    if raw is None:
        return default
    # bool is a subclass of int, so the two have to be told apart by hand.
    if isinstance(raw, kind) and (kind is bool) == isinstance(raw, bool):
        return raw
    try:
        if kind is bool:
            text = str(raw).strip().lower()
            if text in _TRUE:
                return True
            if text in _FALSE:
                return False
            raise ValueError(raw)
        return kind(raw)
    except (TypeError, ValueError):
        return default


def has_pref(key: str) -> bool:
    """Whether *key* was ever written, as opposed to falling back to its default."""
    return _settings().contains(key)


def set_pref(key: str, value) -> None:
    if key not in _SPEC:
        raise KeyError(f"unknown preference: {key}")
    _settings().setValue(key, value)


def flush() -> None:
    """Write pending preferences to disk now.

    QSettings writes when it gets round to it — on destruction, or whenever the
    event loop next idles. Fine for a preference only this process reads; the
    MCP server is a *different* process, and a switch that reaches it a minute
    after it was flipped is a switch nobody would trust.
    """
    _settings().sync()
