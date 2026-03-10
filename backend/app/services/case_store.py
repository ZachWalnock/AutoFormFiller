from __future__ import annotations

import asyncio
import copy
import json
import logging
import secrets
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from time import perf_counter
from typing import Any

from fastapi import UploadFile

from backend.app.services.extend_service import ExtendEditArtifact, ExtendService
from backend.app.services.hybrid_search import HybridSearchService, OpenAIEmbeddingClient
from backend.app.services.instruction_service import (
    FormSchemaService,
    InstructionGenerationResult,
    InstructionService,
    OpenAIFormSchemaService,
    OpenAIInstructionService,
)
from backend.app.services.pdf_utils import SplitPdfPageArtifact, merge_pdfs, split_pdf_to_pages


ROOT = Path(__file__).resolve().parents[3]
EXPERIMENTS_DIR = ROOT / "experiments"
MOCK_DIR = ROOT / "data" / "mock"
PERMIT_DIR = ROOT / "permit"
SUPPORTING_DOCS_DIR = ROOT / "supporting_docs"
NORMALIZED_FORM_PATH = ROOT / "permit" / "normalized" / "form.review (1).pdf"
NORMALIZED_SUPPORT_DOC = ROOT / "permit" / "input" / "01_facility_registration_packet.docx"
PARSER_OUTPUT_DIR = ROOT / "permit" / "parser-output"
DEFAULT_INTAKE_ID = "default-intake"
LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)


@dataclass(frozen=True)
class PreparedCaseRun:
    run_id: str
    run_dir: Path
    form_path: Path
    supporting_dir: Path
    supporting_names: list[str]


@dataclass(frozen=True)
class PageProcessingResult:
    page_number: int
    source_path: Path
    schema_fields: list[dict[str, Any]]
    retrieval_payload: list[dict[str, Any]]
    fields_payload: dict[str, Any]
    edit_instructions: str
    index_summary: dict[str, Any]
    duration_seconds: float


@dataclass(frozen=True)
class PdfPageRenderPlan:
    page_number: int
    source_path: Path
    edit_instructions: str
    field_count: int


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _run_id() -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    return f"run-{stamp}-{secrets.token_hex(3)}"


def _display_name_from_path(path: Path) -> str:
    return path.stem.replace("_", " ").replace("-", " ").strip().title()


def _load_mock_case() -> dict[str, Any]:
    return _read_json(MOCK_DIR / "case.json")


def _load_mock_fields() -> dict[str, Any]:
    return _read_json(MOCK_DIR / "fields.json")


def _load_mock_schema() -> dict[str, Any]:
    return _read_json(MOCK_DIR / "form.schema.json")


def _load_mock_preview() -> dict[str, Any]:
    return _read_json(MOCK_DIR / "document-preview.json")


def _reviewed_field_count(fields_payload: dict[str, Any]) -> int:
    return sum(field["status"] != "proposed" for field in fields_payload["fields"])


def _fallback_bundle_from_manifest(case_id: str, manifest: dict[str, Any] | None, vendor_metadata: dict[str, Any]) -> dict[str, Any]:
    case = copy.deepcopy(_load_mock_case())
    case["id"] = case_id
    if manifest:
        case["title"] = manifest.get("title", case["title"])
        case["permitForm"] = manifest.get("formFile", case["permitForm"])
        case["status"] = manifest.get("status", case["status"])
        case["updatedAt"] = manifest.get("createdAt", case["updatedAt"])

    fields = _load_mock_fields()
    case["totalFields"] = len(fields["fields"])
    case["reviewedFields"] = _reviewed_field_count(fields)

    experiment = manifest or {
        "id": case_id,
        "title": case["title"],
        "createdAt": case["updatedAt"],
        "formFile": case["permitForm"],
        "supportingFiles": 0,
        "status": case["status"],
    }

    return {
        "experiment": experiment,
        "case": case,
        "fields": fields,
        "facilityClusters": _read_json(MOCK_DIR / "facility-clusters.json"),
        "documentPreview": _load_mock_preview(),
        "schema": _load_mock_schema(),
        "previewPdfUrl": _preview_pdf_url(case_id),
        "previewVersion": int(vendor_metadata.get("previewVersion", 0)),
        "previewStatus": vendor_metadata.get("previewStatus", "ready"),
        "reductoFileIds": vendor_metadata.get("fileIds", {}),
        "reductoFieldDetectionMetadata": vendor_metadata.get("fieldDetectionMetadata", []),
    }


def _empty_index_summary(source_dir: Path, semantic_enabled: bool) -> dict[str, Any]:
    return {
        "sourceDir": str(source_dir),
        "documentCount": 0,
        "chunkCount": 0,
        "semanticEnabled": semantic_enabled,
        "embeddingModel": "text-embedding-3-small" if semantic_enabled else None,
        "documentsUsed": [],
        "mode": "hybrid" if semantic_enabled else "lexical",
    }


def _citation_from_result(field_key: str, index: int, result: Any) -> dict[str, Any]:
    return {
        "id": f"{field_key}-source-{index + 1}",
        "documentName": result.document_name,
        "section": result.section,
        "excerpt": result.excerpt,
    }


def _field_identifier(field: dict[str, Any]) -> str:
    key = str(field.get("key") or "").strip()
    if key:
        return key
    return str(field.get("label") or "").lower().replace(" ", "_")


def _build_retrieval_payload(
    schema_payload: dict[str, Any],
    supporting_dir: Path,
    use_semantic: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    embedder = None
    if use_semantic:
        try:
            embedder = OpenAIEmbeddingClient()
        except RuntimeError:
            embedder = None

    service = HybridSearchService(corpus_dir=supporting_dir, embedder=embedder)
    mode = "hybrid" if service.semantic_enabled else "lexical"
    service.warm_index(precompute_embeddings=service.semantic_enabled)
    used_documents: list[str] = []
    retrieval_payload: list[dict[str, Any]] = []

    for field in schema_payload["fields"]:
        options = field.get("options") or []
        query = field["label"]
        field_key = _field_identifier(field)
        if options:
            query = f"{field['label']} options: {' | '.join(options)}"
        results = service.search(query, limit=3, mode=mode)
        evidence = []
        for index, result in enumerate(results):
            citation = _citation_from_result(field_key, index, result)
            evidence.append(
                {
                    "citation_id": citation["id"],
                    "document_name": citation["documentName"],
                    "section": citation["section"],
                    "excerpt": citation["excerpt"][:420],
                }
            )
            if result.document_name not in used_documents:
                used_documents.append(result.document_name)
        retrieval_payload.append(
            {
                "field_key": field_key,
                "description": field["label"],
                "type": field["type"],
                "options": options,
                "evidence": evidence,
            }
        )

    return retrieval_payload, {
        "mode": mode,
        **service.index_summary(),
        "documentsUsed": used_documents,
    }


def _build_fields_payload(
    schema_payload: dict[str, Any],
    retrieval_payload: list[dict[str, Any]],
    generation_result: InstructionGenerationResult,
) -> dict[str, Any]:
    extraction_lookup = {field.field_key: field for field in generation_result.fields}
    evidence_lookup = {field["field_key"]: field["evidence"] for field in retrieval_payload}
    fields: list[dict[str, Any]] = []

    for field in schema_payload["fields"]:
        field_key = _field_identifier(field)
        extraction = extraction_lookup.get(field_key)
        evidence = evidence_lookup.get(field_key, [])
        selected_ids = set(extraction.source_ids if extraction else [])
        citations = [
            {
                "id": item["citation_id"],
                "documentName": item["document_name"],
                "section": item["section"],
                "excerpt": item["excerpt"],
            }
            for item in evidence
            if item["citation_id"] in selected_ids or not selected_ids
        ]
        if not citations and evidence:
            citations = [
                {
                    "id": item["citation_id"],
                    "documentName": item["document_name"],
                    "section": item["section"],
                    "excerpt": item["excerpt"],
                }
                for item in evidence[:1]
            ]
        value = extraction.value if extraction is not None else ""
        confidence = extraction.confidence if extraction is not None else 0.0
        reasoning_summary = (
            extraction.reasoning_summary if extraction is not None else "No value was generated for this field."
        )
        fields.append(
            {
                "fieldKey": field_key,
                "value": value,
                "normalizedValue": value,
                "confidence": confidence,
                "status": "accepted" if value else "proposed",
                "citations": citations,
                "conflicts": [],
                "reasoningSummary": reasoning_summary,
                "parts": [],
            }
        )

    return {"fields": fields}


def _build_case_payload(run_id: str, form_filename: str, schema_payload: dict[str, Any], fields_payload: dict[str, Any]) -> dict[str, Any]:
    case = copy.deepcopy(_load_mock_case())
    label_lookup = {_field_identifier(field): field["label"].lower() for field in schema_payload["fields"]}
    facility_name = form_filename
    for field in fields_payload["fields"]:
        if "facility name" in label_lookup.get(field["fieldKey"], "") and isinstance(field["value"], str) and field["value"]:
            facility_name = field["value"]
            break

    case["id"] = run_id
    case["status"] = "review"
    case["title"] = f"{facility_name} GIS Application"
    case["permitForm"] = form_filename
    case["updatedAt"] = _now_iso()
    case["totalFields"] = len(fields_payload["fields"])
    case["reviewedFields"] = _reviewed_field_count(fields_payload)
    return case


def _build_facility_clusters(case_payload: dict[str, Any], supporting_names: list[str]) -> dict[str, Any]:
    return {
        "clusters": [
            {
                "id": "cluster-uploaded",
                "label": case_payload["title"],
                "score": 1.0,
                "documents": supporting_names,
                "summary": "Primary facility inferred from the supporting documents.",
                "selected": True,
            }
        ]
    }


def _preview_pdf_path(run_dir: Path) -> Path:
    return run_dir / "render" / "form.review.pdf"


def _source_pages_dir(run_dir: Path) -> Path:
    return run_dir / "render" / "source-pages"


def _edited_pages_dir(run_dir: Path) -> Path:
    return run_dir / "render" / "edited-pages"


def _preview_pdf_url(case_id: str) -> str:
    return f"/cases/{case_id}/preview-pdf"


def _vendor_metadata_path(run_dir: Path) -> Path:
    return run_dir / "vendor.json"


def _load_vendor_metadata(run_dir: Path) -> dict[str, Any]:
    vendor_path = _vendor_metadata_path(run_dir)
    if vendor_path.exists():
        return _read_json(vendor_path)
    legacy_path = run_dir / "reducto.json"
    if legacy_path.exists():
        return _read_json(legacy_path)
    return {}


def _normalize_loaded_schema(schema_payload: dict[str, Any]) -> dict[str, Any]:
    normalized_fields: list[dict[str, Any]] = []
    for field in schema_payload.get("fields", []):
        normalized = copy.deepcopy(field)
        normalized["key"] = _field_identifier(normalized)
        if str(normalized.get("type") or "").strip().lower() == "yes_no_checkbox_group":
            normalized["type"] = "enum_checkbox_group"
        normalized_fields.append(normalized)
    return {"fields": normalized_fields}


def _fields_to_instruction_text(schema_payload: dict[str, Any], fields_payload: dict[str, Any]) -> str:
    metadata = {_field_identifier(field): field for field in schema_payload["fields"]}
    lines: list[str] = []
    for field in fields_payload["fields"]:
        value = str(field.get("value", "") or "").strip()
        if not value:
            continue
        field_meta = metadata.get(field["fieldKey"], {})
        label = field_meta.get("label", field["fieldKey"])
        field_type = field_meta.get("type", "text")
        options = field_meta.get("options") or []
        if field_type == "multi_select_checkbox_group":
            selected = [item.strip() for item in value.split("|") if item.strip()]
            if not selected:
                continue
            unselected = [option for option in options if option not in selected]
            selected_text = ", ".join(f'"{item}"' for item in selected)
            lines.append(f'In "{label}", check: {selected_text}.')
            if unselected:
                unselected_text = ", ".join(f'"{item}"' for item in unselected)
                lines.append(f'In "{label}", leave unchecked: {unselected_text}.')
            continue
        if "checkbox" in field_type:
            lines.append(f'For "{label}", check only "{value}". Leave all other options unchecked.')
            continue
        lines.append(f'Fill "{label}" with "{value}".')
    return "\n".join(lines) or "Leave the PDF unchanged."


def _default_instruction_text() -> str:
    return "Leave the PDF unchanged because no supported values were found."


def _is_empty_schema_error(exc: Exception) -> bool:
    message = str(exc).upper()
    return "EMPTY_SCHEMA" in message or "EMTY_SCHEMA" in message


def _instruction_is_noop(value: str) -> bool:
    normalized = value.strip()
    return normalized in {_default_instruction_text(), "Leave the PDF unchanged.", ""}


def _namespace_page_schema(schema_payload: dict[str, Any], page_number: int) -> dict[str, Any]:
    namespaced_fields: list[dict[str, Any]] = []
    for field in schema_payload.get("fields", []):
        namespaced = copy.deepcopy(field)
        namespaced["key"] = f"page-{page_number}-{_field_identifier(namespaced)}"
        namespaced["page"] = page_number
        section = str(namespaced.get("section") or "").strip()
        if not section or section.lower().startswith("page "):
            namespaced["section"] = f"Page {page_number}"
        namespaced_fields.append(namespaced)
    return {"fields": namespaced_fields}


def _merge_page_results(
    page_results: list[PageProcessingResult],
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]], dict[str, Any], str, list[dict[str, Any]]]:
    sorted_results = sorted(page_results, key=lambda item: item.page_number)
    schema_fields: list[dict[str, Any]] = []
    merged_fields: list[dict[str, Any]] = []
    retrieval_payload: list[dict[str, Any]] = []
    instructions: list[str] = []
    documents_used: list[str] = []
    page_processing_metadata: list[dict[str, Any]] = []
    base_index_summary = copy.deepcopy(sorted_results[0].index_summary) if sorted_results else {}

    for result in sorted_results:
        schema_fields.extend(result.schema_fields)
        merged_fields.extend(result.fields_payload["fields"])
        retrieval_payload.extend(result.retrieval_payload)
        instruction = result.edit_instructions.strip()
        if not _instruction_is_noop(instruction):
            instructions.append(instruction)
        for document_name in result.index_summary.get("documentsUsed", []):
            if document_name not in documents_used:
                documents_used.append(document_name)
        page_processing_metadata.append(
            {
                "pageNumber": result.page_number,
                "sourcePath": str(result.source_path),
                "fieldCount": len(result.schema_fields),
                "retrievalFieldCount": len(result.retrieval_payload),
                "schemaFields": copy.deepcopy(result.schema_fields),
                "editInstructions": result.edit_instructions,
                "instructionChars": len(result.edit_instructions),
                "durationSeconds": round(result.duration_seconds, 3),
            }
        )

    base_index_summary["documentsUsed"] = documents_used
    base_index_summary["pageTasks"] = len(sorted_results)
    base_index_summary["pageNumbers"] = [result.page_number for result in sorted_results]
    return (
        {"fields": schema_fields},
        {"fields": merged_fields},
        retrieval_payload,
        base_index_summary,
        "\n\n".join(instructions) or "Leave the PDF unchanged.",
        page_processing_metadata,
    )


def _build_pdf_review_page_plans(
    schema_payload: dict[str, Any],
    fields_payload: dict[str, Any],
    page_artifacts: list[SplitPdfPageArtifact],
) -> list[PdfPageRenderPlan]:
    schema_fields_by_page: dict[int, list[dict[str, Any]]] = {}
    for field in schema_payload.get("fields", []):
        try:
            page_number = max(1, int(field.get("page") or 1))
        except (TypeError, ValueError):
            page_number = 1
        schema_fields_by_page.setdefault(page_number, []).append(field)

    field_lookup = {str(field.get("fieldKey") or ""): field for field in fields_payload.get("fields", [])}
    plans: list[PdfPageRenderPlan] = []

    for page_artifact in sorted(page_artifacts, key=lambda item: item.page_number):
        page_schema_fields = schema_fields_by_page.get(page_artifact.page_number, [])
        page_fields_payload = {
            "fields": [
                copy.deepcopy(field_lookup[field_key])
                for field_key in (_field_identifier(field) for field in page_schema_fields)
                if field_key in field_lookup
            ]
        }
        page_instructions = _fields_to_instruction_text({"fields": page_schema_fields}, page_fields_payload)
        plans.append(
            PdfPageRenderPlan(
                page_number=page_artifact.page_number,
                source_path=page_artifact.path,
                edit_instructions=page_instructions,
                field_count=len(page_schema_fields),
            )
        )

    return plans


async def _save_upload(upload: UploadFile, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    content = await upload.read()
    destination.write_bytes(content)
    await upload.close()


def _ensure_docx(source: Path, destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)

    if source.suffix.lower() == ".docx":
        shutil.copyfile(source, destination)
        return destination

    subprocess.run(
        ["textutil", "-convert", "docx", "-output", str(destination), str(source)],
        check=True,
        cwd=ROOT,
    )
    return destination


def _form_to_pdf(source: Path, destination: Path) -> Path:
    """Convert .doc or .docx form to PDF; destination must be a .pdf path."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    if source.suffix.lower() == ".pdf":
        shutil.copyfile(source, destination)
        return destination
    out_dir = destination.parent
    soffice_candidates = [
        "soffice",
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
    ]
    converted = False
    for soffice in soffice_candidates:
        try:
            subprocess.run(
                [
                    soffice,
                    "--headless",
                    "--convert-to",
                    "pdf",
                    "--outdir",
                    str(out_dir),
                    str(source),
                ],
                check=True,
                cwd=ROOT,
                capture_output=True,
                timeout=120,
            )
            converted = True
            break
        except (FileNotFoundError, subprocess.CalledProcessError):
            continue
    if not converted:
        raise RuntimeError(
            "Could not convert form to PDF. Install LibreOffice (e.g. brew install --cask libreoffice)."
        )
    result = out_dir / f"{source.stem}.pdf"
    if result != destination and result.exists():
        shutil.move(str(result), str(destination))
        return destination
    return result if result.exists() else destination


class CaseStore:
    def __init__(
        self,
        experiments_dir: Path = EXPERIMENTS_DIR,
        use_semantic_search: bool = True,
        pdf_render_concurrency: int = 6,
        extend_service: ExtendService | None = None,
        form_schema_service: FormSchemaService | None = None,
        instruction_service: InstructionService | None = None,
    ) -> None:
        self._experiments_dir = experiments_dir
        self._use_semantic_search = use_semantic_search
        self._pdf_render_concurrency = max(1, pdf_render_concurrency)
        self._extend_service = extend_service or ExtendService()
        self._form_schema_service = form_schema_service or OpenAIFormSchemaService()
        self._instruction_service = instruction_service or OpenAIInstructionService()
        self._experiments_dir.mkdir(parents=True, exist_ok=True)

    def _run_dir(self, case_id: str) -> Path:
        return self._experiments_dir / case_id

    def _default_intake_documents(self) -> list[dict[str, Any]]:
        pdf_paths = sorted(path for path in PERMIT_DIR.iterdir() if path.is_file() and path.suffix.lower() == ".pdf")
        primary_path = next((path for path in pdf_paths if path.name == "form.pdf"), pdf_paths[0] if pdf_paths else None)
        documents: list[dict[str, Any]] = []

        for path in pdf_paths:
            documents.append(
                {
                    "id": path.stem.lower().replace(" ", "-").replace("_", "-"),
                    "name": _display_name_from_path(path),
                    "kind": "form" if primary_path is not None and path == primary_path else "supporting",
                    "path": path,
                }
            )

        return documents

    def list_experiments(self) -> list[dict[str, Any]]:
        manifests: list[dict[str, Any]] = []
        for path in self._experiments_dir.iterdir():
            manifest_path = path / "manifest.json"
            if path.is_dir() and manifest_path.exists():
                manifests.append(_read_json(manifest_path))
        manifests.sort(key=lambda item: item["createdAt"], reverse=True)
        return manifests

    def get_default_intake(self) -> dict[str, Any]:
        documents = self._default_intake_documents()
        if not documents:
            raise FileNotFoundError("No stored intake PDFs are configured.")

        primary_document = next((document for document in documents if document["kind"] == "form"), None)
        if primary_document is None:
            raise FileNotFoundError("The default intake is missing a primary form PDF.")

        return {
            "intakeId": DEFAULT_INTAKE_ID,
            "title": primary_document["name"],
            "primaryDocumentId": primary_document["id"],
            "documents": [
                {
                    "id": document["id"],
                    "name": document["name"],
                    "kind": document["kind"],
                    "previewUrl": f"/intake/default/documents/{document['id']}/preview",
                    "mimeType": "application/pdf",
                    "selectable": True,
                }
                for document in documents
            ],
        }

    def get_default_intake_document_path(self, document_id: str) -> Path:
        for document in self._default_intake_documents():
            if document["id"] == document_id:
                return Path(document["path"])
        raise FileNotFoundError(f"Unknown intake document: {document_id}")

    def load_case_bundle(self, case_id: str) -> dict[str, Any]:
        run_dir = self._run_dir(case_id)
        if not run_dir.exists():
            fields = _load_mock_fields()
            return {
                "experiment": {
                    "id": case_id,
                    "title": _load_mock_case()["title"],
                    "createdAt": _load_mock_case()["updatedAt"],
                    "formFile": _load_mock_case()["permitForm"],
                    "supportingFiles": 0,
                    "status": _load_mock_case()["status"],
                },
                "case": _load_mock_case(),
                "fields": fields,
                "facilityClusters": _read_json(MOCK_DIR / "facility-clusters.json"),
                "documentPreview": _load_mock_preview(),
                "schema": _load_mock_schema(),
                "previewPdfUrl": "/artifacts/preview-pdf",
                "previewVersion": 0,
                "previewStatus": "ready",
                "reductoFileIds": {},
                "reductoFieldDetectionMetadata": [],
            }

        manifest_path = run_dir / "manifest.json"
        manifest = _read_json(manifest_path) if manifest_path.exists() else None
        vendor_metadata = _load_vendor_metadata(run_dir)
        required_paths = [
            run_dir / "case.json",
            run_dir / "fields.json",
            run_dir / "facility-clusters.json",
            run_dir / "document-preview.json",
            run_dir / "schema.json",
        ]
        if not all(path.exists() for path in required_paths):
            LOGGER.warning("Experiment bundle is incomplete; using fallback bundle: run=%s", case_id)
            return _fallback_bundle_from_manifest(case_id, manifest, vendor_metadata)
        return {
            "experiment": manifest or _fallback_bundle_from_manifest(case_id, None, vendor_metadata)["experiment"],
            "case": _read_json(run_dir / "case.json"),
            "fields": _read_json(run_dir / "fields.json"),
            "facilityClusters": _read_json(run_dir / "facility-clusters.json"),
            "documentPreview": _read_json(run_dir / "document-preview.json"),
            "schema": _normalize_loaded_schema(_read_json(run_dir / "schema.json")),
            "previewPdfUrl": _preview_pdf_url(case_id),
            "previewVersion": int(vendor_metadata.get("previewVersion", 0)),
            "previewStatus": vendor_metadata.get("previewStatus", "ready"),
            "reductoFileIds": vendor_metadata.get("fileIds", {}),
            "reductoFieldDetectionMetadata": vendor_metadata.get("fieldDetectionMetadata", []),
        }

    def get_form_docx_path(self, case_id: str) -> Path:
        """Return the form template path (PDF or DOCX) for this case."""
        run_dir = self._run_dir(case_id)
        form_pdf = run_dir / "render" / "form.template.pdf"
        if form_pdf.exists():
            return form_pdf
        form_docx = run_dir / "render" / "form.template.docx"
        if form_docx.exists():
            return form_docx
        return NORMALIZED_FORM_PATH

    def get_preview_pdf_path(self, case_id: str) -> Path:
        run_dir = self._run_dir(case_id)
        pdf_path = _preview_pdf_path(run_dir)
        if pdf_path.exists():
            return pdf_path
        return PARSER_OUTPUT_DIR / "form.preview.pdf"

    def _render_with_extend(
        self,
        run_dir: Path,
        file_id: str,
        edit_instructions: str,
    ) -> ExtendEditArtifact:
        LOGGER.info(
            "Final PDF render started with Extend: run=%s instruction_chars=%s",
            run_dir.name,
            len(edit_instructions),
        )
        edit_artifact = self._extend_service.edit_document(
            file_id=file_id,
            instructions=edit_instructions,
            flatten_pdf=True,
            table_parsing_enabled=False,
        )
        if edit_artifact.document_url:
            self._extend_service.download_artifact(edit_artifact.document_url, _preview_pdf_path(run_dir))
        LOGGER.info("Final PDF render completed with Extend for run=%s", run_dir.name)
        return edit_artifact

    def _split_pdf_for_render(self, run_dir: Path, form_path: Path) -> list[SplitPdfPageArtifact]:
        source_dir = _source_pages_dir(run_dir)
        shutil.rmtree(source_dir, ignore_errors=True)
        page_artifacts = split_pdf_to_pages(form_path, source_dir)
        LOGGER.info("Split PDF into page artifacts: pages=%s run=%s", len(page_artifacts), run_dir.name)
        return page_artifacts

    async def _render_single_pdf_page_with_extend(
        self,
        page_plan: PdfPageRenderPlan,
        edited_dir: Path,
        semaphore: asyncio.Semaphore,
    ) -> dict[str, Any]:
        async with semaphore:
            destination = edited_dir / f"page-{page_plan.page_number:03d}.pdf"

            if page_plan.field_count <= 0:
                await asyncio.to_thread(shutil.copyfile, page_plan.source_path, destination)
                return {
                    "pageNumber": page_plan.page_number,
                    "sourcePath": str(page_plan.source_path),
                    "fieldCount": page_plan.field_count,
                    "editInstructions": page_plan.edit_instructions,
                    "upload": None,
                    "edit": {
                        "mode": "per_page",
                        "status": "SKIPPED",
                        "failureReason": "EMPTY_SCHEMA",
                    },
                    "editedPath": str(destination),
                    "passthroughOriginal": True,
                }

            upload_artifact = await self._extend_service.upload_file_async(page_plan.source_path)
            try:
                edit_artifact = await self._extend_service.edit_document_async(
                    file_id=upload_artifact.file_id,
                    instructions=page_plan.edit_instructions,
                    flatten_pdf=True,
                    table_parsing_enabled=False,
                )
            except RuntimeError as exc:
                if not _is_empty_schema_error(exc):
                    raise
                await asyncio.to_thread(shutil.copyfile, page_plan.source_path, destination)
                return {
                    "pageNumber": page_plan.page_number,
                    "sourcePath": str(page_plan.source_path),
                    "fieldCount": page_plan.field_count,
                    "editInstructions": page_plan.edit_instructions,
                    "upload": upload_artifact.to_dict(),
                    "edit": {
                        "mode": "per_page",
                        "status": "SKIPPED",
                        "failureReason": "EMPTY_SCHEMA",
                    },
                    "editedPath": str(destination),
                    "passthroughOriginal": True,
                }

            if not edit_artifact.document_url:
                raise RuntimeError(f"Extend did not return a downloadable artifact for page {page_plan.page_number}.")
            await self._extend_service.download_artifact_async(edit_artifact.document_url, destination)
            return {
                "pageNumber": page_plan.page_number,
                "sourcePath": str(page_plan.source_path),
                "fieldCount": page_plan.field_count,
                "editInstructions": page_plan.edit_instructions,
                "upload": upload_artifact.to_dict(),
                "edit": edit_artifact.to_dict(),
                "editedPath": str(destination),
                "passthroughOriginal": False,
            }

    async def _render_pdf_with_extend_by_page(
        self,
        run_dir: Path,
        page_plans: list[PdfPageRenderPlan],
        *,
        fallback_file_id: str,
        fallback_instructions: str,
    ) -> dict[str, Any]:
        edited_dir = _edited_pages_dir(run_dir)
        shutil.rmtree(edited_dir, ignore_errors=True)
        edited_dir.mkdir(parents=True, exist_ok=True)
        semaphore = asyncio.Semaphore(self._pdf_render_concurrency)

        try:
            page_render_metadata = await asyncio.gather(
                *(
                    self._render_single_pdf_page_with_extend(page_plan, edited_dir, semaphore)
                    for page_plan in sorted(page_plans, key=lambda item: item.page_number)
                )
            )
            page_render_metadata = sorted(page_render_metadata, key=lambda item: int(item["pageNumber"]))
            merged_sources = [Path(page["editedPath"]) for page in page_render_metadata]
            merge_pdfs(merged_sources, _preview_pdf_path(run_dir))
            return {
                "renderMode": "per_page",
                "edit": {
                    "mode": "per_page",
                    "status": "PROCESSED",
                    "pageCount": len(page_plans),
                    "failureReason": None,
                },
                "pageRenders": page_render_metadata,
                "fallback": None,
            }
        except Exception as exc:
            LOGGER.exception("Per-page Extend render failed for run=%s; falling back to single-file render", run_dir.name)
            fallback_edit = await asyncio.to_thread(
                self._render_with_extend,
                run_dir,
                fallback_file_id,
                fallback_instructions,
            )
            return {
                "renderMode": "single_file_fallback",
                "edit": fallback_edit.to_dict(),
                "pageRenders": [],
                "fallback": {
                    "reason": str(exc),
                    "completedPages": 0,
                    "requestedPages": len(page_plans),
                },
            }

    async def _prepare_case_run(
        self,
        form_file: UploadFile,
        supporting_files: list[UploadFile],
    ) -> PreparedCaseRun:
        run_id = _run_id()
        run_dir = self._run_dir(run_id)
        form_dir = run_dir / "uploads" / "form"
        supporting_dir = run_dir / "uploads" / "supporting"
        form_path = form_dir / (form_file.filename or "form.doc")
        run_dir.mkdir(parents=True, exist_ok=True)
        await _save_upload(form_file, form_path)

        supporting_names: list[str] = []
        for upload in supporting_files:
            filename = upload.filename or "supporting-document"
            supporting_names.append(filename)
            await _save_upload(upload, supporting_dir / filename)

        return PreparedCaseRun(
            run_id=run_id,
            run_dir=run_dir,
            form_path=form_path,
            supporting_dir=supporting_dir,
            supporting_names=supporting_names,
        )

    def _prepare_case_run_from_stored_paths(
        self,
        form_source: Path,
        supporting_sources: list[Path],
    ) -> PreparedCaseRun:
        run_id = _run_id()
        run_dir = self._run_dir(run_id)
        form_dir = run_dir / "uploads" / "form"
        supporting_dir = run_dir / "uploads" / "supporting"
        form_path = form_dir / form_source.name
        run_dir.mkdir(parents=True, exist_ok=True)
        form_dir.mkdir(parents=True, exist_ok=True)
        supporting_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(form_source, form_path)

        supporting_names: list[str] = []
        for source in supporting_sources:
            supporting_names.append(source.name)
            shutil.copyfile(source, supporting_dir / source.name)

        return PreparedCaseRun(
            run_id=run_id,
            run_dir=run_dir,
            form_path=form_path,
            supporting_dir=supporting_dir,
            supporting_names=supporting_names,
        )

    def _process_single_document(
        self,
        form_path: Path,
        supporting_dir: Path,
    ) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]], dict[str, Any], str, list[dict[str, Any]]]:
        schema_detection = self._form_schema_service.detect(form_path)
        schema_payload = schema_detection.schema_payload
        if not schema_payload.get("fields"):
            raise RuntimeError("The LLM did not return a usable field schema for the uploaded form.")

        retrieval_payload, index_summary = _build_retrieval_payload(
            schema_payload,
            supporting_dir,
            use_semantic=self._use_semantic_search,
        )
        generation_result = self._instruction_service.generate(retrieval_payload)
        fields_payload = _build_fields_payload(schema_payload, retrieval_payload, generation_result)
        return (
            schema_payload,
            fields_payload,
            retrieval_payload,
            index_summary,
            generation_result.edit_instructions,
            [],
        )

    def _process_pdf_page_sync(
        self,
        page_artifact: SplitPdfPageArtifact,
        supporting_dir: Path,
    ) -> PageProcessingResult:
        start = perf_counter()
        schema_detection = self._form_schema_service.detect(page_artifact.path)
        schema_payload = _namespace_page_schema(schema_detection.schema_payload, page_artifact.page_number)

        if not schema_payload["fields"]:
            LOGGER.info("PDF page processing found no fields: page=%s", page_artifact.page_number)
            return PageProcessingResult(
                page_number=page_artifact.page_number,
                source_path=page_artifact.path,
                schema_fields=[],
                retrieval_payload=[],
                fields_payload={"fields": []},
                edit_instructions=_default_instruction_text(),
                index_summary=_empty_index_summary(supporting_dir, semantic_enabled=False),
                duration_seconds=perf_counter() - start,
            )

        retrieval_payload, index_summary = _build_retrieval_payload(
            schema_payload,
            supporting_dir,
            use_semantic=self._use_semantic_search,
        )
        generation_result = self._instruction_service.generate(retrieval_payload)
        fields_payload = _build_fields_payload(schema_payload, retrieval_payload, generation_result)
        return PageProcessingResult(
            page_number=page_artifact.page_number,
            source_path=page_artifact.path,
            schema_fields=schema_payload["fields"],
            retrieval_payload=retrieval_payload,
            fields_payload=fields_payload,
            edit_instructions=generation_result.edit_instructions,
            index_summary=index_summary,
            duration_seconds=perf_counter() - start,
        )

    async def _process_pdf_page(
        self,
        page_artifact: SplitPdfPageArtifact,
        supporting_dir: Path,
    ) -> PageProcessingResult:
        try:
            return await asyncio.to_thread(self._process_pdf_page_sync, page_artifact, supporting_dir)
        except Exception as exc:
            raise RuntimeError(f"Page {page_artifact.page_number} processing failed: {exc}") from exc

    async def _process_pdf_document(
        self,
        run_dir: Path,
        form_path: Path,
        supporting_dir: Path,
    ) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]], dict[str, Any], str, list[dict[str, Any]]]:
        page_artifacts = self._split_pdf_for_render(run_dir, form_path)
        page_results = await asyncio.gather(
            *(self._process_pdf_page(page_artifact, supporting_dir) for page_artifact in page_artifacts)
        )

        return _merge_page_results(page_results)

    async def _finalize_case_bundle(
        self,
        prepared_run: PreparedCaseRun,
        schema_payload: dict[str, Any],
        fields_payload: dict[str, Any],
        retrieval_payload: list[dict[str, Any]],
        index_summary: dict[str, Any],
        edit_instructions: str,
        page_processing_metadata: list[dict[str, Any]],
        pipeline_start: float,
    ) -> dict[str, Any]:
        form_filename = prepared_run.form_path.name
        case_payload = _build_case_payload(prepared_run.run_id, form_filename, schema_payload, fields_payload)
        experiment_payload = {
            "id": prepared_run.run_id,
            "title": case_payload["title"],
            "createdAt": case_payload["updatedAt"],
            "formFile": form_filename,
            "supportingFiles": len(prepared_run.supporting_names),
            "status": case_payload["status"],
        }
        clusters_payload = _build_facility_clusters(case_payload, prepared_run.supporting_names)
        preview_payload = _load_mock_preview()

        step_start = perf_counter()
        extend_upload = self._extend_service.upload_file(prepared_run.form_path)
        LOGGER.info(
            "Extend source file ready for final render: run=%s file_id=%s duration=%.2fs",
            prepared_run.run_id,
            extend_upload.file_id,
            perf_counter() - step_start,
        )
        step_start = perf_counter()
        render_metadata: dict[str, Any]
        if prepared_run.form_path.suffix.lower() == ".pdf":
            page_artifacts = self._split_pdf_for_render(prepared_run.run_dir, prepared_run.form_path)
            page_plans = [
                PdfPageRenderPlan(
                    page_number=int(page["pageNumber"]),
                    source_path=page_artifact.path,
                    edit_instructions=str(page.get("editInstructions") or _default_instruction_text()),
                    field_count=int(page.get("fieldCount") or 0),
                )
                for page, page_artifact in zip(
                    sorted(page_processing_metadata, key=lambda item: int(item["pageNumber"])),
                    sorted(page_artifacts, key=lambda item: item.page_number),
                    strict=False,
                )
            ]
            render_metadata = self._render_pdf_with_extend_by_page(
                prepared_run.run_dir,
                page_plans,
                fallback_file_id=extend_upload.file_id,
                fallback_instructions=edit_instructions,
            )
            render_metadata = await render_metadata
        else:
            edit_artifact = self._render_with_extend(
                prepared_run.run_dir,
                extend_upload.file_id,
                edit_instructions,
            )
            render_metadata = {
                "renderMode": "single_file",
                "edit": edit_artifact.to_dict(),
                "pageRenders": [],
                "fallback": None,
            }
        LOGGER.info(
            "Extend final PDF generated: run=%s render_mode=%s duration=%.2fs",
            prepared_run.run_id,
            render_metadata["renderMode"],
            perf_counter() - step_start,
        )
        vendor_metadata = {
            "fileIds": {"form": extend_upload.to_dict()},
            "edit": render_metadata["edit"],
            "fieldDetectionMetadata": schema_payload["fields"],
            "retrievalPayload": retrieval_payload,
            "generatedEditInstructions": edit_instructions,
            "previewVersion": 1,
            "previewStatus": "ready",
            "renderMode": render_metadata["renderMode"],
            "pageRenders": render_metadata["pageRenders"],
            "renderFallback": render_metadata["fallback"],
            "pageProcessing": page_processing_metadata,
        }

        LOGGER.info("Persisting case bundle to run_dir=%s", prepared_run.run_dir.resolve())
        _write_json(prepared_run.run_dir / "manifest.json", experiment_payload)
        _write_json(prepared_run.run_dir / "case.json", case_payload)
        _write_json(prepared_run.run_dir / "fields.json", fields_payload)
        _write_json(prepared_run.run_dir / "facility-clusters.json", clusters_payload)
        _write_json(prepared_run.run_dir / "document-preview.json", preview_payload)
        _write_json(prepared_run.run_dir / "schema.json", schema_payload)
        _write_json(prepared_run.run_dir / "search-index.json", index_summary)
        _write_json(_vendor_metadata_path(prepared_run.run_dir), vendor_metadata)
        total_duration_seconds = perf_counter() - pipeline_start
        LOGGER.info(
            "Case bundle creation completed: run=%s reviewed_fields=%s total_fields=%s total_duration_seconds=%.2fs",
            prepared_run.run_id,
            case_payload["reviewedFields"],
            case_payload["totalFields"],
            total_duration_seconds,
        )
        return {
            "experiment": experiment_payload,
            "case": case_payload,
            "fields": fields_payload,
            "facilityClusters": clusters_payload,
            "documentPreview": preview_payload,
            "schema": schema_payload,
            "previewPdfUrl": _preview_pdf_url(prepared_run.run_id),
            "previewVersion": vendor_metadata["previewVersion"],
            "previewStatus": vendor_metadata["previewStatus"],
            "reductoFileIds": vendor_metadata["fileIds"],
            "reductoFieldDetectionMetadata": vendor_metadata["fieldDetectionMetadata"],
            "totalDurationSeconds": round(total_duration_seconds, 3),
        }

    async def create_case_bundle(
        self,
        form_file: UploadFile,
        supporting_files: list[UploadFile],
    ) -> dict[str, Any]:
        """
        Create a new case/experiment from an uploaded form and supporting documents.

        Pipeline: save uploads → detect form schema (LLM) → run hybrid search over
        supporting docs → generate field values + edit instructions (LLM) → build
        fields/case/clusters → upload to Extend → render final PDF → persist all
        artifacts to run_dir. Returns the same shape as load_case_bundle for the new case.
        """
        pipeline_start = perf_counter()
        form_filename = form_file.filename or "form.doc"
        LOGGER.info(
            "Case bundle creation started: run=%s form=%s supporting_files=%s experiments_dir=%s run_dir=%s",
            "pending",
            form_filename,
            len(supporting_files),
            self._experiments_dir.resolve(),
            "<pending>",
        )
        prepared_run = await self._prepare_case_run(form_file, supporting_files)
        LOGGER.info(
            "Case bundle creation prepared: run=%s form=%s supporting_files=%s run_dir=%s",
            prepared_run.run_id,
            prepared_run.form_path.name,
            len(prepared_run.supporting_names),
            prepared_run.run_dir.resolve(),
        )

        if prepared_run.form_path.suffix.lower() == ".pdf":
            schema_payload, fields_payload, retrieval_payload, index_summary, edit_instructions, page_processing_metadata = (
                await self._process_pdf_document(
                    prepared_run.run_dir,
                    prepared_run.form_path,
                    prepared_run.supporting_dir,
                )
            )
        else:
            schema_payload, fields_payload, retrieval_payload, index_summary, edit_instructions, page_processing_metadata = (
                self._process_single_document(
                    prepared_run.form_path,
                    prepared_run.supporting_dir,
                )
            )

        LOGGER.info(
            "Generated edit instructions for run=%s:\n%s",
            prepared_run.run_id,
            edit_instructions,
        )
        return await self._finalize_case_bundle(
            prepared_run,
            schema_payload,
            fields_payload,
            retrieval_payload,
            index_summary,
            edit_instructions,
            page_processing_metadata,
            pipeline_start,
        )

    async def stream_case_bundle_from_stored_docs(
        self, intake_id: str, document_id: str | None = None
    ):
        """Async generator that yields dicts as NDJSON progress events, ending with the ReviewBundle."""
        if intake_id != DEFAULT_INTAKE_ID:
            raise FileNotFoundError(f"Unknown intake package: {intake_id}")

        documents = self._default_intake_documents()
        primary_document = (
            next((document for document in documents if document["id"] == document_id), None)
            if document_id
            else next((document for document in documents if document["kind"] == "form"), None)
        )
        if primary_document is None:
            raise FileNotFoundError("The requested intake form PDF could not be found.")

        supporting_documents = (
            sorted(p for p in SUPPORTING_DOCS_DIR.iterdir() if p.is_file())
            if SUPPORTING_DOCS_DIR.exists()
            else []
        )
        pipeline_start = perf_counter()
        form_name = Path(primary_document["path"]).name
        LOGGER.info(
            "Streaming stored-doc case bundle started: intake=%s form=%s supporting_files=%s",
            intake_id, form_name, len(supporting_documents),
        )

        yield {"currentStep": "load_stored_form", "status": "running", "detail": f"Loading {form_name}..."}
        prepared_run = self._prepare_case_run_from_stored_paths(
            Path(primary_document["path"]),
            supporting_documents,
        )
        yield {"currentStep": "load_stored_form", "status": "complete", "detail": f"Loaded {form_name}."}

        if prepared_run.form_path.suffix.lower() == ".pdf":
            page_artifacts = self._split_pdf_for_render(prepared_run.run_dir, prepared_run.form_path)
            total = len(page_artifacts)

            # Emit the full ordered step list so the frontend can replace its static template
            yield {
                "replaceSteps": True,
                "steps": [
                    {"id": "load_stored_form", "label": "Load stored form", "status": "complete", "detail": f"Loaded {form_name}."},
                    *[
                        {"id": f"page_{a.page_number}", "label": f"Page {a.page_number} of {total}", "status": "pending", "detail": "Queued"}
                        for a in page_artifacts
                    ],
                    {"id": "prepare_extend_render", "label": "Prepare Extend render", "status": "pending", "detail": "Upload the source form to Extend so the final PDF render can start."},
                    {"id": "render_final_pdf", "label": "Render final PDF", "status": "pending", "detail": "Apply the generated edit instructions and build the final preview PDF."},
                    {"id": "persist_case_bundle", "label": "Persist case bundle", "status": "pending", "detail": "Write the manifest, fields, schema, preview, and vendor metadata for the new run."},
                ],
            }

            # Process pages in parallel; emit events via queue as each starts and completes
            event_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

            async def process_one(artifact: SplitPdfPageArtifact) -> PageProcessingResult:
                await event_queue.put({
                    "currentStep": f"page_{artifact.page_number}",
                    "status": "running",
                    "detail": f"Analyzing page {artifact.page_number} of {total}...",
                })
                result = await self._process_pdf_page(artifact, prepared_run.supporting_dir)
                field_count = len(result.schema_fields)
                noun = "field" if field_count == 1 else "fields"
                await event_queue.put({
                    "currentStep": f"page_{artifact.page_number}",
                    "status": "complete",
                    "detail": f"Page {artifact.page_number} — {field_count} {noun} found.",
                })
                return result

            tasks = [asyncio.create_task(process_one(a)) for a in page_artifacts]

            pages_done = 0
            while pages_done < total:
                event = await event_queue.get()
                yield event
                if event.get("status") == "complete":
                    pages_done += 1

            page_results: tuple[PageProcessingResult, ...] = await asyncio.gather(*tasks)
            schema_payload, fields_payload, retrieval_payload, index_summary, edit_instructions, page_processing_metadata = (
                _merge_page_results(list(page_results))
            )
        else:
            yield {"currentStep": "load_stored_form", "status": "complete", "detail": "Processing single document..."}
            schema_payload, fields_payload, retrieval_payload, index_summary, edit_instructions, page_processing_metadata = (
                self._process_single_document(prepared_run.form_path, prepared_run.supporting_dir)
            )

        yield {"currentStep": "prepare_extend_render", "status": "running", "detail": "Uploading form to Extend..."}
        bundle = await self._finalize_case_bundle(
            prepared_run, schema_payload, fields_payload, retrieval_payload,
            index_summary, edit_instructions, page_processing_metadata, pipeline_start,
        )
        yield {"currentStep": "persist_case_bundle", "status": "complete", "detail": "Case bundle saved."}
        LOGGER.info("Streaming stored-doc case bundle complete: run=%s", prepared_run.run_id)
        yield bundle

    async def create_case_bundle_from_stored_docs(self, intake_id: str, document_id: str | None = None) -> dict[str, Any]:
        if intake_id != DEFAULT_INTAKE_ID:
            raise FileNotFoundError(f"Unknown intake package: {intake_id}")

        documents = self._default_intake_documents()
        primary_document = (
            next((document for document in documents if document["id"] == document_id), None)
            if document_id
            else next((document for document in documents if document["kind"] == "form"), None)
        )
        if primary_document is None:
            raise FileNotFoundError("The requested intake form PDF could not be found.")

        supporting_documents = (
            sorted(p for p in SUPPORTING_DOCS_DIR.iterdir() if p.is_file())
            if SUPPORTING_DOCS_DIR.exists()
            else []
        )
        pipeline_start = perf_counter()
        LOGGER.info(
            "Stored-doc case bundle creation started: intake=%s form=%s supporting_files=%s experiments_dir=%s",
            intake_id,
            Path(primary_document["path"]).name,
            len(supporting_documents),
            self._experiments_dir.resolve(),
        )
        prepared_run = self._prepare_case_run_from_stored_paths(
            Path(primary_document["path"]),
            supporting_documents,
        )
        LOGGER.info(
            "Stored-doc case bundle prepared: run=%s form=%s supporting_files=%s run_dir=%s",
            prepared_run.run_id,
            prepared_run.form_path.name,
            len(prepared_run.supporting_names),
            prepared_run.run_dir.resolve(),
        )

        if prepared_run.form_path.suffix.lower() == ".pdf":
            schema_payload, fields_payload, retrieval_payload, index_summary, edit_instructions, page_processing_metadata = (
                await self._process_pdf_document(
                    prepared_run.run_dir,
                    prepared_run.form_path,
                    prepared_run.supporting_dir,
                )
            )
        else:
            schema_payload, fields_payload, retrieval_payload, index_summary, edit_instructions, page_processing_metadata = (
                self._process_single_document(
                    prepared_run.form_path,
                    prepared_run.supporting_dir,
                )
            )

        LOGGER.info(
            "Generated stored-doc edit instructions for run=%s:\n%s",
            prepared_run.run_id,
            edit_instructions,
        )
        return await self._finalize_case_bundle(
            prepared_run,
            schema_payload,
            fields_payload,
            retrieval_payload,
            index_summary,
            edit_instructions,
            page_processing_metadata,
            pipeline_start,
        )

    async def render_review(self, case_id: str, fields_payload: dict[str, Any]) -> dict[str, Any]:
        """
        Re-render the case preview PDF from the current (possibly user-edited) fields.

        Loads existing case/schema and Extend file_id, converts fields_payload to
        edit instructions, calls Extend to produce a new PDF, then persists updated
        fields, case, and vendor_metadata (bumping previewVersion). Used after the
        user reviews/edits proposed values and wants to see an updated preview.
        """
        pipeline_start = perf_counter()
        run_dir = self._run_dir(case_id)
        if not run_dir.exists():
            raise FileNotFoundError(f"Unknown case: {case_id}")
        LOGGER.info("Review render started: run=%s", case_id)

        schema_payload = _read_json(run_dir / "schema.json")  # field keys/labels/types for building edit instructions
        case_payload = _read_json(run_dir / "case.json")
        vendor_metadata_path = _vendor_metadata_path(run_dir)
        vendor_metadata = _load_vendor_metadata(run_dir)
        file_id = vendor_metadata["fileIds"]["form"]["file_id"]

        # Build edit instructions from current field values and send to Extend for new PDF
        step_start = perf_counter()
        edit_instructions = _fields_to_instruction_text(schema_payload, fields_payload)
        LOGGER.info("Review edit instructions for run=%s:\n%s", case_id, edit_instructions)
        form_path = run_dir / "uploads" / "form" / case_payload["permitForm"]
        if form_path.suffix.lower() == ".pdf":
            page_artifacts = self._split_pdf_for_render(run_dir, form_path)
            page_plans = _build_pdf_review_page_plans(schema_payload, fields_payload, page_artifacts)
            render_metadata = await self._render_pdf_with_extend_by_page(
                run_dir,
                page_plans,
                fallback_file_id=file_id,
                fallback_instructions=edit_instructions,
            )
        else:
            edit_artifact = self._render_with_extend(
                run_dir,
                file_id,
                edit_instructions,
            )
            render_metadata = {
                "renderMode": "single_file",
                "edit": edit_artifact.to_dict(),
                "pageRenders": [],
                "fallback": None,
            }
        LOGGER.info("Review render completed: run=%s duration=%.2fs", case_id, perf_counter() - step_start)

        case_payload["updatedAt"] = _now_iso()
        case_payload["reviewedFields"] = _reviewed_field_count(fields_payload)
        vendor_metadata["edit"] = render_metadata["edit"]
        vendor_metadata["generatedEditInstructions"] = edit_instructions
        vendor_metadata["previewVersion"] = int(vendor_metadata.get("previewVersion", 1)) + 1
        vendor_metadata["previewStatus"] = "ready"
        vendor_metadata["renderMode"] = render_metadata["renderMode"]
        vendor_metadata["pageRenders"] = render_metadata["pageRenders"]
        vendor_metadata["renderFallback"] = render_metadata["fallback"]

        # Persist updated fields, case, and vendor metadata for next load/render
        _write_json(run_dir / "fields.json", fields_payload)
        _write_json(run_dir / "case.json", case_payload)
        _write_json(vendor_metadata_path, vendor_metadata)
        LOGGER.info(
            "Review render state persisted: run=%s preview_version=%s total_duration=%.2fs",
            case_id,
            vendor_metadata["previewVersion"],
            perf_counter() - pipeline_start,
        )

        return {
            "case": case_payload,
            "fields": fields_payload,
            "previewPdfUrl": _preview_pdf_url(case_id),
            "previewVersion": vendor_metadata["previewVersion"],
            "previewStatus": vendor_metadata["previewStatus"],
            "reductoFieldDetectionMetadata": vendor_metadata["fieldDetectionMetadata"],
        }


async def _run_create_bundle_test() -> None:
    """
    Run create_case_bundle with real form + supporting files for manual testing.
    Uses permit/normalized/form.docx and one small supporting text file; writes
    to a temp experiments dir. Requires OPENAI_API_KEY and Extend credentials.
    """
    form_file = UploadFile(
        filename=NORMALIZED_FORM_PATH.name,
        file=BytesIO(NORMALIZED_FORM_PATH.read_bytes()),
    )
    supporting_files = [
        UploadFile(filename=NORMALIZED_SUPPORT_DOC.name, file=BytesIO(NORMALIZED_SUPPORT_DOC.read_bytes())),
    ]

    with tempfile.TemporaryDirectory() as tempdir:
        store = CaseStore(experiments_dir=Path(tempdir))
        LOGGER.info("Running create_case_bundle test (experiments_dir=%s)", tempdir)
        result = await store.create_case_bundle(form_file, supporting_files)
    LOGGER.info(
        "create_case_bundle completed: case_id=%s fields=%s",
        result["case"]["id"],
        len(result["fields"].get("fields", [])),
    )
    print("Case ID:", result["case"]["id"])
    print("Preview URL:", result.get("previewPdfUrl"))
    print("Fields count:", len(result["fields"].get("fields", [])))


if __name__ == "__main__":
    asyncio.run(_run_create_bundle_test())
