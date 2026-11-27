"""Folding two devices' edits of one page together, item by item.

A page changed on both sides between two sync rounds used to become a conflict
copy straight away. Most of the time the two edits never touched the same
thing: a stroke drawn on the phone, a text box typed on the laptop. Each item
on a page has a uid, so the two copies can be compared with the last version
both agreed on, the way workspace.json is (src/io/sync.merge_metadata):

- an item only one side changed, added or deleted takes that side's change;
- the same change on both sides is no disagreement;
- an item changed on both sides differently, or changed on one and deleted on
  the other, is a real clash, and :func:`merge_page` returns None so the round
  falls back to the conflict copy.

Ink can't clash: a new stroke is always a new item, and the partial eraser
deletes the stroke it cuts and adds its pieces as new ones.

The phone's port is org.penultimate.sync.Merge.page, held to this by
spec/sync_scenarios.
"""

from __future__ import annotations

import json

from .sync import _merge_order

# Lists of items with a uid, merged item by item. Their order is drawing order.
ITEM_LISTS = ("strokes", "text_boxes", "media_items", "frames")
# Lists of plain values, merged as sets: what either side added or removed.
SET_LISTS = ("tags", "links")

_MISSING = object()


class _Clash(Exception):
    pass


def _pick(base, ours, theirs):
    """One value changed on at most one side, or the same way on both."""
    if ours == theirs or theirs == base:
        return ours
    if ours == base:
        return theirs
    raise _Clash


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


def _merge_items(base: list, ours: list, theirs: list) -> list:
    was, mine, other = _by_uid(base), _by_uid(ours), _by_uid(theirs)
    kept: dict[str, dict] = {}
    for uid in {**was, **mine, **other}:
        b, o, t = was.get(uid, _MISSING), mine.get(uid, _MISSING), other.get(uid, _MISSING)
        value = _pick(b, o, t)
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


def merge_page(base: dict, ours: dict, theirs: dict) -> dict | None:
    """*ours* and *theirs* folded together over *base*, or None on a real clash."""
    if not all(isinstance(d, dict) for d in (base, ours, theirs)):
        return None
    try:
        merged: dict = {}
        keys = list(ours) + [k for k in theirs if k not in ours]
        for key in keys:
            b, o, t = base.get(key, _MISSING), ours.get(key, _MISSING), theirs.get(key, _MISSING)
            if key == "modified_at" and all(type(v) in (int, float) for v in (o, t)):
                value = max(o, t)
            elif key in ITEM_LISTS and all(isinstance(v, list) for v in (o, t)):
                value = _merge_items(b if isinstance(b, list) else [], o, t)
            elif key in SET_LISTS and all(isinstance(v, list) for v in (o, t)):
                value = _merge_set(b if isinstance(b, list) else [], o, t)
            else:
                value = _pick(b, o, t)
            if value is not _MISSING:
                merged[key] = value
    except _Clash:
        return None
    # The page format puts the content last, so a header-only read still works.
    content = ("strokes", "text_boxes", "media_items", "frames", "presentation_minutes")
    tail = {k: merged.pop(k) for k in content if k in merged}
    return {**merged, **tail}
