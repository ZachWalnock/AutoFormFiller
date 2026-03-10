from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas


ROOT = Path(__file__).resolve().parents[3]
PERMIT_DIR = ROOT / "permit"
NORMALIZED_DIR = PERMIT_DIR / "normalized"
PARSER_OUTPUT_DIR = PERMIT_DIR / "parser-output"
MOCK_DIR = ROOT / "data" / "mock"


@dataclass
class ParserArtifacts:
    schema_path: Path
    overlay_path: Path
    report_path: Path
    preview_pdf_path: Path


def _run_textutil_conversion(source: Path, fmt: str, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["textutil", "-convert", fmt, "-output", str(output), str(source)],
        check=True,
        cwd=ROOT
    )


def _run_textutil_stdout(source: Path, fmt: str) -> str:
    return subprocess.check_output(
        ["textutil", "-convert", fmt, "-stdout", str(source)],
        cwd=ROOT,
        text=True
    )


def normalize_template(source: Path | None = None) -> dict[str, Path]:
    source = source or PERMIT_DIR / "form.doc"
    NORMALIZED_DIR.mkdir(parents=True, exist_ok=True)

    txt_path = NORMALIZED_DIR / "form.txt"
    html_path = NORMALIZED_DIR / "form.html"
    docx_path = NORMALIZED_DIR / "form.docx"

    txt_path.write_text(_run_textutil_stdout(source, "txt"), encoding="utf-8")
    html_path.write_text(_run_textutil_stdout(source, "html"), encoding="utf-8")
    _run_textutil_conversion(source, "docx", docx_path)

    return {
      "txt": txt_path,
      "html": html_path,
      "docx": docx_path
    }


def _split_fillable_pages(text: str) -> list[str]:
    pages = []
    for page in text.split("\f"):
        if "INSTRUCTIONS FOR GIS" in page:
            break
        stripped = page.strip()
        if stripped:
            pages.append(stripped)
    return pages


def _candidate_lines(pages: list[str]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    field_pattern = re.compile(r"_+")
    checkbox_pattern = re.compile(r"_{2,}\s*[A-Za-z]")

    for page_number, page in enumerate(pages, start=1):
        for line_number, line in enumerate(page.splitlines(), start=1):
            normalized = line.strip()
            if not normalized:
                continue

            is_candidate = bool(field_pattern.search(normalized)) or "___" in normalized
            if not is_candidate:
                continue

            candidate_type = "inline_blank"
            if checkbox_pattern.search(normalized):
                candidate_type = "checkbox_group"

            if any(token in normalized for token in ("Process", "Products", "SIC")) and page_number == 3:
                candidate_type = "table_header"

            candidates.append(
                {
                    "page": page_number,
                    "line": line_number,
                    "text": normalized,
                    "candidate_type": candidate_type,
                }
            )

    return candidates


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _schema_keys(schema: dict[str, Any]) -> set[str]:
    return {field["key"] for field in schema["fields"]}


def _build_report(candidates: list[dict[str, Any]], schema: dict[str, Any], overlays: dict[str, Any]) -> dict[str, Any]:
    overlay_count = sum(len(items) for items in overlays["overlays"].values())
    unmatched_lines = []

    for candidate in candidates:
        text = candidate["text"]
        if "Permit number(s)" in text:
            continue
        if "___YES" in text or "___ YES" in text or "___Initial" in text:
            continue
        if "Telephone (" in text or "Facility name" in text or "Emission unit(s)" in text:
            continue
        if "NOx" in text or "City " in text or "Name " in text:
            continue
        if "General permit identifier" in text:
            continue
        unmatched_lines.append(candidate)

    return {
        "source_template": str(PERMIT_DIR / "form.doc"),
        "approved_schema_source": str(MOCK_DIR / "form.schema.json"),
        "approved_overlay_source": str(MOCK_DIR / "form.overlay.json"),
        "page_count": 5,
        "schema_field_count": len(_schema_keys(schema)),
        "overlay_field_count": len(overlays["overlays"]),
        "overlay_box_count": overlay_count,
        "candidate_line_count": len(candidates),
        "unmatched_candidate_count": len(unmatched_lines),
        "unmatched_candidates": unmatched_lines,
        "notes": [
            "Instruction pages are excluded after 'INSTRUCTIONS FOLLOW'.",
            "Repeated table sections are represented as row schemas rather than individual underscore runs.",
            "The approved schema is GIS-specific and acts as the runtime contract for the first milestone."
        ]
    }


def _draw_wrapped_text(pdf: canvas.Canvas, text: str, x: float, y: float, width: float, leading: float = 11) -> None:
    words = text.split()
    line = ""
    cursor_y = y

    for word in words:
        test = f"{line} {word}".strip()
        if pdf.stringWidth(test, "Helvetica", 9) <= width:
            line = test
        else:
            pdf.drawString(x, cursor_y, line)
            cursor_y -= leading
            line = word

    if line:
      pdf.drawString(x, cursor_y, line)


def _build_preview_pdf(preview_path: Path, schema: dict[str, Any], overlays: dict[str, Any]) -> None:
    preview_path.parent.mkdir(parents=True, exist_ok=True)
    pdf = canvas.Canvas(str(preview_path), pagesize=letter)
    page_width, page_height = letter

    grouped_fields: dict[int, list[dict[str, Any]]] = {}
    for field in schema["fields"]:
        grouped_fields.setdefault(field["page"], []).append(field)

    overlay_lookup = overlays["overlays"]

    for page_number in range(1, 6):
        pdf.setFillColor(HexColor("#fdfbf7"))
        pdf.rect(0, 0, page_width, page_height, fill=1, stroke=0)
        pdf.setStrokeColor(HexColor("#252c37"))
        pdf.setFillColor(HexColor("#1b2432"))
        pdf.setLineWidth(1)
        pdf.roundRect(40, 36, page_width - 80, page_height - 72, 18, stroke=1, fill=0)
        pdf.setFont("Helvetica-Bold", 14)
        pdf.drawString(56, page_height - 54, f"EPA GIS parser preview - page {page_number}")
        pdf.setFont("Helvetica", 9)
        pdf.setFillColor(HexColor("#667188"))
        pdf.drawString(56, page_height - 72, "Normalized template preview for overlay approval")

        current_y = page_height - 110
        for field in grouped_fields.get(page_number, []):
            pdf.setFillColor(HexColor("#1b2432"))
            pdf.setFont("Helvetica-Bold", 10)
            pdf.drawString(58, current_y, f"{field['section']}. {field['label']}")
            pdf.setFont("Helvetica", 9)
            pdf.setFillColor(HexColor("#667188"))
            _draw_wrapped_text(
                pdf,
                f"{field['key']} • {field['type']} • render={field['renderMode']}",
                58,
                current_y - 14,
                page_width - 180
            )

            for overlay in overlay_lookup.get(field["key"], []):
                if overlay["page"] != page_number:
                    continue
                box_x = 420
                box_y = current_y - 10
                box_width = 130
                box_height = 18
                pdf.setFillColor(HexColor("#dce7ff"))
                pdf.roundRect(box_x, box_y, box_width, box_height, 8, fill=1, stroke=0)
                pdf.setFillColor(HexColor("#2353d4"))
                pdf.setFont("Helvetica", 8)
                pdf.drawString(
                    box_x + 8,
                    box_y + 6,
                    f"x={overlay['x']} y={overlay['y']} w={overlay['width']} h={overlay['height']}"
                )
                current_y -= 6

            current_y -= 40
            if current_y < 110:
                break

        pdf.setFillColor(HexColor("#667188"))
        pdf.setFont("Helvetica", 8)
        pdf.drawRightString(page_width - 56, 24, f"Page {page_number} of 5")
        pdf.showPage()

    pdf.save()


def generate_parser_artifacts() -> ParserArtifacts:
    normalized = normalize_template()
    fillable_pages = _split_fillable_pages(normalized["txt"].read_text(encoding="utf-8"))
    candidates = _candidate_lines(fillable_pages)

    schema = _load_json(MOCK_DIR / "form.schema.json")
    overlays = _load_json(MOCK_DIR / "form.overlay.json")
    report = _build_report(candidates, schema, overlays)

    PARSER_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    schema_path = PARSER_OUTPUT_DIR / "form.schema.json"
    overlay_path = PARSER_OUTPUT_DIR / "form.overlay.json"
    report_path = PARSER_OUTPUT_DIR / "parser_report.json"
    preview_path = PARSER_OUTPUT_DIR / "form.preview.pdf"

    schema_path.write_text(json.dumps(schema, indent=2), encoding="utf-8")
    overlay_path.write_text(json.dumps(overlays, indent=2), encoding="utf-8")
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    _build_preview_pdf(preview_path, schema, overlays)

    return ParserArtifacts(
        schema_path=schema_path,
        overlay_path=overlay_path,
        report_path=report_path,
        preview_pdf_path=preview_path,
    )
