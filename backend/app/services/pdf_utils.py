from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader, PdfWriter


@dataclass(frozen=True)
class SplitPdfPageArtifact:
    page_number: int
    path: Path


def split_pdf_to_pages(source: Path, destination_dir: Path) -> list[SplitPdfPageArtifact]:
    destination_dir.mkdir(parents=True, exist_ok=True)
    reader = PdfReader(str(source))
    artifacts: list[SplitPdfPageArtifact] = []

    for page_number, page in enumerate(reader.pages, start=1):
        writer = PdfWriter()
        writer.add_page(page)
        destination = destination_dir / f"page-{page_number:03d}.pdf"
        with destination.open("wb") as handle:
            writer.write(handle)
        artifacts.append(SplitPdfPageArtifact(page_number=page_number, path=destination))

    return artifacts


def merge_pdfs(sources: list[Path], destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    writer = PdfWriter()

    for source in sources:
        reader = PdfReader(str(source))
        for page in reader.pages:
            writer.add_page(page)

    with destination.open("wb") as handle:
        writer.write(handle)
    return destination
