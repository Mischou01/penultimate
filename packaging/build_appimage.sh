#!/usr/bin/env bash
# Packs a PyInstaller build (dist/Penultimate) into Penultimate-x86_64.AppImage.
# Usage: packaging/build_appimage.sh [dist-dir] [output]; APPIMAGETOOL picks the tool.
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
dist=${1:-$root/dist/Penultimate}
output=${2:-Penultimate-x86_64.AppImage}

appdir=$(mktemp -d)/Penultimate.AppDir
trap 'rm -rf "$(dirname "$appdir")"' EXIT
cp -r "$dist" "$appdir"
ln -s Penultimate "$appdir/AppRun"
# penultimate, not Penultimate: the app tells Wayland its id is "penultimate",
# and that is the name a desktop matches the window to its entry and icon by.
(cd "$root" && "${PYTHON:-python}" -m src.core.desktop_entry print Penultimate) > "$appdir/penultimate.desktop"
cp "$root/src/assets/app_icon.png" "$appdir/penultimate.png"

ARCH=x86_64 "${APPIMAGETOOL:-appimagetool}" "$appdir" "$output"
