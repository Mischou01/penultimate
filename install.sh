#!/usr/bin/env bash
#
# Penultimate — Linux installer
#
# Detects hardware, session, and capabilities (local only, no network), then
# installs the app into a per-project .venv on Ubuntu / Mint / Arch / Fedora.
#
# Usage:
#   ./install.sh            interactive (asks before anything mutating)
#   ./install.sh --dry-run  detect + print commands, change nothing
#   ./install.sh --yes      non-interactive, no prompts (still asks for sudo)
#   ./install.sh --latest   ignore requirements.lock, take the newest deps
#
set -euo pipefail

# On failure (set -e aborts), print a clear banner instead of a bare exit.
# The banner is only for *unexplained* failures: a zero exit (--help) or a
# deliberate `die` has already told the user what happened.
INSTALL_OK=0
EXPLAINED=0
cleanup_on_error() {
  local rc=$?
  if [[ $INSTALL_OK -ne 1 && $rc -ne 0 && $EXPLAINED -ne 1 ]]; then
    err "Installer aborted. Nothing was rolled back; re-run to continue or inspect the last command above."
  fi
}
trap cleanup_on_error EXIT

# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #
APP_NAME="penultimate"
VENV_DIR=".venv"
MIN_PY_MAJOR=3
MIN_PY_MINOR=12
PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

DRY_RUN=0
ASSUME_YES=0
USE_LOCK=1
LOCK_FILE="requirements.lock"

# --------------------------------------------------------------------------- #
# Output helpers
# --------------------------------------------------------------------------- #
c_bold=""; c_green=""; c_yellow=""; c_red=""; c_reset=""
if [[ -t 1 ]]; then
  c_bold=$'\033[1m'; c_green=$'\033[32m'; c_yellow=$'\033[33m'
  c_red=$'\033[31m'; c_reset=$'\033[0m'
fi

info()  { printf '%s•%s %s\n' "$c_bold" "$c_reset" "$*"; }
ok()    { printf '%s✓%s %s\n' "$c_green" "$c_reset" "$*"; }
warn()  { printf '%s!%s %s\n' "$c_yellow" "$c_reset" "$*" >&2; }
err()   { printf '%s✗%s %s\n' "$c_red" "$c_reset" "$*" >&2; }
step()  { printf '\n%s== %s ==%s\n' "$c_bold" "$*" "$c_reset"; }
die()   { err "$*"; EXPLAINED=1; exit 1; }

# --------------------------------------------------------------------------- #
# Confirmation
# --------------------------------------------------------------------------- #
# Answers are read from the controlling terminal, never from stdin: when stdin
# is a pipe or is closed (`curl | bash`, a launcher, CI) `read` fails instantly
# without even printing its prompt, so every question would silently take its
# default — including the ones that shell out to sudo. Probe in a subshell so a
# missing /dev/tty can't kill the script.
TTY_DEV=""
if (: </dev/tty) 2>/dev/null; then
  TTY_DEV="/dev/tty"
elif [[ -t 0 ]]; then
  TTY_DEV="/dev/stdin"
fi

# confirm <prompt> <default-y/n>  -> returns 0 (yes) or 1 (no)
confirm() {
  local prompt="$1" default="$2"
  if [[ $ASSUME_YES -eq 1 ]]; then
    info "$prompt [auto-yes]"
    return 0
  fi
  if [[ -z "$TTY_DEV" ]]; then
    err "Need an answer to: $prompt"
    die "No terminal available to ask — re-run from a terminal, or pass --yes / --dry-run."
  fi
  local yn
  if [[ "$default" == "y" ]]; then
    read -r -p "$prompt [Y/n] " yn <"$TTY_DEV" || yn=""
    [[ -z "$yn" || "$yn" =~ ^[Yy] ]]
  else
    read -r -p "$prompt [y/N] " yn <"$TTY_DEV" || yn=""
    [[ "$yn" =~ ^[Yy] ]]
  fi
}

# run_or_show <description> <command...>
# Runs the command unless --dry-run; always prints what it will/would do.
run_or_show() {
  local desc="$1"; shift
  if [[ $DRY_RUN -eq 1 ]]; then
    warn "[dry-run] $desc:"
    printf '    %s\n' "$*"
    return 0
  fi
  info "$desc"
  printf '    %s\n' "$*"
  "$@"
}

# --------------------------------------------------------------------------- #
# Detection
# --------------------------------------------------------------------------- #
detect_distro() {
  if [[ ! -r /etc/os-release ]]; then
    die "Cannot read /etc/os-release — unsupported or non-Linux system."
  fi
  # shellcheck disable=SC1091
  source /etc/os-release
  DISTRO_ID="${ID:-unknown}"
  DISTRO_NAME="${NAME:-unknown}"
  DISTRO_LIKE="${ID_LIKE:-}"

  case "$DISTRO_ID" in
    ubuntu|linuxmint|debian) PKG_FAMILY="debian"; MGR="apt";;
    arch|manjaro|endeavouros) PKG_FAMILY="arch"; MGR="pacman";;
    fedora|rhel|centos|rocky|almalinux) PKG_FAMILY="fedora"; MGR="dnf";;
    *)
      # Fall back on ID_LIKE
      case "$DISTRO_LIKE" in
        *debian*) PKG_FAMILY="debian"; MGR="apt";;
        *arch*)   PKG_FAMILY="arch";   MGR="pacman";;
        *fedora*|*rhel*) PKG_FAMILY="fedora"; MGR="dnf";;
        *) PKG_FAMILY="unknown"; MGR="";;
      esac
      ;;
  esac

  if [[ "$PKG_FAMILY" == "unknown" ]]; then
    err "Unsupported distro: $DISTRO_NAME ($DISTRO_ID)."
    die "Supported: Ubuntu, Linux Mint, Arch (and derivatives), Fedora."
  fi
  ok "Distro: $DISTRO_NAME ($DISTRO_ID) — package family: $PKG_FAMILY ($MGR)"
}

detect_arch() {
  ARCH="$(uname -m)"
  case "$ARCH" in
    x86_64)  ARCH_NOTE="standard amd64 — PySide6 wheels available";;
    aarch64) ARCH_NOTE="arm64 — PySide6 wheels available, slower native builds if any";;
    *)       ARCH_NOTE="unusual arch — pip wheels may be missing, builds from source likely";;
  esac
  ok "Architecture: $ARCH ($ARCH_NOTE)"
}

detect_cpu() {
  if [[ -r /proc/cpuinfo ]]; then
    CPU_MODEL="$(grep -m1 '^model name' /proc/cpuinfo | cut -d: -f2 | xargs 2>/dev/null || echo unknown)"
  else
    CPU_MODEL="$(uname -p 2>/dev/null || echo unknown)"
  fi
  CPU_CORES="$(nproc 2>/dev/null || echo unknown)"
  ok "CPU: ${CPU_MODEL:-unknown} — $CPU_CORES logical cores"
}

detect_ram() {
  if [[ -r /proc/meminfo ]]; then
    local kb
    kb="$(awk '/^MemTotal:/{print $2}' /proc/meminfo)"
    RAM_GB="$(awk "BEGIN{printf \"%.1f\", $kb/1024/1024}")"
  else
    RAM_GB="unknown"
  fi
  if [[ "$RAM_GB" != "unknown" ]] && awk "BEGIN{exit !($RAM_GB < 4)}"; then
    warn "Low RAM (${RAM_GB} GB). PDF rendering + matplotlib can be heavy; performance may suffer."
  else
    ok "RAM: ${RAM_GB} GB"
  fi
}

detect_session() {
  SESSION_TYPE="${XDG_SESSION_TYPE:-unknown}"
  if [[ "$SESSION_TYPE" == "wayland" ]]; then
    QT_PLATFORM_HINT="xcb"
    warn "Wayland session detected. App defaults to QT_QPA_PLATFORM=xcb (XWayland) for reliable stylus/cursor. If a future Qt regresses xcb to a black window, use PENULTIMATE_QT_PLATFORM=wayland."
  elif [[ "$SESSION_TYPE" == "x11" ]]; then
    QT_PLATFORM_HINT="xcb (native X11)"
    ok "X11 session detected — native xcb, no extra config needed."
  else
    QT_PLATFORM_HINT="xcb (default)"
    warn "Session type unknown ($SESSION_TYPE). Will assume xcb; override with QT_QPA_PLATFORM / PENULTIMATE_QT_PLATFORM if needed."
  fi
}

detect_gpu() {
  GPU_INFO="unknown"
  if command -v glxinfo >/dev/null 2>&1; then
    GPU_INFO="$(glxinfo -B 2>/dev/null | awk -F': ' '/OpenGL renderer string/{print $2}' | head -1 || echo unknown)"
  elif [[ -r /proc/driver/gpu ]]; then
    GPU_INFO="$(head -1 /proc/driver/gpu 2>/dev/null || echo unknown)"
  fi
  ok "GPU/GL: ${GPU_INFO:-unknown} (if 'unknown', GL libs auto-installed by package list)"
}

detect_stylus() {
  STYLUS_FOUND=0
  STYLUS_DEVICES=()
  # libinput is the most reliable probe. The `list-devices` subcommand was
  # removed in libinput >= 1.19; newer releases expose the same data via
  # `libinput list` (or `libinput debug devices`). Try both shapes.
  if command -v libinput >/dev/null 2>&1; then
    local libinput_out
    libinput_out="$(libinput list-devices 2>/dev/null)"
    if [[ -z "$libinput_out" ]]; then
      libinput_out="$(libinput list 2>/dev/null)"
    fi
    if [[ -z "$libinput_out" ]]; then
      libinput_out="$(libinput debug devices 2>/dev/null)"
    fi
    while IFS= read -r dev; do
      [[ -n "$dev" ]] && STYLUS_DEVICES+=("$dev")
    done < <(printf '%s\n' "$libinput_out" | awk '
      /^Device:/{name=$0; sub(/^Device:[\t ]*/,"",name)}
      /Tablet|Touchscreen|Pen|Stylus|Wacom|Digitizer/ && name!=""{print name; name=""}')
  fi
  # Fallback: scan input classes for tablet/pen keywords
  if [[ ${#STYLUS_DEVICES[@]} -eq 0 && -d /sys/class/input ]]; then
    for d in /sys/class/input/input*/device/name; do
      [[ -r "$d" ]] || continue
      if grep -qiE 'tablet|stylus|pen|wacom|digitizer' "$d" 2>/dev/null; then
        STYLUS_DEVICES+=("$(cat "$d")")
      fi
    done
  fi

  if [[ ${#STYLUS_DEVICES[@]} -gt 0 ]]; then
    STYLUS_FOUND=1
    ok "Stylus/tablet detected:"
    for d in "${STYLUS_DEVICES[@]}"; do printf '      - %s\n' "$d"; done
    info "Stylus side-buttons map to a temporary eraser/tool (hold to switch, release to snap back)."
  else
    warn "No stylus/tablet detected via libinput or /sys/class/input. Mouse/trackpad inking works; pen features inactive."
  fi
}

detect_python() {
  PY_INTERP=""
  # Prefer an explicit 3.12+ on PATH
  local candidate
  for candidate in python3."$MIN_PY_MINOR" python3.13 python3.14 python3; do
    if command -v "$candidate" >/dev/null 2>&1; then
      local ver
      ver="$("$candidate" -c 'import sys;print("%d.%d"%sys.version_info[:2])' 2>/dev/null || echo "")"
      if [[ -n "$ver" ]]; then
        local maj min
        maj="$(cut -d. -f1 <<<"$ver")"; min="$(cut -d. -f2 <<<"$ver")"
        if (( maj > MIN_PY_MAJOR )) || { (( maj == MIN_PY_MAJOR )) && (( min >= MIN_PY_MINOR )); }; then
          PY_INTERP="$candidate"
          PY_VERSION="$ver"
          break
        fi
      fi
    fi
  done

  if [[ -z "$PY_INTERP" ]]; then
    warn "No Python >= $MIN_PY_MAJOR.$MIN_PY_MINOR found on PATH."
    PY_VERSION="missing"
  else
    ok "Python: $PY_INTERP ($PY_VERSION)"
  fi
}

# --------------------------------------------------------------------------- #
# Package resolution (per distro)
# --------------------------------------------------------------------------- #
resolve_packages() {
  SYS_PKGS=()
  case "$PKG_FAMILY" in
    debian)
      SYS_PKGS=(
        "python3" "python3-venv" "python3-pip" "python3-dev"
        "build-essential" "libgl1" "libglib2.0-0"
        "libxkbcommon-x11-0" "libdbus-1-3" "libegl1" "libxcb-cursor0"
        "libxcb-icccm4" "libxcb-keysyms1" "libxcb-shape0"
      )
      MGR_INSTALL=(sudo apt-get install -y)
      MGR_UPDATE=(sudo apt-get update)
      ;;
    arch)
      SYS_PKGS=(
        "python" "python-pip" "base-devel"
        "qt6-base" "glib2" "libxkbcommon" "gtk3"
      )
      MGR_INSTALL=(sudo pacman -S --needed)
      [[ $ASSUME_YES -eq 1 ]] && MGR_INSTALL+=(--noconfirm)
      MGR_UPDATE=()
      ;;
    fedora)
      SYS_PKGS=(
        "python3" "python3-pip" "python3-devel"
        "gcc" "glib2" "qt6-qtbase" "qt6-qtbase-gui"
        "libxkbcommon-x11" "gtk3"
      )
      MGR_INSTALL=(sudo dnf install -y)
      MGR_UPDATE=()
      ;;
  esac
}

# --------------------------------------------------------------------------- #
# Install steps
# --------------------------------------------------------------------------- #
install_system_packages() {
  if [[ ${#SYS_PKGS[@]} -eq 0 ]]; then return; fi

  step "System packages required"
  printf '  %s\n' "${SYS_PKGS[*]}"

  if confirm "Install these system packages via $MGR?" y; then
    if [[ ${#MGR_UPDATE[@]} -gt 0 ]]; then
      run_or_show "Refreshing package indexes" "${MGR_UPDATE[@]}"
    fi
    run_or_show "Installing system packages" "${MGR_INSTALL[@]}" "${SYS_PKGS[@]}"
  else
    warn "Skipping system packages. If PySide6 fails to import later, install the Qt runtime libs above manually."
  fi
}

create_venv() {
  step "Python virtual environment"
  if [[ ! -d "$VENV_DIR" ]]; then
    # Asked again: the system packages may have just installed it.
    [[ -z "$PY_INTERP" ]] && detect_python
    if [[ -z "$PY_INTERP" || "$PY_VERSION" == "missing" ]]; then
      err "Still no Python $MIN_PY_MAJOR.$MIN_PY_MINOR+. Older releases (Ubuntu 22.04, Mint 21) ship 3.10."
      die "Use the AppImage from the releases page instead, or install python3.$MIN_PY_MINOR (e.g. from the deadsnakes PPA) and re-run."
    fi
    run_or_show "Creating venv at ./$VENV_DIR" "$PY_INTERP" -m venv "$VENV_DIR"
  else
    ok "Existing venv at ./$VENV_DIR (reusing)"
  fi
}

install_app() {
  step "Installing Penultimate + Python dependencies"
  local pip="$VENV_DIR/bin/pip"
  run_or_show "Upgrading pip in venv" "$pip" install --upgrade pip
  if [[ -f pyproject.toml ]]; then
    # The lockfile holds the versions the app was last actually run against.
    # Installing it first, then the app with --no-deps, is what stops pip from
    # resolving a fresh Qt (or numpy, or matplotlib) that nobody has tested on
    # the day someone happens to install.
    if [[ $USE_LOCK -eq 1 && -f "$LOCK_FILE" ]]; then
      run_or_show "Installing pinned dependencies ($LOCK_FILE)" \
        "$pip" install -r "$LOCK_FILE"
      run_or_show "Installing app (editable)" "$pip" install -e . --no-deps
    else
      [[ $USE_LOCK -eq 1 ]] && warn "No $LOCK_FILE found — resolving latest versions."
      run_or_show "Installing app (editable) + deps" "$pip" install -e .
    fi
  elif confirm "No pyproject.toml in $PROJECT_ROOT — pip install from PyPI ($APP_NAME) instead?" n; then
    run_or_show "Installing app from PyPI" "$pip" install "$APP_NAME"
  else
    die "No pyproject.toml in $PROJECT_ROOT and PyPI install declined — is this checkout complete?"
  fi
}

smoke_test() {
  step "Smoke test (import + entry point)"
  local py="$VENV_DIR/bin/python"
  if [[ $DRY_RUN -eq 1 ]]; then
    warn "[dry-run] would run: $py -c 'import PySide6, src.main; print(\"import OK\")'"
    return 0
  fi
  info "Checking PySide6 + app import..."
  local errlog
  errlog="$(mktemp -t penultimate_import_err.XXXXXX)"
  if "$py" -c "import PySide6, src.main; print('import OK')" 2>"$errlog"; then
    ok "Import test passed."
    rm -f "$errlog"
  else
    warn "Import test failed. Common cause: missing Qt runtime libs. Details:"
    sed 's/^/    /' "$errlog" >&2
    rm -f "$errlog"
    warn "Re-run after installing the system packages, or set QT_QPA_PLATFORM appropriately."
  fi
}

create_desktop_entry() {
  step "Desktop launcher"
  # Freedesktop Desktop Entry spec — same file works unmodified on GNOME
  # (Ubuntu/Fedora), Cinnamon (Mint), KDE and XFCE (Arch): all of them watch
  # ~/.local/share/applications for changes, so no distro-specific handling.
  local apps_dir="$HOME/.local/share/applications"
  local desktop_file="$apps_dir/$APP_NAME.desktop"
  local exec_path="$PROJECT_ROOT/$VENV_DIR/bin/penultimate"
  local icon_source="$PROJECT_ROOT/icons/Penultimate-icon-light.png"

  if [[ $DRY_RUN -eq 1 ]]; then
    warn "[dry-run] would offer to write a desktop entry to $desktop_file"
    printf '    Exec="%s"\n    Icon=%s (installed into the hicolor icon theme)\n' \
      "$exec_path" "$APP_NAME"
    return
  fi

  if ! confirm "Create a desktop launcher (adds Penultimate to your application menu)?" y; then
    warn "Skipping desktop launcher."
    return
  fi

  install_icon_theme "$icon_source"

  mkdir -p "$apps_dir"
  # StartupWMClass ties the running window back to this entry: without it the
  # taskbar treats the window as an unknown app and shows a generic icon (most
  # visible on KDE and GNOME). Qt reports the class as the application name.
  cat > "$desktop_file" <<EOF
[Desktop Entry]
Type=Application
Name=Penultimate
Comment=Another note-taking app
Exec="$exec_path"
Icon=$APP_NAME
Terminal=false
Categories=Utility;
StartupWMClass=$APP_NAME
EOF
  ok "Desktop entry written: $desktop_file"

  # Cache refresh is a nicety for MIME "Open With" lookups, not required for
  # the entry to show up in app menus (those pick up new files via inotify).
  if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$apps_dir" >/dev/null 2>&1 || true
  fi
}

# install_icon_theme <source-png>
# Copies the icon into the user's hicolor theme. An absolute Icon= path is
# legal but several desktops (and every Wayland compositor, which matches
# windows to .desktop files rather than reading a window icon) only look the
# name up in the theme, so a checkout-local path silently yields no icon.
install_icon_theme() {
  local source="$1"
  if [[ ! -r "$source" ]]; then
    warn "Icon not found at $source — the launcher will fall back to a generic icon."
    return
  fi
  local theme_dir="$HOME/.local/share/icons/hicolor"
  local size
  for size in 512 256 128 64 48; do
    mkdir -p "$theme_dir/${size}x${size}/apps"
  done

  # Qt is already in the venv by now, so the per-size copies can be resampled
  # properly instead of leaning on ImageMagick or shipping one 1024px file
  # under every size directory (which reads as mush at 48px on some panels).
  if ! "$VENV_DIR/bin/python" - "$source" "$theme_dir" "$APP_NAME" <<'PY' 2>/dev/null
import sys
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

source, theme_dir, name = sys.argv[1:4]
image = QImage(source)
if image.isNull():
    raise SystemExit(1)
for size in (512, 256, 128, 64, 48):
    scaled = image.scaled(
        size,
        size,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    if not scaled.save(f"{theme_dir}/{size}x{size}/apps/{name}.png"):
        raise SystemExit(1)
PY
  then
    warn "Could not resample the icon; installing the full-size copy instead."
    for size in 512 256 128 64 48; do
      cp -f "$source" "$theme_dir/${size}x${size}/apps/$APP_NAME.png"
    done
  fi
  ok "Icon installed into $theme_dir"
  if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "$theme_dir" >/dev/null 2>&1 || true
  fi
}

capability_prompt() {
  step "Capability sanity check"
  local stylus="no stylus"
  [[ $STYLUS_FOUND -eq 1 ]] && stylus="stylus present"
  info "Detected: $stylus${RAM_GB:+ | ${RAM_GB} GB RAM}${SESSION_TYPE:+ | session=$SESSION_TYPE}"
  if confirm "Is this your primary machine, and are all input devices (tablet, second display, etc.) listed above correct?" y; then
    ok "Noted — proceeding with detected configuration."
  else
    warn "You flagged a discrepancy. If a device wasn't detected, pen/display features for it may be inactive; the app still runs."
    warn "You can re-run detection or report the missing device. No install changes were made based on this answer."
  fi
}

print_summary() {
  step "Done — how to run"
  local venv="$PROJECT_ROOT/$VENV_DIR"
  cat <<EOF
  Activate the environment and launch:

      source $venv/bin/activate
      penultimate

  Or directly:

      $venv/bin/penultimate

  On Wayland the app runs through XWayland, for steadier pen input. If its
  window comes up blank, try native Wayland instead:

      PENULTIMATE_QT_PLATFORM=wayland $venv/bin/penultimate

  From a source checkout you can also run:

      cd $PROJECT_ROOT && $venv/bin/python -m src.main
EOF
  if [[ $DRY_RUN -eq 1 ]]; then
    warn "This was a --dry-run: nothing was installed or changed."
  fi
}

# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
usage() {
  cat <<EOF
Penultimate Linux installer

Usage: $0 [options]

Options:
  -h, --help     Show this help
  -y, --yes      Non-interactive: auto-confirm prompts (sudo still prompts)
  -n, --dry-run  Detect + print actions, change nothing
  --latest       Ignore requirements.lock; resolve the newest dependencies

Supported: Ubuntu, Linux Mint, Arch (and derivatives), Fedora.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    -h|--help) usage; exit 0;;
    -y|--yes)  ASSUME_YES=1;;
    -n|--dry-run) DRY_RUN=1;;
    --latest) USE_LOCK=0;;
    *) usage >&2; die "Unknown option: $1";;
  esac
  shift
done

# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
main() {
  # Everything below (venv, pyproject.toml, the paths in the desktop entry) is
  # relative to the checkout, not to wherever the user happened to invoke us
  # from — otherwise `bash ~/path/to/install.sh` builds a venv in $PWD and then
  # asks to install from PyPI because it can't see the pyproject.toml next door.
  cd "$PROJECT_ROOT"

  step "Detecting system (local only)"
  ok "Project root: $PROJECT_ROOT"
  detect_distro
  detect_arch
  detect_cpu
  detect_ram
  detect_session
  detect_gpu
  detect_stylus
  detect_python

  resolve_packages

  if [[ $DRY_RUN -eq 1 ]]; then
    step "[dry-run] Actions that would be taken"
    printf '  Package family : %s (%s)\n' "$PKG_FAMILY" "$MGR"
    printf '  System packages: %s\n' "${SYS_PKGS[*]:-none}"
    printf '  Python         : %s (%s)\n' "${PY_INTERP:-none}" "$PY_VERSION"
    printf '  Venv target    : %s/%s\n' "$PROJECT_ROOT" "$VENV_DIR"
    if [[ $USE_LOCK -eq 1 && -f "$LOCK_FILE" ]]; then
      printf '  Dependencies   : pinned (%s)\n' "$LOCK_FILE"
    else
      printf '  Dependencies   : newest available (resolved by pip)\n'
    fi
    printf '  Qt platform    : %s\n' "$QT_PLATFORM_HINT"
    create_desktop_entry
    print_summary
    INSTALL_OK=1
    exit 0
  fi

  install_system_packages
  create_venv
  install_app
  smoke_test
  create_desktop_entry
  capability_prompt
  print_summary
  INSTALL_OK=1
}

main "$@"
