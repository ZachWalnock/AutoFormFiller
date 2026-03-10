from __future__ import annotations

import json
import unittest
from pathlib import Path

from backend.app.services.parser import generate_parser_artifacts


ROOT = Path(__file__).resolve().parents[2]
PARSER_OUTPUT_DIR = ROOT / "permit" / "parser-output"


class ParserArtifactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        generate_parser_artifacts()

    def test_schema_contains_expected_sections(self) -> None:
        schema = json.loads((PARSER_OUTPUT_DIR / "form.schema.json").read_text(encoding="utf-8"))
        sections = {field["section"] for field in schema["fields"]}
        self.assertEqual(sections, {"A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L", "M"})

    def test_every_field_has_overlay(self) -> None:
        schema = json.loads((PARSER_OUTPUT_DIR / "form.schema.json").read_text(encoding="utf-8"))
        overlays = json.loads((PARSER_OUTPUT_DIR / "form.overlay.json").read_text(encoding="utf-8"))

        for field in schema["fields"]:
            self.assertIn(field["key"], overlays["overlays"])
            self.assertGreaterEqual(len(overlays["overlays"][field["key"]]), 1)

    def test_instruction_pages_are_excluded(self) -> None:
        report = json.loads((PARSER_OUTPUT_DIR / "parser_report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["page_count"], 5)

    def test_preview_pdf_exists(self) -> None:
        self.assertTrue((PARSER_OUTPUT_DIR / "form.preview.pdf").exists())


if __name__ == "__main__":
    unittest.main()
