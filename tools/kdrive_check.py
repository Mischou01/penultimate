"""Exercise the cloud mirror against a real kDrive, in a throwaway folder.

    read -rs PENULTIMATE_KDRIVE_TOKEN; export PENULTIMATE_KDRIVE_TOKEN
    .venv/bin/python tools/kdrive_check.py <drive id or kDrive address>

Two temporary "devices" sync a small fake notebook through
Penultimate/_check-<time> on the drive: first upload, a clone, edits on both
sides, a conflict, a merge, a deletion. The folder goes to the kDrive trash at
the end. Nothing else on the drive is read or written, and the token is never
printed.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.io import sync
from src.io.cloud_sync import SyncState, sync_once
from src.io.kdrive import (
    KDrive,
    KDriveFolder,
    find_or_make_dir,
    parse_drive_id,
    private_space,
)


def touch(path: Path, text: str) -> None:
    path.write_text(text)
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))


def check(label: str, ok: bool) -> None:
    print(f"  {'ok ' if ok else 'FAIL'}  {label}")
    if not ok:
        raise SystemExit(1)


def main() -> None:
    token = os.environ.get("PENULTIMATE_KDRIVE_TOKEN", "")
    drive_id = parse_drive_id(sys.argv[1] if len(sys.argv) > 1 else "")
    if not token or not drive_id:
        raise SystemExit(__doc__)
    drive = KDrive(token, drive_id)
    space = private_space(drive)
    print(f"private space: {space['name'] if space else '(none — using the root)'}")
    parent = find_or_make_dir(drive, (space or {"id": 1})["id"], "Penultimate")
    folder = drive.make_dir(parent["id"], f"_check-{int(time.time())}")
    print(f"test folder: Penultimate/{folder['name']}")
    remote = KDriveFolder(drive, folder["id"])
    try:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            a, b = tmp / "a", tmp / "b"
            (a / "Maths").mkdir(parents=True)
            (a / "assets").mkdir()
            b.mkdir()
            (a / "workspace.json").write_text(json.dumps({"uid": "check", "title": "Check"}))
            (a / "Maths" / "section.json").write_text(
                json.dumps({"uid": "s1", "title": "Maths", "page_order": ["p1", "p2"]})
            )
            (a / "Maths" / "p1.page").write_text('{"uid":"p1","title":"One"}')
            (a / "Maths" / "p2.page").write_text('{"uid":"p2","title":"Two"}')
            (a / "assets" / "big.bin").write_bytes(os.urandom(3 * 1024 * 1024))
            sa, sb = SyncState(tmp / "sa.json"), SyncState(tmp / "sb.json")

            r = sync_once(a, remote, sa)
            check(f"first upload sent 5 files ({r.uploaded})", r.uploaded == 5)
            r = sync_once(a, remote, sa)
            check(f"second round moves nothing ({r.moved})", r.moved == 0)

            r = sync_once(b, remote, sb)
            check(f"clone fetched 5 files ({r.downloaded})", r.downloaded == 5)
            check("clone is byte-identical",
                  (b / "assets" / "big.bin").read_bytes() == (a / "assets" / "big.bin").read_bytes())
            r = sync_once(b, remote, sb)
            check(f"clone settles ({r.moved})", r.moved == 0)

            touch(a / "Maths" / "p1.page", '{"uid":"p1","title":"edited on A"}')
            sync_once(a, remote, sa)
            r = sync_once(b, remote, sb)
            check("an edit travels A → B", "edited on A" in (b / "Maths" / "p1.page").read_text())
            check(f"replacing kept one remote file ({r.downloaded})",
                  sum(rel == "Maths/p1.page" for rel in remote.listing()) == 1)
            r = sync_once(a, remote, sa)
            check(f"A sees no news after its own upload ({r.moved})", r.moved == 0)

            touch(a / "Maths" / "p2.page", '{"uid":"p2","title":"A says"}')
            touch(b / "Maths" / "p2.page", '{"uid":"p2","title":"B says"}')
            sync_once(a, remote, sa)
            r = sync_once(b, remote, sb)
            check(f"both edited → one conflict copy ({r.conflicts})",
                  r.conflicts == 1 and len(sync.list_conflicts(b)) == 1)
            sync_once(a, remote, sa)
            check("the copy reached A too", len(sync.list_conflicts(a)) == 1)

            meta = json.loads((a / "Maths" / "section.json").read_text())
            meta["title"] = "Algebra"
            touch(a / "Maths" / "section.json", json.dumps(meta))
            meta = json.loads((b / "Maths" / "section.json").read_text())
            meta["page_order"] = ["p2", "p1"]
            touch(b / "Maths" / "section.json", json.dumps(meta))
            sync_once(a, remote, sa)
            sync_once(b, remote, sb)
            sync_once(a, remote, sa)
            merged = json.loads((a / "Maths" / "section.json").read_text())
            check("rename on A + reorder on B both survive",
                  merged["title"] == "Algebra" and merged["page_order"] == ["p2", "p1"])

            (a / "Maths" / "p1.page").unlink()
            sync_once(a, remote, sa)
            r = sync_once(b, remote, sb)
            check(f"a deletion travels ({r.deleted_here})", not (b / "Maths" / "p1.page").exists())
    finally:
        drive.trash(folder["id"])
        print("test folder moved to the kDrive trash")
    print("all good")


if __name__ == "__main__":
    main()
