#!/usr/bin/env bash
# Copy a notebook folder into a connected phone's debug build of the app, until
# sync (phase 2) does it. Writes through run-as, so the files belong to the app.
#   android/tools/push_notebook.sh ~/Documents/notes/Q13
set -euo pipefail
src=${1:?usage: push_notebook.sh <notebook folder>}
adb=${ADB:-adb}
pkg=org.penultimate.notes
tmp=/data/local/tmp/penultimate-notebook
[[ -f "$src/workspace.json" ]] || { echo "not a notebook: $src" >&2; exit 1; }
"$adb" shell rm -rf "$tmp"
"$adb" push "$src/." "$tmp/" >/dev/null
"$adb" shell rm -rf "$tmp/.history"   # local version history: the phone keeps its own
"$adb" shell run-as "$pkg" sh -c "'rm -rf files/notebook && mkdir -p files && cp -r $tmp files/notebook'"
"$adb" shell rm -rf "$tmp"
echo "copied $(basename "$src") into $pkg"
