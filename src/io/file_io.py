"""File I/O — save and load workspaces (directory-backed) and import legacy .note bundles."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import tempfile
import unicodedata
import zipfile
from pathlib import Path

from ..model.media_item import MediaItem
from ..model.notebook import Notebook
from ..core.device import this_device
from ..model.page import Page
from ..model.section import Section
from . import sync

MANIFEST_NAME = "notebook.json"


def _sanitize_dir_name(title: str) -> str:
    """Sanitize a section title for safe use as a directory name."""
    name = unicodedata.normalize("NFKD", title)
    name = re.sub(r"[\0-\x1f\x7f<>:\"/\\|?*]", "", name)
    name = name.strip(". ")
    if not name:
        name = "Untitled"
    return name


def _is_section_dir(child: Path) -> bool:
    """True for a directory that may hold section data.

    ``assets/`` is shared storage, and dot-directories are ours (``.trash/``,
    ``.history/``). Both matter: ``load_workspace`` keeps the newest copy of each
    page uid it finds anywhere, so a stored ``.page`` would beat the live page on
    mtime, and one belonging to a deleted page would resurrect it into
    ``__recovered__``.
    """
    return (
        child.is_dir() and child.name != "assets" and not child.name.startswith(".")
    )


def _read_section_uid(section_dir: Path) -> str | None:
    """Return the uid recorded in ``section_dir/section.json``, or None."""
    section_json = section_dir / "section.json"
    if not section_json.is_file():
        return None
    try:
        with open(section_json, "r", encoding="utf-8") as f:
            return json.load(f).get("uid")
    except (OSError, json.JSONDecodeError):
        return None


def section_dir_name(
    workspace_path: Path | str, title: str, section_uid: str | None = None
) -> str:
    """Return the on-disk directory name for a section (stable per uid)."""
    return _resolve_section_dir_name(Path(workspace_path), title, section_uid)


# Last directory name seen for a section uid, per workspace. Only ever a hint:
# every hit is re-read off disk before it is trusted, so a stale entry costs one
# wasted open and then falls through to the full scan. Without it an autosave
# tick opened and parsed every section.json once *per section* — S² reads.
_section_dir_hints: dict[str, dict[str, str]] = {}


def _resolve_section_dir_name(
    workspace_path: Path, title: str, section_uid: str | None = None
) -> str:
    """Return the *stable* on-disk directory name for a section.

    A section is identified by its ``uid``, not its title: if a directory already
    holds this section (its ``section.json`` carries the same uid), that directory
    is reused regardless of the current title. Otherwise the sanitised title is
    claimed, disambiguated with ``-2``, ``-3`` … only against directories owned by
    a *different* section. Keeping this mapping stable across saves is what stops
    every save from spawning a fresh ``Title-N`` directory.
    """
    base = _sanitize_dir_name(title)
    if section_uid is not None and workspace_path.is_dir():
        hints = _section_dir_hints.setdefault(str(workspace_path), {})
        hinted = hints.get(section_uid)
        if hinted is not None:
            hinted_dir = workspace_path / hinted
            if _is_section_dir(hinted_dir) and _read_section_uid(hinted_dir) == section_uid:
                return hinted
            del hints[section_uid]
        for child in workspace_path.iterdir():
            if not _is_section_dir(child):
                continue
            if _read_section_uid(child) == section_uid:
                hints[section_uid] = child.name
                return child.name

    candidate = base
    counter = 1
    while True:
        candidate_path = workspace_path / candidate
        if not candidate_path.exists():
            return candidate
        owner = _read_section_uid(candidate_path)
        if owner is None or section_uid is None or owner == section_uid:
            return candidate
        counter += 1
        candidate = f"{base}-{counter}"


def _unique_dir_name(
    workspace_path: Path, title: str, *, exclude_name: str | None = None
) -> str:
    """Return a filesystem-unique (unused) directory name for *title*.

    Only used when allocating a genuinely new directory (e.g. renaming a section
    to a fresh name); append ``-2``, ``-3`` … until a free name is found, treating
    *exclude_name* (the section's own current directory) as free.
    """
    base = _sanitize_dir_name(title)
    candidate = base
    counter = 1
    while True:
        candidate_path = workspace_path / candidate
        if not candidate_path.exists() or candidate == exclude_name:
            return candidate
        counter += 1
        candidate = f"{base}-{counter}"


def _infer_asset_extension(media: MediaItem) -> str:
    for candidate in (media.asset_path, media.source_path):
        if not candidate:
            continue
        suffix = Path(candidate).suffix.lower()
        if suffix:
            return suffix
    if media.kind == "pdf":
        return ".pdf"
    return ".bin"


def _iter_media_items(notebook: Notebook):
    for section in notebook.sections:
        for page in section.pages:
            for media in page.media_items:
                yield media


def _save_page_assets(assets_dir: Path, page: Page) -> None:
    """Save media assets for a given page to the assets directory."""
    for media in page.media_items:
        data = media.asset_bytes
        if data is None:
            source = media.source_path
            if source:
                source_path = Path(source)
                if source_path.is_file():
                    try:
                        data = source_path.read_bytes()
                    except OSError:
                        data = None
        if data is None:
            continue

        asset_ext = _infer_asset_extension(media)
        # A known digest whose file is already stored is the answer: re-hashing
        # tens of MB of resident PDF on every save only ever reproduced it.
        # Rests on the invariant that nothing swaps asset_bytes for different
        # content while keeping asset_sha256 — the only writers either build a
        # fresh MediaItem (no digest yet) or copy the bytes the digest names.
        known = media.asset_sha256
        asset_filename = f"{known}{asset_ext}" if known else None
        if asset_filename is None or not (assets_dir / asset_filename).exists():
            asset_sha256 = hashlib.sha256(data).hexdigest()
            asset_filename = f"{asset_sha256}{asset_ext}"
            asset_path = assets_dir / asset_filename
            if not asset_path.exists():
                asset_path.write_bytes(data)
            media.asset_sha256 = asset_sha256
        media.asset_path = f"assets/{asset_filename}"


def store_asset(workspace_path: Path | str, source: Path | str) -> str:
    """Copy *source* into the notebook's ``assets/``; its notebook-relative path."""
    data = Path(source).read_bytes()
    name = hashlib.sha256(data).hexdigest() + Path(source).suffix.lower()
    assets_dir = Path(workspace_path) / "assets"
    assets_dir.mkdir(exist_ok=True)
    target = assets_dir / name
    if not target.exists():
        target.write_bytes(data)
    return f"assets/{name}"


def _atomic_write_json(
    path: Path,
    payload: object,
    *,
    indent: int | None = None,
    separators: tuple[str, str] | None = None,
) -> bytes:
    """Atomically write JSON to disk via temp file + replace.

    Returns the bytes written, so a caller that has to remember what it put on
    disk does not have to read it back to find out.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, indent=indent, separators=separators).encode("utf-8")
    fd, temp_path = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        os.replace(temp_path, path)
        return raw
    except Exception:
        with contextlib.suppress(OSError):
            Path(temp_path).unlink()
        raise


def _guard_page_file(page_file: Path, page: Page) -> Path | None:
    """Park another device's copy aside when it landed under an open page.

    Returns where it was parked, or None when the file on disk is still the one
    we last read or wrote and can simply be overwritten. Ours keeps the real
    name: the user is looking at it, and the other version is safer as a file
    than as the thing we just deleted.
    """
    stamp = sync.file_stamp(page_file)
    if stamp is None:
        return None  # nothing there yet, nothing to lose

    # A stamp only speaks for the file it was taken from. Saving a page into a
    # different workspace (Save As) carries the old one, which says nothing
    # about this path.
    known = bool(page.file_path) and Path(page.file_path) == page_file.resolve()
    if known and stamp == page.disk_stamp:
        return None
    if known and sync.file_digest(page_file) == page.disk_digest:
        page.disk_stamp = stamp  # same bytes, fresh metadata: no edit here
        return None
    return sync.stash_conflict(page_file)


def save_page(
    workspace_path: Path | str,
    section_title: str,
    page: Page,
    section_uid: str | None = None,
) -> Path | None:
    """Save a single page and its assets to the workspace.

    Returns the path another device's copy of this page was moved to, when one
    had arrived under it since we last read the file — see src/io/sync.py.
    """
    if not page.is_loaded:
        return None

    workspace_path = Path(workspace_path)
    dir_name = _resolve_section_dir_name(workspace_path, section_title, section_uid)
    section_dir = workspace_path / dir_name
    section_dir.mkdir(parents=True, exist_ok=True)

    assets_dir = workspace_path / "assets"
    assets_dir.mkdir(exist_ok=True)

    _save_page_assets(assets_dir, page)
    page.notebook_dir = str(workspace_path)

    page.stamp_edited_on(this_device())
    page_dict = page.to_dict()
    page_file = section_dir / f"{page.uid}.page"
    conflict = _guard_page_file(page_file, page)
    raw = _atomic_write_json(page_file, page_dict, separators=(",", ":"))
    page.file_path = str(page_file.resolve())
    page.disk_stamp = sync.file_stamp(page_file)
    page.disk_digest = sync.digest_bytes(raw)
    page.note_disk_text()
    return conflict


def rename_section(
    workspace_path: Path | str,
    section_title: str,
    new_title: str,
    section_uid: str | None = None,
) -> None:
    """Update section title in its section.json and rename the directory on disk."""
    workspace_path = Path(workspace_path)
    old_dir_name = _resolve_section_dir_name(workspace_path, section_title, section_uid)
    section_dir = workspace_path / old_dir_name
    if not section_dir.exists():
        return
    section_json = section_dir / "section.json"
    if section_json.is_file():
        with open(section_json, "r", encoding="utf-8") as f:
            sec_dict = json.load(f)
        sec_dict["title"] = new_title
        _atomic_write_json(section_json, sec_dict, indent=2)

    new_dir_name = _unique_dir_name(workspace_path, new_title, exclude_name=old_dir_name)
    if new_dir_name != old_dir_name:
        new_dir = workspace_path / new_dir_name
        import shutil
        shutil.move(str(section_dir), str(new_dir))


def rename_page(
    workspace_path: Path | str,
    section_title: str,
    page: Page,
    section_uid: str | None = None,
) -> None:
    """Update page title in its .page file. Re-saves the whole page if loaded."""
    if page.is_loaded:
        save_page(workspace_path, section_title, page, section_uid)
    else:
        workspace_path = Path(workspace_path)
        dir_name = _resolve_section_dir_name(workspace_path, section_title, section_uid)
        page_file = workspace_path / dir_name / f"{page.uid}.page"
        if page_file.is_file():
            with open(page_file, "r", encoding="utf-8") as f:
                page_dict = json.load(f)
            page_dict["title"] = page.title
            # The stamp travels with the title: this branch writes the file
            # without going through save_page, so nothing else would carry it.
            page_dict["modified_at"] = page.modified_at
            _atomic_write_json(page_file, page_dict, separators=(",", ":"))


# Where the notebook's own metadata baseline is filed. Sections use their uid,
# which is a hex string and so can never collide with this.
_WORKSPACE_META = "workspace.json"


def _workspace_payload(notebook: Notebook) -> dict:
    return {
        "version": 4,
        "uid": notebook.uid,
        "title": notebook.title,
        "created_at": notebook.created_at,
        "modified_at": notebook.modified_at,
        "section_order": [section.uid for section in notebook.sections],
    }


def _section_payload(section: Section) -> dict:
    return {
        "uid": section.uid,
        "title": section.title,
        "created_at": section.created_at,
        "modified_at": section.modified_at,
        "hidden": section.hidden,
        "parent_uid": section.parent_uid,
        "default_template": section.default_template,
        "page_order": [page.uid for page in section.pages],
    }


def _held_baseline(meta: dict, section: Section) -> dict:
    """*meta* as a baseline: its page order cut down to the pages held here.

    The merge reads a page in the baseline but not in ours as one we deleted.
    A page the file lists whose own file has not arrived yet was never held
    here, so it must not be in the baseline — or our next write drops it, and
    it comes back at the bottom in file-name order when it lands.
    """
    order = meta.get("page_order")
    if not isinstance(order, list):
        return meta
    held = {page.uid for page in section.pages}
    return {**meta, "page_order": [uid for uid in order if uid in held]}


def _read_metadata_file(path: Path) -> dict | None:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _apply_order(items: list, order: list[str], uid_of) -> bool:
    """Put *items* in the order *order* names. Ones it does not name go last."""
    rank = {uid: index for index, uid in enumerate(order)}
    tail = len(rank)
    reordered = sorted(items, key=lambda item: rank.get(uid_of(item), tail))
    if all(a is b for a, b in zip(reordered, items)):
        return False
    items[:] = reordered
    return True


def _adopt_workspace_meta(notebook: Notebook, merged: dict) -> bool:
    """Take the merged workspace metadata into the model. True if it shows."""
    # Timestamps are taken quietly: nobody is looking at them, but leaving the
    # model behind the file would make every later merge think we changed them.
    notebook.created_at = merged.get("created_at", notebook.created_at)
    notebook.modified_at = merged.get("modified_at", notebook.modified_at)

    changed = False
    title = merged.get("title")
    if isinstance(title, str) and title != notebook.title:
        notebook.title = title
        changed = True
    order = merged.get("section_order")
    if isinstance(order, list) and _apply_order(
        notebook.sections, order, lambda section: section.uid
    ):
        changed = True
    return changed


def _adopt_section_meta(section: Section, merged: dict) -> bool:
    section.created_at = merged.get("created_at", section.created_at)
    section.modified_at = merged.get("modified_at", section.modified_at)

    changed = False
    title = merged.get("title")
    if isinstance(title, str) and title != section.title:
        section.title = title
        changed = True
    hidden = bool(merged.get("hidden", section.hidden))
    if hidden != section.hidden:
        section.hidden = hidden
        changed = True
    if "parent_uid" in merged:
        # Taken as given here and vetted afterwards: which sections exist is not
        # knowable one file at a time, so a parent that has gone (or a cycle two
        # devices agreed on separately) is undone by normalize_section_parents
        # once every section.json has been read.
        parent_uid = merged.get("parent_uid") or None
        if parent_uid != section.parent_uid:
            section.parent_uid = parent_uid
            changed = True
    template = str(merged.get("default_template") or "")
    if template != section.default_template:
        section.default_template = template
        changed = True
    order = merged.get("page_order")
    if isinstance(order, list) and _apply_order(
        section.pages, order, lambda page: page.uid
    ):
        changed = True
    return changed


def _reconcile_metadata_file(
    notebook: Notebook,
    root: str,
    key: str,
    path: Path,
    ours: dict,
    *,
    write: bool,
    section: Section | None = None,
) -> dict:
    """Merge one metadata file with what we hold, optionally writing it back.

    Whether or not we write, what we remember afterwards is what the file says
    as of now — the same rule the page stamps follow — less, for a section,
    the pages it lists that are not here yet.
    """
    theirs = _read_metadata_file(path)
    merged = sync.merge_metadata(notebook.metadata_baseline(root, key), ours, theirs)
    written = write and merged != theirs
    if written:
        _atomic_write_json(path, merged, indent=2)
    remembered = merged if written else theirs
    if remembered is not None:
        if section is not None:
            remembered = _held_baseline(remembered, section)
        notebook.remember_metadata(root, key, remembered)
    return merged


def _reconcile_metadata(
    workspace_path: Path, notebook: Notebook, *, write: bool
) -> bool:
    root = str(workspace_path.resolve())
    adopted = _adopt_workspace_meta(
        notebook,
        _reconcile_metadata_file(
            notebook,
            root,
            _WORKSPACE_META,
            workspace_path / "workspace.json",
            _workspace_payload(notebook),
            write=write,
        ),
    )

    for section in notebook.sections:
        dir_name = _resolve_section_dir_name(
            workspace_path, section.title, section.uid
        )
        section_dir = workspace_path / dir_name
        if write:
            section_dir.mkdir(parents=True, exist_ok=True)
        merged = _reconcile_metadata_file(
            notebook,
            root,
            section.uid,
            section_dir / "section.json",
            _section_payload(section),
            write=write,
            section=section,
        )
        if _adopt_section_meta(section, merged):
            adopted = True

    # Adopting happened one file at a time; whether the parents those files
    # name are still there is a question about all of them at once.
    if notebook.normalize_section_parents():
        adopted = True
    return adopted


def refresh_workspace_metadata(
    workspace_path: Path | str, notebook: Notebook
) -> bool:
    """Take into *notebook* what another device changed in the metadata files.

    Reads only — the half of the merge that runs when the folder moved under
    us rather than when we are about to write. Returns True when something a
    person would see moved, so the sidebar can be redrawn.
    """
    workspace_path = Path(workspace_path)
    if not workspace_path.is_dir():
        return False
    return _reconcile_metadata(workspace_path, notebook, write=False)


def save_workspace_metadata_checkpoint(
    workspace_path: Path | str, notebook: Notebook
) -> bool:
    """Persist workspace + section metadata without writing page bodies.

    These files are merged rather than overwritten (see src/io/sync.py), so a
    rename or reordering another device made while we held the notebook is not
    lost to whoever saved last. Returns True when that merge brought something
    back that the sidebar is now showing wrongly.
    """
    workspace_path = Path(workspace_path)
    workspace_path.mkdir(parents=True, exist_ok=True)
    return _reconcile_metadata(workspace_path, notebook, write=True)


def move_page_file(
    workspace_path: Path | str,
    page_uid: str,
    old_section_title: str,
    new_section_title: str,
    old_section_uid: str | None = None,
    new_section_uid: str | None = None,
) -> None:
    """Move a page's .page file from one section directory to another."""
    import shutil

    workspace_path = Path(workspace_path)
    old_dir_name = _resolve_section_dir_name(
        workspace_path, old_section_title, old_section_uid
    )
    new_dir_name = _resolve_section_dir_name(
        workspace_path, new_section_title, new_section_uid
    )
    old_file = workspace_path / old_dir_name / f"{page_uid}.page"
    new_dir = workspace_path / new_dir_name
    new_dir.mkdir(parents=True, exist_ok=True)
    new_file = new_dir / f"{page_uid}.page"
    if old_file.is_file():
        shutil.move(str(old_file), str(new_file))


def delete_page_file(
    workspace_path: Path | str,
    section_title: str,
    page_uid: str,
    section_uid: str | None = None,
) -> None:
    """Move a page's .page file to the trash."""
    from .trash import trash_page

    workspace_path = Path(workspace_path)
    dir_name = _resolve_section_dir_name(workspace_path, section_title, section_uid)
    page_file = workspace_path / dir_name / f"{page_uid}.page"
    if page_file.is_file():
        trash_page(
            workspace_path,
            page_file,
            section_uid=section_uid,
            section_title=section_title,
        )
        page_file.unlink()


def section_dirs_for(
    workspace_path: Path, section_title: str, section_uid: str | None = None
) -> list[Path]:
    """Every directory that holds this section, canonical one first.

    A section is normally one directory, but not always: a legacy uid-named
    directory that a rename left behind, or two copies a sync brought together,
    both carry the same uid in their ``section.json`` and ``load_workspace``
    merges them into one section. Anything that acts on "the section's
    directory" therefore has to mean all of them.
    """
    primary = workspace_path / _resolve_section_dir_name(
        workspace_path, section_title, section_uid
    )
    dirs = [primary] if primary.is_dir() else []
    if section_uid is None:
        return dirs
    try:
        children = sorted(workspace_path.iterdir(), key=lambda entry: entry.name)
    except OSError:
        return dirs
    for child in children:
        if child == primary or not _is_section_dir(child):
            continue
        if _read_section_uid(child) == section_uid:
            dirs.append(child)
    return dirs


def delete_section_dir(
    workspace_path: Path | str, section_title: str, section_uid: str | None = None
) -> None:
    """Move a section — every directory it owns, and all their pages — to the trash."""
    import shutil

    from .trash import trash_section

    workspace_path = Path(workspace_path)
    section_dirs = section_dirs_for(workspace_path, section_title, section_uid)
    if not section_dirs:
        return
    # Record before removing anything: a half-deleted section whose entry never
    # got written is exactly the loss this is guarding against.
    trash_section(workspace_path, section_dirs)
    for section_dir in section_dirs:
        shutil.rmtree(str(section_dir), ignore_errors=True)


def save_workspace(workspace_path: Path | str, notebook: Notebook) -> None:
    """Save the entire notebook to a directory-backed workspace."""
    workspace_path = Path(workspace_path)
    workspace_path.mkdir(parents=True, exist_ok=True)

    save_workspace_metadata_checkpoint(workspace_path, notebook)

    # Save page bodies
    for section in notebook.sections:
        for page in section.pages:
            save_page(workspace_path, section.title, page, section.uid)


def load_workspace(workspace_path: Path | str) -> Notebook:  # noqa: C901
    """Load a notebook from a directory-backed workspace."""
    workspace_path = Path(workspace_path)
    workspace_file = workspace_path / "workspace.json"
    if not workspace_file.is_file():
        raise FileNotFoundError(
            f"Workspace is invalid: missing {workspace_file.name} in {workspace_path}"
        )

    with open(workspace_file, "r", encoding="utf-8") as f:
        nb_dict = json.load(f)

    notebook = Notebook(
        uid=nb_dict.get("uid", ""),
        title=nb_dict.get("title", "Untitled"),
        created_at=nb_dict.get("created_at", 0.0),
        modified_at=nb_dict.get("modified_at", 0.0),
    )
    notebook.sections = []
    # What these files said when we read them, so a later save can tell a field
    # we changed from one another device did (see save_workspace_metadata_checkpoint).
    meta_root = str(workspace_path.resolve())
    notebook.remember_metadata(meta_root, _WORKSPACE_META, nb_dict)
    section_order = nb_dict.get("section_order", [])

    def _strip_suffix(name: str) -> str:
        return re.sub(r"-\d+$", "", name)

    # ── Best-effort: give legacy 12-hex directories their title-based name ──
    for child in list(workspace_path.iterdir()):
        if not _is_section_dir(child):
            continue
        if not re.fullmatch(r"[0-9a-f]{12}", child.name):
            continue
        try:
            with open(child / "section.json", "r", encoding="utf-8") as f:
                title = json.load(f).get("title", "")
        except (OSError, json.JSONDecodeError):
            continue
        target = _sanitize_dir_name(title)
        if target and not (workspace_path / target).exists():
            with contextlib.suppress(OSError):
                child.rename(workspace_path / target)

    # ── Collect section metadata, grouped by uid (collapsing duplicate dirs) ──
    # Each group is one section; `pages` maps a page uid to the freshest copy
    # found across *any* directory belonging to the section.
    groups: dict[str, dict] = {}
    group_order: list[str] = []
    page_owners: dict[str, list[str]] = {}  # page uid -> group keys (from page_order)
    dir_owner: dict[str, str] = {}  # directory name -> group key (from its section.json)

    for child in sorted(workspace_path.iterdir(), key=lambda entry: entry.name):
        if not _is_section_dir(child):
            continue
        section_json = child / "section.json"
        if not section_json.is_file():
            continue
        try:
            with open(section_json, "r", encoding="utf-8") as f:
                sec_dict = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        uid = sec_dict.get("uid") or child.name
        canonical = child.name == _sanitize_dir_name(sec_dict.get("title", ""))
        group = groups.get(uid)
        if group is None:
            groups[uid] = {"sec": sec_dict, "dir": child, "pages": {}}
            group_order.append(uid)
        elif canonical:
            # Prefer the canonically-named directory's metadata.
            group["sec"] = sec_dict
            group["dir"] = child
        dir_owner[child.name] = uid
        for page_uid in sec_dict.get("page_order", []):
            owners = page_owners.setdefault(page_uid, [])
            if uid not in owners:
                owners.append(uid)

    title_to_group = {
        _sanitize_dir_name(g["sec"].get("title", "")): key
        for key, g in groups.items()
    }

    def _recovered_group(base: str) -> str:
        key = f"__recovered__:{base}"
        if key not in groups:
            groups[key] = {
                "sec": {"uid": key, "title": base or "Recovered"},
                "dir": None,
                "pages": {},
            }
            group_order.append(key)
        return key

    # ── Assign every .page file to its section: by page uid first (reliable),
    #    then by the directory it sits in, keeping the newest copy of each ──
    # The directory's own section.json is asked before its name is: after a
    # rename made on another device the folder is still called Maths while the
    # section is called Algebra, and a page the renaming device had not yet
    # heard of — so not in page_order either — would otherwise be recovered
    # into a phantom section named after the folder.
    # sync.page_files() and not a bare glob: a sync client's conflict copy is
    # named `<uid>.sync-conflict-….page`, so a glob hands us a second file
    # claiming this page's uid — and a fresher mtime would let it win here.
    for child in sorted(workspace_path.iterdir(), key=lambda entry: entry.name):
        if not _is_section_dir(child):
            continue
        for page_file in sync.page_files(child):
            # Header only: what follows is built into a lazy stub, so parsing
            # the strokes here would be work thrown away a line later.
            try:
                raw = page_file.read_bytes()
                page_dict = sync.page_header(raw)
                if page_dict is None:
                    page_dict = json.loads(raw)
            except (OSError, json.JSONDecodeError):
                continue
            page_uid = page_dict.get("uid", "")
            # Listed by two sections (a stale entry, or a move another device
            # has only half-told us about), a page belongs to the one whose
            # folder holds its file: moving a page moves the file. Taking the
            # first folder by name instead put it in whichever section sorts
            # first, so it jumped there on the next start.
            owners = page_owners.get(page_uid, [])
            here = dir_owner.get(child.name)
            key = here if here in owners else (owners[0] if owners else here)
            if key is None:
                key = title_to_group.get(_sanitize_dir_name(_strip_suffix(child.name)))
            if key is None:
                key = _recovered_group(_strip_suffix(child.name))
            stamp = sync.file_stamp(page_file) or (0, len(raw))
            store = groups[key]["pages"]
            prev = store.get(page_uid)
            if prev is None or stamp[0] >= prev[0][0]:
                store[page_uid] = (stamp, page_file, page_dict, sync.digest_bytes(raw))

    # ── Emit one section per group, ordered by the notebook's section_order ──
    ordered_keys: list[str] = []
    emitted: set[str] = set()
    for uid in section_order:
        if uid in groups and uid not in emitted:
            ordered_keys.append(uid)
            emitted.add(uid)
    for key in group_order:
        if key not in emitted:
            ordered_keys.append(key)
            emitted.add(key)

    for key in ordered_keys:
        group = groups[key]
        sec_dict = group["sec"]
        section = Section(
            uid=sec_dict.get("uid", key),
            title=sec_dict.get("title", "Untitled Section"),
            created_at=sec_dict.get("created_at", 0.0),
            modified_at=sec_dict.get("modified_at", 0.0),
            hidden=bool(sec_dict.get("hidden", False)),
            parent_uid=sec_dict.get("parent_uid") or None,
            default_template=str(sec_dict.get("default_template") or ""),
        )
        section.pages = []

        pages = group["pages"]
        ordered_puids: list[str] = []
        seen: set[str] = set()
        for page_uid in sec_dict.get("page_order", []):
            if page_uid in pages and page_uid not in seen:
                ordered_puids.append(page_uid)
                seen.add(page_uid)
        for page_uid in sorted(pages, key=lambda p: pages[p][1].name):
            if page_uid not in seen:
                ordered_puids.append(page_uid)
                seen.add(page_uid)

        for page_uid in ordered_puids:
            stamp, page_file, page_dict, digest = pages[page_uid]
            # A lazy stub: content waits for load_content(). Metadata cannot —
            # see Page.apply_stub_fields, which is also what a page arriving
            # from another device mid-session is rebuilt from.
            page = Page(uid=page_dict.get("uid", ""))
            page.apply_stub_fields(page_dict)
            page.file_path = str(page_file.resolve())
            page.is_loaded = False
            page.disk_stamp = stamp
            page.disk_digest = digest
            section.pages.append(page)

        if group["dir"] is not None:
            notebook.remember_metadata(
                meta_root, section.uid, _held_baseline(sec_dict, section)
            )
        notebook.sections.append(section)

    # Only now is the whole cast known, so only now can a parent pointer be
    # checked against it.
    notebook.normalize_section_parents()

    return notebook


def save_notebook(notebook: Notebook, path: Path | str) -> None:
    """Save a notebook as a .note zip bundle."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    # Keep one stored asset per payload digest and inferred extension.
    sha_ext_to_asset_path: dict[tuple[str, str], str] = {}
    asset_payloads: dict[str, bytes] = {}
    source_path_cache: dict[str, bytes | None] = {}

    for media in _iter_media_items(notebook):
        data = media.asset_bytes
        if data is None:
            source = media.source_path
            if source:
                if source in source_path_cache:
                    data = source_path_cache[source]
                else:
                    source_path = Path(source)
                    if source_path.is_file():
                        try:
                            data = source_path.read_bytes()
                        except OSError:
                            data = None
                    else:
                        data = None
                    source_path_cache[source] = data
        if data is None:
            continue

        asset_sha256 = hashlib.sha256(data).hexdigest()
        asset_ext = _infer_asset_extension(media)
        dedup_key = (asset_sha256, asset_ext)
        asset_path = sha_ext_to_asset_path.get(dedup_key)
        if asset_path is None:
            asset_path = f"assets/sha256/{asset_sha256}{asset_ext}"
            sha_ext_to_asset_path[dedup_key] = asset_path
            asset_payloads[asset_path] = data

        media.asset_sha256 = asset_sha256
        media.asset_path = asset_path

    manifest = json.dumps(notebook.to_dict(), separators=(",", ":")).encode("utf-8")
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(MANIFEST_NAME, manifest)
        for asset_path, payload in asset_payloads.items():
            zf.writestr(asset_path, payload)


def load_notebook(path: Path | str) -> Notebook:
    """Load a notebook from a .note zip bundle."""
    path = Path(path)
    with zipfile.ZipFile(path, "r") as zf:
        raw = zf.read(MANIFEST_NAME)
        data = json.loads(raw)
        notebook = Notebook.from_dict(data)
        asset_cache: dict[str, bytes] = {}

        for media in _iter_media_items(notebook):
            asset_path = media.asset_path
            media.asset_bytes = None
            if asset_path:
                normalized = asset_path.replace("\\", "/").lstrip("/")
                if normalized in asset_cache:
                    media.asset_bytes = asset_cache[normalized]
                else:
                    try:
                        asset_bytes = zf.read(normalized)
                        asset_cache[normalized] = asset_bytes
                        media.asset_bytes = asset_bytes
                    except KeyError:
                        media.asset_bytes = None
            if media.asset_bytes is not None and not media.asset_sha256:
                media.asset_sha256 = hashlib.sha256(media.asset_bytes).hexdigest()
            source_path = media.source_path
            if source_path:
                source_candidate = Path(source_path)
                if not source_candidate.is_absolute():
                    media.source_path = str((path.parent / source_candidate).resolve())
    return notebook


