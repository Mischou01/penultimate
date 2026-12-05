"""Record the desktop's accent colourway (``core/accent.derive``), for the
phone's port (android/render/.../Accent.kt).

``spec/render/accent.json`` holds, per preset and a few picked colours, the
four roles in light and dark.

    QT_QPA_PLATFORM=offscreen .venv/bin/python spec/make_accent_golden.py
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

OUT = Path(__file__).resolve().parent / "render" / "accent.json"

# Picked colours: grey (no hue), a neon one and a near-grey one (pulled into
# the presets' band), pure primaries, a dark and a pale one.
PICKED = ["#808080", "#ff00ff", "#7a7d78", "#ff0000", "#00ff00", "#0000ff", "#1b2a10", "#f3e9e4", "#123456", "#abcdef"]


def build() -> dict:
    from src.core.accent import PRESETS, derive

    return {
        value: {"light": derive(value, False), "dark": derive(value, True)}
        for value in [*PRESETS, *PICKED]
    }


def main() -> None:
    OUT.write_text(json.dumps(build(), indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
