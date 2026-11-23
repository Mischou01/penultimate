#!/usr/bin/env bash
# Every page of a notebook drawn by the desktop and by a connected phone's debug
# build, compared; the report (worst first) lands in <out>/report.html. The
# phone must hold the same notebook (android/tools/push_notebook.sh).
#   PYTHON=.venv/bin/python android/tools/compare/run.sh ~/Documents/notes/Q13 /tmp/compare
set -euo pipefail
nb=${1:?usage: run.sh <notebook folder> <out folder>}
out=${2:?usage: run.sh <notebook folder> <out folder>}
adb=${ADB:-adb}
py=${PYTHON:-python3}
pkg=org.penultimate.notes
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$out"

# The desktop reads settings; keep it away from the user's own.
home=$(mktemp -d)
trap 'rm -rf "$home"' EXIT
HOME=$home XDG_CONFIG_HOME=$home/.config QT_QPA_PLATFORM=offscreen "$py" "$here/desktop_pages.py" "$nb" "$out"

"$adb" push "$out/pages.json" /data/local/tmp/penultimate-pages.json >/dev/null
"$adb" shell run-as "$pkg" sh -c "'rm -rf files/compare && mkdir -p files/compare && cp /data/local/tmp/penultimate-pages.json files/compare/pages.json'"
"$adb" shell rm -f /data/local/tmp/penultimate-pages.json
"$adb" shell am start -W -n "$pkg/org.penultimate.app.CompareActivity" >/dev/null
echo "drawing on the phone..."
until "$adb" shell run-as "$pkg" cat files/compare/done 2>/dev/null | grep -q .; do sleep 5; done
"$adb" shell run-as "$pkg" cat files/compare/done
rm -rf "$out/phone"
"$adb" exec-out run-as "$pkg" tar c -C files/compare phone | tar x -C "$out"
"$adb" shell run-as "$pkg" rm -rf files/compare
"$adb" shell am force-stop "$pkg"
"$py" "$here/compare.py" "$out"
