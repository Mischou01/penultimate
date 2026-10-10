"""Spoken commands, picked out of dictation without a wake word.

The trick is that :mod:`src.core.voice_capture` already cuts the microphone at
pauses, so a slice of audio *is* an utterance: it began after silence and ended
in silence. Matching a command against a whole slice therefore means "you said
this on its own", and a command phrase buried in a sentence — "so undo that and
then" — arrives as part of a longer slice and cannot match at all. That one
property does most of the work of keeping prose out of the command path, and it
is why nothing here ever looks for a phrase *inside* a string.

The rest is deliberately dull. The recogniser is the fuzzy layer already; a
second one stacked on top would only make the failures harder to reason about.
So matching is exact against a curated list of ways to say each thing, with a
tight similarity check behind it to forgive the slips a recogniser actually
makes — a plural, a compound split in two, a swallowed syllable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

# Not a shortcut id: closing the orb belongs to the orb, and routing it through
# the window would mean the assistant asking somebody else to stop it talking.
STOP = "voice_stop"

# Anything longer is a sentence. The similarity check below would almost
# certainly reject it anyway; this is the cheap early-out that says so.
_MAX_WORDS = 5

# Where a mis-hear stops and a different phrase begins. Measured against the
# confusions this actually has to survive: "text page" for "next page" and "pin
# tool" for "pen tool" both score 0.889, while the slips worth forgiving —
# "next pages", "save the note book", "stop listing" — start at 0.923.
_RATIO = 0.92

_PUNCTUATION = re.compile(r"[^a-z0-9]+")
_APOSTROPHES = re.compile(r"['‘’]")


@dataclass(frozen=True)
class VoiceCommand:
    action: str  # a shortcut id, or :data:`STOP`
    label: str  # what the orb reports having done, in the orb's label width
    phrases: tuple[str, ...]


# Every action here is reversible with one gesture, opens no dialog, and loses
# nothing if it fires by mistake. That is the entry requirement, not a summary:
# a modal appearing at the end of a dictation would steal the caret the text was
# about to land in, and an action that cost work would make a false trigger
# expensive at exactly the moment the user cannot see it coming.
#
# Phrases are chosen to be things nobody writes in a note. Single words are out
# on principle — "eraser" is a word one might dictate, "eraser tool" is not.
COMMANDS: tuple[VoiceCommand, ...] = (
    VoiceCommand(
        "next_page",
        "Next page",
        ("next page", "go to the next page", "forward a page"),
    ),
    VoiceCommand(
        "prev_page",
        "Previous page",
        ("previous page", "go to the previous page", "back a page"),
    ),
    VoiceCommand(
        "start_page",
        "Start page",
        ("start page", "go to the start page", "go home", "todays page"),
    ),
    # These two make something rather than move somewhere, which still meets the
    # bar above: a page nobody wanted is an empty page, and it costs a delete.
    # "new tab" is here because a page *is* a tab once it opens — the user says
    # both for the same thing, and there is nothing else it could mean.
    VoiceCommand(
        "new_page",
        "New page",
        ("new page", "new tab", "add a page", "start a new page"),
    ),
    VoiceCommand(
        "new_section",
        "New section",
        ("new section", "add a section", "start a new section"),
    ),
    VoiceCommand("tool_pen", "Pen tool", ("pen tool", "switch to the pen")),
    VoiceCommand(
        "tool_highlighter",
        "Highlighter",
        ("highlighter tool", "switch to the highlighter"),
    ),
    VoiceCommand("tool_eraser", "Eraser", ("eraser tool", "switch to the eraser")),
    VoiceCommand("tool_select", "Select tool", ("select tool", "selection tool")),
    VoiceCommand("tool_text", "Text tool", ("text tool",)),
    VoiceCommand(
        "tool_laser",
        "Laser pointer",
        ("laser pointer", "laser pointer tool", "pointer tool"),
    ),
    VoiceCommand(
        "save",
        "Notebook saved",
        ("save the notebook", "save the note book", "save my notes"),
    ),
    VoiceCommand(STOP, "Stopping", ("stop listening", "stop the assistant")),
)


def normalize(text: str) -> str:
    """Reduce a transcription to the form phrases are written in.

    The recogniser punctuates and capitalises on its own, so "New page." has to
    come out the same as the phrase "new page". Apostrophes are *dropped* rather
    than treated as separators, so "today's" collapses to one word and matches a
    phrase list that cannot know which way the recogniser will spell it.
    """
    lowered = _APOSTROPHES.sub("", text.casefold())
    return _PUNCTUATION.sub(" ", lowered).strip()


_BY_PHRASE: dict[str, VoiceCommand] = {}
for _command in COMMANDS:
    for _phrase in _command.phrases:
        _BY_PHRASE.setdefault(normalize(_phrase), _command)


def match(text: str) -> VoiceCommand | None:
    """The command *text* is, taken as a whole utterance. ``None`` if it is prose.

    Never matches a phrase inside a longer string: the caller is expected to
    hand over one slice of audio's worth of transcription, and a slice that
    holds a sentence holds a sentence.
    """
    phrase = normalize(text)
    if not phrase or len(phrase.split()) > _MAX_WORDS:
        return None
    exact = _BY_PHRASE.get(phrase)
    if exact is not None:
        return exact

    best: VoiceCommand | None = None
    score = _RATIO
    for known, command in _BY_PHRASE.items():
        ratio = SequenceMatcher(None, phrase, known).ratio()
        if ratio >= score:
            best, score = command, ratio
    return best


def split(chunks: list[str]) -> list[tuple[str, object]]:
    """Turn transcribed slices into what to do about them, in the order spoken.

    Returns ``("text", str)`` and ``("command", VoiceCommand)`` pairs. Adjacent
    text runs are joined, so a dictation with no commands in it produces exactly
    one entry holding exactly the string it would have without any of this.
    """
    segments: list[tuple[str, object]] = []
    pending: list[str] = []
    for chunk in chunks:
        text = chunk.strip()
        if not text:
            continue
        command = match(text)
        if command is None:
            pending.append(text)
            continue
        if pending:
            segments.append(("text", " ".join(pending)))
            pending = []
        segments.append(("command", command))
    if pending:
        segments.append(("text", " ".join(pending)))
    return segments
