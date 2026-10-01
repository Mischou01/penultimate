"""What the Studio asks a model to do, and reading back what it answers.

Each action is a sentence of instructions plus a couple of options the panel
shows as chips. Flashcards and quizzes come back as JSON, read tolerantly —
models wrap it in code fences, add a sentence before it, leave a trailing
comma — and a reply that still cannot be read gets one repair request.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Action:
    id: str
    label: str
    # option key -> ((value, label), ...); the first value is the default.
    options: dict[str, tuple[tuple[str, str], ...]] = field(default_factory=dict)
    # Answers that are data rather than prose.
    structured: bool = False


ACTIONS: tuple[Action, ...] = (
    Action(
        "summarize",
        "Summarize",
        {
            "style": (
                ("brief", "Brief"),
                ("detailed", "Detailed"),
                ("outline", "Outline"),
                ("cornell", "Cornell"),
            )
        },
    ),
    Action(
        "explain",
        "Explain",
        {
            "level": (
                ("student", "Like a student"),
                ("simple", "Simply"),
                ("deep", "In depth"),
            ),
            "extra": (("example", "With an example"), ("steps", "Step by step"), ("none", "Plain")),
        },
    ),
    Action(
        "flashcards",
        "Flashcards",
        {
            "count": (("auto", "As many as fit"), ("5", "5 cards"), ("10", "10 cards"), ("20", "20 cards")),
            "kind": (("basic", "Question/answer"), ("cloze", "Fill the gap")),
        },
        structured=True,
    ),
    Action(
        "quiz",
        "Quiz",
        {"count": (("5", "5 questions"), ("3", "3 questions"), ("10", "10 questions"))},
        structured=True,
    ),
    Action("terms", "Key terms"),
    Action("check", "Check my notes"),
)

ACTIONS_BY_ID = {a.id: a for a in ACTIONS}


def defaults(action_id: str) -> dict[str, str]:
    action = ACTIONS_BY_ID[action_id]
    return {key: values[0][0] for key, values in action.options.items()}


def system_prompt(language: str = "") -> str:
    lang = (
        f"Always answer in {language}."
        if language
        else "Answer in the language the notes are written in."
    )
    return (
        "You are the study companion inside Penultimate, a notes app where people "
        "write by hand, type, and annotate PDFs. You help them learn what is in "
        "their own material.\n"
        "- The material is given as tagged items like [p1], [p2]. Ground what you "
        "say in it, and show where: after a statement that comes from the material, "
        "cite the item and quote the few words it rests on, exactly as they appear "
        'there, as [p2: "the quoted words"]. Keep quotes short (3–12 words) and '
        "verbatim so they can be found again in the notes; for handwriting or a "
        "screenshot, quote what is written. Cite at the end of the sentence or "
        "point it supports, once per point rather than after every clause. Use a "
        "bare [p2] only when no particular words carry the point. Never cite an "
        "item for something it does not say.\n"
        "- Highlighted passages and handwritten notes on a PDF show what the person "
        "found important; weight them accordingly.\n"
        "- Images show pages with the person's handwriting on them; read the "
        "handwriting as part of the notes.\n"
        "- Write mathematics as LaTeX between $…$ (inline) or $$…$$ (display).\n"
        "- Use Markdown: short paragraphs, lists and **bold** for key terms.\n"
        "- Be accurate. If the notes contain a mistake, point it out kindly. If the "
        "material does not cover something, say so rather than inventing it.\n"
        f"- {lang}"
    )


_SUMMARY = {
    "brief": "Summarize the material in 3–6 bullet points that capture what matters most.",
    "detailed": (
        "Write a thorough summary of the material, organised under short headings, "
        "keeping definitions, formulas and the reasoning that connects them."
    ),
    "outline": "Turn the material into a hierarchical outline (nested bullet list) of its structure.",
    "cornell": (
        "Write Cornell-style notes: a '## Cues' list of questions/keywords, a "
        "'## Notes' section answering them, and a 2–3 sentence '## Summary'."
    ),
}
_LEVEL = {
    "simple": "Explain it simply, as to a curious 12-year-old, without jargon.",
    "student": "Explain it clearly for a university student meeting it for the first time.",
    "deep": "Explain it in depth, with the precise definitions, the why, and edge cases.",
}
_EXTRA = {
    "example": " Include one concrete worked example.",
    "steps": " Go step by step.",
    "none": "",
}


def instruction(action_id: str, options: dict[str, str] | None = None) -> str:
    """The user-turn text that asks for *action_id* over the attached material."""
    opts = {**defaults(action_id), **(options or {})}
    if action_id == "summarize":
        return _SUMMARY.get(opts["style"], _SUMMARY["brief"])
    if action_id == "explain":
        return (
            "Explain the material (or the selected passage, if there is one). "
            + _LEVEL.get(opts["level"], _LEVEL["student"])
            + _EXTRA.get(opts["extra"], "")
        )
    if action_id == "flashcards":
        count = opts["count"]
        how_many = (
            "as many flashcards as the material deserves (usually 5–15)"
            if count == "auto"
            else f"exactly {count} flashcards"
        )
        if opts["kind"] == "cloze":
            shape = (
                'Each card is a cloze deletion: "front" is one self-contained sentence '
                "with the key term wrapped as {{c1::term}}, \"back\" is a short extra note "
                "(may be empty)."
            )
        else:
            shape = (
                '"front" is a precise question that tests understanding (not trivia), '
                '"back" is a concise answer.'
            )
        return (
            f"Make {how_many} from the material. {shape} Prefer what was highlighted "
            "or annotated. Reply with ONLY a JSON array, no prose, of objects "
            '{"front": "...", "back": "...", "source": "p1", "quote": "..."} where source '
            "is the tag of the item the card came from and quote is the few words of it "
            "(verbatim, 3–12 words) the card rests on. LaTeX inside strings must escape "
            "backslashes."
        )
    if action_id == "quiz":
        return (
            f"Write a {opts['count']}-question multiple-choice quiz on the material, "
            "each with 4 plausible choices and one correct answer. Reply with ONLY a "
            'JSON array of {"question": "...", "choices": ["...", "...", "...", "..."], '
            '"answer": 0, "explanation": "...", "source": "p1", "quote": "..."} where '
            "answer is the index of the correct choice and quote is the few words of the "
            "source item (verbatim, 3–12 words) that settle it."
        )
    if action_id == "terms":
        return (
            "List the key terms and concepts in the material as a Markdown list, "
            "one per line, in the form '- **Term** — one-sentence definition'."
        )
    if action_id == "check":
        return (
            "Review these notes as a tutor would. Point out (1) mistakes or "
            "misconceptions, (2) important things from the source material that the "
            "notes leave out, and (3) one or two questions to test understanding. "
            "Be specific: quote the line in the notes each remark is about."
        )
    raise KeyError(action_id)


REPAIR = (
    "That reply could not be read as JSON. Reply again with ONLY the JSON array — "
    "no code fences, no commentary."
)


# ── Reading answers ──────────────────────────────────────────────────


def _json_array(text: str) -> list | None:
    text = re.sub(r"^```[a-zA-Z]*\s*|\s*```\s*$", "", text.strip())
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end <= start:
        return None
    chunk = text[start : end + 1]
    for candidate in (chunk, re.sub(r",\s*([\]}])", r"\1", chunk)):
        try:
            value = json.loads(candidate)
        except ValueError:
            # A model that writes \frac in a JSON string has not escaped it.
            try:
                value = json.loads(re.sub(r'\\(?![\\"/bfnrtu])', r"\\\\", candidate))
            except ValueError:
                continue
        if isinstance(value, list):
            return value
    return None


# An unescaped \frac is valid JSON — a form feed and "rac" — so a model that
# forgot to escape its LaTeX parses cleanly into nonsense. These characters
# never belong on a flashcard, so turning them back is safe; newline is only
# undone before the commands that start with n, since real line breaks happen.
_SWALLOWED = re.compile(r"[\f\b]|\t(?=[a-z])|\r(?=[a-z])|\n(?=(?:abla|eq|u\b|ot|i\b|ewline|exists))")
_ESCAPES = {"\f": "\\f", "\b": "\\b", "\t": "\\t", "\r": "\\r", "\n": "\\n"}


def _text(value: object) -> str:
    return _SWALLOWED.sub(lambda m: _ESCAPES[m.group(0)], str(value or "")).strip()


def _source(value: object) -> str:
    return str(value or "").strip().strip("[]")


def parse_cards(text: str) -> list[dict] | None:
    """``[{front, back, source}]``; None when the reply is not readable at all."""
    rows = _json_array(text)
    if rows is None:
        return None
    cards = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        front = _text(row.get("front") or row.get("question"))
        back = _text(row.get("back") or row.get("answer"))
        if front:
            cards.append(
                {"front": front, "back": back, "source": _source(row.get("source")), "quote": _text(row.get("quote"))}
            )
    return cards


def parse_quiz(text: str) -> list[dict] | None:
    rows = _json_array(text)
    if rows is None:
        return None
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        choices = [_text(c) for c in row.get("choices") or () if str(c).strip()]
        try:
            answer = int(row.get("answer", -1))
        except (TypeError, ValueError):
            answer = -1
        question = _text(row.get("question"))
        if question and len(choices) >= 2 and 0 <= answer < len(choices):
            out.append(
                {
                    "question": question,
                    "choices": choices,
                    "answer": answer,
                    "explanation": _text(row.get("explanation")),
                    "source": _source(row.get("source")),
                    "quote": _text(row.get("quote")),
                }
            )
    return out


def parse_terms(text: str) -> list[str]:
    """The bold terms of a key-terms answer, for tagging the page with them."""
    terms = []
    for match in re.finditer(r"^\s*[-*]\s+\*\*(.+?)\*\*", text, re.MULTILINE):
        term = match.group(1).strip().rstrip(":")
        if term and term.lower() not in (t.lower() for t in terms):
            terms.append(term)
    return terms


def find_quote(text: str, quote: str) -> tuple[int, int] | None:
    """Where a cited *quote* sits in *text*, as (start, length), or None.

    Models re-flow whitespace and drop the odd word, so this matches across any
    run of spaces, ignoring case, and falls back to the quote's first and then
    last few words — enough to land the eye on the right line.
    """
    words = re.findall(r"\S+", quote.strip(" \"'“”‘’…."))
    runs = [words] + ([words[:5], words[-5:]] if len(words) > 5 else [])
    for run in runs if words else ():
        match = re.search(r"\s+".join(map(re.escape, run)), text, re.IGNORECASE)
        if match:
            return match.start(), match.end() - match.start()
    return None


CLOZE = re.compile(r"\{\{c\d+::(.+?)(?:::(.*?))?\}\}")


def cloze_front(text: str) -> str:
    return CLOZE.sub(lambda m: f"[{m.group(2)}]" if m.group(2) else "[…]", text)


def cloze_back(text: str) -> str:
    return CLOZE.sub(lambda m: f"**{m.group(1)}**", text)
