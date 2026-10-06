"""Updating a checkout in place — the machinery behind ``penultimate update``.

Penultimate is installed from a git clone into a per-project ``.venv`` (see
install.sh), so updating is: fetch, fast-forward, reinstall in case the
dependencies moved. Doing it by hand means remembering all three, which is why
this exists.

Three callers share it:

* the terminal command, :func:`run_update`;
* the app, which polls :func:`check_for_update` on a background thread and puts
  the answer on the About page;
* the detached runner :func:`run_apply_detached`, which is how the app applies
  an update *after* it has quit.

That last one is not squeamishness. Rewriting the source files of a running
Python process leaves it half-updated: modules already imported keep the old
code, while anything imported lazily afterwards — the speech backend, PDF
rendering, matplotlib — loads the new. So the app never applies an update to
itself; it hands the job to a process that waits for it to exit first.

Nothing here imports Qt: the CLI runs before any Qt import, and the runner
outlives the GUI.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .core import processes

#: Where the project lives, spelled once. The Help page links to it and the
#: reinstall hint below clones from it.
PROJECT_URL = "https://github.com/Mischou01/penultimate"
RELEASES_URL = f"{PROJECT_URL}/releases/latest"

#: A PyInstaller build: no checkout, no pip, and a running
#: .exe cannot replace itself, so updating means downloading the next release.
FROZEN = bool(getattr(sys, "frozen", False))

#: The AppImage this copy runs from, if it is one. Unlike the Windows folder it
#: is a single file, and Linux lets a running program's file be renamed over —
#: the process keeps the old one until it exits — so this build can update
#: itself.
APPIMAGE = os.environ.get("APPIMAGE", "") if FROZEN else ""
_APPIMAGE_ASSET = "Penultimate-x86_64.AppImage"

#: The Windows build as the installer put it, told apart by the uninstaller
#: Inno Setup leaves beside the program. It updates by running the next
#: release's installer over itself once the app has quit.
INSTALLED = (
    FROZEN
    and sys.platform == "win32"
    and (Path(sys.executable).parent / "unins000.exe").is_file()
)
_INSTALLER_ASSET = "Penultimate-Setup.exe"

#: Whether this copy can fetch and apply a release by itself. A Windows copy
#: unpacked from the old zip cannot: it has nowhere it was installed to, so it
#: is sent to the download.
SELF_UPDATING = bool(APPIMAGE or INSTALLED)

USAGE = """\
Usage: penultimate update [--check] [--yes]

  --check   report whether an update is available, change nothing
  --yes     don't ask for confirmation before updating
"""

# How many incoming commit subjects to carry around. The About page shows a
# handful; the terminal prints more but not an unbounded backlog.
_LOG_LIMIT = 20


def _repo_root() -> Path:
    """The checkout this module was imported from (src/ lives inside it)."""
    return Path(__file__).resolve().parent.parent


def install_location() -> Path:
    """Where this copy lives — the checkout an update would move."""
    if not FROZEN:
        return _repo_root()
    # An AppImage runs from a temporary mount; the file the user has is this.
    return Path(APPIMAGE) if APPIMAGE else Path(sys.executable).parent


def _git(repo: Path, *args: str, timeout: float | None = None) -> tuple[int, str]:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError:
        return 127, "git is not installed."
    except subprocess.TimeoutExpired:
        # Only the network calls pass a timeout, and only because the app runs
        # them on a pool thread it has to be able to quit out from under.
        return 124, "timed out."
    output = (result.stdout + result.stderr).strip()
    return result.returncode, output


# Long enough for a slow connection, short enough that quitting the app never
# waits on a fetch that is never going to answer.
_FETCH_TIMEOUT_S = 30.0


def installed_version() -> str:
    """The version that will actually run.

    For the editable install the installer creates, that is whatever the
    checkout says — and the checkout is what an update moves, so reading it
    directly also avoids importlib.metadata caching a version we just replaced.
    """
    pyproject = _repo_root() / "pyproject.toml"
    if pyproject.is_file():
        import tomllib

        try:
            with pyproject.open("rb") as handle:
                return str(tomllib.load(handle)["project"]["version"])
        except (OSError, KeyError, tomllib.TOMLDecodeError):
            pass

    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("penultimate")
    except PackageNotFoundError:
        return "unknown"


def _version_at(repo: Path, ref: str) -> str:
    """The version pyproject.toml declares at ``ref``, or "" if unreadable.

    Read out of the object database rather than the working tree, so it answers
    "what would I be updating *to*" without touching a single file.
    """
    code, blob = _git(repo, "show", f"{ref}:pyproject.toml")
    if code != 0 or not blob:
        return ""
    import tomllib

    try:
        return str(tomllib.loads(blob)["project"]["version"])
    except (KeyError, tomllib.TOMLDecodeError):
        return ""


def _upstream(repo: Path) -> str | None:
    """The branch this checkout tracks, e.g. ``origin/master``."""
    code, output = _git(repo, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if code == 0 and output:
        return output
    # No tracking branch configured — guess the usual remote for this branch.
    code, branch = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    if code != 0 or not branch:
        return None
    candidate = f"origin/{branch}"
    code, _ = _git(repo, "rev-parse", "--verify", "--quiet", candidate)
    return candidate if code == 0 else None


@dataclass(frozen=True)
class UpdateStatus:
    """What a check found. Every field is safe to show a user as-is."""

    # "current" | "available" | "not-git" | "no-remote" | "error"
    state: str = "error"
    behind: int = 0
    commits: tuple[str, ...] = ()  # incoming subjects, newest first
    local_version: str = ""
    remote_version: str = ""
    dirty: bool = False
    message: str = ""
    upstream: str = ""
    download_url: str = ""  # the release's AppImage, when there is one

    @property
    def available(self) -> bool:
        return self.state == "available"

    @property
    def can_apply(self) -> bool:
        """An update exists *and* nothing in the checkout is in its way."""
        return self.available and not self.dirty


NOT_A_CHECKOUT = (
    "This copy was not installed from a git checkout, so there is nothing to "
    "pull."
)


def check_for_update(fetch: bool = True) -> UpdateStatus:
    """Ask the remote what is new. Blocking — call it off the UI thread.

    ``fetch=False`` answers from refs already on disk, for a second opinion
    that costs no network (re-reading the same state a moment later).
    """
    if FROZEN:
        return _check_release()
    repo = _repo_root()
    local_version = installed_version()

    if not (repo / ".git").exists():
        return UpdateStatus(
            state="not-git", local_version=local_version, message=NOT_A_CHECKOUT
        )

    if fetch:
        code, output = _git(repo, "fetch", "--quiet", timeout=_FETCH_TIMEOUT_S)
        if code != 0:
            return UpdateStatus(
                state="error",
                local_version=local_version,
                message=f"Could not reach the remote: {output}",
            )

    upstream = _upstream(repo)
    if upstream is None:
        return UpdateStatus(
            state="no-remote",
            local_version=local_version,
            message="This branch tracks no remote, so there is nothing to "
            "update from.",
        )

    code, count = _git(repo, "rev-list", "--count", f"HEAD..{upstream}")
    if code != 0:
        return UpdateStatus(
            state="error",
            local_version=local_version,
            upstream=upstream,
            message=f"Could not compare with {upstream}: {count}",
        )
    behind = int(count) if count.isdigit() else 0

    # Only ever reported, never acted on — a dirty tree is what makes an update
    # unappliable, and saying so is more use than a fast-forward that fails.
    code, dirty_out = _git(repo, "status", "--porcelain")
    dirty = bool(code == 0 and dirty_out)

    if behind == 0:
        return UpdateStatus(
            state="current",
            local_version=local_version,
            remote_version=local_version,
            dirty=dirty,
            upstream=upstream,
        )

    _, log = _git(
        repo, "log", "--format=%s", "--no-decorate", f"HEAD..{upstream}"
    )
    commits = tuple(line for line in log.splitlines() if line)[:_LOG_LIMIT]

    return UpdateStatus(
        state="available",
        behind=behind,
        commits=commits,
        local_version=local_version,
        remote_version=_version_at(repo, upstream) or local_version,
        dirty=dirty,
        upstream=upstream,
    )


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", version))


def _check_release() -> UpdateStatus:
    """Whether GitHub has a newer release than this build."""
    local_version = installed_version()
    api = "https://api.github.com/repos/" + PROJECT_URL.removeprefix("https://github.com/")
    try:
        with urllib.request.urlopen(
            f"{api}/releases/latest", timeout=_FETCH_TIMEOUT_S
        ) as response:
            release = json.load(response)
        tag = str(release.get("tag_name") or "")
        wanted = _APPIMAGE_ASSET if APPIMAGE else _INSTALLER_ASSET if INSTALLED else ""
        download_url = next(
            (
                str(asset.get("browser_download_url") or "")
                for asset in release.get("assets") or ()
                if wanted and asset.get("name") == wanted
            ),
            "",
        )
    except (OSError, ValueError, AttributeError) as exc:
        # 404 is what a repo with no release answers, and a private one too.
        if isinstance(exc, urllib.error.HTTPError) and exc.code == 404:
            return UpdateStatus(
                state="no-remote",
                local_version=local_version,
                message="No release has been published to update from.",
            )
        return UpdateStatus(
            state="error",
            local_version=local_version,
            message=f"Could not reach GitHub: {exc}",
        )
    remote_version = tag.removeprefix("v")
    if not remote_version or _version_key(remote_version) <= _version_key(local_version):
        return UpdateStatus(
            state="current", local_version=local_version, remote_version=local_version
        )
    return UpdateStatus(
        state="available",
        local_version=local_version,
        remote_version=remote_version,
        download_url=download_url,
    )


def replace_appimage(url: str) -> tuple[bool, str]:
    """Download the new AppImage over the running one. Blocking.

    Written beside it and renamed over, so a download that fails halfway
    leaves the old file whole.
    """
    target = Path(APPIMAGE)
    part = target.with_name(f".{target.name}.part")
    try:
        with urllib.request.urlopen(url, timeout=_FETCH_TIMEOUT_S) as response:
            with part.open("wb") as out:
                shutil.copyfileobj(response, out)
        with part.open("rb") as check:
            if check.read(4) != b"\x7fELF":
                raise ValueError("what arrived is not an AppImage")
        part.chmod(0o755)
        os.replace(part, target)
    except (OSError, ValueError) as exc:
        with contextlib.suppress(OSError):
            part.unlink()
        return False, f"Could not download the update: {exc}"
    return True, ""


def relaunch_appimage_after(pid: int) -> None:
    """Start the AppImage again once *pid* has quit.

    Waited on by sh rather than by us: this process lives inside the old
    AppImage's mount, which goes when the app does.
    """
    subprocess.Popen(
        [
            "sh",
            "-c",
            'while kill -0 "$1" 2>/dev/null; do sleep 0.2; done; exec "$2"',
            "sh",
            str(pid),
            APPIMAGE,
        ],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def installer_path() -> Path:
    """Where the next release's Windows installer is downloaded to."""
    return Path(tempfile.gettempdir()) / _INSTALLER_ASSET


def fetch_installer(url: str) -> tuple[bool, str]:
    """Download the next release's installer. Blocking."""
    target = installer_path()
    part = target.with_name(f"{target.name}.part")
    try:
        with urllib.request.urlopen(url, timeout=_FETCH_TIMEOUT_S) as response:
            with part.open("wb") as out:
                shutil.copyfileobj(response, out)
        with part.open("rb") as check:
            if check.read(2) != b"MZ":
                raise ValueError("what arrived is not a Windows program")
        os.replace(part, target)
    except (OSError, ValueError) as exc:
        with contextlib.suppress(OSError):
            part.unlink()
        return False, f"Could not download the update: {exc}"
    return True, ""


def run_installer_after(pid: int) -> None:
    """Start the downloaded installer, to replace this copy once *pid* quits.

    The installer does the waiting (``/waitpid``, see packaging/penultimate.iss):
    nothing of this program may still be running while its files are replaced.
    ``/SILENT`` still shows a progress window, so the gap between the app
    closing and coming back is not a blank one.
    """
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )
    subprocess.Popen(
        [
            str(installer_path()),
            "/SILENT",
            "/SUPPRESSMSGBOXES",
            "/NORESTART",
            f"/waitpid={pid}",
            "/relaunch=1",
        ],
        creationflags=flags,
        close_fds=True,
    )


def download_update(url: str) -> tuple[bool, str]:
    """Fetch the release at *url* the way this build updates. Blocking."""
    return replace_appimage(url) if APPIMAGE else fetch_installer(url)


def restart_into_update(pid: int) -> None:
    """Have the downloaded update take over once *pid* has quit."""
    if APPIMAGE:
        relaunch_appimage_after(pid)
    else:
        run_installer_after(pid)


def _install_steps(repo: Path) -> list[list[str]]:
    """How to get the dependencies in line after a fast-forward.

    Read *after* the merge, so a release that moves the pins is installed with
    the pins it shipped with.
    """
    lock = repo / "requirements.lock"
    pip = [sys.executable, "-m", "pip", "install", "--quiet"]
    if lock.is_file():
        return [
            [*pip, "-r", str(lock)],
            [*pip, "-e", str(repo), "--no-deps"],
        ]
    return [[*pip, "-e", str(repo)]]


def apply_update() -> tuple[bool, str]:
    """Fast-forward and reinstall. Returns (ok, message).

    Assumes a check has already said this is sensible; it re-verifies the
    cheap invariants anyway, since the app asks a human in between.
    """
    repo = _repo_root()
    upstream = _upstream(repo)
    if upstream is None:
        return False, "This branch tracks no remote."

    code, dirty = _git(repo, "status", "--porcelain")
    if code == 0 and dirty:
        return False, "The checkout has uncommitted changes."

    code, output = _git(repo, "merge", "--ff-only", upstream)
    if code != 0:
        return False, f"Could not fast-forward — the checkout has diverged from {upstream}:\n{output}"

    for step in _install_steps(repo):
        result = subprocess.run(step, cwd=repo)
        if result.returncode != 0:
            return False, (
                "The code was updated but reinstalling dependencies failed. "
                f"Run:\n    {' '.join(step)}"
            )

    return True, f"Updated to {installed_version()}."


# ── the app's handoff ────────────────────────────────────────────────────────


def _log_path() -> Path:
    """Where the detached runner leaves its account of what happened.

    Deliberately outside the checkout: `git status` counts untracked files, so
    a log dropped next to the code would make the tree dirty and block the
    *next* update.
    """
    if sys.platform == "win32":
        cache = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    else:
        cache = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(cache) / "penultimate" / "update.log"


def _write_log(text: str) -> None:
    path = _log_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\n{text}\n")
    except OSError:
        pass


def _relaunch(repo: Path) -> None:
    """Start the updated app and let go of it."""
    console_script = Path(sys.executable).parent / "penultimate"
    command = (
        [str(console_script)]
        if console_script.is_file()
        else [sys.executable, "-m", "src.main"]
    )
    try:
        subprocess.Popen(
            command,
            cwd=repo,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as exc:  # pragma: no cover — depends on the install layout
        _write_log(f"Update applied, but relaunching failed: {exc}")


def _wait_for_exit(pid: int, timeout: float = 30.0) -> bool:
    """Block until ``pid`` is gone. False if it outlived the timeout."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not processes.alive(pid):
            return True
        time.sleep(0.1)
    return False


def run_apply_detached(pid: int) -> int:
    """Wait for the app to quit, update, then start it again.

    Spawned by the app itself and orphaned on purpose, so it survives the very
    exit it is waiting for. Failure here is not fatal: the checkout stays on
    the version that was running, and relaunching brings that back.
    """
    repo = _repo_root()
    if not _wait_for_exit(pid):
        _write_log(
            f"Penultimate (pid {pid}) was still running after 30s; "
            "the update was not applied."
        )
        return 1

    ok, message = apply_update()
    _write_log(message)
    _relaunch(repo)
    return 0 if ok else 1


def request_update_on_quit() -> bool:
    """Hand the update to a process that outlives us. Called from the app.

    Returns whether the runner started — the caller quits either way, but a
    failure to spawn should not be reported to the user as a pending update.
    """
    repo = _repo_root()
    try:
        subprocess.Popen(
            [sys.executable, "-m", "src.updater", "--apply-detached", str(os.getpid())],
            cwd=repo,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return False
    return True


# ── the terminal command ─────────────────────────────────────────────────────


def _confirm(prompt: str) -> bool:
    try:
        answer = input(f"{prompt} [Y/n] ").strip().lower()
    except EOFError:
        return False
    return answer in ("", "y", "yes")


def run_update(args: list[str]) -> int:
    check_only = "--check" in args
    assume_yes = "--yes" in args or "-y" in args
    unknown = [a for a in args if a not in ("--check", "--yes", "-y")]
    if unknown:
        print(f"penultimate update: unknown option {unknown[0]}\n", file=sys.stderr)
        print(USAGE, file=sys.stderr)
        return 2

    print(f"Penultimate {installed_version()} — {_repo_root()}")

    status = check_for_update()

    if status.state == "not-git":
        print(
            f"{status.message}\nReinstall over it with:\n"
            f"    git clone {PROJECT_URL}.git\n"
            "    cd penultimate && ./install.sh",
            file=sys.stderr,
        )
        return 1
    if status.state in ("error", "no-remote"):
        print(status.message, file=sys.stderr)
        return 1
    if status.state == "current":
        print("Already up to date.")
        return 0

    plural = "s" if status.behind != 1 else ""
    print(f"{status.behind} new commit{plural} on {status.upstream}:")
    for subject in status.commits:
        print(f"  {subject}")
    if status.behind > len(status.commits):
        print(f"  … and {status.behind - len(status.commits)} more")

    if check_only:
        print("\nRun `penultimate update` to install them.")
        return 0

    # A fast-forward silently fails on a dirty tree, and the resulting mixed
    # state is far harder to explain than refusing up front.
    if status.dirty:
        print(
            "\nThere are uncommitted changes in the checkout. Commit or stash "
            "them first, then re-run.",
            file=sys.stderr,
        )
        return 1

    if not assume_yes and not _confirm("\nUpdate now?"):
        print("Nothing changed.")
        return 0

    print("Refreshing dependencies…")
    ok, message = apply_update()
    if not ok:
        print(message, file=sys.stderr)
        return 1
    print(f"{message} Restart Penultimate to use it.")
    return 0


def main(argv: list[str] | None = None) -> int:
    """``python -m src.updater`` — only the app's detached runner comes here."""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 2 and args[0] == "--apply-detached" and args[1].isdigit():
        return run_apply_detached(int(args[1]))
    print(USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
