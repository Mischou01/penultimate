"""Record the snapshot the desktop takes of the fixture notebook
(``io/history.snapshot``), for the phone's port (android/format/.../io/History.kt).

``spec/fixtures/history_snapshot.json`` is the manifest it writes, with its
``created_at`` set to 0: which pages it stores under which hash, and what it
keeps of each section and of workspace.json.

    .venv/bin/python spec/make_history_golden.py
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.device import set_this_device  # noqa: E402

# Pages record the device that edited them: never the machine that ran this.
set_this_device({"kind": "laptop", "name": "Spec laptop"})

HERE = Path(__file__).resolve().parent
NOTEBOOK = HERE / "fixtures" / "notebook"
OUT = HERE / "fixtures" / "history_snapshot.json"
LABEL = "pre-restore"


def build() -> dict:
    from src.io import history

    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / "notebook"
        shutil.copytree(NOTEBOOK, folder)
        snapshot_id = history.snapshot(folder, label=LABEL)
        manifest = json.loads((folder / ".history" / "snapshots" / f"{snapshot_id}.json").read_bytes())
    manifest["created_at"] = 0
    return manifest


def main() -> None:
    OUT.write_text(json.dumps(build(), indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
