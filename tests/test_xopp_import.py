"""Tests for Xournal++ importer."""

from __future__ import annotations

import base64
import gzip
import tempfile
import unittest
from pathlib import Path

from src.io import xopp_import
from src.io.xopp_import import load_xopp_notebook
from src.model.page import BackgroundStyle


class XoppImportTests(unittest.TestCase):
    def test_import_plain_xopp_with_background_stroke_text_and_image(self) -> None:
        image_payload = base64.b64encode(b"IMG_BYTES").decode("ascii")
        xml = f"""<?xml version=\"1.0\" encoding=\"UTF-8\"?>
<xournal>
  <page width=\"612\" height=\"792\">
    <background type=\"graph\"/>
    <layer>
      <stroke color=\"blue\" width=\"2 2\">0 0 72 72</stroke>
      <text x=\"10\" y=\"20\">Hello &amp; Goodbye</text>
      <image left=\"10\" top=\"15\" right=\"30\" bottom=\"45\">{image_payload}</image>
    </layer>
  </page>
</xournal>
"""

        with tempfile.TemporaryDirectory() as tmp_dir:
            xopp_path = Path(tmp_dir) / "sample.xopp"
            xopp_path.write_text(xml, encoding="utf-8")

            notebook = load_xopp_notebook(xopp_path)

        self.assertEqual(len(notebook.sections), 1)
        self.assertEqual(len(notebook.sections[0].pages), 1)

        page = notebook.sections[0].pages[0]
        self.assertEqual(page.background, BackgroundStyle.GRID)
        self.assertEqual(len(page.strokes), 1)
        self.assertEqual(page.strokes[0].color, "#0000ff")
        self.assertAlmostEqual(
            page.strokes[0].base_width, 2.0 * (96.0 / 72.0), places=6
        )
        self.assertEqual(len(page.strokes[0].points), 2)
        self.assertAlmostEqual(page.strokes[0].points[1].x, 96.0, places=6)
        self.assertAlmostEqual(page.strokes[0].points[1].y, 96.0, places=6)

        self.assertEqual(len(page.text_boxes), 1)
        self.assertIn("Hello &amp; Goodbye", page.text_boxes[0].html)
        self.assertEqual(len(page.media_items), 1)
        self.assertEqual(page.media_items[0].kind, "image")
        self.assertEqual(page.media_items[0].asset_bytes, b"IMG_BYTES")

    def test_import_gzip_xopp_with_pdf_background(self) -> None:
        xml = """<?xml version=\"1.0\" encoding=\"UTF-8\"?>
<xournal>
  <page width=\"300\" height=\"200\">
    <background type=\"pdf\" filename=\"source.pdf\" pageno=\"3\"/>
    <layer>
      <stroke color=\"#f00\" width=\"1\">0 0 10 10</stroke>
    </layer>
  </page>
</xournal>
"""

        with tempfile.TemporaryDirectory() as tmp_dir:
            xopp_path = Path(tmp_dir) / "sample_gzip.xopp"
            pdf_path = Path(tmp_dir) / "source.pdf"
            pdf_path.write_bytes(b"%PDF-1.4 test")
            xopp_path.write_bytes(gzip.compress(xml.encode("utf-8")))

            notebook = load_xopp_notebook(xopp_path)

        page = notebook.sections[0].pages[0]
        self.assertEqual(page.background, BackgroundStyle.BLANK)
        self.assertEqual(len(page.media_items), 1)

        media = page.media_items[0]
        self.assertEqual(media.kind, "pdf")
        self.assertEqual(media.page_index, 3)
        self.assertEqual(media.asset_bytes, b"%PDF-1.4 test")
        self.assertEqual(Path(media.source_path or "").name, "source.pdf")

    def test_import_pdf_background_path_traversal_does_not_ingest_bytes(self) -> None:
        xml = """<?xml version=\"1.0\" encoding=\"UTF-8\"?>
<xournal>
  <page width=\"300\" height=\"200\">
    <background type=\"pdf\" filename=\"../outside.pdf\" pageno=\"0\"/>
    <layer/>
  </page>
</xournal>
"""

        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            notebook_dir = root / "notebook"
            notebook_dir.mkdir()
            xopp_path = notebook_dir / "sample.xopp"
            xopp_path.write_text(xml, encoding="utf-8")
            (root / "outside.pdf").write_bytes(b"%PDF-1.4 outside")

            notebook = load_xopp_notebook(xopp_path)

        page = notebook.sections[0].pages[0]
        self.assertEqual(len(page.media_items), 1)
        media = page.media_items[0]
        self.assertEqual(media.kind, "pdf")
        self.assertEqual(media.source_path, "../outside.pdf")
        self.assertIsNone(media.asset_bytes)

    def test_import_rejects_oversized_plain_xml(self) -> None:
        oversized = xopp_import.MAX_XML_INPUT_BYTES + 1
        payload = b" " * max(1, oversized - len(b"<xournal/>"))
        xml_bytes = b"<xournal/>" + payload

        with tempfile.TemporaryDirectory() as tmp_dir:
            xopp_path = Path(tmp_dir) / "oversized.xopp"
            xopp_path.write_bytes(xml_bytes)

            with self.assertRaises(ValueError):
                load_xopp_notebook(xopp_path)


if __name__ == "__main__":
    unittest.main()
