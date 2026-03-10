from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from pypdf import PdfReader, PdfWriter

from backend.app.services.pdf_utils import merge_pdfs, split_pdf_to_pages


ROOT = Path(__file__).resolve().parents[2]
PDF_FIXTURE = ROOT / "permit" / "parser-output" / "form.preview.pdf"


class PdfUtilsTests(unittest.TestCase):
    def test_split_pdf_to_pages_preserves_single_page_pdf(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            temp_root = Path(tempdir)
            source = temp_root / "single-page.pdf"
            reader = PdfReader(str(PDF_FIXTURE))
            writer = PdfWriter()
            writer.add_page(reader.pages[0])
            with source.open("wb") as handle:
                writer.write(handle)

            pages = split_pdf_to_pages(source, temp_root / "split")

            self.assertEqual(len(pages), 1)
            self.assertEqual(pages[0].page_number, 1)
            self.assertEqual(len(PdfReader(str(pages[0].path)).pages), 1)

    def test_split_pdf_to_pages_preserves_page_order(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            pages = split_pdf_to_pages(PDF_FIXTURE, Path(tempdir) / "split")

            self.assertEqual(len(pages), 5)
            self.assertEqual([page.page_number for page in pages], [1, 2, 3, 4, 5])
            self.assertEqual([page.path.name for page in pages], [f"page-{index:03d}.pdf" for index in range(1, 6)])
            self.assertTrue(all(len(PdfReader(str(page.path)).pages) == 1 for page in pages))

    def test_merge_pdfs_restores_page_count_and_order(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            temp_root = Path(tempdir)
            pages = split_pdf_to_pages(PDF_FIXTURE, temp_root / "split")

            merged_path = merge_pdfs([page.path for page in pages], temp_root / "merged" / "roundtrip.pdf")

            merged_reader = PdfReader(str(merged_path))
            fixture_reader = PdfReader(str(PDF_FIXTURE))
            self.assertEqual(len(merged_reader.pages), len(fixture_reader.pages))
            self.assertEqual(
                [float(page.mediabox.height) for page in merged_reader.pages],
                [float(page.mediabox.height) for page in fixture_reader.pages],
            )


if __name__ == "__main__":
    unittest.main()
