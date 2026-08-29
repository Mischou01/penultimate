"""Publishing a built site to GitHub Pages.

One direction, on demand. This is deliberately *not* a sync transport: pages
are minified single-line JSON that git can neither diff nor merge, assets are
tens of megabytes that git would never forget, and the notebook already has a
conflict model (:mod:`io.sync`) and a version store (:mod:`io.history`) that do
those jobs properly. What git is genuinely good at is taking a folder and
serving it at a URL, which is all that happens here.

Two consequences of that framing shape the whole module:

* **The site is a build artifact, not a history.** Every publish throws the
  repository metadata away, commits the folder once and force-pushes it, so the
  branch is always exactly one commit and the repository stays the size of one
  site however many times it is published. Keeping the history would recreate
  the growth problem git was rejected for.

* **We never hold a credential.** Authentication is delegated to the ``gh`` CLI,
  which already owns the user's token and keeps it in the system keyring. The
  app stores no secret, which is why it can stay a program with no account.

Free of Qt so the git plumbing can be tested against a local bare repo without
a display or a network.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

# Long enough for a slow connection pushing a few MB of assets, short enough
# that a wedged network does not hold the app open forever.
PUSH_TIMEOUT_S = 300.0
_GH_TIMEOUT_S = 60.0

DEFAULT_BRANCH = "gh-pages"
_COMMIT_MESSAGE = "Publish notebook"

# GitHub allows letters, digits, dot, dash and underscore in a repository name.
_REPO_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


class PublishError(RuntimeError):
    """Something went wrong that the user has to be told about verbatim."""


@dataclass
class Target:
    """Where a site is published, and what it will be reachable at."""

    owner: str
    repo: str
    branch: str = DEFAULT_BRANCH
    private: bool = False

    @property
    def slug(self) -> str:
        return f"{self.owner}/{self.repo}"

    @property
    def url(self) -> str:
        return f"https://{self.owner.lower()}.github.io/{self.repo}/"


def repo_name_for(title: str) -> str:
    """A repository name derived from a notebook title."""
    cleaned = _REPO_SAFE.sub("-", title.strip()).strip("-._")
    return (cleaned[:80] or "notebook").lower()


# ── the two command runners ───────────────────────────────────────────── #


def _run(args: list[str], *, cwd: Path | None = None, timeout: float) -> tuple[int, str]:
    try:
        result = subprocess.run(
            args, cwd=cwd, capture_output=True, text=True, timeout=timeout
        )
    except FileNotFoundError:
        return 127, f"{args[0]} is not installed."
    except subprocess.TimeoutExpired:
        return 124, f"{args[0]} timed out."
    return result.returncode, (result.stdout + result.stderr).strip()


def _git(repo: Path, *args: str, timeout: float = 30.0) -> tuple[int, str]:
    return _run(["git", *args], cwd=repo, timeout=timeout)


def _gh(*args: str, timeout: float = _GH_TIMEOUT_S) -> tuple[int, str]:
    return _run(["gh", *args], timeout=timeout)


# ── what the settings page needs to report ────────────────────────────── #


def has_gh() -> bool:
    """Is the GitHub CLI installed at all?"""
    return shutil.which("gh") is not None


def gh_account() -> str | None:
    """The logged-in GitHub account, or None when there is not one.

    Measured rather than remembered — a token can be revoked between one
    publish and the next, and a settings page that reports a stale login is
    worse than one that reports nothing.
    """
    if not has_gh():
        return None
    code, out = _gh("api", "user", "--jq", ".login")
    if code != 0:
        return None
    login = out.strip().splitlines()[-1] if out.strip() else ""
    return login or None


def repo_exists(slug: str) -> bool:
    code, _ = _gh("repo", "view", slug, "--json", "name")
    return code == 0


def repo_is_private(slug: str) -> bool | None:
    """Whether *slug* is private, or None when that cannot be read."""
    code, out = _gh("repo", "view", slug, "--json", "isPrivate", "--jq", ".isPrivate")
    if code != 0:
        return None
    answer = out.strip().splitlines()[-1].lower() if out.strip() else ""
    return True if answer == "true" else False if answer == "false" else None


def live_site(target: Target) -> tuple[bool, str]:
    """(could we tell, the address being served) for an already-published site.

    Returns an empty address when GitHub is serving nothing — the repository
    was deleted, or Pages was turned off somewhere other than here. Only a
    plain "not found" counts as that answer: any other failure (no network, a
    revoked token) leaves the caller's remembered address alone rather than
    throwing away a working link because the machine is offline.
    """
    code, out = _gh("api", f"repos/{target.slug}/pages")
    if code == 0:
        try:
            return True, json.loads(out).get("html_url") or target.url
        except (ValueError, AttributeError):
            return True, target.url
    return ("not found" in out.lower()), ""


def ensure_repo(target: Target) -> None:
    """Create the repository, or bring an existing one to the asked-for visibility.

    Made **private** when asked for, which is worth being precise about: a
    private repository keeps the *source* private, but GitHub Pages serves the
    built site publicly either way, and turning Pages on for a private
    repository needs a paid plan. Callers must say so before publishing rather
    than discover it here.

    The visibility is reconciled on every publish rather than only at creation.
    A setting that took effect once, for whoever happened to publish first, and
    then silently did nothing is worse than no setting: the checkbox says what
    the repository *is*, so ticking it has to be able to change one that is
    already there.
    """
    if not repo_exists(target.slug):
        code, out = _gh(
            "repo",
            "create",
            target.slug,
            "--private" if target.private else "--public",
            "--description",
            "Published from a Penultimate notebook",
        )
        if code != 0:
            raise PublishError(f"Could not create {target.slug}:\n{out}")
        return

    if repo_is_private(target.slug) is target.private:
        return
    code, out = _gh(
        "api",
        f"repos/{target.slug}",
        "--method",
        "PATCH",
        "--field",
        f"private={'true' if target.private else 'false'}",
    )
    if code != 0:
        raise PublishError(
            f"Could not make {target.slug} "
            f"{'private' if target.private else 'public'}:\n{out}"
        )


def publish_site(
    site_dir: Path | str,
    target: Target,
    *,
    remote: str | None = None,
    message: str = _COMMIT_MESSAGE,
) -> None:
    """Push *site_dir* so it becomes the whole of *target*'s branch.

    The repository is made inside the built site, so the push is a plain commit
    of a working tree rather than a copy into a scratch clone.

    The branch is replaced rather than added to, and the force-push is the
    point rather than a shortcut: a site is generated output, so keeping its
    history would grow the repository without bound for content nobody will
    ever read back. A page deleted from the notebook therefore disappears from
    the published site instead of lingering at its old URL.
    """
    root = Path(site_dir)
    if not (root / "index.html").is_file():
        raise PublishError("There is no built site here to publish.")

    url = remote or f"https://github.com/{target.slug}.git"

    # Start from nothing every single time. Reusing the repository and trying
    # to orphan a branch that already exists silently falls back to building on
    # the old history — the second publish then carries the first, and the
    # repository grows with every publish after that. Throwing the metadata away
    # makes "one commit" structural instead of something to maintain, and the
    # working tree beside it is generated output that costs nothing to re-hash.
    metadata = root / ".git"
    if metadata.is_dir():
        shutil.rmtree(metadata)

    code, out = _git(root, "init", "--quiet", "--initial-branch", target.branch)
    if code != 0:
        raise PublishError(f"Could not start a repository:\n{out}")

    code, out = _git(root, "remote", "add", "origin", url)
    if code != 0:
        raise PublishError(f"Could not set the remote:\n{out}")

    code, out = _git(root, "add", "--all")
    if code != 0:
        raise PublishError(f"Could not stage the site:\n{out}")

    code, out = _git(root, "commit", "--quiet", "--message", message)
    # Nothing changed since the last publish is a success, not a failure.
    if code != 0 and "nothing to commit" not in out.lower():
        raise PublishError(f"Could not commit the site:\n{out}")

    code, out = _git(
        root,
        "push",
        "--force",
        "origin",
        f"{target.branch}:{target.branch}",
        timeout=PUSH_TIMEOUT_S,
    )
    if code != 0:
        raise PublishError(f"Could not push to {target.slug}:\n{out}")


def enable_pages(target: Target) -> str | None:
    """Point GitHub Pages at the branch we just pushed.

    Returns the live URL, or None when GitHub declined — which it does for a
    private repository on a free plan. That is a real answer to show the user,
    not an error: the push succeeded and the site is sitting there ready the
    moment Pages can be turned on.
    """
    code, out = _gh(
        "api",
        f"repos/{target.slug}/pages",
        "--method",
        "POST",
        "--field",
        f"source[branch]={target.branch}",
        "--field",
        "source[path]=/",
    )
    if code != 0 and "already exists" in out.lower():
        code, out = _gh(
            "api",
            f"repos/{target.slug}/pages",
            "--method",
            "PUT",
            "--field",
            f"source[branch]={target.branch}",
            "--field",
            "source[path]=/",
        )
    if code != 0:
        return None

    try:
        return json.loads(out).get("html_url") or target.url
    except (ValueError, AttributeError):
        return target.url


def _delete_pages(target: Target) -> tuple[int, str]:
    return _gh("api", f"repos/{target.slug}/pages", "--method", "DELETE")


def unpublish(target: Target) -> None:
    """Stop the site answering.

    Asking GitHub to deactivate Pages is the obvious move and it is refused —
    ``422 Deactivating GitHub pages for this repository is not allowed`` — for
    precisely the repositories this module makes. A branch called ``gh-pages``
    predates the Pages settings and publishes on sight, so while it exists
    GitHub will not let the site be switched off.

    Deleting the branch is therefore what actually takes a site down, and it is
    the right thing to delete rather than a way around the refusal: the branch
    holds one force-pushed build of a site the notebook regenerates on the next
    publish, never anything the user typed. With it gone the deactivation is
    usually allowed, so it is asked for a second time to leave no site record
    behind either.
    """
    code, out = _delete_pages(target)
    if code == 0 or "not found" in out.lower():
        return

    refusal = out
    code, out = _gh(
        "api",
        f"repos/{target.slug}/git/refs/heads/{target.branch}",
        "--method",
        "DELETE",
    )
    if code != 0 and "not found" not in out.lower():
        raise PublishError(f"Could not unpublish {target.slug}:\n{refusal}")

    _delete_pages(target)
