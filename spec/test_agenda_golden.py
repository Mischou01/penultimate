"""spec/fixtures/agenda_parse.json is how the desktop reads a typed event today.

When this fails, ``parse_event`` changed: run ``spec/make_agenda_golden.py`` and
commit the result with the change; the phone's ``EventTextTest`` then says what
it has to follow.
"""

import json

import make_agenda_golden


def test_event_parsing_is_current():
    committed = json.loads(make_agenda_golden.OUT.read_text(encoding="utf-8"))
    assert make_agenda_golden.build() == committed
