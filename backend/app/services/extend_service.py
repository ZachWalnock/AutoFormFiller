from __future__ import annotations

import logging
import os
import shutil
import asyncio
from dataclasses import asdict, dataclass
from pathlib import Path
from time import perf_counter
from typing import Any

import httpx
from dotenv import load_dotenv
from extend_ai import AsyncExtend, Extend


ROOT = Path(__file__).resolve().parents[3]
load_dotenv(ROOT / ".env")
LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)


@dataclass(frozen=True)
class ExtendUploadArtifact:
    file_id: str
    file_name: str
    file_type: str
    presigned_url: str | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ExtendFileArtifact:
    file_id: str
    file_name: str
    file_type: str
    presigned_url: str | None
    raw_text: str
    markdown: str
    response: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ExtendEditArtifact:
    edit_run_id: str
    status: str
    edited_file_id: str | None
    document_url: str | None
    output: dict[str, Any] | None
    usage: dict[str, Any] | None
    failure_reason: str | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ExtendService:
    def __init__(
        self,
        api_key: str | None = None,
        client: Extend | None = None,
        async_client: AsyncExtend | None = None,
    ) -> None:
        self._api_key = api_key or os.getenv("EXTEND_KEY")
        if client is None and not self._api_key:
            raise RuntimeError("EXTEND_KEY is not configured.")
        self._client = client or Extend(token=self._api_key)
        self._async_client = async_client or AsyncExtend(token=self._api_key)

    def upload_file(self, path: Path) -> ExtendUploadArtifact:
        start = perf_counter()
        LOGGER.info("Extend upload started: %s", path.name)
        with path.open("rb") as handle:
            file_payload = self._client.files.upload(file=(path.name, handle))
        artifact = ExtendUploadArtifact(
            file_id=file_payload.id,
            file_name=file_payload.name,
            file_type=str(file_payload.type or ""),
            presigned_url=file_payload.presigned_url,
        )
        LOGGER.info(
            "Extend upload completed: %s file_id=%s type=%s duration=%.2fs",
            path.name,
            artifact.file_id,
            artifact.file_type,
            perf_counter() - start,
        )
        return artifact

    def get_file(self, file_id: str, *, raw_text: bool = True, markdown: bool = True) -> ExtendFileArtifact:
        start = perf_counter()
        LOGGER.info("Extend get file started: file_id=%s raw_text=%s markdown=%s", file_id, raw_text, markdown)
        file_payload = self._client.files.retrieve(file_id, raw_text=raw_text, markdown=markdown)
        contents = file_payload.contents
        artifact = ExtendFileArtifact(
            file_id=file_payload.id,
            file_name=file_payload.name,
            file_type=str(file_payload.type or ""),
            presigned_url=file_payload.presigned_url,
            raw_text=str(getattr(contents, "raw_text", "") or ""),
            markdown=str(getattr(contents, "markdown", "") or ""),
            response=file_payload.model_dump(by_alias=True),
        )
        LOGGER.info(
            "Extend get file completed: file_id=%s raw_text_chars=%s markdown_chars=%s duration=%.2fs",
            file_id,
            len(artifact.raw_text),
            len(artifact.markdown),
            perf_counter() - start,
        )
        return artifact

    async def upload_file_async(self, path: Path) -> ExtendUploadArtifact:
        start = perf_counter()
        LOGGER.info("Extend async upload started: %s", path.name)
        with path.open("rb") as handle:
            file_payload = await self._async_client.files.upload(file=(path.name, handle))
        artifact = ExtendUploadArtifact(
            file_id=file_payload.id,
            file_name=file_payload.name,
            file_type=str(file_payload.type or ""),
            presigned_url=file_payload.presigned_url,
        )
        LOGGER.info(
            "Extend async upload completed: %s file_id=%s type=%s duration=%.2fs",
            path.name,
            artifact.file_id,
            artifact.file_type,
            perf_counter() - start,
        )
        return artifact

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
        start = perf_counter()
        LOGGER.info(
            "Extend edit run started: file_id=%s instruction_chars=%s flatten_pdf=%s table_parsing=%s",
            file_id,
            len(instructions),
            flatten_pdf,
            table_parsing_enabled,
        )
        edit_run = self._client.edit_runs.create_and_poll(
            file={"id": file_id},
            config={
                "instructions": instructions,
                "advanced_options": {
                    "flatten_pdf": flatten_pdf,
                    "table_parsing_enabled": table_parsing_enabled,
                },
            },
        )
        output = edit_run.output.model_dump(by_alias=True) if getattr(edit_run, "output", None) is not None else {}
        edited_file = getattr(edit_run.output, "edited_file", None) if getattr(edit_run, "output", None) is not None else None
        artifact = ExtendEditArtifact(
            edit_run_id=edit_run.id,
            status=str(edit_run.status),
            edited_file_id=getattr(edited_file, "id", None),
            document_url=getattr(edited_file, "presigned_url", None),
            output=output or None,
            usage=edit_run.usage.model_dump(by_alias=True) if getattr(edit_run, "usage", None) is not None else None,
            failure_reason=edit_run.failure_reason,
        )
        if artifact.status == "FAILED":
            raise RuntimeError(f"Extend edit failed: {artifact.failure_reason or 'Unknown failure'}")
        LOGGER.info(
            "Extend edit run completed: edit_run_id=%s output_url=%s duration=%.2fs",
            artifact.edit_run_id,
            artifact.document_url,
            perf_counter() - start,
        )
        return artifact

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
        start = perf_counter()
        LOGGER.info(
            "Extend async edit run started: file_id=%s instruction_chars=%s flatten_pdf=%s table_parsing=%s",
            file_id,
            len(instructions),
            flatten_pdf,
            table_parsing_enabled,
        )
        edit_run = await self._async_client.edit_runs.create_and_poll(
            file={"id": file_id},
            config={
                "instructions": instructions,
                "advanced_options": {
                    "flatten_pdf": flatten_pdf,
                    "table_parsing_enabled": table_parsing_enabled,
                },
            },
        )
        output = edit_run.output.model_dump(by_alias=True) if getattr(edit_run, "output", None) is not None else {}
        edited_file = getattr(edit_run.output, "edited_file", None) if getattr(edit_run, "output", None) is not None else None
        artifact = ExtendEditArtifact(
            edit_run_id=edit_run.id,
            status=str(edit_run.status),
            edited_file_id=getattr(edited_file, "id", None),
            document_url=getattr(edited_file, "presigned_url", None),
            output=output or None,
            usage=edit_run.usage.model_dump(by_alias=True) if getattr(edit_run, "usage", None) is not None else None,
            failure_reason=edit_run.failure_reason,
        )
        if artifact.status == "FAILED":
            raise RuntimeError(f"Extend edit failed: {artifact.failure_reason or 'Unknown failure'}")
        LOGGER.info(
            "Extend async edit run completed: edit_run_id=%s output_url=%s duration=%.2fs",
            artifact.edit_run_id,
            artifact.document_url,
            perf_counter() - start,
        )
        return artifact

    def download_artifact(self, document_url: str, destination: Path) -> Path:
        start = perf_counter()
        LOGGER.info("Extend artifact download started: %s -> %s", document_url, destination)
        destination.parent.mkdir(parents=True, exist_ok=True)

        if document_url.startswith("file://"):
            shutil.copyfile(document_url.replace("file://", ""), destination)
            LOGGER.info("Extend artifact download completed from file URL in %.2fs", perf_counter() - start)
            return destination

        response = httpx.get(document_url, follow_redirects=True, timeout=300.0)
        response.raise_for_status()
        destination.write_bytes(response.content)
        LOGGER.info("Extend artifact download completed in %.2fs", perf_counter() - start)
        return destination

    async def download_artifact_async(self, document_url: str, destination: Path) -> Path:
        start = perf_counter()
        LOGGER.info("Extend async artifact download started: %s -> %s", document_url, destination)
        destination.parent.mkdir(parents=True, exist_ok=True)

        if document_url.startswith("file://"):
            await asyncio.to_thread(shutil.copyfile, document_url.replace("file://", ""), destination)
            LOGGER.info("Extend async artifact download completed from file URL in %.2fs", perf_counter() - start)
            return destination

        async with httpx.AsyncClient(follow_redirects=True, timeout=300.0) as client:
            response = await client.get(document_url)
            response.raise_for_status()
        await asyncio.to_thread(destination.write_bytes, response.content)
        LOGGER.info("Extend async artifact download completed in %.2fs", perf_counter() - start)
        return destination


class FakeExtendService:
    def __init__(self, fixture_pdf: Path) -> None:
        self._fixture_pdf = fixture_pdf
        self.uploaded_paths: list[str] = []
        self.edit_calls: list[dict[str, Any]] = []
        self._uploaded_files: dict[str, Path] = {}

    def upload_file(self, path: Path) -> ExtendUploadArtifact:
        self.uploaded_paths.append(str(path))
        file_id = f"file-{path.stem}"
        self._uploaded_files[file_id] = path
        return ExtendUploadArtifact(
            file_id=file_id,
            file_name=path.name,
            file_type="PDF",
            presigned_url="file://" + str(path),
        )

    async def upload_file_async(self, path: Path) -> ExtendUploadArtifact:
        return self.upload_file(path)

    def get_file(self, file_id: str, *, raw_text: bool = True, markdown: bool = True) -> ExtendFileArtifact:
        raw = "Facility name ____________\nAn offshore source in federal waters? ___YES ___ NO"
        markdown_text = "Facility name ____________\n\nAn offshore source in federal waters? ___YES ___ NO"
        return ExtendFileArtifact(
            file_id=file_id,
            file_name="form.pdf",
            file_type="PDF",
            presigned_url="file://" + str(self._fixture_pdf),
            raw_text=raw if raw_text else "",
            markdown=markdown_text if markdown else "",
            response={"file": {"id": file_id}},
        )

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
        self.edit_calls.append(
            {
                "file_id": file_id,
                "instructions": instructions,
                "flatten_pdf": flatten_pdf,
                "table_parsing_enabled": table_parsing_enabled,
            }
        )
        return ExtendEditArtifact(
            edit_run_id=f"edr-{len(self.edit_calls)}",
            status="PROCESSED",
            edited_file_id="file-edited",
            document_url="file://" + str(self._uploaded_files.get(file_id, self._fixture_pdf)),
            output={
                "editedFile": {
                    "id": "file-edited",
                    "presignedUrl": "file://" + str(self._uploaded_files.get(file_id, self._fixture_pdf)),
                }
            },
            usage={"credits": 1},
            failure_reason=None,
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
        return self.edit_document(
            file_id,
            instructions,
            flatten_pdf=flatten_pdf,
            table_parsing_enabled=table_parsing_enabled,
            poll_interval_seconds=poll_interval_seconds,
            max_polls=max_polls,
        )

    def download_artifact(self, document_url: str, destination: Path) -> Path:
        destination.parent.mkdir(parents=True, exist_ok=True)
        if document_url.startswith("file://"):
            shutil.copyfile(document_url.replace("file://", ""), destination)
            return destination
        shutil.copyfile(self._fixture_pdf, destination)
        return destination

    async def download_artifact_async(self, document_url: str, destination: Path) -> Path:
        return self.download_artifact(document_url, destination)
