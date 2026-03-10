from __future__ import annotations

import base64
import json
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Any, Iterable

from dotenv import load_dotenv
from openai import OpenAI


ROOT = Path(__file__).resolve().parents[3]
load_dotenv(ROOT / ".env")
LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)

EXTEND_SCHEMA_EXAMPLE = {
    "fields": [
        "Policy number: a short text field for the policyholder's unique ID.",
        "Policyholder first name: a text field for the first name.",
        "Permanent address change: a checkbox to tick if the address given is a permanent change.",
        "Patient sex (Male): a checkbox to indicate the patient's sex is Male.",
]}

@dataclass(frozen=True)
class FieldExtraction:
    field_key: str
    value: str
    confidence: float
    reasoning_summary: str
    source_ids: list[str]


@dataclass(frozen=True)
class InstructionGenerationResult:
    fields: list[FieldExtraction]
    edit_instructions: str


@dataclass(frozen=True)
class FormSchemaDetectionResult:
    schema_payload: dict[str, Any]
    raw_payload: dict[str, Any]


def _clean_json_payload(content: str) -> dict[str, Any]:
    normalized = content.strip()
    if not normalized:
        raise ValueError("LLM response was empty.")
    if normalized.startswith("```"):
        fence_match = normalized.split("```")
        if len(fence_match) >= 3:
            normalized = fence_match[1]
        normalized = normalized.strip()
        if normalized.startswith("json"):
            normalized = normalized[4:].strip()
    try:
        payload = json.loads(normalized)
    except json.JSONDecodeError:
        start = normalized.find("{")
        end = normalized.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise
        payload = json.loads(normalized[start : end + 1])
    if not isinstance(payload, dict):
        raise ValueError("LLM response was not a JSON object.")
    return payload


def _slugify(value: str) -> str:
    normalized = "".join(character.lower() if character.isalnum() else "-" for character in value).strip("-")
    while "--" in normalized:
        normalized = normalized.replace("--", "-")
    return normalized or "field"


def _normalize_whitespace(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().lower()


def _extract_chat_content(response: Any) -> str:
    return response.choices[0].message.content or ""


def _text_contains_anchor(document_text: str, anchor_text: str) -> bool:
    return bool(anchor_text.strip()) and _normalize_whitespace(anchor_text) in _normalize_whitespace(document_text)


def _normalize_form_schema_payload(
    raw_payload: dict[str, Any],
    document_text: str,
    require_anchor_match: bool = True,
) -> dict[str, Any]:
    normalized_fields: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    allowed_types = {
        "text",
        "boolean_checkbox",
        "single_select_checkbox_group",
        "multi_select_checkbox_group",
        "masked_text",
    }

    for index, item in enumerate(raw_payload.get("fields", []), start=1):
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or item.get("description") or "").strip()
        anchor_text = str(item.get("anchor_text") or "").strip()
        if not label:
            continue
        if require_anchor_match and not _text_contains_anchor(document_text, anchor_text or label):
            continue
        field_type = str(item.get("type") or "text").strip().lower()
        if field_type not in allowed_types:
            field_type = "text"
        options = [str(option).strip() for option in item.get("options", []) if str(option).strip()]
        page_value = item.get("page")
        try:
            page = max(1, int(page_value))
        except (TypeError, ValueError):
            page = 1
        section = str(item.get("section") or f"Page {page}").strip()
        base_key = _slugify(str(item.get("key") or label))
        seen[base_key] = seen.get(base_key, 0) + 1
        key = base_key if seen[base_key] == 1 else f"{base_key}-{seen[base_key]}"
        normalized_fields.append(
            {
                "key": key,
                "section": section,
                "label": label,
                "type": field_type,
                "page": page,
                "renderMode": "checkbox" if "checkbox" in field_type else "inline",
                "options": options or None,
                "anchorText": anchor_text or label,
                "extendFieldType": str(item.get("extend_edit:field_type") or "").strip() or None,
                "extendPageIndex": item.get("extend_edit:page_index"),
                "textEditOptions": item.get("extend_edit:text_edit_options")
                if isinstance(item.get("extend_edit:text_edit_options"), dict)
                else None,
                "parts": None,
                "repeatable": False,
                "rowSchema": None,
            }
        )

    return {"fields": normalized_fields}


def _chunked(items: list[dict[str, Any]], size: int) -> Iterable[list[dict[str, Any]]]:
    for index in range(0, len(items), size):
        yield items[index : index + size]


class InstructionService:
    def generate(self, fields: list[dict[str, Any]]) -> InstructionGenerationResult:
        raise NotImplementedError


class FormSchemaService:
    def detect(self, form_path: Path) -> FormSchemaDetectionResult:
        raise NotImplementedError


class OpenAIFormSchemaService(FormSchemaService):
    def __init__(
        self,
        api_key: str | None = None,
        model: str = "gpt-5.2",
    ) -> None:
        self._api_key = api_key or os.getenv("OPENAI_API_KEY")
        if not self._api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured.")
        self._client = OpenAI(api_key=self._api_key)
        self._model = model

    def detect(self, form_path: Path) -> FormSchemaDetectionResult:
        start = perf_counter()
        LOGGER.info("LLM form schema detection started: file=%s", form_path.name)

        with form_path.open("rb") as f:
            data = f.read()
        base64_string = base64.b64encode(data).decode("utf-8")
        filename = form_path.name
        file_data = f"data:application/pdf;base64,{base64_string}"

        response = self._client.responses.create(
            model=self._model,
            temperature=0,
            text={"format": {"type": "json_object"}},
            input=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "input_file",
                            "filename": filename,
                            "file_data": file_data,
                        },
                        {
                            "type": "input_text",
                            "text": (
                                "Inspect this uploaded permit form file directly and return only JSON with a top-level 'fields' array. "
                                "Do not summarize the document. Do not return prose. "
                                "Extract the logical fillable fields a reviewer would complete from the file itself. "
                                "Never invent generic fields that are not visible in the file. "
                                "Focus on underlined blanks, masked text fields, yes/no checkboxes, single-select checkbox groups, and multi-select checkbox groups. "
                                "Multi-check groups are critical: if multiple boxes can be checked, return a single field with type 'multi_select_checkbox_group' and list every visible option in order. "
                                "Rules: "
                                "1. label must match visible file text. "
                                "2. Be specific about what type of field it is. Check box, radio button, dropdown, text field, etc. "
                                "4. Be concise but accurate."
                                "If it relates to other fields, mention it in the description briefly"
                                "Use these Extend examples as style references for field metadata: "
                                + json.dumps(EXTEND_SCHEMA_EXAMPLE)
                            ),
                        },
                    ],
                }
            ],
        )
        raw_response_text = getattr(response, "output_text", "") or ""
        print(raw_response_text)
        try:
            raw_payload = _clean_json_payload(raw_response_text or "{}")
        except Exception:
            LOGGER.exception(
                "LLM form schema detection JSON parse failed: file=%s raw_response=%s",
                form_path.name,
                (raw_response_text or "<empty>")[:4000],
            )
            raise
        schema_payload = _normalize_form_schema_payload(
            raw_payload,
            document_text="",
            require_anchor_match=False,
        )
        if not schema_payload["fields"]:
            LOGGER.warning(
                "LLM form schema detection produced no normalized fields: file=%s raw=%s",
                form_path.name,
                json.dumps(raw_payload)[:2000],
            )
        LOGGER.info(
            "LLM form schema detection completed: file=%s fields=%s duration=%.2fs",
            form_path.name,
            len(schema_payload["fields"]),
            perf_counter() - start,
        )
        return FormSchemaDetectionResult(
            schema_payload=schema_payload,
            raw_payload=raw_payload,
        )


class OpenAIInstructionService(InstructionService):
    def __init__(
        self,
        api_key: str | None = None,
        model: str = "gpt-4.1-mini",
        batch_size: int = 18,
    ) -> None:
        self._api_key = api_key or os.getenv("OPENAI_API_KEY")
        if not self._api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured.")
        self._client = OpenAI(api_key=self._api_key)
        self._model = model
        self._batch_size = batch_size

    def _extract_fields_batch(self, fields: list[dict[str, Any]]) -> list[FieldExtraction]:
        start = perf_counter()
        LOGGER.info("LLM field extraction batch started: fields=%s", len(fields))
        response = self._client.chat.completions.create(
            model=self._model,
            temperature=0,
            response_format={"type": "json_object"},
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You extract form field values from retrieved evidence. "
                        "Use only the provided evidence. If the value is unknown, return an empty string. "
                        "Return JSON with a top-level 'fields' array. Each item must contain "
                        "field_key, value, confidence (0 to 1), reasoning_summary, and source_ids. "
                        "For single-select or boolean checkboxes, return the selected option label exactly. "
                        "For multi-select checkbox groups, return every selected option label joined by ' | ' in the document's label wording."
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "fields": fields,
                            "instructions": {
                                "checkbox_or_radio_values": (
                                    "Return the exact selected option label. "
                                    "For multi-select checkbox groups, join all selected option labels with ' | '."
                                ),
                                "unknown_values": "Use an empty string and confidence 0.",
                            },
                        },
                        indent=2,
                    ),
                },
            ],
        )
        content = response.choices[0].message.content or "{}"
        payload = _clean_json_payload(content)
        extractions: list[FieldExtraction] = []
        for item in payload.get("fields", []):
            field_key = str(item.get("field_key", "")).strip()
            if not field_key:
                continue
            extractions.append(
                FieldExtraction(
                    field_key=field_key,
                    value=str(item.get("value", "") or "").strip(),
                    confidence=max(0.0, min(1.0, float(item.get("confidence", 0.0) or 0.0))),
                    reasoning_summary=str(item.get("reasoning_summary", "") or "").strip(),
                    source_ids=[str(source_id) for source_id in item.get("source_ids", [])],
                )
            )
        LOGGER.info(
            "LLM field extraction batch completed: extracted=%s duration=%.2fs",
            len(extractions),
            perf_counter() - start,
        )
        return extractions

    def _generate_edit_instructions(self, fields: list[FieldExtraction], metadata: dict[str, dict[str, Any]]) -> str:
        editable_fields = [
            {
                "field": metadata.get(field.field_key, {}).get("description", field.field_key),
                "value": field.value,
                "type": metadata.get(field.field_key, {}).get("type", "text"),
                "options": metadata.get(field.field_key, {}).get("options", []),
            }
            for field in fields
            if field.value
        ]

        if not editable_fields:
            LOGGER.info("LLM instruction generation skipped: no editable fields")
            return "Leave the PDF unchanged because no supported values were found."

        start = perf_counter()
        LOGGER.info("LLM instruction generation started: editable_fields=%s", len(editable_fields))
        response = self._client.chat.completions.create(
            model=self._model,
            temperature=0,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Convert extracted field values into plain-language PDF editing instructions for Extend. "
                        "Write short imperative lines only. "
                        "For text or masked fields: Fill \"<field>\" with \"<value>\". "
                        "For boolean checkboxes: Check only the selected option and leave the opposite option unchecked. "
                        "For single-select checkbox groups: Check only the selected option and leave every other option unchecked. "
                        "For multi-select checkbox groups: Check every selected option and explicitly say to leave all other options unchecked. "
                        "Multi-select checkbox groups are critical. Be explicit and exhaustive."
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps({"fields": editable_fields}, indent=2),
                },
            ],
        )
        instructions = (response.choices[0].message.content or "").strip()
        LOGGER.info(
            "LLM instruction generation completed: instruction_chars=%s duration=%.2fs",
            len(instructions),
            perf_counter() - start,
        )
        return instructions

    def generate(self, fields: list[dict[str, Any]]) -> InstructionGenerationResult:
        start = perf_counter()
        LOGGER.info("LLM generation pipeline started: fields=%s batch_size=%s", len(fields), self._batch_size)
        extracted: list[FieldExtraction] = []
        metadata = {
            field["field_key"]: {
                "description": field["description"],
                "type": field.get("type", "text"),
                "options": field.get("options", []),
            }
            for field in fields
        }

        for batch in _chunked(fields, self._batch_size):
            extracted.extend(self._extract_fields_batch(batch))

        edit_instructions = self._generate_edit_instructions(extracted, metadata)
        LOGGER.info(
            "LLM generation pipeline completed: extracted=%s duration=%.2fs",
            len(extracted),
            perf_counter() - start,
        )
        return InstructionGenerationResult(fields=extracted, edit_instructions=edit_instructions)


class FakeInstructionService(InstructionService):
    def generate(self, fields: list[dict[str, Any]]) -> InstructionGenerationResult:
        extracted: list[FieldExtraction] = []
        edits: list[dict[str, str]] = []

        for field in fields:
            evidence = field.get("evidence", [])
            primary = evidence[0] if evidence else None
            description = str(field["description"])
            lowered = description.lower()
            if primary:
                value = "YES" if "checkbox" in str(field.get("type", "")).lower() else primary["excerpt"][:60].strip()
                source_ids = [primary["citation_id"]]
                reasoning = f"Used the top-ranked snippet from {primary['document_name']}."
                confidence = 0.66
            elif "facility name" in lowered:
                value = "Midwest Petrochemical Solutions, Inc."
                source_ids = []
                reasoning = "Used the fallback fake value for facility name."
                confidence = 0.5
            else:
                value = ""
                source_ids = []
                reasoning = "No supporting evidence was provided."
                confidence = 0.0

            extracted.append(
                FieldExtraction(
                    field_key=field["field_key"],
                    value=value,
                    confidence=confidence,
                    reasoning_summary=reasoning,
                    source_ids=source_ids,
                )
            )
            if value:
                edits.append({"field": description, "value": value})

        return InstructionGenerationResult(
            fields=extracted,
            edit_instructions=json.dumps({"edits": edits}, indent=2),
        )


class FakeFormSchemaService(FormSchemaService):
    def detect(self, form_path: Path) -> FormSchemaDetectionResult:
        raw_payload = {
            "fields": [
                {
                    "key": "facility_name",
                    "label": "Facility name",
                    "anchor_text": "Facility name ____________",
                    "type": "text",
                    "page": 1,
                    "section": "Section A",
                    "options": [],
                },
                {
                    "key": "offshore_source_federal_waters",
                    "label": "An offshore source in federal waters?",
                    "anchor_text": "An offshore source in federal waters? ___YES ___ NO",
                    "type": "boolean_checkbox",
                    "options": ["YES", "NO"],
                    "page": 1,
                    "section": "Section C",
                },
            ]
        }
        return FormSchemaDetectionResult(
            schema_payload=_normalize_form_schema_payload(
                raw_payload,
                document_text="Facility name ____________\nAn offshore source in federal waters? ___YES ___ NO",
            ),
            raw_payload=raw_payload,
        )
