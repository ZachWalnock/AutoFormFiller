from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Literal

from fastapi import Body, Depends, FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse

from backend.app.services.case_store import CaseStore
from backend.app.services.hybrid_search import HybridSearchService, get_hybrid_search_service


ROOT = Path(__file__).resolve().parents[2]
MOCK_DIR = ROOT / "data" / "mock"
PARSER_OUTPUT_DIR = ROOT / "permit" / "parser-output"
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logging.getLogger().setLevel(logging.INFO)
LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)


def _read_json(name: str) -> dict[str, Any]:
    return json.loads((MOCK_DIR / name).read_text(encoding="utf-8"))


app = FastAPI(title="AutoDocFiller API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_case_store() -> CaseStore:
    return CaseStore()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/cases/{case_id}")
def get_case(case_id: str, store: CaseStore = Depends(get_case_store)) -> dict[str, Any]:
    return store.load_case_bundle(case_id)["case"]


@app.get("/cases/{case_id}/fields")
def get_fields(case_id: str, store: CaseStore = Depends(get_case_store)) -> dict[str, Any]:
    return store.load_case_bundle(case_id)["fields"]


@app.get("/cases/{case_id}/facility-clusters")
def get_facility_clusters(case_id: str, store: CaseStore = Depends(get_case_store)) -> dict[str, Any]:
    return store.load_case_bundle(case_id)["facilityClusters"]


@app.get("/cases/{case_id}/document-preview")
def get_document_preview(case_id: str, store: CaseStore = Depends(get_case_store)) -> dict[str, Any]:
    return store.load_case_bundle(case_id)["documentPreview"]


@app.get("/cases/{case_id}/review-bundle")
def get_review_bundle(case_id: str, store: CaseStore = Depends(get_case_store)) -> dict[str, Any]:
    return store.load_case_bundle(case_id)


@app.get("/cases/{case_id}/form-docx")
def get_case_form_docx(case_id: str, store: CaseStore = Depends(get_case_store)) -> FileResponse:
    path = store.get_form_docx_path(case_id)
    if path.suffix.lower() == ".pdf":
        return FileResponse(
            path,
            media_type="application/pdf",
            filename="form.template.pdf",
            content_disposition_type="inline",
        )
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename="form.template.docx",
    )


@app.get("/cases/{case_id}/preview-pdf")
def get_case_preview_pdf(case_id: str, store: CaseStore = Depends(get_case_store)) -> FileResponse:
    return FileResponse(
        store.get_preview_pdf_path(case_id),
        media_type="application/pdf",
        filename="form.review.pdf",
        content_disposition_type="inline",
    )


@app.get("/experiments")
def get_experiments(store: CaseStore = Depends(get_case_store)) -> dict[str, Any]:
    return {"experiments": store.list_experiments()}


@app.get("/intake/default")
def get_default_intake(store: CaseStore = Depends(get_case_store)) -> dict[str, Any]:
    try:
        return store.get_default_intake()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/intake/default/documents/{document_id}/preview")
def get_default_intake_document_preview(document_id: str, store: CaseStore = Depends(get_case_store)) -> FileResponse:
    try:
        path = store.get_default_intake_document_path(document_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(
        path,
        media_type="application/pdf",
        filename=path.name,
        content_disposition_type="inline",
    )


@app.post("/cases")
async def create_case(
    form_file: UploadFile = File(...),
    supporting_files: list[UploadFile] | None = File(default=None),
    store: CaseStore = Depends(get_case_store),
) -> dict[str, Any]:
    LOGGER.info(
        "POST /cases received: form=%s supporting_files=%s",
        form_file.filename or "form.doc",
        len(supporting_files or []),
    )
    
    return await store.create_case_bundle(form_file, supporting_files or [])


@app.post("/cases/from-stored-docs")
async def create_case_from_stored_docs(
    payload: dict[str, Any] = Body(...),
    store: CaseStore = Depends(get_case_store),
) -> StreamingResponse:
    intake_id = str(payload.get("intakeId") or "").strip()
    document_id = str(payload.get("documentId") or "").strip() or None
    if not intake_id:
        raise HTTPException(status_code=422, detail="intakeId is required.")

    LOGGER.info("POST /cases/from-stored-docs received: intake=%s document=%s", intake_id, document_id or "<default>")

    async def generate():
        try:
            async for event in store.stream_case_bundle_from_stored_docs(intake_id, document_id=document_id):
                yield json.dumps(event, default=str) + "\n"
        except FileNotFoundError as exc:
            yield json.dumps({"status": "error", "detail": str(exc)}) + "\n"
        except Exception as exc:
            LOGGER.exception("Streaming error in /cases/from-stored-docs")
            yield json.dumps({"status": "error", "detail": str(exc)}) + "\n"

    return StreamingResponse(generate(), media_type="application/x-ndjson")


@app.post("/cases/{case_id}/render-review")
async def render_review(
    case_id: str,
    payload: dict[str, Any] = Body(...),
    store: CaseStore = Depends(get_case_store),
) -> dict[str, Any]:
    LOGGER.info("POST /cases/%s/render-review received", case_id)
    try:
        return await store.render_review(case_id, payload)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/cases/{case_id}/search")
def search_case(
    case_id: str,
    q: str = Query(..., min_length=1),
    limit: int = Query(5, ge=1, le=25),
    mode: Literal["hybrid", "lexical", "semantic"] = Query("hybrid"),
    service: HybridSearchService = Depends(get_hybrid_search_service),
) -> dict[str, Any]:
    try:
        results = service.search(q, limit=limit, mode=mode)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return {
        "caseId": case_id,
        "query": q,
        "mode": mode,
        "results": [result.to_dict() for result in results],
        "index": service.index_summary(),
    }


@app.get("/cases/{case_id}/search/index")
def get_search_index(
    case_id: str,
    service: HybridSearchService = Depends(get_hybrid_search_service),
) -> dict[str, Any]:
    return {
        "caseId": case_id,
        **service.index_summary(),
    }


@app.patch("/cases/{case_id}/fields/{field_key}")
def patch_field(case_id: str, field_key: str) -> dict[str, Any]:
    return {"caseId": case_id, "fieldKey": field_key, "status": "mock-only"}


@app.post("/cases/{case_id}/facility-selection")
def post_facility_selection(case_id: str) -> dict[str, Any]:
    return {"caseId": case_id, "status": "mock-only"}


@app.get("/artifacts/schema")
def get_schema() -> dict[str, Any]:
    return _read_json("form.schema.json")


@app.get("/artifacts/overlays")
def get_overlays() -> dict[str, Any]:
    return _read_json("form.overlay.json")


@app.get("/artifacts/parser-report")
def get_parser_report() -> dict[str, Any]:
    report_path = PARSER_OUTPUT_DIR / "parser_report.json"
    if report_path.exists():
        return json.loads(report_path.read_text(encoding="utf-8"))
    return {"status": "missing", "detail": "Run backend/scripts/generate_parser_artifacts.py first."}


@app.get("/artifacts/preview-pdf")
def get_preview_pdf() -> FileResponse:
    preview_path = PARSER_OUTPUT_DIR / "form.preview.pdf"
    return FileResponse(preview_path)
