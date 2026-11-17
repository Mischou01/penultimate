"""Exercise the cloud mirror against a real Google Drive, in a throwaway folder.

    .venv/bin/python tools/gdrive_check.py ~/Downloads/client_secret_….json

The argument is the OAuth client's "Download JSON" file from the Google Cloud
Console. A browser opens to sign in; then the same two-device run as
tools/kdrive_check.py goes through Penultimate/_check-<time> on the Drive, and
the folder goes to its trash at the end. The app can see nothing else there,
and neither the client secret nor a token is printed or kept.
"""

from __future__ import annotations

import sys
import time
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kdrive_check import exercise  # noqa: E402 - beside this file

from src.io.drive import DriveFolder, find_or_make_dir  # noqa: E402
from src.io.gdrive import GDrive, SignIn, parse_client  # noqa: E402


def main() -> None:
    client = parse_client(Path(sys.argv[1]).read_text()) if len(sys.argv) > 1 else None
    if client is None:
        raise SystemExit(__doc__)
    sign_in = SignIn(client)
    print("Sign in in the browser that opens…")
    webbrowser.open(sign_in.url)
    drive = GDrive(client, sign_in.wait())
    parent = find_or_make_dir(drive, "root", "Penultimate")
    folder = drive.make_dir(parent["id"], f"_check-{int(time.time())}")
    print(f"test folder: Penultimate/{folder['name']}")
    try:
        exercise(DriveFolder(drive, folder["id"]))
    finally:
        drive.trash(folder["id"])
        print("test folder moved to the Drive's trash")
    print("all good")


if __name__ == "__main__":
    main()
