"""Multi-language spell-checker using QSyntaxHighlighter for real-time spell checking."""

from __future__ import annotations

import re
from typing import cast

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QSyntaxHighlighter, QTextCharFormat, QTextDocument
from spellchecker import SpellChecker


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
    Supports American English, German, and French with language switching.
    Uses a class-level cache to reuse spell-checker instances across all
    highlighter instances for better performance.
    """

    # Class-level cache for spell-checker instances
    _spell_checkers: dict[str, SpellChecker] = {}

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

    # Supported language codes
    SUPPORTED_LANGUAGES = {"en", "de", "fr"}

    def __init__(self, document: QTextDocument | None = None, language: str = "en"):
        """Initialize the spell checker highlighter.

        Args:
            document: The QTextDocument to attach the highlighter to.
            language: Language code ('en', 'de', or 'fr'). Defaults to 'en'.
        """
        super().__init__(document)
        self._enabled = True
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
        self._apply_theme_colors()

        # Initialize spell checker for the selected language
        self._ensure_spell_checker(language)

    def set_theme_mode(self, dark: bool) -> None:
        """Update colors for the current theme."""
        self._dark = dark
        self._apply_theme_colors()

    def _apply_theme_colors(self) -> None:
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
    def _ensure_spell_checker(cls, language: str) -> None:
        """Ensure a spell checker exists for the given language.

        Args:
            language: Language code to create spell checker for.
        """
        if language not in cls.SUPPORTED_LANGUAGES:
            raise ValueError(
                f"Unsupported language '{language}'. "
                f"Supported languages: {cls.SUPPORTED_LANGUAGES}"
            )

        if language not in cls._spell_checkers:
            cls._spell_checkers[language] = SpellChecker(language=language)

    def highlightBlock(self, text: str) -> None:
        """Highlight misspelled words in the given text block.

        Called automatically by Qt when the document content changes.

        Args:
            text: The text block to check for spelling errors.
        """
        if not text:
            return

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

        spell_checker = self._spell_checkers.get(self._language)
        if spell_checker is None:
            return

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
            language: Language code ('en', 'de', or 'fr').

        Raises:
            ValueError: If the language is not supported.
        """
        if language not in self.SUPPORTED_LANGUAGES:
            raise ValueError(
                f"Unsupported language '{language}'. "
                f"Supported languages: {self.SUPPORTED_LANGUAGES}"
            )

        self._ensure_spell_checker(language)
        self._language = language
        self.rehighlight()

    def enable(self) -> None:
        """Enable spell checking and rehighlight the document."""
        if not self._enabled:
            self._enabled = True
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

    def get_language(self) -> str:
        """Get the current language code.

        Returns:
            Current language code ('en', 'de', or 'fr').
        """
        return self._language
