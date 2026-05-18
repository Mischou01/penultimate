"""Tests for image/PDF content item model and .note persistence."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from src.io.file_io import load_notebook, save_notebook
from src.model.media_item import MediaItem
from src.model.notebook import Notebook
from src.model.page import Page
from src.model.section import Section


class MediaContentTypeTests(unittest.TestCase):
    def test_page_media_items_round_trip(self) -> None:
        page = Page(uid="p1", title="Media")
        page.media_items.append(
            MediaItem(
                uid="m3",
                kind="image",
                width=240.0,
                height=160.0,
                asset_path="assets/m3.png",
            )
        )

        restored = Page.from_dict(page.to_dict())

        self.assertEqual(len(restored.media_items), 1)
        self.assertEqual(restored.media_items[0].uid, "m3")
        self.assertEqual(restored.media_items[0].kind, "image")
        self.assertEqual(restored.media_items[0].asset_path, "assets/m3.png")

    def test_media_item_round_trip_defaults(self) -> None:
        media = MediaItem(
            uid="m1",
            kind="pdf",
            x=15.0,
            y=25.0,
            width=420.0,
            height=560.0,
            rotation=12.0,
            source_path="/tmp/sample.pdf",
            asset_path="assets/m1.pdf",
            asset_sha256="abc123",
            pdf_source_uid="src1",
            pdf_page_count=5,
            page_index=2,
        )

        restored = MediaItem.from_dict(media.to_dict())

        self.assertEqual(restored.uid, "m1")
        self.assertEqual(restored.kind, "pdf")
        self.assertEqual(restored.x, 15.0)
        self.assertEqual(restored.y, 25.0)
        self.assertEqual(restored.width, 420.0)
        self.assertEqual(restored.height, 560.0)
        self.assertEqual(restored.rotation, 12.0)
        self.assertEqual(restored.source_path, "/tmp/sample.pdf")
        self.assertEqual(restored.asset_path, "assets/m1.pdf")
        self.assertEqual(restored.asset_sha256, "abc123")
        self.assertEqual(restored.pdf_source_uid, "src1")
        self.assertEqual(restored.pdf_page_count, 5)
        self.assertEqual(restored.page_index, 2)

    def test_media_item_backwards_compatible_without_asset_sha256(self) -> None:
        restored = MediaItem.from_dict(
            {"uid": "legacy", "kind": "image", "asset_path": "assets/legacy.png"}
        )
        self.assertIsNone(restored.asset_sha256)

    def test_media_item_invalid_kind_falls_back_to_image(self) -> None:
        restored = MediaItem.from_dict({"uid": "m2", "kind": "audio"})
        self.assertEqual(restored.kind, "image")

    def test_note_bundle_persists_embedded_media_assets(self) -> None:
        notebook = Notebook(title="Media Notebook")
        section = notebook.add_section(Section(title="Section 1"))
        page = notebook.add_page(Page(title="Page 1"), section_uid=section.uid)

        image_media = MediaItem(
            uid="img1",
            kind="image",
            source_path="/tmp/picture.png",
            asset_path="assets/img1.png",
            width=300.0,
            height=180.0,
            asset_bytes=b"PNGDATA",
        )
        pdf_media = MediaItem(
            uid="pdf1",
            kind="pdf",
            source_path="/tmp/file.pdf",
            asset_path="assets/pdf1.pdf",
            width=420.0,
            height=560.0,
            asset_bytes=b"PDFDATA",
        )
        page.media_items.extend([image_media, pdf_media])

        with tempfile.TemporaryDirectory() as tmp_dir:
            out_path = Path(tmp_dir) / "media.note"
            save_notebook(notebook, out_path)

            expected_image_sha = hashlib.sha256(b"PNGDATA").hexdigest()
            expected_pdf_sha = hashlib.sha256(b"PDFDATA").hexdigest()
            expected_image_path = f"assets/sha256/{expected_image_sha}.png"
            expected_pdf_path = f"assets/sha256/{expected_pdf_sha}.pdf"

            with zipfile.ZipFile(out_path, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("notebook.json", names)
                self.assertIn(expected_image_path, names)
                self.assertIn(expected_pdf_path, names)

            loaded = load_notebook(out_path)
            loaded_page = loaded.sections[0].pages[0]
            self.assertEqual(len(loaded_page.media_items), 2)

            loaded_map = {media.uid: media for media in loaded_page.media_items}
            self.assertEqual(loaded_map["img1"].kind, "image")
            self.assertEqual(loaded_map["img1"].asset_sha256, expected_image_sha)
            self.assertEqual(loaded_map["img1"].asset_path, expected_image_path)
            self.assertEqual(loaded_map["img1"].asset_bytes, b"PNGDATA")
            self.assertEqual(loaded_map["pdf1"].kind, "pdf")
            self.assertEqual(loaded_map["pdf1"].asset_sha256, expected_pdf_sha)
            self.assertEqual(loaded_map["pdf1"].asset_path, expected_pdf_path)
            self.assertEqual(loaded_map["pdf1"].asset_bytes, b"PDFDATA")

    def test_note_bundle_deduplicates_shared_payload_content(self) -> None:
        notebook = Notebook(title="Payload Dedup")
        section = notebook.add_section(Section(title="Section 1"))
        page = notebook.add_page(Page(title="Page 1"), section_uid=section.uid)

        page.media_items.extend(
            [
                MediaItem(
                    uid="img_a",
                    kind="image",
                    asset_path="assets/original-a.png",
                    asset_bytes=b"SAME_BYTES",
                ),
                MediaItem(
                    uid="img_b",
                    kind="image",
                    asset_path="assets/original-b.png",
                    asset_bytes=b"SAME_BYTES",
                ),
            ]
        )

        with tempfile.TemporaryDirectory() as tmp_dir:
            out_path = Path(tmp_dir) / "dedup.note"
            save_notebook(notebook, out_path)

            shared_sha = hashlib.sha256(b"SAME_BYTES").hexdigest()
            shared_asset_path = f"assets/sha256/{shared_sha}.png"

            with zipfile.ZipFile(out_path, "r") as zf:
                names = [name for name in zf.namelist() if name.startswith("assets/")]
                self.assertEqual(names, [shared_asset_path])
                self.assertEqual(zf.read(shared_asset_path), b"SAME_BYTES")

            loaded = load_notebook(out_path)
            loaded_page = loaded.sections[0].pages[0]
            self.assertEqual(len(loaded_page.media_items), 2)
            for media in loaded_page.media_items:
                self.assertEqual(media.asset_path, shared_asset_path)
                self.assertEqual(media.asset_sha256, shared_sha)
                self.assertEqual(media.asset_bytes, b"SAME_BYTES")

    def test_note_bundle_keeps_distinct_assets_for_same_payload_with_different_extensions(
        self,
    ) -> None:
        notebook = Notebook(title="Payload Dedup By Extension")
        section = notebook.add_section(Section(title="Section 1"))
        page = notebook.add_page(Page(title="Page 1"), section_uid=section.uid)

        shared_payload = b"SAME_BYTES"
        page.media_items.extend(
            [
                MediaItem(
                    uid="img_png",
                    kind="image",
                    asset_path="assets/original-image.png",
                    asset_bytes=shared_payload,
                ),
                MediaItem(
                    uid="doc_pdf",
                    kind="pdf",
                    asset_path="assets/original-doc.pdf",
                    asset_bytes=shared_payload,
                ),
            ]
        )

        with tempfile.TemporaryDirectory() as tmp_dir:
            out_path = Path(tmp_dir) / "dedup-by-ext.note"
            save_notebook(notebook, out_path)

            shared_sha = hashlib.sha256(shared_payload).hexdigest()
            png_asset_path = f"assets/sha256/{shared_sha}.png"
            pdf_asset_path = f"assets/sha256/{shared_sha}.pdf"

            with zipfile.ZipFile(out_path, "r") as zf:
                names = set(zf.namelist())
                self.assertIn(png_asset_path, names)
                self.assertIn(pdf_asset_path, names)
                self.assertEqual(zf.read(png_asset_path), shared_payload)
                self.assertEqual(zf.read(pdf_asset_path), shared_payload)

            loaded = load_notebook(out_path)
            loaded_page = loaded.sections[0].pages[0]
            loaded_map = {media.uid: media for media in loaded_page.media_items}
            self.assertEqual(loaded_map["img_png"].asset_path, png_asset_path)
            self.assertEqual(loaded_map["doc_pdf"].asset_path, pdf_asset_path)
            self.assertEqual(loaded_map["img_png"].asset_sha256, shared_sha)
            self.assertEqual(loaded_map["doc_pdf"].asset_sha256, shared_sha)

    def test_save_notebook_shared_source_path_media_persists_for_each_item(
        self,
    ) -> None:
        notebook = Notebook(title="Shared Source Path")
        section = notebook.add_section(Section(title="Section 1"))
        page = notebook.add_page(Page(title="Page 1"), section_uid=section.uid)

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_root = Path(tmp_dir)
            source_file = tmp_root / "shared.bin"
            source_file.write_bytes(b"SHARED_SOURCE")

            page.media_items.extend(
                [
                    MediaItem(
                        uid="img_1",
                        kind="image",
                        source_path=str(source_file),
                        asset_path="assets/original-1.bin",
                        asset_bytes=None,
                    ),
                    MediaItem(
                        uid="img_2",
                        kind="image",
                        source_path=str(source_file),
                        asset_path="assets/original-2.bin",
                        asset_bytes=None,
                    ),
                ]
            )

            out_path = tmp_root / "shared-source.note"
            save_notebook(notebook, out_path)

            expected_sha = hashlib.sha256(b"SHARED_SOURCE").hexdigest()
            expected_asset_path = f"assets/sha256/{expected_sha}.bin"

            with zipfile.ZipFile(out_path, "r") as zf:
                asset_names = [
                    name for name in zf.namelist() if name.startswith("assets/")
                ]
                self.assertEqual(asset_names, [expected_asset_path])
                self.assertEqual(zf.read(expected_asset_path), b"SHARED_SOURCE")

            loaded = load_notebook(out_path)
            loaded_page = loaded.sections[0].pages[0]
            self.assertEqual(len(loaded_page.media_items), 2)
            for media in loaded_page.media_items:
                self.assertEqual(media.asset_path, expected_asset_path)
                self.assertEqual(media.asset_sha256, expected_sha)
                self.assertEqual(media.asset_bytes, b"SHARED_SOURCE")

    def test_note_bundle_persists_zero_byte_media_and_backfills_sha(self) -> None:
        notebook = Notebook(title="Zero Bytes")
        section = notebook.add_section(Section(title="Section 1"))
        page = notebook.add_page(Page(title="Page 1"), section_uid=section.uid)

        media = MediaItem(
            uid="img_zero",
            kind="image",
            asset_path="assets/zero.png",
            asset_bytes=b"",
        )
        page.media_items.append(media)

        with tempfile.TemporaryDirectory() as tmp_dir:
            out_path = Path(tmp_dir) / "zero.note"
            save_notebook(notebook, out_path)

            expected_sha = hashlib.sha256(b"").hexdigest()
            expected_asset_path = f"assets/sha256/{expected_sha}.png"

            with zipfile.ZipFile(out_path, "r") as zf:
                self.assertIn(expected_asset_path, zf.namelist())
                self.assertEqual(zf.read(expected_asset_path), b"")

            loaded = load_notebook(out_path)

        loaded_page = loaded.sections[0].pages[0]
        self.assertEqual(len(loaded_page.media_items), 1)
        loaded_media = loaded_page.media_items[0]
        self.assertEqual(loaded_media.asset_path, expected_asset_path)
        self.assertEqual(loaded_media.asset_bytes, b"")
        self.assertEqual(loaded_media.asset_sha256, expected_sha)

    def test_save_notebook_uses_source_path_when_asset_bytes_missing(self) -> None:
        notebook = Notebook(title="Source Fallback")
        section = notebook.add_section(Section(title="Section 1"))
        page = notebook.add_page(Page(title="Page 1"), section_uid=section.uid)

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_root = Path(tmp_dir)
            source_file = tmp_root / "payload.bin"
            source_file.write_bytes(b"FROM_SOURCE")

            media = MediaItem(
                uid="img_source",
                kind="image",
                source_path=str(source_file),
                asset_path="assets/original.bin",
                asset_bytes=None,
            )
            page.media_items.append(media)

            out_path = tmp_root / "source.note"
            save_notebook(notebook, out_path)

            expected_sha = hashlib.sha256(b"FROM_SOURCE").hexdigest()
            expected_asset_path = f"assets/sha256/{expected_sha}.bin"

            with zipfile.ZipFile(out_path, "r") as zf:
                self.assertIn(expected_asset_path, zf.namelist())
                self.assertEqual(zf.read(expected_asset_path), b"FROM_SOURCE")

            self.assertEqual(media.asset_sha256, expected_sha)
            self.assertEqual(media.asset_path, expected_asset_path)

    def test_load_notebook_backfills_sha_and_resolves_relative_source_path(
        self,
    ) -> None:
        notebook = Notebook(
            uid="nb1", title="Legacy", sections=[Section(uid="s1", title="S")]
        )
        page = Page(uid="p1", title="P")
        page.media_items.append(
            MediaItem(
                uid="m1",
                kind="image",
                source_path="relative/image.png",
                asset_path="assets/sha256/payload.png",
                asset_sha256=None,
            )
        )
        notebook.sections[0].pages.append(page)

        with tempfile.TemporaryDirectory() as tmp_dir:
            out_path = Path(tmp_dir) / "legacy.note"
            payload = b"PAYLOAD"
            manifest = notebook.to_dict()
            with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("notebook.json", json.dumps(manifest).encode("utf-8"))
                zf.writestr("assets/sha256/payload.png", payload)

            loaded = load_notebook(out_path)

        loaded_media = loaded.sections[0].pages[0].media_items[0]
        self.assertEqual(loaded_media.asset_bytes, b"PAYLOAD")
        self.assertEqual(loaded_media.asset_sha256, hashlib.sha256(payload).hexdigest())
        self.assertEqual(
            loaded_media.source_path,
            str((out_path.parent / "relative" / "image.png").resolve()),
        )


if __name__ == "__main__":
    unittest.main()
