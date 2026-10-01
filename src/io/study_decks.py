"""Flashcard decks and Studio conversations, kept beside the notebook.

``.studio/decks/<uid>.json``, ``.studio/threads/<page uid>.json`` and the
conversations set aside, ``.studio/threads/past/<id>.json``. Inside
the workspace and synced like ``.index/``: cards are the person's work, and a
deck reviewed on the laptop should be due on the phone.

Two devices can review the same deck between syncs, so a save is a
read-merge-write against the file on disk, card by card, newest ``modified``
winning, with a tombstone per deleted card so a delete is not undone by the
other side's older copy.

Scheduling is SM-2 with four grades (Again / Hard / Good / Easy). Pure
functions of a card and a clock, so it is tested without waiting for days.
"""

from __future__ import annotations

import contextlib
import json
import os
import time
import uuid
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path

STUDIO_DIR = ".studio"
_THREAD_CAP = 60

AGAIN, HARD, GOOD, EASY = 1, 2, 3, 4
_DAY = 86_400.0
_RELEARN_S = 10 * 60.0
_MIN_EASE = 1.3


def _uid() -> str:
    return uuid.uuid4().hex[:12]


@dataclass
class Card:
    front: str
    back: str = ""
    kind: str = "basic"  # "basic" | "cloze"
    source_page: str = ""  # page uid the card was made from
    source_label: str = ""  # what to call it: "Thermodynamics · p.3"
    uid: str = field(default_factory=_uid)
    created: float = field(default_factory=time.time)
    modified: float = field(default_factory=time.time)
    due: float = 0.0  # 0 = new, due now
    interval: float = 0.0  # days
    ease: float = 2.5
    reps: int = 0
    lapses: int = 0
    reviewed_at: float = 0.0

    @property
    def is_new(self) -> bool:
        return self.reps == 0 and self.reviewed_at == 0.0

    @classmethod
    def from_dict(cls, data: dict) -> Card | None:
        if not isinstance(data, dict) or not data.get("front"):
            return None
        known = {f.name for f in fields(cls)}
        try:
            return cls(**{k: v for k, v in data.items() if k in known})
        except TypeError:
            return None


@dataclass
class Deck:
    title: str
    uid: str = field(default_factory=_uid)
    created: float = field(default_factory=time.time)
    modified: float = field(default_factory=time.time)
    cards: list[Card] = field(default_factory=list)
    # card uid -> when it was deleted
    deleted: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "uid": self.uid,
            "title": self.title,
            "created": self.created,
            "modified": self.modified,
            "cards": [asdict(c) for c in self.cards],
            "deleted": self.deleted,
        }

    @classmethod
    def from_dict(cls, data: dict) -> Deck:
        cards = [c for c in (Card.from_dict(d) for d in data.get("cards") or ()) if c]
        deleted = data.get("deleted") if isinstance(data.get("deleted"), dict) else {}
        return cls(
            title=str(data.get("title") or "Deck"),
            uid=str(data.get("uid") or _uid()),
            created=float(data.get("created") or 0.0),
            modified=float(data.get("modified") or 0.0),
            cards=cards,
            deleted={str(k): float(v) for k, v in deleted.items()},
        )

    def remove(self, card_uid: str, now: float | None = None) -> None:
        self.cards = [c for c in self.cards if c.uid != card_uid]
        self.deleted[card_uid] = time.time() if now is None else now
        self.modified = time.time() if now is None else now


# ── Scheduling ───────────────────────────────────────────────────────


def review(card: Card, grade: int, now: float | None = None) -> Card:
    """The card after being answered with *grade*."""
    now = time.time() if now is None else now
    ease, interval, reps, lapses = card.ease, card.interval, card.reps, card.lapses
    if grade == AGAIN:
        if reps:
            lapses += 1
        reps = 0
        ease = max(_MIN_EASE, ease - 0.2)
        return replace(
            card,
            ease=ease,
            interval=0.0,
            reps=0,
            lapses=lapses,
            due=now + _RELEARN_S,
            reviewed_at=now,
            modified=now,
        )
    if grade == HARD:
        interval = max(1.0, interval * 1.2) if reps else 1.0
        ease = max(_MIN_EASE, ease - 0.15)
    elif reps == 0:
        interval = 1.0 if grade == GOOD else 4.0
    elif reps == 1:
        interval = 6.0 if grade == GOOD else 8.0
    else:
        interval = max(interval + 1.0, interval * ease * (1.3 if grade == EASY else 1.0))
    if grade == EASY:
        ease += 0.15
    return replace(
        card,
        ease=ease,
        interval=interval,
        reps=reps + 1,
        lapses=lapses,
        due=now + interval * _DAY,
        reviewed_at=now,
        modified=now,
    )


def preview(card: Card, now: float | None = None) -> dict[int, float]:
    """grade -> seconds until the card would be due, for the button labels."""
    now = time.time() if now is None else now
    return {g: review(card, g, now).due - now for g in (AGAIN, HARD, GOOD, EASY)}


def human_interval(seconds: float) -> str:
    if seconds < 3600:
        return f"{max(1, round(seconds / 60))} min"
    if seconds < _DAY:
        return f"{round(seconds / 3600)} h"
    days = seconds / _DAY
    if days < 30:
        return f"{round(days)} d"
    if days < 365:
        return f"{days / 30:.1f} mo".replace(".0 ", " ")
    return f"{days / 365:.1f} y".replace(".0 ", " ")


def due_cards(deck: Deck, now: float | None = None, new_limit: int = 20) -> list[Card]:
    """What to review now: due reviews first (most overdue first), then new cards."""
    now = time.time() if now is None else now
    reviews = sorted((c for c in deck.cards if not c.is_new and c.due <= now), key=lambda c: c.due)
    new = [c for c in deck.cards if c.is_new][:new_limit]
    return reviews + new


def due_count(deck: Deck, now: float | None = None) -> int:
    return len(due_cards(deck, now))


# ── Storage ──────────────────────────────────────────────────────────


def decks_dir(workspace: Path | str) -> Path:
    return Path(workspace) / STUDIO_DIR / "decks"


def threads_dir(workspace: Path | str) -> Path:
    return Path(workspace) / STUDIO_DIR / "threads"


def _read_json(path: Path) -> object:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def load_deck(workspace: Path | str, uid: str) -> Deck | None:
    data = _read_json(decks_dir(workspace) / f"{uid}.json")
    return Deck.from_dict(data) if isinstance(data, dict) else None


def list_decks(workspace: Path | str) -> list[Deck]:
    folder = decks_dir(workspace)
    if not folder.is_dir():
        return []
    decks = []
    for path in folder.glob("*.json"):
        data = _read_json(path)
        if isinstance(data, dict):
            decks.append(Deck.from_dict(data))
    decks.sort(key=lambda d: d.modified, reverse=True)
    return decks


def merge(ours: Deck, theirs: Deck) -> Deck:
    """Both sides' cards, each at its newest; deletions win over older edits."""
    deleted = dict(theirs.deleted)
    for k, v in ours.deleted.items():
        deleted[k] = max(v, deleted.get(k, 0.0))
    cards: dict[str, Card] = {}
    order: list[str] = []
    for card in [*ours.cards, *theirs.cards]:
        held = cards.get(card.uid)
        if held is None:
            order.append(card.uid)
            cards[card.uid] = card
        elif card.modified > held.modified:
            cards[card.uid] = card
    kept = [cards[u] for u in order if cards[u].modified > deleted.get(u, -1.0)]
    newer = ours if ours.modified >= theirs.modified else theirs
    return replace(
        newer,
        cards=kept,
        deleted=deleted,
        modified=max(ours.modified, theirs.modified),
        created=min(ours.created or theirs.created, theirs.created or ours.created),
    )


def save_deck(workspace: Path | str, deck: Deck) -> Deck:
    """Write *deck*, merged with whatever another device left on disk."""
    on_disk = load_deck(workspace, deck.uid)
    merged = merge(deck, on_disk) if on_disk is not None else deck
    _write_json(decks_dir(workspace) / f"{deck.uid}.json", merged.to_dict())
    return merged


def delete_deck(workspace: Path | str, uid: str) -> None:
    with contextlib.suppress(OSError):
        (decks_dir(workspace) / f"{uid}.json").unlink()


# ── Export ───────────────────────────────────────────────────────────


def to_anki_tsv(deck: Deck) -> str:
    """Anki's plain-text import: front, back, tags. Cloze syntax is Anki's own."""
    tag = "".join(c if c.isalnum() else "_" for c in deck.title).strip("_") or "penultimate"

    def cell(text: str) -> str:
        return text.replace("\t", " ").replace("\r", "").replace("\n", "<br>")

    lines = ["#separator:tab", "#html:true", "#tags column:3"]
    lines += [f"{cell(c.front)}\t{cell(c.back)}\t{tag}" for c in deck.cards]
    return "\n".join(lines) + "\n"


# ── Conversations ────────────────────────────────────────────────────


def load_thread(workspace: Path | str, page_uid: str) -> list[dict]:
    if not page_uid:
        return []
    data = _read_json(threads_dir(workspace) / f"{page_uid}.json")
    rows = data.get("messages") if isinstance(data, dict) else None
    return [m for m in rows or () if isinstance(m, dict) and m.get("role") and "text" in m]


def save_thread(workspace: Path | str, page_uid: str, messages: list[dict], title: str = "") -> None:
    if not page_uid:
        return
    path = threads_dir(workspace) / f"{page_uid}.json"
    if not messages:
        with contextlib.suppress(OSError):
            path.unlink()
        return
    _write_json(path, {"page": page_uid, "title": title, "messages": messages[-_THREAD_CAP:]})


# A page's conversation is kept as long as the page. One set aside with "New
# conversation" is kept _KEEP_DAYS after it was last used, or for good if starred.
_KEEP_DAYS = 30


@dataclass
class Conversation:
    id: str  # "" for the conversation open on its page
    page: str
    title: str  # the page's
    subject: str  # the first thing asked
    updated: float
    turns: int
    starred: bool = False


def past_dir(workspace: Path | str) -> Path:
    return threads_dir(workspace) / "past"


def _summary(data: dict, id_: str) -> Conversation | None:
    rows = [m for m in data.get("messages") or () if isinstance(m, dict) and m.get("role")]
    if not rows:
        return None
    asked = [m for m in rows if m.get("role") == "user"]
    stamps = [float(m.get("at") or 0) for m in rows]
    return Conversation(
        id=id_,
        page=str(data.get("page") or ""),
        title=str(data.get("title") or ""),
        subject=" ".join(str(asked[0].get("text", "") if asked else "").split()),
        updated=float(data.get("updated") or max(stamps, default=0.0)),
        turns=len(asked),
        starred=bool(data.get("starred")),
    )


def archive_thread(
    workspace: Path | str, page_uid: str, messages: list[dict], title: str = "", now: float | None = None
) -> str:
    """Set a page's conversation aside, so a new one can start. Returns its id."""
    if not page_uid or not messages:
        return ""
    stamps = [float(m.get("at") or 0) for m in messages]
    id_ = _uid()
    _write_json(
        past_dir(workspace) / f"{id_}.json",
        {
            "id": id_,
            "page": page_uid,
            "title": title,
            "updated": max(stamps, default=0.0) or (time.time() if now is None else now),
            "starred": False,
            "messages": messages[-_THREAD_CAP:],
        },
    )
    return id_


def list_conversations(workspace: Path | str, now: float | None = None) -> list[Conversation]:
    """Every page's open conversation and every one set aside, newest first.

    Set-aside ones past their time are deleted on the way.
    """
    now = time.time() if now is None else now
    found: list[Conversation] = []
    for path in threads_dir(workspace).glob("*.json"):
        data = _read_json(path)
        if isinstance(data, dict) and (c := _summary({"page": path.stem, **data}, "")):
            found.append(c)
    for path in past_dir(workspace).glob("*.json"):
        data = _read_json(path)
        c = _summary(data, path.stem) if isinstance(data, dict) else None
        if c is None or (not c.starred and now - c.updated > _KEEP_DAYS * _DAY):
            with contextlib.suppress(OSError):
                path.unlink()
            continue
        found.append(c)
    found.sort(key=lambda c: c.updated, reverse=True)
    return found


def star_conversation(workspace: Path | str, id_: str, starred: bool) -> None:
    path = past_dir(workspace) / f"{id_}.json"
    data = _read_json(path)
    if isinstance(data, dict):
        _write_json(path, {**data, "starred": starred})


def delete_conversation(workspace: Path | str, id_: str) -> None:
    with contextlib.suppress(OSError):
        (past_dir(workspace) / f"{id_}.json").unlink()


def restore_conversation(workspace: Path | str, id_: str) -> str:
    """Make a set-aside conversation its page's open one again.

    Whatever was open on that page is set aside in its place. Returns the
    page's uid, or "" if the conversation is gone.
    """
    data = _read_json(past_dir(workspace) / f"{id_}.json")
    if not isinstance(data, dict) or not data.get("page"):
        return ""
    page = str(data["page"])
    open_now = _read_json(threads_dir(workspace) / f"{page}.json")
    if isinstance(open_now, dict):
        archive_thread(workspace, page, load_thread(workspace, page), str(open_now.get("title") or ""))
    save_thread(workspace, page, list(data.get("messages") or []), str(data.get("title") or ""))
    delete_conversation(workspace, id_)
    return page
