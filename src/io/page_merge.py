"""Folding two devices' edits of one page together, item by item.

Each item on a page has a uid, so two copies can be compared with the last
version both agreed on, the way workspace.json is (src/io/sync.merge_metadata):

- an item only one side changed, added or deleted takes that side's change;
- the same change on both sides is no disagreement;
- an item both sides changed differently goes to the newer edit: the item's
  own ``modified_at`` where both have one (text boxes, media), otherwise the
  page edited last; a tie goes to ours;
- an item changed on one side and deleted on the other is kept: an edit beats
  an erase, and once kept it is in the base, so erasing it again sticks;
- a page field (title, paper, ...) both sides changed goes to the page edited
  last, the same way.

A side that lost anything that way is named in :attr:`Merged.overruled`, and
the round keeps that side's whole page in history, so nothing is ever only
in the other device's past. Only pages whose items can't be lined up (missing
or repeated uids) are not merged: :func:`merge_page` returns None and the
round falls back to a conflict copy.

The phone's port is org.penultimate.sync.Merge.page, held to this by
spec/sync_scenarios.
"""

from __future__ import annotations

import json
from typing import NamedTuple

from .sync import _merge_order

# Lists of items with a uid, merged item by item. Their order is drawing order.
ITEM_LISTS = ("strokes", "text_boxes", "media_items", "frames")
# Lists of plain values, merged as sets: what either side added or removed.
SET_LISTS = ("tags", "links")

_MISSING = object()


class _Clash(Exception):
    pass


class Merged(NamedTuple):
    page: dict
    overruled: frozenset[str]  # "ours" and/or "theirs": whose edits lost a clash


class _Picker:
    """Decides each value, settling a clash the way the module says."""

    def __init__(self, ours_page: dict, theirs_page: dict) -> None:
        o, t = _stamp(ours_page), _stamp(theirs_page)
        self.newer = "theirs" if t > o else "ours"
        self.overruled: set[str] = set()

    def __call__(self, base, ours, theirs):
        if ours == theirs or theirs == base:
            return ours
        if ours == base:
            return theirs
        if ours is _MISSING or theirs is _MISSING:  # an edit beats an erase
            winner = "theirs" if ours is _MISSING else "ours"
        else:
            winner = self._newer_item(ours, theirs) or self.newer
        self.overruled.add("ours" if winner == "theirs" else "theirs")
        return theirs if winner == "theirs" else ours

    @staticmethod
    def _newer_item(ours, theirs) -> str | None:
        if not (isinstance(ours, dict) and isinstance(theirs, dict)):
            return None
        o, t = ours.get("modified_at"), theirs.get("modified_at")
        if _is_number(o) and _is_number(t) and o != t:
            return "theirs" if t > o else "ours"
        return None


def _is_number(value) -> bool:
    return type(value) in (int, float)


def _stamp(page: dict) -> float:
    value = page.get("modified_at")
    return float(value) if _is_number(value) else 0.0


def _key(value) -> str:
    return json.dumps(value, sort_keys=True)


def _merge_set(base: list, ours: list, theirs: list) -> list:
    was = {_key(v) for v in base}
    mine = {_key(v) for v in ours}
    gone = {k for k in was if k not in {_key(v) for v in theirs}}
    merged = [v for v in ours if _key(v) not in gone]
    held = {_key(v) for v in merged}
    for value in theirs:
        k = _key(value)
        if k not in held and k not in was and k not in mine:
            merged.append(value)
            held.add(k)
    return merged


def _by_uid(items: list) -> dict[str, dict]:
    found: dict[str, dict] = {}
    for item in items:
        uid = item.get("uid") if isinstance(item, dict) else None
        if not isinstance(uid, str) or uid in found:
            raise _Clash  # not ours to line up
        found[uid] = item
    return found


def _merge_items(base: list, ours: list, theirs: list, pick: _Picker) -> list:
    was, mine, other = _by_uid(base), _by_uid(ours), _by_uid(theirs)
    kept: dict[str, dict] = {}
    for uid in {**was, **mine, **other}:
        b, o, t = was.get(uid, _MISSING), mine.get(uid, _MISSING), other.get(uid, _MISSING)
        value = pick(b, o, t)
        if value is not _MISSING:
            kept[uid] = value

    def order(items: list) -> list[str]:
        return [item["uid"] for item in items if item["uid"] in kept]

    base_order, our_order, their_order = order(base), order(ours), order(theirs)
    # Whoever rearranged what both held sets the order; the other side's new
    # items go in after what they followed there.
    common = [uid for uid in base_order if uid in mine and uid in other]
    if [uid for uid in our_order if uid in common] == common:
        winner, loser = their_order, our_order
    else:
        winner, loser = our_order, their_order
    weave = [uid for uid in loser if uid not in winner]
    return [kept[uid] for uid in _merge_order(winner, loser, weave)]


def merge_page(base: dict, ours: dict, theirs: dict) -> Merged | None:
    """*ours* and *theirs* folded together over *base*; None if they can't be lined up."""
    if not all(isinstance(d, dict) for d in (base, ours, theirs)):
        return None
    pick = _Picker(ours, theirs)
    try:
        merged: dict = {}
        keys = list(ours) + [k for k in theirs if k not in ours]
        for key in keys:
            b, o, t = base.get(key, _MISSING), ours.get(key, _MISSING), theirs.get(key, _MISSING)
            if key == "modified_at" and all(_is_number(v) for v in (o, t)):
                value = max(o, t)
            elif key == "edited_on" and o is not _MISSING and t is not _MISSING:
                # Who edited it last: the page edited last says.
                value = t if pick.newer == "theirs" else o
            elif key in ITEM_LISTS and all(isinstance(v, list) for v in (o, t)):
                value = _merge_items(b if isinstance(b, list) else [], o, t, pick)
            elif key in SET_LISTS and all(isinstance(v, list) for v in (o, t)):
                value = _merge_set(b if isinstance(b, list) else [], o, t)
            else:
                value = pick(b, o, t)
            if value is not _MISSING:
                merged[key] = value
    except _Clash:
        return None
    # The page format puts the content last, so a header-only read still works.
    content = ("strokes", "text_boxes", "media_items", "frames", "presentation_minutes")
    tail = {k: merged.pop(k) for k in content if k in merged}
    return Merged({**merged, **tail}, frozenset(pick.overruled))
