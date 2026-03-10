from __future__ import annotations

import json
import logging
import os
import shutil
from time import perf_counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv
from reducto import Reducto


ROOT = Path(__file__).resolve().parents[3]
load_dotenv(ROOT / ".env")
LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)


@dataclass(frozen=True)
class ReductoUploadArtifact:
    file_id: str
    document_url: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ReductoParseArtifact:
    job_id: str
    pdf_url: str | None
    studio_link: str | None
    duration: float | None
    result: dict[str, Any] | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ReductoEditArtifact:
    document_url: str
    form_schema: list[dict[str, Any]] | None
    usage: dict[str, Any] | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ReductoService:
    def __init__(self, api_key: str | None = None, client: Reducto | None = None) -> None:
        self._api_key = api_key or os.getenv("REDUCTO_API")
        if client is None and not self._api_key:
            raise RuntimeError("REDUCTO_API is not configured.")
        self._client = client or Reducto(api_key=self._api_key)

    def upload_file(self, path: Path) -> ReductoUploadArtifact:
        start = perf_counter()
        LOGGER.info("Reducto upload started: %s", path.name)
        response = self._client.upload(file=path)
        file_id = str(response.file_id)
        document_url = file_id if file_id.startswith("reducto://") else f"reducto://{file_id}"
        LOGGER.info(
            "Reducto upload completed: %s file_id=%s duration=%.2fs",
            path.name,
            file_id,
            perf_counter() - start,
        )
        return ReductoUploadArtifact(file_id=file_id, document_url=document_url)

    def parse_document(self, document_url: str) -> ReductoParseArtifact:
        start = perf_counter()
        LOGGER.info("Reducto parse started: %s", document_url)
        response = self._client.parse.run(input=document_url)
        if response.result is None:
            result = None
        elif hasattr(response.result, "model_dump"):
            result = response.result.model_dump()
        else:
            result = dict(response.result)
        artifact = ReductoParseArtifact(
            job_id=response.job_id,
            pdf_url=response.pdf_url,
            studio_link=response.studio_link,
            duration=response.duration,
            result=result,
        )
        LOGGER.info(
            "Reducto parse completed: job_id=%s pdf_ready=%s duration=%.2fs",
            artifact.job_id,
            bool(artifact.pdf_url),
            perf_counter() - start,
        )
        return artifact

    def edit_document(
        self,
        document_url: str,
        edit_instructions: str,
        form_schema: list[dict[str, Any]] | None = None,
    ) -> ReductoEditArtifact:
        start = perf_counter()
        LOGGER.info(
            "Reducto edit started: document_url=%s form_schema_fields=%s instruction_chars=%s",
            document_url,
            len(form_schema or []),
            len(edit_instructions),
        )
        response = self._client.edit.run(
            document_url=document_url,
            edit_instructions=edit_instructions,
            form_schema=form_schema or None,
        )
        if response.form_schema is None:
            schema_payload = None
        else:
            schema_payload = [
                item.model_dump() if hasattr(item, "model_dump") else dict(item) for item in response.form_schema
            ]
        artifact = ReductoEditArtifact(
            document_url=response.document_url,
            form_schema=schema_payload,
            usage=response.usage.model_dump() if getattr(response, "usage", None) is not None else None,
        )
        LOGGER.info(
            "Reducto edit completed: output_url=%s returned_schema_fields=%s duration=%.2fs",
            artifact.document_url,
            len(artifact.form_schema or []),
            perf_counter() - start,
        )
        return artifact

    def download_artifact(self, document_url: str, destination: Path) -> Path:
        start = perf_counter()
        LOGGER.info("Artifact download started: %s -> %s", document_url, destination)
        destination.parent.mkdir(parents=True, exist_ok=True)

        if document_url.startswith("file://"):
            shutil.copyfile(document_url.replace("file://", ""), destination)
            LOGGER.info("Artifact download completed from file URL in %.2fs", perf_counter() - start)
            return destination

        response = httpx.get(document_url, follow_redirects=True, timeout=120.0)
        response.raise_for_status()
        destination.write_bytes(response.content)
        LOGGER.info("Artifact download completed from remote URL in %.2fs", perf_counter() - start)
        return destination


class FakeReductoService:
    def __init__(self, fixture_pdf: Path) -> None:
        self._fixture_pdf = fixture_pdf
        self.uploaded_paths: list[str] = []
        self.edit_calls: list[dict[str, Any]] = []

    def upload_file(self, path: Path) -> ReductoUploadArtifact:
        self.uploaded_paths.append(str(path))
        stem = Path(path).stem
        return ReductoUploadArtifact(file_id=f"reducto://file-{stem}", document_url=f"reducto://file-{stem}")

    def parse_document(self, document_url: str) -> ReductoParseArtifact:
        return ReductoParseArtifact(
            job_id="parse-job-1",
            pdf_url="file://" + str(self._fixture_pdf),
            studio_link="https://example.test/studio",
            duration=1.2,
            result={"document_url": document_url},
        )

    def edit_document(
        self,
        document_url: str,
        edit_instructions: str,
        form_schema: list[dict[str, Any]] | None = None,
    ) -> ReductoEditArtifact:
        self.edit_calls.append(
            {
                "document_url": document_url,
                "edit_instructions": edit_instructions,
                "form_schema": json.loads(json.dumps(form_schema)) if form_schema is not None else None,
            }
        )
        return ReductoEditArtifact(
            document_url="file://" + str(self._fixture_pdf),
            form_schema=form_schema
            or [
                {
                    "bbox": {"x": 10, "y": 10, "width": 100, "height": 20, "page": 1},
                    "description": "Facility name",
                    "type": "text",
                    "fill": True,
                    "value": "Midwest Petrochemical Solutions, Inc.",
                }
            ],
            usage={"input_pages": 5},
        )

    def download_artifact(self, document_url: str, destination: Path) -> Path:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self._fixture_pdf, destination)
        return destination
