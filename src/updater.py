"""``penultimate update`` — pull the latest version into this checkout.

Penultimate is installed from a git clone into a per-project ``.venv`` (see
install.sh), so updating is: fetch, fast-forward, reinstall in case the
dependencies moved. Doing it by hand means remembering all three, which is why
this exists.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

USAGE = """\
Usage: penultimate update [--check] [--yes]

  --check   report whether an update is available, change nothing
  --yes     don't ask for confirmation before updating
"""


def _repo_root() -> Path:
    """The checkout this module was imported from (src/ lives inside it)."""
    return Path(__file__).resolve().parent.parent


def _git(repo: Path, *args: str) -> tuple[int, str]:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=repo,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        return 127, "git is not installed."
    output = (result.stdout + result.stderr).strip()
    return result.returncode, output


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

    repo = _repo_root()
    print(f"Penultimate {installed_version()} — {repo}")

    if not (repo / ".git").exists():
        print(
            "This copy was not installed from a git checkout, so there is "
            "nothing to pull.\nReinstall over it with:\n"
            "    git clone https://github.com/Mischou01/penultimate.git\n"
            "    cd penultimate && ./install.sh",
            file=sys.stderr,
        )
        return 1

    code, output = _git(repo, "fetch", "--quiet")
    if code != 0:
        print(f"Could not reach the remote:\n{output}", file=sys.stderr)
        return 1

    upstream = _upstream(repo)
    if upstream is None:
        print(
            "This branch tracks no remote, so there is nothing to update from.",
            file=sys.stderr,
        )
        return 1

    code, count = _git(repo, "rev-list", "--count", f"HEAD..{upstream}")
    behind = int(count) if code == 0 and count.isdigit() else 0
    if behind == 0:
        print("Already up to date.")
        return 0

    print(f"{behind} new commit{'s' if behind != 1 else ''} on {upstream}:")
    _, log = _git(repo, "log", "--oneline", "--no-decorate", f"HEAD..{upstream}")
    for line in log.splitlines()[:20]:
        print(f"  {line}")
    if behind > 20:
        print(f"  … and {behind - 20} more")

    if check_only:
        print("\nRun `penultimate update` to install them.")
        return 0

    # A fast-forward silently fails on a dirty tree, and the resulting mixed
    # state is far harder to explain than refusing up front.
    code, dirty = _git(repo, "status", "--porcelain")
    if code == 0 and dirty:
        print(
            "\nThere are uncommitted changes in the checkout. Commit or stash "
            "them first, then re-run.",
            file=sys.stderr,
        )
        return 1

    if not assume_yes and not _confirm("\nUpdate now?"):
        print("Nothing changed.")
        return 0

    code, output = _git(repo, "merge", "--ff-only", upstream)
    if code != 0:
        print(
            f"Could not fast-forward — the checkout has diverged from "
            f"{upstream}:\n{output}",
            file=sys.stderr,
        )
        return 1

    # Dependencies can move between releases, so a pull alone isn't enough.
    print("Refreshing dependencies…")
    result = subprocess.run(
        [sys.executable, "-m", "pip", "install", "--quiet", "-e", str(repo)],
        cwd=repo,
    )
    if result.returncode != 0:
        print(
            "The code was updated but reinstalling dependencies failed. "
            f"Run:\n    {sys.executable} -m pip install -e {repo}",
            file=sys.stderr,
        )
        return 1

    print(f"Updated to {installed_version()}. Restart Penultimate to use it.")
    return 0
