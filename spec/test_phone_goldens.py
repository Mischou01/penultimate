"""spec/fixtures/agenda_parse.json, history_snapshot.json and ink_edits.json are
what the desktop does today with a typed event, with a snapshot of the fixture
notebook, and with a page ink was drawn on and erased from.

When this fails, the desktop changed: run the matching ``spec/make_*_golden.py``
and commit the result with the change; the phone's ``EventTextTest``,
``HistoryTest`` and ``InkEditTest`` then say what it has to follow.
"""

import json

import make_agenda_golden


def test_event_parsing_is_current():
    committed = json.loads(make_agenda_golden.OUT.read_text(encoding="utf-8"))
    assert make_agenda_golden.build() == committed


def test_history_snapshot_is_current():
    import make_history_golden

    committed = json.loads(make_history_golden.OUT.read_text(encoding="utf-8"))
    assert make_history_golden.build() == committed


def test_ink_edits_are_current():
    import make_ink_golden

    committed = json.loads(make_ink_golden.OUT.read_text(encoding="utf-8"))
    assert make_ink_golden.build() == committed
