"""File I/O — save and load workspaces (directory-backed) and import legacy .note bundles."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import zipfile
from pathlib import Path

from ..model.notebook import Notebook
from ..model.page import Page
from ..model.section import Section

NOTE_EXTENSION = ".note"
MANIFEST_NAME = "notebook.json"


def _infer_asset_extension(media: object) -> str:
    for candidate in (
        getattr(media, "asset_path", None),
        getattr(media, "source_path", None),
    ):
        if not candidate:
            continue
        suffix = Path(candidate).suffix.lower()
        if suffix:
            return suffix
    if getattr(media, "kind", "image") == "pdf":
        return ".pdf"
    return ".bin"


def _iter_media_items(notebook: Notebook):
    for section in notebook.sections:
        for page in section.pages:
            for media in getattr(page, "media_items", []):
                yield media


def _save_page_assets(assets_dir: Path, page: Page) -> None:
    """Save media assets for a given page to the assets directory."""
    for media in getattr(page, "media_items", []):
        data = getattr(media, "asset_bytes", None)
        if data is None:
            source = getattr(media, "source_path", None)
            if source:
                source_path = Path(source)
                if source_path.is_file():
                    try:
                        data = source_path.read_bytes()
                    except OSError:
                        data = None
        if data is None:
            continue

        asset_sha256 = hashlib.sha256(data).hexdigest()
        asset_ext = _infer_asset_extension(media)
        asset_filename = f"{asset_sha256}{asset_ext}"
        asset_path = assets_dir / asset_filename

        if not asset_path.exists():
            asset_path.write_bytes(data)

        media.asset_sha256 = asset_sha256
        media.asset_path = f"assets/{asset_filename}"


def _atomic_write_json(
    path: Path,
    payload: object,
    *,
    indent: int | None = None,
    separators: tuple[str, str] | None = None,
) -> None:
    """Atomically write JSON to disk via temp file + replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=indent, separators=separators)
        os.replace(temp_path, path)
    except Exception:
        try:
            Path(temp_path).unlink()
        except OSError:
            pass
        raise


def save_page(workspace_path: Path | str, section_uid: str, page: Page) -> None:
    """Save a single page and its assets to the workspace."""
    if not getattr(page, "is_loaded", True):
        return

    workspace_path = Path(workspace_path)
    section_dir = workspace_path / section_uid
    section_dir.mkdir(parents=True, exist_ok=True)

    assets_dir = workspace_path / "assets"
    assets_dir.mkdir(exist_ok=True)

    _save_page_assets(assets_dir, page)

    page_dict = page.to_dict()
    page_file = section_dir / f"{page.uid}.page"
    _atomic_write_json(page_file, page_dict, separators=(",", ":"))


def rename_section(
    workspace_path: Path | str, section_uid: str, new_title: str
) -> None:
    """Update section title in its section.json without modifying its content."""
    workspace_path = Path(workspace_path)
    section_dir = workspace_path / section_uid
    if not section_dir.exists():
        return
    section_json = section_dir / "section.json"
    if section_json.is_file():
        with open(section_json, "r", encoding="utf-8") as f:
            sec_dict = json.load(f)
        sec_dict["title"] = new_title
        _atomic_write_json(section_json, sec_dict, indent=2)


def rename_page(workspace_path: Path | str, section_uid: str, page: Page) -> None:
    """Update page title in its .page file. Re-saves the whole page if loaded."""
    if getattr(page, "is_loaded", True):
        save_page(workspace_path, section_uid, page)
    else:
        workspace_path = Path(workspace_path)
        page_file = workspace_path / section_uid / f"{page.uid}.page"
        if page_file.is_file():
            with open(page_file, "r", encoding="utf-8") as f:
                page_dict = json.load(f)
            page_dict["title"] = page.title
            _atomic_write_json(page_file, page_dict, separators=(",", ":"))


def save_workspace_metadata_checkpoint(
    workspace_path: Path | str, notebook: Notebook
) -> None:
    """Persist workspace + section metadata without writing page bodies."""
    workspace_path = Path(workspace_path)
    workspace_path.mkdir(parents=True, exist_ok=True)

    workspace_dict = {
        "version": 4,
        "uid": notebook.uid,
        "title": notebook.title,
        "created_at": notebook.created_at,
        "modified_at": notebook.modified_at,
        "section_order": [section.uid for section in notebook.sections],
    }
    _atomic_write_json(workspace_path / "workspace.json", workspace_dict, indent=2)

    for section in notebook.sections:
        section_dir = workspace_path / section.uid
        section_dir.mkdir(parents=True, exist_ok=True)
        section_dict = {
            "uid": section.uid,
            "title": section.title,
            "created_at": section.created_at,
            "modified_at": section.modified_at,
            "hidden": section.hidden,
            "page_order": [page.uid for page in section.pages],
        }
        _atomic_write_json(section_dir / "section.json", section_dict, indent=2)


def move_page_file(
    workspace_path: Path | str,
    page_uid: str,
    old_section_uid: str,
    new_section_uid: str,
) -> None:
    """Move a page's .page file from one section directory to another."""
    import shutil

    workspace_path = Path(workspace_path)
    old_file = workspace_path / old_section_uid / f"{page_uid}.page"
    new_dir = workspace_path / new_section_uid
    new_dir.mkdir(parents=True, exist_ok=True)
    new_file = new_dir / f"{page_uid}.page"
    if old_file.is_file():
        shutil.move(str(old_file), str(new_file))


def delete_page_file(
    workspace_path: Path | str, section_uid: str, page_uid: str
) -> None:
    """Delete a page's .page file."""
    workspace_path = Path(workspace_path)
    page_file = workspace_path / section_uid / f"{page_uid}.page"
    if page_file.is_file():
        page_file.unlink()


def delete_section_dir(workspace_path: Path | str, section_uid: str) -> None:
    """Delete a section directory and all its contents."""
    import shutil

    workspace_path = Path(workspace_path)
    section_dir = workspace_path / section_uid
    if section_dir.is_dir():
        shutil.rmtree(str(section_dir))


def save_workspace(workspace_path: Path | str, notebook: Notebook) -> None:
    """Save the entire notebook to a directory-backed workspace."""
    workspace_path = Path(workspace_path)
    workspace_path.mkdir(parents=True, exist_ok=True)

    save_workspace_metadata_checkpoint(workspace_path, notebook)

    # Save page bodies
    for section in notebook.sections:
        for page in section.pages:
            save_page(workspace_path, section.uid, page)


def load_workspace(workspace_path: Path | str) -> Notebook:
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
    section_order = nb_dict.get("section_order", [])

    section_records: list[tuple[str, Path, dict]] = []
    for child in sorted(workspace_path.iterdir(), key=lambda entry: entry.name):
        if not child.is_dir() or child.name == "assets":
            continue
        section_json = child / "section.json"
        if not section_json.is_file():
            continue
        with open(section_json, "r", encoding="utf-8") as f:
            sec_dict = json.load(f)
        section_uid = sec_dict.get("uid", child.name)
        section_records.append((section_uid, child, sec_dict))

    section_buckets: dict[str, list[tuple[str, Path, dict]]] = {}
    for record in section_records:
        section_buckets.setdefault(record[0], []).append(record)

    ordered_sections: list[tuple[str, Path, dict]] = []
    seen_section_dirs: set[Path] = set()
    for section_uid in section_order:
        bucket = section_buckets.get(section_uid)
        if not bucket:
            continue
        record = bucket.pop(0)
        ordered_sections.append(record)
        seen_section_dirs.add(record[1])

    for record in section_records:
        if record[1] in seen_section_dirs:
            continue
        ordered_sections.append(record)
        seen_section_dirs.add(record[1])

    for _, section_dir, sec_dict in ordered_sections:
        section = Section(
            uid=sec_dict.get("uid", section_dir.name),
            title=sec_dict.get("title", "Untitled Section"),
            created_at=sec_dict.get("created_at", 0.0),
            modified_at=sec_dict.get("modified_at", 0.0),
            hidden=bool(sec_dict.get("hidden", False)),
        )
        section.pages = []

        page_records: list[tuple[str, Path, dict]] = []
        for page_file in sorted(
            section_dir.glob("*.page"), key=lambda entry: entry.name
        ):
            with open(page_file, "r", encoding="utf-8") as f:
                page_dict = json.load(f)
            page_records.append((page_dict.get("uid", ""), page_file, page_dict))

        page_buckets: dict[str, list[tuple[str, Path, dict]]] = {}
        for record in page_records:
            page_buckets.setdefault(record[0], []).append(record)

        ordered_pages: list[tuple[str, Path, dict]] = []
        seen_page_files: set[Path] = set()
        for page_uid in sec_dict.get("page_order", []):
            bucket = page_buckets.get(page_uid)
            if not bucket:
                continue
            record = bucket.pop(0)
            ordered_pages.append(record)
            seen_page_files.add(record[1])

        for record in page_records:
            if record[1] in seen_page_files:
                continue
            ordered_pages.append(record)
            seen_page_files.add(record[1])

        for _, page_file, page_dict in ordered_pages:
            page = Page(
                uid=page_dict.get("uid", ""),
                title=page_dict.get("title", "Untitled"),
            )
            page.file_path = str(page_file.resolve())
            page.is_loaded = False
            section.pages.append(page)

        notebook.sections.append(section)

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
        data = getattr(media, "asset_bytes", None)
        if data is None:
            source = getattr(media, "source_path", None)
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
            asset_path = getattr(media, "asset_path", None)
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
            if media.asset_bytes is not None and not getattr(
                media, "asset_sha256", None
            ):
                media.asset_sha256 = hashlib.sha256(media.asset_bytes).hexdigest()
            source_path = getattr(media, "source_path", None)
            if source_path:
                source_candidate = Path(source_path)
                if not source_candidate.is_absolute():
                    media.source_path = str((path.parent / source_candidate).resolve())
    return notebook


def import_legacy_note(path: str | Path) -> Notebook:
    """Load a notebook from a legacy .note file."""
    return load_notebook(path)
