"""CLI converter for Xournal++ notebooks."""

from __future__ import annotations

import argparse
from pathlib import Path

from .io.file_io import save_notebook
from .io.xopp_import import load_xopp_notebook


def main() -> int:
    parser = argparse.ArgumentParser(description="Convert .xopp files to .note bundles")
    parser.add_argument("input_dir", nargs="?", default="~/Documents/notes")
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--pattern", default="*.xopp")
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()

    input_dir = Path(args.input_dir).expanduser().resolve()
    if not input_dir.exists():
        print(f"error: input directory does not exist: {input_dir}")
        return 1
    if not input_dir.is_dir():
        print(f"error: input path is not a directory: {input_dir}")
        return 1

    output_dir = (
        Path(args.output_dir).expanduser().resolve()
        if args.output_dir is not None
        else (input_dir / "converted-note").resolve()
    )

    matches = sorted(path for path in input_dir.rglob(args.pattern) if path.is_file())
    converted = 0
    failed = 0

    for src_path in matches:
        relative_path = src_path.relative_to(input_dir)
        dest_path = output_dir / relative_path.with_suffix(".note")

        if dest_path.exists() and not args.overwrite:
            print(f"skip {src_path} -> {dest_path} (exists)")
            continue

        try:
            notebook = load_xopp_notebook(src_path, media_root=input_dir)
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            save_notebook(notebook, dest_path)
            converted += 1
            print(f"ok   {src_path} -> {dest_path}")
        except Exception as exc:
            failed += 1
            print(f"fail {src_path}: {exc}")

    print(f"summary: converted={converted} failed={failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
