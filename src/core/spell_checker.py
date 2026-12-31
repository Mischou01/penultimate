"""Multi-language spell-checker using QSyntaxHighlighter for real-time spell checking."""

from __future__ import annotations

import contextlib
import re
import weakref

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QSyntaxHighlighter, QTextCharFormat, QTextDocument
from spellchecker import SpellChecker

from .accent import accent
from .readable_ink import readable_run
from .text_decor import (
    CHECK_GLYPHS,
    CHECK_ROOM_EM,
    CHIP_LEAD_EM,
    CHIP_TAIL_EM,
    DONE,
    DONE_INK,
    font_at as _font_at,
    words_at,
)
from .text_links import links_in


# Every dictionary pyspellchecker ships is installed with it — nothing is
# fetched at runtime, so the language list is whatever is on disk. Codes we
# have no name for still get offered, under their bare code.
_LANGUAGE_NAMES = {
    "ar": "Arabic",
    "de": "German",
    "en": "English",
    "es": "Spanish",
    "eu": "Basque",
    "fa": "Persian",
    "fr": "French",
    "it": "Italian",
    "lv": "Latvian",
    "nl": "Dutch",
    "pt": "Portuguese",
    "ru": "Russian",
}

DEFAULT_LANGUAGE = "en"


def _installed_language_codes() -> set[str]:
    try:
        from importlib.resources import files

        resources = files("spellchecker") / "resources"
        codes = {
            entry.name.split(".", 1)[0]
            for entry in resources.iterdir()
            if entry.name.endswith(".json.gz")
        }
    except Exception:
        # Packaging that hides the resource dir (a zipimport, a trimmed build)
        # shouldn't cost the user every language — fall back to the known set.
        codes = set(_LANGUAGE_NAMES)
    return codes or {DEFAULT_LANGUAGE}


def available_languages() -> list[tuple[str, str]]:
    """``(code, display name)`` for each dictionary present, name-sorted."""
    pairs = [
        (code, _LANGUAGE_NAMES.get(code, code.upper()))
        for code in _installed_language_codes()
    ]
    return sorted(pairs, key=lambda pair: pair[1])


def resolve_language(code: str) -> str:
    """Clamp a stored language code to one that actually has a dictionary.

    A preference written by an install that shipped more languages than this
    one must not reach the highlighter, which raises on an unknown code.
    """
    installed = _installed_language_codes()
    if code in installed:
        return code
    if DEFAULT_LANGUAGE in installed:
        return DEFAULT_LANGUAGE
    return sorted(installed)[0]


# Bare-domain (www.) and explicit-scheme web links. Shared by the highlighter
# (to colour/skip them) and TextBoxItem (to make them clickable).
URL_PATTERN = re.compile(r"(?:https?://|www\.)[^\s<>]+", re.IGNORECASE)
_URL_TRAILING = ".,;:!?)]}'\"»…"


def iter_url_spans(text: str):
    """Yield ``(start, end, url)`` for each web link in *text*.

    Trailing sentence punctuation is trimmed off the match so a link at the end
    of a sentence opens cleanly (``…example.com.`` → ``example.com``).
    """
    for match in URL_PATTERN.finditer(text):
        start, end = match.start(), match.end()
        while end > start and text[end - 1] in _URL_TRAILING:
            end -= 1
        if end > start:
            yield start, end, text[start:end]


def normalize_url(url: str) -> str:
    """Give bare ``www.`` links an https scheme so the browser opens them."""
    return "https://" + url if url.lower().startswith("www.") else url


class MultiLanguageSpellChecker(QSyntaxHighlighter):
    """Real-time spell checker supporting multiple languages.

    Highlights misspelled words with red underlines as the user types.
    Any dictionary shipped with pyspellchecker can be switched to at runtime;
    see :func:`available_languages`. Uses a class-level cache to reuse
    spell-checker instances across all highlighter instances for better
    performance.
    """

    # Class-level cache for spell-checker instances
    _spell_checkers: dict[str, SpellChecker] = {}

    # Words the user has taught us via "Add to Dictionary" / "Ignore". Shared
    # across every language and every live highlighter so a word accepted in one
    # text box stops being flagged everywhere. Persisted words are loaded once
    # from preferences on first use; "Ignore" adds here without persisting.
    _custom_words: set[str] = set()
    _custom_loaded = False
    _instances: "weakref.WeakSet[MultiLanguageSpellChecker]" = weakref.WeakSet()

    # Regex pattern to extract words, including accented characters
    _WORD_PATTERN = re.compile(r"\b[\w\u00C0-\u024F]+\b")
    _SUPPORTED_LATEX_COMMANDS = {
        "frac",
        "sqrt",
        "text",
        "left",
        "right",
        "alpha",
        "beta",
        "gamma",
        "delta",
        "epsilon",
        "theta",
        "lambda",
        "mu",
        "pi",
        "sigma",
        "omega",
        "Gamma",
        "Delta",
        "Theta",
        "Lambda",
        "Pi",
        "Sigma",
        "Omega",
        "cdot",
        "times",
        "pm",
        "mp",
        "neq",
        "leq",
        "geq",
        "approx",
        "infty",
        "rightarrow",
        "leftarrow",
        "Rightarrow",
        "Leftarrow",
        "to",
        "sum",
        "prod",
        "int",
    }
    _LATEX_COMMAND_PATTERN = re.compile(
        r"\\(?:"
        + "|".join(
            sorted(
                (re.escape(command) for command in _SUPPORTED_LATEX_COMMANDS),
                key=len,
                reverse=True,
            )
        )
        + r")(?![A-Za-z])"
    )
    _WIKI_LINK_PATTERN = re.compile(r"\[\[(.*?)\]\]")
    _TAG_PATTERN = re.compile(r"#\w+")

    # Language codes with a dictionary installed alongside pyspellchecker.
    SUPPORTED_LANGUAGES = _installed_language_codes()

    def __init__(
        self,
        document: QTextDocument | None = None,
        language: str = DEFAULT_LANGUAGE,
        enabled: bool = True,
    ):
        """Initialize the spell checker highlighter.

        Args:
            document: The QTextDocument to attach the highlighter to.
            language: One of :data:`SUPPORTED_LANGUAGES`. Defaults to English.
            enabled: Whether to spell-check. The dictionary is only built once
                something is checked, and building one costs ~150 ms.
        """
        super().__init__(document)
        # Off while the formats are set up: the theme's rehighlight below would
        # otherwise build a dictionary for a box that is about to be disabled.
        # When enabled, Qt's own deferred first highlight does the checking.
        self._enabled = False
        type(self)._load_custom_words_once()
        type(self)._instances.add(self)
        language = resolve_language(language)
        self._language = language
        self._underline_format = QTextCharFormat()
        self._underline_format.setUnderlineColor(QColor(Qt.GlobalColor.red))
        self._underline_format.setUnderlineStyle(
            QTextCharFormat.UnderlineStyle.SpellCheckUnderline
        )
        self._latex_command_format = QTextCharFormat()
        self._latex_command_format.setForeground(QColor("#8fbc9f"))

        self.link_format = QTextCharFormat()
        self.tag_format = QTextCharFormat()
        self.url_format = QTextCharFormat()
        self.url_format.setFontUnderline(True)
        self._dark = True
        self._ink = QColor("#ece9e1")
        self._apply_theme_colors()
        self._enabled = enabled

    def set_theme_mode(self, dark: bool, ink: QColor | None = None) -> None:
        """Update colors for the current theme; *ink* is text with no colour."""
        self._dark = dark
        if ink is not None:
            self._ink = QColor(ink)
        self._apply_theme_colors()

    def _apply_theme_colors(self) -> None:
        self._chip_ink = QColor(accent("text"))
        if self._dark:
            self.link_format.setForeground(QColor("#e0875f"))
            self.tag_format.setForeground(QColor("#d6a444"))
            self.url_format.setForeground(QColor("#7fa6c4"))
        else:
            self.link_format.setForeground(QColor("#c15f3c"))
            self.tag_format.setForeground(QColor("#a9772a"))
            self.url_format.setForeground(QColor("#3f72a0"))
        self.rehighlight()

    @classmethod
    def _check_supported(cls, language: str) -> None:
        if language not in cls.SUPPORTED_LANGUAGES:
            raise ValueError(
                f"Unsupported language '{language}'. "
                f"Supported languages: {sorted(cls.SUPPORTED_LANGUAGES)}"
            )

    @classmethod
    def _ensure_spell_checker(cls, language: str) -> None:
        """Ensure a spell checker exists for the given language.

        Args:
            language: Language code to create spell checker for.
        """
        cls._check_supported(language)
        if language not in cls._spell_checkers:
            checker = SpellChecker(language=language)
            if cls._custom_words:
                checker.word_frequency.load_words(sorted(cls._custom_words))
            cls._spell_checkers[language] = checker

    @classmethod
    def _load_custom_words_once(cls) -> None:
        if cls._custom_loaded:
            return
        cls._custom_loaded = True
        try:
            from .preferences import get_pref_set

            for word in get_pref_set("custom_dictionary"):
                cls._custom_words.add(word.lower())
        except Exception:
            pass

    @classmethod
    def mark_known(cls, word: str) -> str:
        """Teach every language/highlighter to accept *word* for this session.

        Returns the normalised (lower-cased) form so the caller can persist it.
        Persistence is the caller's job — this only affects the running app.
        """
        key = word.strip().lower()
        if not key:
            return ""
        cls._custom_words.add(key)
        for checker in cls._spell_checkers.values():
            with contextlib.suppress(Exception):
                checker.word_frequency.add(key)
        for inst in list(cls._instances):
            with contextlib.suppress(RuntimeError):
                inst.rehighlight()
        return key

    def highlightBlock(self, text: str) -> None:
        """Called by Qt for every block whose text changed (or on rehighlight)."""
        if text:
            self._mark_words(text)
            self._keep_colours_readable()
            self._dress_checklist(text)
            self._dress_links()

    def _dress_links(self) -> None:
        """A page link is drawn as a chip (see :mod:`text_decor`): its brackets
        go clear and become the room for the chip's icon and its end."""
        links = links_in(self.currentBlock())
        if not links:
            return
        doc = self.document()
        base = self.currentBlock().position()
        device = doc.documentLayout().paintDevice()
        for link in links:
            start, end = link.start - base, link.end - base
            font = _font_at(doc, link.start + 3)
            fm = QFontMetricsF(font, device) if device else QFontMetricsF(font)
            em = fm.height() / 1.2
            for at, glyphs, room in (
                (start, "[[", CHIP_LEAD_EM * em),
                (end - 2, "]]", CHIP_TAIL_EM * em),
            ):
                bracket = self.format(at)
                bracket.setForeground(QColor(0, 0, 0, 0))
                bracket.setFontUnderline(False)
                bracket.setFontStrikeOut(False)
                bracket.setFontLetterSpacingType(QFont.SpacingType.AbsoluteSpacing)
                bracket.setFontLetterSpacing((room - fm.horizontalAdvance(glyphs)) / 2.0)
                self.setFormat(at, 2, bracket)
            for at in range(start + 2, end - 2):
                fmt = self.format(at)
                fmt.setForeground(self._chip_ink)
                fmt.setFontUnderline(False)
                self.setFormat(at, 1, fmt)

    def _dress_checklist(self, text: str) -> None:
        """A checklist line's ``☐``/``☑`` is drawn by the box itself (see
        :mod:`text_decor`), so the glyph goes clear; a done item's words fade
        and are struck through. Drawing only: the file keeps both as typed."""
        state = text[:1]
        if state not in CHECK_GLYPHS:
            return
        glyph = self.format(0)
        glyph.setForeground(QColor(0, 0, 0, 0))
        # The emoji font has a colour ☑, which no foreground can clear: drawn,
        # it showed blue round the box when zoomed in. Unmerged, the text font
        # draws it, or draws nothing.
        glyph.setFontStyleStrategy(QFont.StyleStrategy.NoFontMerging)
        # Room for the box and a gap, the same for ☐ and ☑ so ticking an item
        # doesn't nudge its words: the glyphs differ in width.
        doc = self.document()
        block = self.currentBlock()
        if doc is not None:
            words = _font_at(doc, block.position() + min(2, len(text)))
            glyph_font = _font_at(doc, block.position() + 1)
            glyph_font.setStyleStrategy(QFont.StyleStrategy.NoFontMerging)
            device = doc.documentLayout().paintDevice()
            fm = QFontMetricsF(glyph_font, device) if device else QFontMetricsF(glyph_font)
            target = CHECK_ROOM_EM * QFontMetricsF(words, device).height() / 1.2 if device else 0
            lead = state + " " * (words_at(doc, block) - 1)
            extra = target - fm.horizontalAdvance(lead)
            if extra > 0:
                glyph.setFontLetterSpacingType(QFont.SpacingType.AbsoluteSpacing)
                glyph.setFontLetterSpacing(extra)
        self.setFormat(0, 1, glyph)
        if state != DONE:
            return
        for index in range(2 if text[1:2] == " " else 1, len(text)):
            fmt = self.format(index)
            fmt.setForeground(DONE_INK[self._dark])
            fmt.setFontStrikeOut(True)
            self.setFormat(index, 1, fmt)

    def _keep_colours_readable(self) -> None:
        """Draw typed colours the paper would swallow readably (see
        :mod:`readable_ink`), on top of whatever was marked above. Only the
        drawing changes: the document, and so the file, keeps its colours."""
        block = self.currentBlock()
        base = block.position()
        fragments = block.begin()
        while not fragments.atEnd():
            fragment = fragments.fragment()
            fragments += 1
            fmt = fragment.charFormat()
            # A highlight taken off leaves an empty brush behind, whose colour
            # reads as opaque black: that is no background at all.
            has_fg = fmt.foreground().style() != Qt.BrushStyle.NoBrush
            has_bg = fmt.background().style() != Qt.BrushStyle.NoBrush
            if not has_fg and not has_bg:
                continue
            text_colour, background = readable_run(
                fmt.foreground().color() if has_fg else None,
                fmt.background().color() if has_bg else None,
                self._dark,
                self._ink,
            )
            if text_colour is None and background is None:
                continue
            start = fragment.position() - base
            end = start + fragment.length()
            run_start = start
            while run_start < end:
                current = self.format(run_start)
                run_end = run_start + 1
                while run_end < end and self.format(run_end) == current:
                    run_end += 1
                # A word marked above (a link, a tag) keeps its own colour.
                if text_colour is not None and not current.hasProperty(
                    QTextCharFormat.Property.ForegroundBrush
                ):
                    current.setForeground(text_colour)
                if background is not None:
                    current.setBackground(background)
                self.setFormat(run_start, run_end - run_start, current)
                run_start = run_end

    def _mark_words(self, text: str) -> None:  # noqa: C901
        """Links, tags, LaTeX commands, and misspelled words."""

        latex_ranges: list[tuple[int, int]] = []
        for match in self._LATEX_COMMAND_PATTERN.finditer(text):
            start = match.start()
            end = match.end()
            latex_ranges.append((start, end))
            self.setFormat(start, end - start, self._latex_command_format)

        ignored_ranges: list[tuple[int, int]] = list(latex_ranges)

        url_ranges: list[tuple[int, int]] = []
        for start, end, _url in iter_url_spans(text):
            url_ranges.append((start, end))
            ignored_ranges.append((start, end))
            self.setFormat(start, end - start, self.url_format)

        def _within_url(start: int, end: int) -> bool:
            return any(start < u_end and end > u_start for u_start, u_end in url_ranges)

        for match in self._WIKI_LINK_PATTERN.finditer(text):
            if not match.group(1).strip():
                continue
            start, end = match.start(), match.end()
            ignored_ranges.append((start, end))
            self.setFormat(start, end - start, self.link_format)

        for match in self._TAG_PATTERN.finditer(text):
            start, end = match.start(), match.end()
            if _within_url(start, end):  # e.g. an anchor in example.com/#frag
                continue
            ignored_ranges.append((start, end))
            self.setFormat(start, end - start, self.tag_format)

        if not self._enabled:
            return

        self._ensure_spell_checker(self._language)
        spell_checker = self._spell_checkers[self._language]

        def _overlaps_ignored_ranges(start: int, end: int) -> bool:
            for ignored_start, ignored_end in ignored_ranges:
                if start < ignored_end and end > ignored_start:
                    return True
            return False

        # Find all words in the text
        for match in self._WORD_PATTERN.finditer(text):
            if _overlaps_ignored_ranges(match.start(), match.end()):
                continue
            word = match.group()

            # Check if word is misspelled
            if word and spell_checker.unknown([word]):
                # Apply red underline formatting
                self.setFormat(
                    match.start(), match.end() - match.start(), self._underline_format
                )

    def set_language(self, language: str) -> None:
        """Switch to a different language for spell checking.

        Args:
            language: One of :data:`SUPPORTED_LANGUAGES`.

        Raises:
            ValueError: If the language is not supported.
        """
        self._check_supported(language)
        if language == self._language:
            return
        self._language = language
        if self._enabled:
            self._ensure_spell_checker(language)
        self.rehighlight()

    def enable(self) -> None:
        """Enable spell checking and rehighlight the document."""
        if not self._enabled:
            self._enabled = True
            self._ensure_spell_checker(self._language)
            self.rehighlight()

    def disable(self) -> None:
        """Disable spell checking and remove all highlighting."""
        if self._enabled:
            self._enabled = False
            self.rehighlight()

    def is_enabled(self) -> bool:
        """Check if spell checking is currently enabled.

        Returns:
            True if spell checking is enabled, False otherwise.
        """
        return self._enabled

    def get_suggestions(self, word: str) -> list[str]:
        """Get spelling suggestions for a misspelled word.

        Args:
            word: The word to get suggestions for.

        Returns:
            List of suggested corrections, empty if no suggestions available.
        """
        spell_checker = self._spell_checkers.get(self._language)
        if spell_checker is None:
            return []

        candidates = spell_checker.candidates(word)
        if candidates is None:
            return []

        return list(candidates)
