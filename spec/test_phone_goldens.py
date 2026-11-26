"""spec/fixtures/agenda_parse.json and history_snapshot.json are what the desktop
does today with a typed event and with a snapshot of the fixture notebook.

When this fails, the desktop changed: run ``spec/make_agenda_golden.py`` or
``spec/make_history_golden.py`` and commit the result with the change; the
phone's ``EventTextTest`` and ``HistoryTest`` then say what it has to follow.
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
