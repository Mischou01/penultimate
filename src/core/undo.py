"""Undo/redo as commands over the page *model*.

Every graphics item is rebuilt from its model object when a page loads, so a
command that held item references would be pointing at freed C++ objects the
moment the user switched pages — which is why the previous stack wiped itself
on every switch. Commands here name their targets by model object (``Stroke``,
``TextBox``, ``MediaItem``) and let the scene reconcile the view afterwards.
History therefore survives leaving a page and coming back, and a command
replays whether or not its page is the one currently on screen.

Three commands cover the whole app, because every edit is one of three shapes:
something arrived (:class:`AddItems`), something left (:class:`RemoveItems`),
or something stayed put and changed (:class:`ChangeItems`). A move, a resize,
a rotation, a recolour and a text edit differ only in *which fields* they
patch, so they share one command rather than one branch each.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from PySide6.QtCore import QObject, Signal

# How long two mergeable edits may be apart and still collapse into one step.
_MERGE_WINDOW_S = 1.0

STROKE = "stroke"
TEXT = "text"
MEDIA = "media"


class Canvas(Protocol):
    """The slice of the scene a command needs to show its work.

    Implemented by ``CanvasScene``; kept narrow so commands stay testable
    against a stub.
    """

    def insert_model(self, page: Any, kind: str, obj: Any, index: int) -> None: ...

    def remove_model(self, page: Any, kind: str, obj: Any) -> None: ...

    def refresh_model(self, page: Any, kind: str, obj: Any) -> None: ...


@dataclass
class Entry:
    """One model object and the slot it occupies in its page list."""

    kind: str
    obj: Any
    index: int


@dataclass
class Patch:
    """Model fields before and after an edit, for one object."""

    kind: str
    obj: Any
    before: dict[str, Any]
    after: dict[str, Any]


class Command:
    text = "Edit"

    def undo(self, canvas: Canvas, page: Any) -> None:
        raise NotImplementedError

    def redo(self, canvas: Canvas, page: Any) -> None:
        raise NotImplementedError

    def merge_with(self, other: "Command") -> bool:
        """Absorb *other*, which happened after self. False = keep both."""
        return False

    def targets(self) -> list[Any]:
        """The model objects this command edits."""
        return []


@dataclass
class AddItems(Command):
    """Something arrived: a drawn stroke, a paste, an inserted image."""

    entries: list[Entry]
    text: str = "Add"

    def redo(self, canvas: Canvas, page: Any) -> None:
        # Ascending, so each index is meaningful by the time it is used. Media
        # first: ink drawn on a card is rebuilt as its child, so needs it there.
        for entry in sorted(self.entries, key=lambda e: (e.kind != MEDIA, e.index)):
            canvas.insert_model(page, entry.kind, entry.obj, entry.index)

    def undo(self, canvas: Canvas, page: Any) -> None:
        for entry in self.entries:
            canvas.remove_model(page, entry.kind, entry.obj)

    def targets(self) -> list[Any]:
        return [entry.obj for entry in self.entries]


@dataclass
class RemoveItems(AddItems):
    """Something left: an erase, a deleted selection. The same edit, read
    backwards."""

    text: str = "Remove"

    def redo(self, canvas: Canvas, page: Any) -> None:
        super().undo(canvas, page)

    def undo(self, canvas: Canvas, page: Any) -> None:
        super().redo(canvas, page)


@dataclass
class ReplaceItems(Command):
    """Some items gave way to others: a partial erase cutting strokes into
    the pieces it left. Each list holds the slots of its own side's page."""

    removed: list[Entry]
    added: list[Entry]
    text: str = "Replace"

    def redo(self, canvas: Canvas, page: Any) -> None:
        RemoveItems(self.removed).redo(canvas, page)
        AddItems(self.added).redo(canvas, page)

    def undo(self, canvas: Canvas, page: Any) -> None:
        AddItems(self.added).undo(canvas, page)
        RemoveItems(self.removed).undo(canvas, page)

    def targets(self) -> list[Any]:
        return [entry.obj for entry in self.removed + self.added]


@dataclass
class ChangeItems(Command):
    """Something stayed and changed: move, resize, rotate, recolour, retype.

    *merge_key* lets a run of related edits collapse into one step — typing in
    a text box should be one Ctrl+Z, not one per keystroke. None never merges.
    """

    patches: list[Patch]
    text: str = "Change"
    merge_key: str | None = None
    _at: float = field(default_factory=time.monotonic)

    def redo(self, canvas: Canvas, page: Any) -> None:
        self._apply(canvas, page, "after")

    def undo(self, canvas: Canvas, page: Any) -> None:
        self._apply(canvas, page, "before")

    def _apply(self, canvas: Canvas, page: Any, side: str) -> None:
        for patch in self.patches:
            for name, value in getattr(patch, side).items():
                setattr(patch.obj, name, value)
            canvas.refresh_model(page, patch.kind, patch.obj)

    def targets(self) -> list[Any]:
        return [patch.obj for patch in self.patches]

    def merge_with(self, other: Command) -> bool:
        if (
            not isinstance(other, ChangeItems)
            or self.merge_key is None
            or other.merge_key != self.merge_key
            or other._at - self._at > _MERGE_WINDOW_S
        ):
            return False
        # Keep our "before" (where the run started) and take their "after".
        by_obj = {id(p.obj): p for p in self.patches}
        for patch in other.patches:
            mine = by_obj.get(id(patch.obj))
            if mine is None:
                self.patches.append(patch)
            else:
                mine.after = patch.after
        self._at = other._at
        return True


@dataclass
class Steps(Command):
    """Edits of different kinds that one gesture made, undone as one: an
    eraser swipe that took strokes and highlights."""

    commands: list[Command]
    text: str = "Edit"

    def redo(self, canvas: Canvas, page: Any) -> None:
        for command in self.commands:
            command.redo(canvas, page)

    def undo(self, canvas: Canvas, page: Any) -> None:
        for command in reversed(self.commands):
            command.undo(canvas, page)

    def targets(self) -> list[Any]:
        return [obj for command in self.commands for obj in command.targets()]


class UndoStack(QObject):
    """One page's history. Bounded, so a long session can't grow forever."""

    availability_changed = Signal()
    changed = Signal()  # an edit landed or was replayed; mark dirty

    def __init__(self, page: Any, limit: int = 200) -> None:
        super().__init__()
        self.page = page
        self._limit = limit
        self._done: list[Command] = []
        self._undone: list[Command] = []

    def can_undo(self) -> bool:
        return bool(self._done)

    def can_redo(self) -> bool:
        return bool(self._undone)

    def push(self, command: Command) -> None:
        """Record an edit the caller has *already* performed."""
        self._undone.clear()
        if not self._done or not self._done[-1].merge_with(command):
            self._done.append(command)
            del self._done[: max(0, len(self._done) - self._limit)]
        self.availability_changed.emit()
        self.changed.emit()

    def labels(self) -> tuple[list[str], list[str]]:
        """What undo and redo would replay, nearest step first."""
        return (
            [command.text for command in reversed(self._done)],
            [command.text for command in reversed(self._undone)],
        )

    def undo(self, canvas: Canvas, steps: int = 1) -> bool:
        return self._step(canvas, steps, self._done, self._undone, "undo")

    def redo(self, canvas: Canvas, steps: int = 1) -> bool:
        return self._step(canvas, steps, self._undone, self._done, "redo")

    def _step(
        self,
        canvas: Canvas,
        steps: int,
        source: list[Command],
        target: list[Command],
        method: str,
    ) -> bool:
        taken = 0
        while source and taken < steps:
            command = source.pop()
            getattr(command, method)(canvas, self.page)
            target.append(command)
            taken += 1
        if taken:
            self.availability_changed.emit()
            self.changed.emit()
        return bool(taken)

    def take_since(self, depth: int) -> list[Command]:
        """Withdraw the steps recorded after *depth* without undoing them."""
        taken = self._done[depth:]
        del self._done[depth:]
        if taken:
            self.availability_changed.emit()
        return taken

    def clear(self) -> None:
        self._done.clear()
        self._undone.clear()
        self.availability_changed.emit()

    # ── Presentation's exit sweep ────────────────────────────────────
    #
    # A talk's erasures are undone wholesale when the presenter leaves, but
    # only for ink the page already held: what they both drew and rubbed out
    # during the talk is meant to stay gone.

    def depth(self) -> int:
        """A mark a caller can hand back to :meth:`undo_removals` later."""
        return len(self._done)

    def undo_removals(self, canvas: Canvas, since: int, only: set[str]) -> None:
        """Put back objects removed since *since* whose uid is in *only*.

        Walked newest-first, like undo itself: each removal recorded the index
        its object sat at, and those only line up again if the later removals
        are reversed first. Honoured entries are dropped so a later Ctrl+Z
        doesn't replay our work as a no-op.
        """
        kept: list[Command] = []
        for command in reversed(self._done[since:]):
            if not isinstance(command, RemoveItems):
                kept.append(command)
                continue
            mine = [e for e in command.entries if e.obj.uid in only]
            if not mine:
                kept.append(command)
                continue
            RemoveItems(mine).undo(canvas, self.page)
            taken = {id(e) for e in mine}
            rest = [e for e in command.entries if id(e) not in taken]
            if rest:
                kept.append(RemoveItems(rest, text=command.text))
        self._done[since:] = reversed(kept)
        self.availability_changed.emit()
