from __future__ import annotations

import json
import asyncio
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from fastapi.testclient import TestClient
from pypdf import PdfReader
from starlette.datastructures import UploadFile

from backend.app.main import app, get_case_store
from backend.app.services.case_store import CaseStore
from backend.app.services.extend_service import ExtendEditArtifact, FakeExtendService
from backend.app.services.instruction_service import FakeFormSchemaService, FakeInstructionService

ROOT = Path(__file__).resolve().parents[2]
FORM_FIXTURE = ROOT / "permit" / "normalized" / "form.docx"
PDF_FIXTURE = ROOT / "permit" / "parser-output" / "form.preview.pdf"


class FailingPageExtendService(FakeExtendService):
    def __init__(self, fixture_pdf: Path, fail_on_edit_call: int) -> None:
        super().__init__(fixture_pdf)
        self._fail_on_edit_call = fail_on_edit_call

    def edit_document(
        self,
        file_id: str,
        instructions: str,
        *,
        flatten_pdf: bool = True,
        table_parsing_enabled: bool = False,
        poll_interval_seconds: float = 1.0,
        max_polls: int = 180,
    ) -> ExtendEditArtifact:
        if len(self.edit_calls) + 1 == self._fail_on_edit_call:
            self.edit_calls.append(
                {
                    "file_id": file_id,
                    "instructions": instructions,
                    "flatten_pdf": flatten_pdf,
                    "table_parsing_enabled": table_parsing_enabled,
                    "failed": True,
                }
            )
            raise RuntimeError("Synthetic per-page edit failure")
        return super().edit_document(
            file_id,
            instructions,
            flatten_pdf=flatten_pdf,
            table_parsing_enabled=table_parsing_enabled,
            poll_interval_seconds=poll_interval_seconds,
            max_polls=max_polls,
        )

    async def edit_document_async(
        self,
        file_id: str,
        instructions: str,
        *,
        flatten_pdf: bool = True,
        table_parsing_enabled: bool = False,
        poll_interval_seconds: float = 1.0,
        max_polls: int = 180,
    ) -> ExtendEditArtifact:
        if len(self.edit_calls) + 1 == self._fail_on_edit_call:
            self.edit_calls.append(
                {
                    "file_id": file_id,
                    "instructions": instructions,
                    "flatten_pdf": flatten_pdf,
                    "table_parsing_enabled": table_parsing_enabled,
                    "failed": True,
                }
            )
            raise RuntimeError("Synthetic per-page edit failure")
        return await super().edit_document_async(
            file_id,
            instructions,
            flatten_pdf=flatten_pdf,
            table_parsing_enabled=table_parsing_enabled,
            poll_interval_seconds=poll_interval_seconds,
            max_polls=max_polls,
        )


class TrackingAsyncExtendService(FakeExtendService):
    def __init__(self, fixture_pdf: Path, delay_seconds: float = 0.01) -> None:
        super().__init__(fixture_pdf)
        self._delay_seconds = delay_seconds
        self.current_in_flight = 0
        self.max_in_flight = 0

    async def edit_document_async(
        self,
        file_id: str,
        instructions: str,
        *,
        flatten_pdf: bool = True,
        table_parsing_enabled: bool = False,
        poll_interval_seconds: float = 1.0,
        max_polls: int = 180,
    ) -> ExtendEditArtifact:
        self.current_in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.current_in_flight)
        try:
            await asyncio.sleep(self._delay_seconds)
            return await super().edit_document_async(
                file_id,
                instructions,
                flatten_pdf=flatten_pdf,
                table_parsing_enabled=table_parsing_enabled,
                poll_interval_seconds=poll_interval_seconds,
                max_polls=max_polls,
            )
        finally:
            self.current_in_flight -= 1


class EmptySchemaAsyncExtendService(FakeExtendService):
    def __init__(self, fixture_pdf: Path, fail_on_edit_call: int) -> None:
        super().__init__(fixture_pdf)
        self._fail_on_edit_call = fail_on_edit_call

    async def edit_document_async(
        self,
        file_id: str,
        instructions: str,
        *,
        flatten_pdf: bool = True,
        table_parsing_enabled: bool = False,
        poll_interval_seconds: float = 1.0,
        max_polls: int = 180,
    ) -> ExtendEditArtifact:
        if len(self.edit_calls) + 1 == self._fail_on_edit_call:
            self.edit_calls.append(
                {
                    "file_id": file_id,
                    "instructions": instructions,
                    "flatten_pdf": flatten_pdf,
                    "table_parsing_enabled": table_parsing_enabled,
                    "failed": True,
                    "failure_reason": "EMPTY_SCHEMA",
                }
            )
            raise RuntimeError("Extend edit failed: EMPTY_SCHEMA")
        return await super().edit_document_async(
            file_id,
            instructions,
            flatten_pdf=flatten_pdf,
            table_parsing_enabled=table_parsing_enabled,
            poll_interval_seconds=poll_interval_seconds,
            max_polls=max_polls,
        )


class CaseStoreTests(unittest.IsolatedAsyncioTestCase):
    async def test_create_case_bundle_persists_experiment_files(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            fake_extend = FakeExtendService(PDF_FIXTURE)
            store = CaseStore(
                Path(tempdir),
                use_semantic_search=False,
                extend_service=fake_extend,
                form_schema_service=FakeFormSchemaService(),
                instruction_service=FakeInstructionService(),
            )
            bundle = await store.create_case_bundle(
                UploadFile(filename="form.docx", file=BytesIO(FORM_FIXTURE.read_bytes())),
                [UploadFile(filename="supporting.txt", file=BytesIO(b"benzene hammond permit"))],
            )

            run_dir = Path(tempdir) / bundle["case"]["id"]
            self.assertTrue((run_dir / "manifest.json").exists())
            self.assertTrue((run_dir / "case.json").exists())
            self.assertTrue((run_dir / "fields.json").exists())
            self.assertTrue((run_dir / "uploads" / "form" / "form.docx").exists())
            self.assertTrue((run_dir / "render" / "form.review.pdf").exists())
            self.assertTrue((run_dir / "vendor.json").exists())
            self.assertEqual(bundle["experiment"]["supportingFiles"], 1)
            self.assertEqual(bundle["previewVersion"], 1)
            self.assertEqual(bundle["previewStatus"], "ready")
            self.assertTrue(bundle["reductoFieldDetectionMetadata"])
            self.assertGreaterEqual(len(bundle["schema"]["fields"]), 1)
            self.assertEqual(len(fake_extend.uploaded_paths), 1)

    async def test_create_case_bundle_from_stored_docs_persists_experiment_files(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            fake_extend = FakeExtendService(PDF_FIXTURE)
            store = CaseStore(
                Path(tempdir),
                use_semantic_search=False,
                extend_service=fake_extend,
                form_schema_service=FakeFormSchemaService(),
                instruction_service=FakeInstructionService(),
            )

            bundle = await store.create_case_bundle_from_stored_docs("default-intake")

            run_dir = Path(tempdir) / bundle["case"]["id"]
            self.assertTrue((run_dir / "manifest.json").exists())
            self.assertTrue((run_dir / "case.json").exists())
            self.assertTrue((run_dir / "render" / "form.review.pdf").exists())
            self.assertGreater(bundle["experiment"]["supportingFiles"], 0)
            self.assertEqual(bundle["previewVersion"], 1)
            self.assertEqual(bundle["previewStatus"], "ready")

    def test_get_default_intake_returns_previewable_documents(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            store = CaseStore(
                Path(tempdir),
                use_semantic_search=False,
                extend_service=FakeExtendService(PDF_FIXTURE),
                form_schema_service=FakeFormSchemaService(),
                instruction_service=FakeInstructionService(),
            )

            intake = store.get_default_intake()

            self.assertEqual(intake["intakeId"], "default-intake")
            self.assertTrue(intake["documents"])
            primary_document = next(document for document in intake["documents"] if document["id"] == intake["primaryDocumentId"])
            self.assertEqual(primary_document["kind"], "form")
            self.assertTrue(primary_document["previewUrl"].startswith("/intake/default/documents/"))

    def test_load_case_bundle_normalizes_legacy_schema_and_incomplete_runs(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            temp_root = Path(tempdir)
            store = CaseStore(
                temp_root,
                use_semantic_search=False,
                extend_service=FakeExtendService(PDF_FIXTURE),
                form_schema_service=FakeFormSchemaService(),
                instruction_service=FakeInstructionService(),
            )

            legacy_dir = temp_root / "run-legacy-001"
            legacy_dir.mkdir(parents=True)
            (legacy_dir / "manifest.json").write_text(
                '{"id":"run-legacy-001","title":"Legacy Run","createdAt":"2026-03-09T00:00:00Z","formFile":"form.doc","supportingFiles":1,"status":"review_ready"}',
                encoding="utf-8",
            )

            bundle = store.load_case_bundle("run-legacy-001")
            self.assertTrue(bundle["schema"]["fields"])
            self.assertEqual(bundle["experiment"]["id"], "run-legacy-001")

            current_dir = temp_root / "run-current-001"
            current_dir.mkdir(parents=True)
            (current_dir / "manifest.json").write_text(
                '{"id":"run-current-001","title":"Current Run","createdAt":"2026-03-09T00:00:00Z","formFile":"form.doc","supportingFiles":1,"status":"review"}',
                encoding="utf-8",
            )
            (current_dir / "case.json").write_text(
                '{"id":"run-current-001","status":"review","title":"Current Run","permitForm":"form.doc","selectedFacilityId":"cluster-uploaded","progress":100,"reviewedFields":1,"totalFields":1,"updatedAt":"2026-03-09T00:00:00Z"}',
                encoding="utf-8",
            )
            (current_dir / "fields.json").write_text(
                '{"fields":[{"fieldKey":"is_the_source_subject_to_the_deepwater_port_act?____yes____no","value":"NO","normalizedValue":"NO","confidence":1,"status":"accepted","citations":[],"conflicts":[],"reasoningSummary":"legacy","parts":[]}]}',
                encoding="utf-8",
            )
            (current_dir / "facility-clusters.json").write_text('{"clusters":[]}', encoding="utf-8")
            (current_dir / "document-preview.json").write_text('{"pages":[]}', encoding="utf-8")
            (current_dir / "schema.json").write_text(
                '{"fields":[{"label":"Is the source subject to the Deepwater Port Act? ___YES ___NO","type":"yes_no_checkbox_group","options":["YES","NO"]}]}',
                encoding="utf-8",
            )

            normalized_bundle = store.load_case_bundle("run-current-001")
            schema_field = normalized_bundle["schema"]["fields"][0]
            self.assertEqual(schema_field["key"], "is_the_source_subject_to_the_deepwater_port_act?____yes____no")
            self.assertEqual(schema_field["type"], "enum_checkbox_group")

    async def test_render_review_regenerates_preview_and_increments_version(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            fake_extend = FakeExtendService(PDF_FIXTURE)
            store = CaseStore(
                Path(tempdir),
                use_semantic_search=False,
                extend_service=fake_extend,
                form_schema_service=FakeFormSchemaService(),
                instruction_service=FakeInstructionService(),
            )
            bundle = await store.create_case_bundle(
                UploadFile(filename="form.docx", file=BytesIO(FORM_FIXTURE.read_bytes())),
                [UploadFile(filename="supporting.txt", file=BytesIO(b"benzene hammond permit"))],
            )

            fields_payload = bundle["fields"]
            fields_payload["fields"][0]["value"] = "Updated Facility Name"
            fields_payload["fields"][0]["normalizedValue"] = "Updated Facility Name"
            fields_payload["fields"][0]["status"] = "edited"

            response = await store.render_review(bundle["case"]["id"], fields_payload)

            self.assertEqual(response["previewVersion"], 2)
            self.assertEqual(response["previewStatus"], "ready")
            self.assertEqual(len(fake_extend.edit_calls), 2)
            self.assertEqual(response["fields"]["fields"][0]["value"], "Updated Facility Name")

    async def test_create_case_bundle_renders_pdf_by_page_and_persists_render_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            fake_extend = FakeExtendService(PDF_FIXTURE)
            store = CaseStore(
                Path(tempdir),
                use_semantic_search=False,
                extend_service=fake_extend,
                form_schema_service=FakeFormSchemaService(),
                instruction_service=FakeInstructionService(),
            )

            bundle = await store.create_case_bundle(
                UploadFile(filename="form.pdf", file=BytesIO(PDF_FIXTURE.read_bytes())),
                [UploadFile(filename="supporting.txt", file=BytesIO(b"benzene hammond permit"))],
            )

            run_dir = Path(tempdir) / bundle["case"]["id"]
            vendor_metadata = json.loads((run_dir / "vendor.json").read_text(encoding="utf-8"))
            preview_reader = PdfReader(str(run_dir / "render" / "form.review.pdf"))

            self.assertEqual(len(fake_extend.uploaded_paths), 6)
            self.assertEqual(len(fake_extend.edit_calls), 5)
            self.assertEqual(len(preview_reader.pages), 5)
            self.assertEqual(vendor_metadata["renderMode"], "per_page")
            self.assertEqual(len(vendor_metadata["pageRenders"]), 5)
            self.assertTrue(vendor_metadata["pageProcessing"][0]["sourcePath"].endswith("source-pages/page-001.pdf"))

    async def test_render_review_rerenders_pdf_by_page(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            fake_extend = FakeExtendService(PDF_FIXTURE)
            store = CaseStore(
                Path(tempdir),
                use_semantic_search=False,
                extend_service=fake_extend,
                form_schema_service=FakeFormSchemaService(),
                instruction_service=FakeInstructionService(),
            )

            bundle = await store.create_case_bundle(
                UploadFile(filename="form.pdf", file=BytesIO(PDF_FIXTURE.read_bytes())),
                [UploadFile(filename="supporting.txt", file=BytesIO(b"benzene hammond permit"))],
            )

            fields_payload = bundle["fields"]
            fields_payload["fields"][0]["value"] = "Updated Facility Name"
            fields_payload["fields"][0]["normalizedValue"] = "Updated Facility Name"
            fields_payload["fields"][0]["status"] = "edited"

            response = await store.render_review(bundle["case"]["id"], fields_payload)

            self.assertEqual(response["previewVersion"], 2)
            self.assertEqual(response["previewStatus"], "ready")
            self.assertEqual(len(fake_extend.edit_calls), 10)
            self.assertEqual(len(fake_extend.uploaded_paths), 11)

    async def test_pdf_render_respects_configured_async_concurrency_cap(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            tracking_extend = TrackingAsyncExtendService(PDF_FIXTURE)
            store = CaseStore(
                Path(tempdir),
                use_semantic_search=False,
                pdf_render_concurrency=2,
                extend_service=tracking_extend,
                form_schema_service=FakeFormSchemaService(),
                instruction_service=FakeInstructionService(),
            )

            bundle = await store.create_case_bundle(
                UploadFile(filename="form.pdf", file=BytesIO(PDF_FIXTURE.read_bytes())),
                [UploadFile(filename="supporting.txt", file=BytesIO(b"benzene hammond permit"))],
            )

            self.assertEqual(bundle["previewStatus"], "ready")
            self.assertLessEqual(tracking_extend.max_in_flight, 2)

    async def test_pdf_render_falls_back_to_single_file_when_page_edit_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            failing_extend = FailingPageExtendService(PDF_FIXTURE, fail_on_edit_call=3)
            store = CaseStore(
                Path(tempdir),
                use_semantic_search=False,
                extend_service=failing_extend,
                form_schema_service=FakeFormSchemaService(),
                instruction_service=FakeInstructionService(),
            )

            bundle = await store.create_case_bundle(
                UploadFile(filename="form.pdf", file=BytesIO(PDF_FIXTURE.read_bytes())),
                [UploadFile(filename="supporting.txt", file=BytesIO(b"benzene hammond permit"))],
            )

            run_dir = Path(tempdir) / bundle["case"]["id"]
            vendor_metadata = json.loads((run_dir / "vendor.json").read_text(encoding="utf-8"))

            self.assertTrue((run_dir / "render" / "form.review.pdf").exists())
            self.assertEqual(vendor_metadata["renderMode"], "single_file_fallback")
            self.assertIsNotNone(vendor_metadata["renderFallback"])
            self.assertGreaterEqual(len(failing_extend.edit_calls), 4)

    async def test_pdf_render_treats_empty_schema_as_non_fatal_passthrough(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            empty_schema_extend = EmptySchemaAsyncExtendService(PDF_FIXTURE, fail_on_edit_call=3)
            store = CaseStore(
                Path(tempdir),
                use_semantic_search=False,
                extend_service=empty_schema_extend,
                form_schema_service=FakeFormSchemaService(),
                instruction_service=FakeInstructionService(),
            )

            bundle = await store.create_case_bundle(
                UploadFile(filename="form.pdf", file=BytesIO(PDF_FIXTURE.read_bytes())),
                [UploadFile(filename="supporting.txt", file=BytesIO(b"benzene hammond permit"))],
            )

            run_dir = Path(tempdir) / bundle["case"]["id"]
            vendor_metadata = json.loads((run_dir / "vendor.json").read_text(encoding="utf-8"))
            page_three = next(page for page in vendor_metadata["pageRenders"] if page["pageNumber"] == 3)

            self.assertTrue((run_dir / "render" / "form.review.pdf").exists())
            self.assertEqual(vendor_metadata["renderMode"], "per_page")
            self.assertIsNone(vendor_metadata["renderFallback"])
            self.assertEqual(page_three["edit"]["status"], "SKIPPED")
            self.assertEqual(page_three["edit"]["failureReason"], "EMPTY_SCHEMA")
            self.assertTrue(page_three["passthroughOriginal"])


class CaseApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.store = CaseStore(
            Path(self.tempdir.name),
            use_semantic_search=False,
            extend_service=FakeExtendService(PDF_FIXTURE),
            form_schema_service=FakeFormSchemaService(),
            instruction_service=FakeInstructionService(),
        )
        app.dependency_overrides[get_case_store] = lambda: self.store
        self.client = TestClient(app)

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self.tempdir.cleanup()

    def test_create_case_endpoint_returns_review_bundle(self) -> None:
        response = self.client.post(
            "/cases",
            files=[
                (
                    "form_file",
                    (
                        "form.docx",
                        FORM_FIXTURE.read_bytes(),
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    ),
                ),
                ("supporting_files", ("packet.txt", b"benzene hammond permit", "text/plain")),
            ],
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertIn("case", payload)
        self.assertIn("fields", payload)
        self.assertEqual(payload["experiment"]["supportingFiles"], 1)

        bundle_response = self.client.get(f"/cases/{payload['case']['id']}/review-bundle")
        self.assertEqual(bundle_response.status_code, 200)
        self.assertEqual(bundle_response.json()["case"]["id"], payload["case"]["id"])
        self.assertEqual(bundle_response.json()["previewStatus"], "ready")

    def test_render_review_endpoint_updates_preview_version(self) -> None:
        create_response = self.client.post(
            "/cases",
            files=[
                (
                    "form_file",
                    (
                        "form.docx",
                        FORM_FIXTURE.read_bytes(),
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    ),
                ),
                ("supporting_files", ("packet.txt", b"benzene hammond permit", "text/plain")),
            ],
        )
        self.assertEqual(create_response.status_code, 200)
        payload = create_response.json()
        field_payload = payload["fields"]
        field_payload["fields"][0]["value"] = "Saved Through API"
        field_payload["fields"][0]["normalizedValue"] = "Saved Through API"
        field_payload["fields"][0]["status"] = "edited"

        response = self.client.post(f"/cases/{payload['case']['id']}/render-review", json=field_payload)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["previewVersion"], 2)
        self.assertEqual(response.json()["previewStatus"], "ready")

    def test_default_intake_endpoints_return_documents_and_preview_files(self) -> None:
        intake_response = self.client.get("/intake/default")

        self.assertEqual(intake_response.status_code, 200)
        payload = intake_response.json()
        self.assertEqual(payload["intakeId"], "default-intake")
        self.assertTrue(payload["documents"])

        preview_response = self.client.get(payload["documents"][0]["previewUrl"])
        self.assertEqual(preview_response.status_code, 200)
        self.assertEqual(preview_response.headers["content-type"], "application/pdf")

    def test_create_case_from_stored_docs_endpoint_returns_review_bundle(self) -> None:
        intake_response = self.client.get("/intake/default")
        self.assertEqual(intake_response.status_code, 200)
        intake_payload = intake_response.json()

        response = self.client.post(
            "/cases/from-stored-docs",
            json={"intakeId": "default-intake", "documentId": intake_payload["primaryDocumentId"]},
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertIn("case", payload)
        self.assertIn("fields", payload)
        self.assertGreater(payload["experiment"]["supportingFiles"], 0)


if __name__ == "__main__":
    unittest.main()
