"use client";

import React from "react";
import { startTransition, useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";

const PdfEmbed = dynamic(
  () => import("@/components/pdf-embed").then((m) => m.PdfEmbed),
  { ssr: false }
);

import type {
  CaseRecord,
  DocumentPreviewPage,
  FieldAnswer,
  FieldDefinition,
  PreviewStatus,
  TableRow
} from "@/lib/contracts";

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000";

function schemaLookup(schema: FieldDefinition[]) {
  return Object.fromEntries(schema.map((field) => [field.key, field]));
}

function fieldKeyFromLabel(label: string) {
  return label.trim().toLowerCase().replace(/\s+/g, "_");
}

function collapseUnderscoreRuns(value: string) {
  return value.replace(/_+/g, "_");
}

function titleCaseFieldKey(fieldKey: string) {
  return fieldKey
    .replaceAll(/[._-]/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .replace(/\b\w/g, (character) => character.toUpperCase());
}

function normalizeFieldType(type: string | undefined, value: FieldAnswer["value"]): FieldDefinition["type"] {
  const normalizedType = (type ?? "text").toLowerCase();
  if (normalizedType === "single_select_checkbox_group" || normalizedType === "yes_no_checkbox_group") {
    return "enum_checkbox_group";
  }
  if (normalizedType === "multi_select_checkbox_group") {
    return "multi_select_checkbox";
  }
  if (normalizedType === "masked_text") {
    return "text";
  }
  if (
    normalizedType === "boolean_checkbox" ||
    normalizedType === "enum_checkbox_group" ||
    normalizedType === "multi_select_checkbox" ||
    normalizedType === "table_rows"
  ) {
    return normalizedType;
  }
  if (normalizedType === "date_field" || normalizedType === "date") {
    return "date";
  }
  if (Array.isArray(value) && (value.length === 0 || typeof value[0] === "string")) {
    return "multi_select_checkbox";
  }
  if (typeof value === "boolean") {
    return "boolean_checkbox";
  }
  return "text";
}

function fallbackDefinition(field: FieldAnswer): FieldDefinition {
  return {
    key: field.fieldKey,
    section: "Recovered",
    label: titleCaseFieldKey(field.fieldKey),
    type: normalizeFieldType("text", field.value),
    page: 1,
    renderMode: "inline",
    options: undefined,
    parts: undefined,
    repeatable: false,
    rowSchema: undefined
  };
}

function inferSection(label: string) {
  const match = label.match(/^\s*([A-M])\./);
  return match?.[1] ?? "Recovered";
}

function renderModeForType(type: FieldDefinition["type"]): FieldDefinition["renderMode"] {
  if (type === "boolean_checkbox" || type === "enum_checkbox_group" || type === "multi_select_checkbox") {
    return "checkbox";
  }
  if (type === "table_rows") {
    return "table";
  }
  if (type === "multiline_text") {
    return "block";
  }
  return "inline";
}

function normalizeSchemaDefinition(
  definition: Partial<FieldDefinition> & { label?: string; key?: string; type?: string },
  fields: FieldAnswer[]
): FieldDefinition | null {
  const label = definition.label?.trim() || "";
  const candidateKey = (definition.key?.trim() || (label ? fieldKeyFromLabel(label) : "")).trim();
  const matchingField = fields.find(
    (field) => collapseUnderscoreRuns(field.fieldKey) === collapseUnderscoreRuns(candidateKey)
  );
  const key = (matchingField?.fieldKey || candidateKey).trim();

  if (!label && !key) {
    return null;
  }

  const fieldValue = matchingField?.value ?? "";
  const type = normalizeFieldType(definition.type, fieldValue);

  return {
    key: key || matchingField?.fieldKey || "recovered_field",
    section: definition.section?.trim() || inferSection(label || key),
    label: label || titleCaseFieldKey(key || matchingField?.fieldKey || "recovered_field"),
    type,
    page: typeof definition.page === "number" && Number.isFinite(definition.page) ? definition.page : 1,
    renderMode: definition.renderMode ?? renderModeForType(type),
    options: definition.options,
    parts: definition.parts,
    repeatable: definition.repeatable ?? false,
    rowSchema: definition.rowSchema
  };
}

function mergeSchemaWithFields(schema: FieldDefinition[], fields: FieldAnswer[]) {
  const merged = schema
    .map((definition) => normalizeSchemaDefinition(definition, fields))
    .filter((definition): definition is FieldDefinition => definition !== null);
  const knownKeys = new Set(merged.map((field) => field.key));

  for (const field of fields) {
    if (!knownKeys.has(field.fieldKey)) {
      merged.push(fallbackDefinition(field));
    }
  }

  return merged;
}

function findField(fields: FieldAnswer[], fieldKey: string) {
  return fields.find((field) => field.fieldKey === fieldKey) ?? fields[0];
}

function formatTimestamp(value: string) {
  const date = new Date(value);
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const month = months[date.getUTCMonth()] ?? "Jan";
  const day = date.getUTCDate();
  const year = date.getUTCFullYear();
  const hours24 = date.getUTCHours();
  const minutes = String(date.getUTCMinutes()).padStart(2, "0");
  const meridiem = hours24 >= 12 ? "PM" : "AM";
  const hours12 = hours24 % 12 || 12;

  return `${month} ${day}, ${year}, ${hours12}:${minutes} ${meridiem} UTC`;
}

function normalizeEditedValue(value: FieldAnswer["value"]) {
  if (typeof value === "boolean") {
    return value ? "yes" : "no";
  }

  if (Array.isArray(value)) {
    if (value.length === 0) {
      return "";
    }

    if (typeof value[0] === "string") {
      return (value as string[]).join(",");
    }

    return `${value.length} rows`;
  }

  return String(value);
}

function stringArrayValue(value: FieldAnswer["value"]) {
  return Array.isArray(value) && (value.length === 0 || typeof value[0] === "string")
    ? (value as string[])
    : [];
}

function MetricCard({ label, value }: { label: string; value: string }) {
  return (
    <div className="summaryMetric">
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

function groupDefinitions(schema: FieldDefinition[]) {
  return schema.reduce<Record<string, FieldDefinition[]>>((groups, field) => {
    groups[field.section] = [...(groups[field.section] ?? []), field];
    return groups;
  }, {});
}

function previewStatusLabel(status: PreviewStatus) {
  switch (status) {
    case "rendering":
      return "Rendering preview";
    case "stale":
      return "Preview stale";
    case "error":
      return "Preview error";
    default:
      return "Preview ready";
  }
}

function previewStatusClassName(status: PreviewStatus) {
  switch (status) {
    case "rendering":
      return "statusPillRendering";
    case "stale":
      return "statusPillWarning";
    case "error":
      return "statusPillError";
    default:
      return "statusPillAccepted";
  }
}

function resolveArtifactUrl(url: string, version: number) {
  const base = API_BASE_URL.replace(/\/$/, "");
  const resolvedUrl = url.startsWith("http") ? url : `${base}${url.startsWith("/") ? url : `/${url}`}`;
  const separator = resolvedUrl.includes("?") ? "&" : "?";
  return `${resolvedUrl}${separator}v=${version}`;
}

function CitationList({ field }: { field: FieldAnswer }) {
  if (field.citations.length === 0) {
    return <p className="emptyState">No evidence captured yet.</p>;
  }

  return (
    <div className="inspectorList">
      {field.citations.map((citation) => (
        <article key={citation.id} className="inspectorCard">
          <div className="inspectorCardHeader">
            <strong>{citation.documentName}</strong>
            <span>{citation.pageHint ?? citation.section}</span>
          </div>
          <p className="inspectorSection">{citation.section}</p>
          <p>{citation.excerpt}</p>
        </article>
      ))}
    </div>
  );
}

function sourceDocumentSummary(field: FieldAnswer) {
  const documents = new Map<string, number>();

  for (const citation of field.citations) {
    documents.set(citation.documentName, (documents.get(citation.documentName) ?? 0) + 1);
  }

  for (const part of field.parts ?? []) {
    for (const citation of part.citations) {
      documents.set(citation.documentName, (documents.get(citation.documentName) ?? 0) + 1);
    }
  }

  return Array.from(documents.entries()).map(([name, count]) => ({ name, count }));
}

function ConflictList({ field }: { field: FieldAnswer }) {
  if (field.conflicts.length === 0) {
    return <p className="emptyState">No competing values detected for this field.</p>;
  }

  return (
    <div className="inspectorList">
      {field.conflicts.map((conflict) => (
        <article key={conflict.id} className="inspectorCard inspectorCardWarning">
          <div className="inspectorCardHeader">
            <strong>{conflict.candidateValue}</strong>
            <span>{conflict.source}</span>
          </div>
          <p>{conflict.summary}</p>
        </article>
      ))}
    </div>
  );
}

function StringEditor({
  field,
  onChange
}: {
  field: FieldAnswer;
  onChange: (value: string) => void;
}) {
  const value = typeof field.value === "string" ? field.value : field.normalizedValue;
  const multiline = field.fieldKey.includes("restrictions") || field.fieldKey.includes("information");

  if (multiline) {
    return (
      <textarea
        aria-label="Field value"
        className="editorTextarea"
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    );
  }

  return (
    <input
      aria-label="Field value"
      className="editorInput"
      type="text"
      value={value}
      onChange={(event) => onChange(event.target.value)}
    />
  );
}

function BooleanEditor({
  field,
  onChange
}: {
  field: FieldAnswer;
  onChange: (value: boolean) => void;
}) {
  return (
    <div className="toggleGroup">
      {[true, false].map((option) => (
        <button
          key={String(option)}
          type="button"
          className={`toggleButton ${field.value === option ? "toggleButtonActive" : ""}`}
          onClick={() => onChange(option)}
        >
          {option ? "Yes" : "No"}
        </button>
      ))}
    </div>
  );
}

function EnumEditor({
  field,
  definition,
  onChange
}: {
  field: FieldAnswer;
  definition: FieldDefinition;
  onChange: (value: string) => void;
}) {
  return (
    <div className="choiceGrid">
      {(definition.options ?? []).map((option) => (
        <button
          key={option}
          type="button"
          className={`choiceButton ${field.value === option ? "choiceButtonActive" : ""}`}
          onClick={() => onChange(option)}
        >
          {option.replaceAll("_", " ")}
        </button>
      ))}
    </div>
  );
}

function MultiSelectEditor({
  field,
  definition,
  onChange
}: {
  field: FieldAnswer;
  definition: FieldDefinition;
  onChange: (value: string[]) => void;
}) {
  const selected = new Set(stringArrayValue(field.value));

  return (
    <div className="choiceGrid">
      {(definition.options ?? []).map((option) => {
        const active = selected.has(option);
        return (
          <button
            key={option}
            type="button"
            className={`choiceButton ${active ? "choiceButtonActive" : ""}`}
            onClick={() => {
              const next = new Set(selected);
              if (active) {
                next.delete(option);
              } else {
                next.add(option);
              }

              onChange(Array.from(next));
            }}
          >
            {option.replaceAll("_", " ")}
          </button>
        );
      })}
    </div>
  );
}

function TableEditor({
  field,
  definition,
  onChange
}: {
  field: FieldAnswer;
  definition: FieldDefinition;
  onChange: (value: TableRow[]) => void;
}) {
  const rows = Array.isArray(field.value) ? (field.value as TableRow[]) : [];
  const columns = definition.rowSchema ?? [];

  return (
    <div className="tableEditor">
      <table className="editorTable">
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column.key}>{column.label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, rowIndex) => (
            <tr key={`${field.fieldKey}-${rowIndex}`}>
              {columns.map((column) => (
                <td key={column.key}>
                  <input
                    aria-label={`${column.label} ${rowIndex + 1}`}
                    className="editorInput"
                    type="text"
                    value={row[column.key] ?? ""}
                    onChange={(event) => {
                      const next = rows.map((currentRow, currentIndex) =>
                        currentIndex === rowIndex
                          ? { ...currentRow, [column.key]: event.target.value }
                          : currentRow
                      );

                      onChange(next);
                    }}
                  />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Inspector({
  fields,
  schema,
  onSelectField,
  field,
  definition,
  onFieldChange
}: {
  fields: FieldAnswer[];
  schema: FieldDefinition[];
  onSelectField: (fieldKey: string) => void;
  field: FieldAnswer;
  definition: FieldDefinition;
  onFieldChange: (fieldKey: string, value: FieldAnswer["value"]) => void;
}) {
  const safeField =
    field ??
    ({
      fieldKey: "recovered_field",
      value: "",
      normalizedValue: "",
      confidence: 0,
      status: "proposed",
      citations: [],
      conflicts: [],
      reasoningSummary: "No field data is available for this experiment.",
      parts: []
    } satisfies FieldAnswer);
  const safeDefinition = definition ?? fallbackDefinition(safeField);
  const grouped = groupDefinitions(schema);
  const byKey = Object.fromEntries(fields.map((item) => [item.fieldKey, item]));
  const documents = sourceDocumentSummary(safeField);

  return (
    <aside className="inspectorPane">
      <section className="inspectorSectionBlock">
        <div className="sectionHeaderRow">
          <h4>Fields</h4>
          <span>{schema.length}</span>
        </div>
        <div className="fieldNavList">
          {Object.entries(grouped).map(([section, items]) => (
            <div key={section} className="fieldNavGroup">
              <p className="fieldNavSection">Section {section}</p>
              {items.map((item) => (
                <button
                  key={item.key}
                  type="button"
                  className={`fieldNavButton ${item.key === safeField.fieldKey ? "fieldNavButtonActive" : ""}`}
                  onClick={() => onSelectField(item.key)}
                >
                  <span>{item.label}</span>
                  <small>{byKey[item.key]?.status ?? "proposed"}</small>
                </button>
              ))}
            </div>
          ))}
        </div>
      </section>

      <div className="inspectorHeader">
        <div>
          <p className="topbarEyebrow">Selected field</p>
          <h3>{safeDefinition.label}</h3>
        </div>
        <span className={`statusPill statusPill${safeField.status[0]?.toUpperCase() ?? "P"}${safeField.status.slice(1)}`}>
          {safeField.status}
        </span>
      </div>

      <div className="inspectorMeta">
        <MetricCard label="Section" value={safeDefinition.section} />
        <MetricCard label="Page" value={String(safeDefinition.page)} />
        <MetricCard label="Confidence" value={`${Math.round(safeField.confidence * 100)}%`} />
      </div>

      <div className="inspectorActions">
        <button
          type="button"
          className="ghostButton"
          onClick={() => onFieldChange(safeField.fieldKey, typeof safeField.value === "boolean" ? false : "")}
        >
          Clear field
        </button>
      </div>

      <section className="inspectorSectionBlock">
        <h4>Edit value</h4>
        {safeDefinition.type === "boolean_checkbox" ? (
          <BooleanEditor field={safeField} onChange={(value) => onFieldChange(safeField.fieldKey, value)} />
        ) : null}
        {safeDefinition.type === "enum_checkbox_group" ? (
          <EnumEditor
            field={safeField}
            definition={safeDefinition}
            onChange={(value) => onFieldChange(safeField.fieldKey, value)}
          />
        ) : null}
        {safeDefinition.type === "multi_select_checkbox" ? (
          <MultiSelectEditor
            field={safeField}
            definition={safeDefinition}
            onChange={(value) => onFieldChange(safeField.fieldKey, value)}
          />
        ) : null}
        {safeDefinition.type === "table_rows" ? (
          <TableEditor
            field={safeField}
            definition={safeDefinition}
            onChange={(value) => onFieldChange(safeField.fieldKey, value)}
          />
        ) : null}
        {!["boolean_checkbox", "enum_checkbox_group", "multi_select_checkbox", "table_rows"].includes(
          safeDefinition.type
        ) ? (
          <StringEditor field={safeField} onChange={(value) => onFieldChange(safeField.fieldKey, value)} />
        ) : null}
      </section>

      <section className="inspectorSectionBlock">
        <h4>Reasoning</h4>
        <p className="inspectorText">{safeField.reasoningSummary}</p>
      </section>

      <section className="inspectorSectionBlock">
        <div className="sectionHeaderRow">
          <h4>Source documents</h4>
          <span>{documents.length}</span>
        </div>
        {documents.length > 0 ? (
          <div className="sourceDocList">
            {documents.map((document) => (
              <div key={document.name} className="sourceDocPill">
                <strong>{document.name}</strong>
                <span>{document.count} citation{document.count === 1 ? "" : "s"}</span>
              </div>
            ))}
          </div>
        ) : (
          <p className="emptyState">No source documents are attached to this field yet.</p>
        )}
      </section>

      <section className="inspectorSectionBlock">
        <div className="sectionHeaderRow">
          <h4>Evidence</h4>
          <span>{safeField.citations.length} sources</span>
        </div>
        <CitationList field={safeField} />
      </section>

      <section className="inspectorSectionBlock">
        <div className="sectionHeaderRow">
          <h4>Conflicts</h4>
          <span>{safeField.conflicts.length}</span>
        </div>
        <ConflictList field={safeField} />
      </section>
    </aside>
  );
}

function ReviewDownloadPane({
  caseRecord,
  fields,
  previewUrl,
  previewVersion,
  previewStatus
}: {
  caseRecord: CaseRecord;
  fields: FieldAnswer[];
  previewUrl: string;
  previewVersion: number;
  previewStatus: PreviewStatus;
}) {
  const populatedFields = fields.filter((field) => String(field.value ?? "").trim() !== "").length;
  const citedFields = fields.filter((field) => field.citations.length > 0).length;
  const downloadUrl = resolveArtifactUrl(previewUrl, previewVersion);

  return (
    <section className="documentPane reviewSummaryPane">
      <div className="reviewSummaryCard">
        <p className="topbarEyebrow">PDF output</p>
        <h4>Review fields here, then download the rendered PDF</h4>
        <p className="panelText">
          Inline preview is disabled for now. The backend still generates the Reducto-rendered PDF artifact for this
          run.
        </p>
        <div className="metricGrid">
          <MetricCard label="Detected fields" value={String(caseRecord.totalFields)} />
          <MetricCard label="Populated values" value={String(populatedFields)} />
          <MetricCard label="Fields with evidence" value={String(citedFields)} />
        </div>
        <div className="reviewSummaryActions">
          <a className="primaryButton" href={downloadUrl} download={`form-${caseRecord.id}.pdf`}>
            Download PDF
          </a>
          <span className={`statusPill ${previewStatusClassName(previewStatus)}`}>{previewStatusLabel(previewStatus)}</span>
        </div>
      </div>
    </section>
  );
}

export function ReviewWorkspace({
  templateHtml: _templateHtml,
  caseRecord,
  initialFields,
  schema,
  pages: _pages,
  previewPdfUrl,
  previewVersion,
  previewStatus,
  onBack
}: {
  templateHtml: string;
  caseRecord: CaseRecord;
  initialFields: FieldAnswer[];
  schema: FieldDefinition[];
  pages: DocumentPreviewPage[];
  previewPdfUrl: string;
  previewVersion: number;
  previewStatus: PreviewStatus;
  onBack?: () => void;
}) {
  const [caseState, setCaseState] = useState<CaseRecord>(caseRecord);
  const [fields, setFields] = useState<FieldAnswer[]>(initialFields);
  const [selectedFieldKey, setSelectedFieldKey] = useState(initialFields[0]?.fieldKey ?? "");
  const [previewUrl, setPreviewUrl] = useState(previewPdfUrl);
  const [previewVersionState, setPreviewVersionState] = useState(previewVersion);
  const [previewStatusState, setPreviewStatusState] = useState<PreviewStatus>(previewStatus);
  const [isSaving, setIsSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [inspectorWidth, setInspectorWidth] = useState(580);
  const isDragging = useRef(false);
  const dragStartX = useRef(0);
  const dragStartWidth = useRef(0);

  useEffect(() => {
    function onMouseMove(e: MouseEvent) {
      if (!isDragging.current) return;
      const delta = dragStartX.current - e.clientX;
      setInspectorWidth(Math.max(320, Math.min(960, dragStartWidth.current + delta)));
    }
    function onMouseUp() {
      isDragging.current = false;
    }
    document.addEventListener("mousemove", onMouseMove);
    document.addEventListener("mouseup", onMouseUp);
    return () => {
      document.removeEventListener("mousemove", onMouseMove);
      document.removeEventListener("mouseup", onMouseUp);
    };
  }, []);

  function onResizeStart(e: React.MouseEvent) {
    isDragging.current = true;
    dragStartX.current = e.clientX;
    dragStartWidth.current = inspectorWidth;
    e.preventDefault();
  }

  const normalizedSchema = mergeSchemaWithFields(schema, fields);
  const definitions = schemaLookup(normalizedSchema);
  const selectedField = fields.length > 0 ? findField(fields, selectedFieldKey) : null;
  const selectedDefinition = selectedField
    ? definitions[selectedField.fieldKey] ?? fallbackDefinition(selectedField)
    : null;
  const reviewedFieldCount = fields.filter((field) => field.status !== "proposed").length;
  const canSave = previewStatusState === "stale" || previewStatusState === "error";

  function onFieldChange(fieldKey: string, value: FieldAnswer["value"]) {
    startTransition(() => {
      setFields((current) =>
        current.map((field) =>
          field.fieldKey === fieldKey
            ? {
                ...field,
                value,
                normalizedValue: normalizeEditedValue(value),
                status: "edited"
              }
            : field
        )
      );
      setPreviewStatusState("stale");
      setSaveError(null);
    });
  }

  function onSelectField(fieldKey: string) {
    startTransition(() => {
      setSelectedFieldKey(fieldKey);
    });
  }

  async function onSaveReview() {
    if (isSaving) {
      return;
    }

    setIsSaving(true);
    setSaveError(null);
    setPreviewStatusState("rendering");

    try {
      const response = await fetch(`${API_BASE_URL}/cases/${caseState.id}/render-review`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json"
        },
        body: JSON.stringify({ fields })
      });

      if (!response.ok) {
        throw new Error(`Save failed with status ${response.status}.`);
      }

      const payload = (await response.json()) as {
        case: CaseRecord;
        fields: { fields: FieldAnswer[] };
        previewPdfUrl: string;
        previewVersion: number;
        previewStatus: PreviewStatus;
      };

      setCaseState(payload.case);
      setFields(payload.fields.fields);
      setPreviewUrl(payload.previewPdfUrl);
      setPreviewVersionState(payload.previewVersion);
      setPreviewStatusState(payload.previewStatus);
    } catch (cause) {
      setPreviewStatusState("error");
      setSaveError(cause instanceof Error ? cause.message : "Unable to save review.");
    } finally {
      setIsSaving(false);
    }
  }

  return (
    <div className="workspaceShell reviewWorkspaceShell">
      <section className="workspaceHeaderBar">
        <div className="headerBrand">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src="/interface-inverse.webp" alt="interfAce" className="brandLogo" />
          <div>
            <p className="topbarEyebrow">Review</p>
            <h3>{caseState.title}</h3>
            <p className="workspaceMetaLine">
              {reviewedFieldCount}/{caseState.totalFields} fields reviewed • updated {formatTimestamp(caseState.updatedAt)}
            </p>
          </div>
        </div>
        <div className="pageControls">
          {onBack ? (
            <button type="button" className="ghostButton" onClick={onBack}>
              ← Back
            </button>
          ) : null}
          <span className={`statusPill ${previewStatusClassName(previewStatusState)}`}>
            {previewStatusLabel(previewStatusState)}
          </span>
          <button
            type="button"
            className="ghostButton"
            onClick={() => void onSaveReview()}
            disabled={isSaving || !canSave}
          >
            {isSaving ? "Saving..." : "Save review"}
          </button>
          <a
            className="primaryButton"
            href={resolveArtifactUrl(previewUrl, previewVersionState)}
            download={`form-${caseState.id}.pdf`}
          >
            Download PDF
          </a>
        </div>
      </section>
      {saveError ? <p className="uploadError">{saveError}</p> : null}

      <section
        className="workspaceGrid"
        style={{ gridTemplateColumns: `1fr 16px ${inspectorWidth}px`, gap: "16px 0" }}
      >
        <div className="reviewPdfPane">
          <PdfEmbed
            previewUrl={resolveArtifactUrl(previewUrl, previewVersionState)}
            title="Completed document"
          />
        </div>
        <div className="resizeHandle" onMouseDown={onResizeStart} />
        {selectedField && selectedDefinition ? (
          <Inspector
            fields={fields}
            schema={normalizedSchema}
            onSelectField={onSelectField}
            field={selectedField}
            definition={selectedDefinition}
            onFieldChange={onFieldChange}
          />
        ) : (
          <aside className="inspectorPane">
            <section className="inspectorSectionBlock">
              <h4>No detected fields</h4>
              <p className="emptyState">This experiment did not persist any editable fields. Older runs will fall back to the mock review bundle after the backend reloads.</p>
            </section>
          </aside>
        )}
      </section>
    </div>
  );
}
