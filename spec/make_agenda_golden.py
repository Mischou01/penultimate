"""Record how the desktop reads a typed event ("14:30 Mathe", "Call at 3pm"),
for the phone's port of ``parse_event`` (android/format/.../model/EventText.kt).

``spec/fixtures/agenda_parse.json`` holds, per typed text, what
``io.agenda.parse_event`` makes of it with a default start of 600 (10:00) and
of -1 (no time typed), and what ``parse_clock`` makes of it.

    .venv/bin/python spec/make_agenda_golden.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.device import set_this_device  # noqa: E402

# Pages record the device that edited them: never the machine that ran this.
set_this_device({"kind": "laptop", "name": "Spec laptop"})

OUT = Path(__file__).resolve().parent / "fixtures" / "agenda_parse.json"

TEXTS = [
    "14:30 Mathe",
    "Mathe 14:30",
    "9-10:15 Gym",
    "Gym 9-10:15",
    "9 - 10:15 Gym",
    "9 to 10 Gym",
    "9 TO 10 Gym",
    "9–10 Gym",
    "9—10 Gym",
    "Call at 3pm",
    "Call @ 3pm",
    "Call at",
    "3pm",
    "3 pm Call",
    "3PM call",
    "2:30pm Zahnarzt",
    "12am Midnight snack",
    "12pm Lunch",
    "13pm nonsense",
    "0am nonsense",
    "9.30 Seminar",
    "9h30 Seminar",
    "9h Seminar",
    "24:00 End of day",
    "24:30 Too late",
    "23:30 Late",
    "23:30-23:00 Backwards",
    "23:30 - 00:15 Overnight",
    "10-10 Same",
    "25:00 Wrong hour",
    "9:75 Wrong minute",
    "3 chapters to read",
    "read 3 chapters",
    "Mathe",
    "  Mathe   Klausur  ",
    "",
    "   ",
    "14:30",
    "9-10",
    "at 3pm",
    "Physik 9-10 Raum 3",
    "meet 10:00 - 11:30",
    "meet 10:00 -11:30",
    "meet 10:00- 11:30",
    "10:00 10:30 two times",
    "Ölwechsel 7:15",
    "123:45 odd",
    "1:5 odd",
    "7",
    "7 Uhr Frühstück",
    "Frühstück um 7:00",
    "8:00am to 9:30am Run",
    "8am-9 Run",
    "11pm-1am Party",
]

CLOCKS = ["14:30", "9", " 2:30pm ", "12am", "12pm", "13pm", "24", "24:00", "24:01", "9.05", "9h05", "x", "", "9-10"]


def build() -> dict:
    from src.io.agenda import parse_clock, parse_event

    def event(text: str, default: int):
        parsed = parse_event(text, default)
        return list(parsed) if parsed is not None else None

    return {
        "events": [{"text": t, "at_600": event(t, 600), "at_none": event(t, -1)} for t in TEXTS],
        "clocks": [{"text": t, "minutes": parse_clock(t)} for t in CLOCKS],
    }


def main() -> None:
    OUT.write_text(json.dumps(build(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
