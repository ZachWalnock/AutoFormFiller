import type { ReviewBundle } from "@/lib/contracts";

export type ProcessingStepStatus = "pending" | "running" | "complete" | "error";

export type ProcessingStep = {
  id: string;
  label: string;
  detail: string;
  status: ProcessingStepStatus;
};

export type ProcessingState = {
  headline: string;
  detail: string;
  progress: number;
  steps: ProcessingStep[];
};

type StepTemplate = Omit<ProcessingStep, "status">;
type RawRecord = Record<string, unknown>;
type RawStep = Partial<ProcessingStep> &
  RawRecord & {
    key?: string;
    name?: string;
    state?: string;
  };

const UPLOAD_STEP_TEMPLATES: StepTemplate[] = [
  {
    id: "upload_form",
    label: "Upload form",
    detail: "Save the uploaded form so schema detection and rendering can start."
  },
  {
    id: "detect_form_fields",
    label: "Detect form fields",
    detail: "Run schema detection so the review workspace has the live GIS field contract."
  },
  {
    id: "persist_supporting_documents",
    label: "Persist supporting documents",
    detail: "Store the supporting packet locally before retrieval starts."
  },
  {
    id: "run_hybrid_retrieval",
    label: "Run hybrid retrieval",
    detail: "Chunk the support files and prepare lexical or semantic matches for each field."
  },
  {
    id: "generate_field_values",
    label: "Generate field values",
    detail: "Produce draft answers and edit instructions from the retrieved evidence."
  },
  {
    id: "prepare_extend_render",
    label: "Prepare Extend render",
    detail: "Upload the source form to Extend so the final PDF render can start."
  },
  {
    id: "render_final_pdf",
    label: "Render final PDF",
    detail: "Apply the generated edit instructions and build the final preview PDF."
  },
  {
    id: "persist_case_bundle",
    label: "Persist case bundle",
    detail: "Write the manifest, fields, schema, preview, and vendor metadata for the new run."
  }
];

const STORED_DOCUMENT_STEP_TEMPLATES: StepTemplate[] = [
  {
    id: "load_stored_form",
    label: "Load stored form",
    detail: "Fetch the source form PDF from the backend document store."
  },
  {
    id: "prepare_extend_render",
    label: "Prepare Extend render",
    detail: "Upload the source form to Extend so the final PDF render can start."
  },
  {
    id: "render_final_pdf",
    label: "Render final PDF",
    detail: "Apply the generated edit instructions and build the final preview PDF."
  },
  {
    id: "persist_case_bundle",
    label: "Persist case bundle",
    detail: "Write the manifest, fields, schema, preview, and vendor metadata for the new run."
  }
];

const LOAD_RUN_STEP_TEMPLATES: StepTemplate[] = [
  {
    id: "load_review_bundle",
    label: "Load review bundle",
    detail: "Fetch the saved review payload and preview artifacts for this run."
  }
];

const STEP_ALIASES = new Map<string, string>([
  ["load_stored_form", "load_stored_form"],
  ["load_source_form", "load_stored_form"],
  ["prepare_stored_documents", "persist_supporting_documents"],
  ["upload_form", "upload_form"],
  ["save_upload", "upload_form"],
  ["save_uploaded_files", "upload_form"],
  ["normalize_form", "upload_form"],
  ["form_upload_saved_and_normalized", "upload_form"],
  ["upload_form_and_convert_to_pdf", "upload_form"],
  ["form_upload_saved_and_converted_to_pdf", "upload_form"],
  ["schema_detection", "detect_form_fields"],
  ["detect_schema", "detect_form_fields"],
  ["field_detection", "detect_form_fields"],
  ["detect_form_fields", "detect_form_fields"],
  ["llm_form_field_detection_completed", "detect_form_fields"],
  ["persist_supporting", "persist_supporting_documents"],
  ["supporting_documents_persisted_locally", "persist_supporting_documents"],
  ["persist_supporting_documents", "persist_supporting_documents"],
  ["save_supporting_documents", "persist_supporting_documents"],
  ["build_retrieval", "run_hybrid_retrieval"],
  ["retrieval", "run_hybrid_retrieval"],
  ["hybrid_retrieval", "run_hybrid_retrieval"],
  ["run_retrieval", "run_hybrid_retrieval"],
  ["run_hybrid_retrieval", "run_hybrid_retrieval"],
  ["hybrid_retrieval_completed", "run_hybrid_retrieval"],
  ["hybrid_retrieval_completed_run", "run_hybrid_retrieval"],
  ["generate_values", "generate_field_values"],
  ["generate_instructions", "generate_field_values"],
  ["instruction_generation", "generate_field_values"],
  ["llm_value_instruction_generation_completed", "generate_field_values"],
  ["generate_field_values", "generate_field_values"],
  ["prepare_extend_render", "prepare_extend_render"],
  ["extend_source_file_ready_for_final_render", "prepare_extend_render"],
  ["extend_upload_ready", "prepare_extend_render"],
  ["render_pdf", "render_final_pdf"],
  ["render_preview", "render_final_pdf"],
  ["reducto_render", "render_final_pdf"],
  ["preview_render", "render_final_pdf"],
  ["render_preview_pdf", "render_final_pdf"],
  ["render_final_pdf", "render_final_pdf"],
  ["extend_final_pdf_generated", "render_final_pdf"],
  ["final_pdf_generated", "render_final_pdf"],
  ["persist_case_bundle", "persist_case_bundle"],
  ["persisting_case_bundle_to_run_dir", "persist_case_bundle"],
  ["case_bundle_creation_completed", "persist_case_bundle"],
  ["load_review_bundle", "load_review_bundle"]
]);

function isRecord(value: unknown): value is RawRecord {
  return typeof value === "object" && value !== null;
}

function normalizeKey(value: string) {
  return value
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
}

function humanizeStepKey(value: string) {
  return value
    .split("_")
    .filter(Boolean)
    .map((token) => token[0]?.toUpperCase() + token.slice(1))
    .join(" ");
}

function normalizeStatus(value: unknown): ProcessingStepStatus | null {
  if (typeof value !== "string") {
    return null;
  }

  const normalized = normalizeKey(value);
  if (!normalized) {
    return null;
  }
  if (["complete", "completed", "done", "success", "ready", "finished"].includes(normalized)) {
    return "complete";
  }
  if (["running", "processing", "active", "in_progress", "started"].includes(normalized)) {
    return "running";
  }
  if (["error", "failed", "failure"].includes(normalized)) {
    return "error";
  }
  if (["pending", "queued", "waiting", "idle"].includes(normalized)) {
    return "pending";
  }
  return null;
}

function inferStepId(rawValue: string) {
  const normalized = normalizeKey(rawValue);
  if (!normalized) {
    return null;
  }

  // Pass page_N step IDs through directly so they become dynamic steps
  if (/^page_\d+$/.test(normalized)) {
    return normalized;
  }

  const aliasMatch = STEP_ALIASES.get(normalized);
  if (aliasMatch) {
    return aliasMatch;
  }

  for (const [alias, canonical] of STEP_ALIASES) {
    if (normalized.includes(alias) || alias.includes(normalized)) {
      return canonical;
    }
  }

  return normalized;
}

function cloneSteps(templates: StepTemplate[], runningIndex = 0) {
  return templates.map((template, index) => ({
    ...template,
    status: index === runningIndex ? "running" : "pending"
  })) satisfies ProcessingStep[];
}

function getActiveStep(steps: ProcessingStep[]) {
  return (
    steps.find((step) => step.status === "running") ??
    steps.find((step) => step.status === "error") ??
    steps.find((step) => step.status === "pending") ??
    steps.at(-1) ??
    null
  );
}

function calculateProgress(steps: ProcessingStep[]) {
  if (steps.length === 0) {
    return 0;
  }

  const score = steps.reduce((total, step) => {
    if (step.status === "complete") {
      return total + 1;
    }
    if (step.status === "running") {
      return total + 0.5;
    }
    return total;
  }, 0);

  return Math.max(5, Math.min(100, Math.round((score / steps.length) * 100)));
}

function buildState(steps: ProcessingStep[], fallbackDetail: string) {
  const activeStep = getActiveStep(steps);
  return {
    headline: activeStep?.label ?? "Preparing review workspace",
    detail: activeStep?.detail ?? fallbackDetail,
    progress: calculateProgress(steps),
    steps
  } satisfies ProcessingState;
}

function stepLookupKey(step: RawStep) {
  const candidates = [step.id, step.key, step.name, step.label];
  for (const value of candidates) {
    if (typeof value === "string") {
      const stepId = inferStepId(value);
      if (stepId) {
        return stepId;
      }
    }
  }
  return null;
}

function normalizeRawStep(step: RawStep): ProcessingStep | null {
  const id = stepLookupKey(step);
  if (!id) {
    return null;
  }

  const label =
    (typeof step.label === "string" && step.label) ||
    (typeof step.name === "string" && step.name) ||
    humanizeStepKey(id);

  const detail =
    (typeof step.detail === "string" && step.detail) ||
    (typeof step.description === "string" && step.description) ||
    "";

  return {
    id,
    label,
    detail,
    status: normalizeStatus(step.status ?? step.state) ?? "pending"
  };
}

function mergeSteps(current: ProcessingStep[], rawSteps: RawStep[]) {
  const next = current.map((step) => ({ ...step }));
  const indexById = new Map(next.map((step, index) => [step.id, index]));

  for (const rawStep of rawSteps) {
    const normalizedStep = normalizeRawStep(rawStep);
    if (!normalizedStep) {
      continue;
    }

    const existingIndex = indexById.get(normalizedStep.id);
    if (existingIndex === undefined) {
      indexById.set(normalizedStep.id, next.length);
      next.push(normalizedStep);
      continue;
    }

    const existing = next[existingIndex];
    next[existingIndex] = {
      ...existing,
      label: normalizedStep.label || existing.label,
      detail: normalizedStep.detail || existing.detail,
      status: normalizedStep.status
    };
  }

  return next;
}

function markCurrentStep(
  steps: ProcessingStep[],
  stepKey: string,
  status: ProcessingStepStatus | null,
  detail: string | null
) {
  const next = steps.map((step) => ({ ...step }));
  let index = next.findIndex((step) => step.id === stepKey);

  if (index === -1) {
    next.push({
      id: stepKey,
      label: humanizeStepKey(stepKey),
      detail: detail ?? "",
      status: status ?? "running"
    });
    index = next.length - 1;
  }

  for (let i = 0; i < next.length; i += 1) {
    if (i < index && next[i].status !== "error") {
      next[i].status = "complete";
    }
    if (i > index && next[i].status !== "error") {
      next[i].status = "pending";
    }
  }

  const current = next[index];
  current.status = status ?? "running";
  if (detail) {
    current.detail = detail;
  }

  return next;
}

function markError(steps: ProcessingStep[], detail: string | null) {
  const next = steps.map((step) => ({ ...step }));
  const activeIndex = next.findIndex((step) => step.status === "running");
  const targetIndex = activeIndex >= 0 ? activeIndex : 0;
  if (!next[targetIndex]) {
    return steps;
  }
  next[targetIndex].status = "error";
  if (detail) {
    next[targetIndex].detail = detail;
  }
  return next;
}

function extractProgressSource(payload: unknown): RawRecord | null {
  if (!isRecord(payload)) {
    return null;
  }

  const nestedProgress = payload.progress;
  if (isRecord(nestedProgress)) {
    return nestedProgress;
  }

  return payload;
}

export function createUploadProcessingState(formFileName: string, supportingCount: number): ProcessingState {
  const steps = cloneSteps(UPLOAD_STEP_TEMPLATES);
  steps[0].detail =
    supportingCount === 1
      ? `Upload ${formFileName} and queue 1 supporting document for the downstream retrieval flow.`
      : `Upload ${formFileName} and queue ${supportingCount} supporting documents for the downstream retrieval flow.`;
  return buildState(steps, steps[0].detail);
}

export function createStoredDocumentProcessingState(formFileName: string, supportingCount: number): ProcessingState {
  const steps = cloneSteps(STORED_DOCUMENT_STEP_TEMPLATES);
  steps[0].detail =
    supportingCount === 1
      ? `Load ${formFileName} and 1 stored supporting PDF from the backend before retrieval starts.`
      : `Load ${formFileName} and ${supportingCount} stored supporting PDFs from the backend before retrieval starts.`;
  return buildState(steps, steps[0].detail);
}

export function advanceProcessingState(current: ProcessingState): ProcessingState {
  const runningIndex = current.steps.findIndex((step) => step.status === "running");
  if (runningIndex === -1) {
    return current;
  }

  if (runningIndex >= current.steps.length - 1) {
    return {
      ...current,
      progress: Math.max(current.progress, 95)
    };
  }

  const nextSteps = current.steps.map((step, index) => {
    if (index < runningIndex) {
      return { ...step, status: "complete" } as ProcessingStep;
    }
    if (index === runningIndex) {
      return { ...step, status: "complete" } as ProcessingStep;
    }
    if (index === runningIndex + 1) {
      return { ...step, status: "running" } as ProcessingStep;
    }
    return { ...step, status: "pending" } as ProcessingStep;
  });

  const activeStep = nextSteps[runningIndex + 1] ?? nextSteps.at(-1) ?? null;
  return {
    headline: activeStep?.label ?? current.headline,
    detail: activeStep?.detail ?? current.detail,
    progress: calculateProgress(nextSteps),
    steps: nextSteps
  };
}

export function createLoadRunProcessingState(caseId: string): ProcessingState {
  const steps = cloneSteps(LOAD_RUN_STEP_TEMPLATES);
  steps[0].detail = `Loading the saved review workspace for run ${caseId}.`;
  return buildState(steps, steps[0].detail);
}

export function applyProcessingEvent(current: ProcessingState, payload: unknown): ProcessingState {
  const source = extractProgressSource(payload);
  if (!source) {
    return current;
  }

  const rawSteps = Array.isArray(source.steps)
    ? source.steps.filter(isRecord)
    : Array.isArray(source.processingSteps)
      ? source.processingSteps.filter(isRecord)
      : null;

  const rawDetailCandidates = [source.detail, source.description, source.message, source.statusText];
  const detail = rawDetailCandidates.find((value): value is string => typeof value === "string") ?? null;
  const rawStatus = normalizeStatus(source.status ?? source.state);

  let nextSteps = current.steps.map((step) => ({ ...step }));
  if (rawSteps && rawSteps.length > 0) {
    if (source.replaceSteps === true) {
      // Server sent the full ordered step list — use it as ground truth
      nextSteps = rawSteps.map(normalizeRawStep).filter((s): s is ProcessingStep => s !== null);
    } else {
      nextSteps = mergeSteps(nextSteps, rawSteps);
    }
  }

  const rawCurrentStep = source.currentStep ?? source.current_step ?? source.step;
  if (typeof rawCurrentStep === "string") {
    const stepKey = inferStepId(rawCurrentStep);
    if (stepKey) {
      nextSteps = markCurrentStep(nextSteps, stepKey, rawStatus, detail);
    }
  } else if (isRecord(rawCurrentStep)) {
    const stepKey = stepLookupKey(rawCurrentStep);
    if (stepKey) {
      const stepStatus = normalizeStatus(rawCurrentStep.status ?? rawCurrentStep.state) ?? rawStatus;
      const stepDetailCandidates = [rawCurrentStep.detail, rawCurrentStep.description, rawCurrentStep.message, detail];
      const stepDetail = stepDetailCandidates.find((value): value is string => typeof value === "string") ?? null;
      nextSteps = markCurrentStep(nextSteps, stepKey, stepStatus, stepDetail);
    }
  } else if (rawStatus === "error") {
    nextSteps = markError(nextSteps, detail);
  }

  const activeStep = getActiveStep(nextSteps);
  const rawProgress =
    typeof source.progress === "number"
      ? source.progress
      : typeof source.percent === "number"
        ? source.percent
        : typeof source.percentage === "number"
          ? source.percentage
          : null;

  return {
    headline: activeStep?.label ?? current.headline,
    detail: detail ?? activeStep?.detail ?? current.detail,
    progress:
      rawProgress === null ? calculateProgress(nextSteps) : Math.max(0, Math.min(100, Math.round(rawProgress))),
    steps: nextSteps
  };
}

function isReviewBundlePayload(value: unknown): value is ReviewBundle {
  if (!isRecord(value)) {
    return false;
  }

  return (
    isRecord(value.experiment) &&
    isRecord(value.case) &&
    isRecord(value.fields) &&
    isRecord(value.documentPreview) &&
    isRecord(value.schema)
  );
}

export function extractReviewBundle(payload: unknown): ReviewBundle | null {
  if (isReviewBundlePayload(payload)) {
    return payload;
  }

  if (!isRecord(payload)) {
    return null;
  }

  for (const key of ["bundle", "result", "data", "payload"]) {
    const nested = payload[key];
    if (isReviewBundlePayload(nested)) {
      return nested;
    }
  }

  return null;
}

export function parseProcessingMessages(buffer: string, contentType: string) {
  if (contentType.includes("text/event-stream")) {
    const blocks = buffer.split(/\r?\n\r?\n/);
    const rest = blocks.pop() ?? "";
    const messages = blocks
      .map((block) =>
        block
          .split(/\r?\n/)
          .filter((line) => line.startsWith("data:"))
          .map((line) => line.slice(5).trimStart())
          .join("\n")
      )
      .filter((value) => value && value !== "[DONE]")
      .flatMap((value) => {
        try {
          return [JSON.parse(value)];
        } catch {
          return [];
        }
      });

    return { messages, rest };
  }

  const lines = buffer.split(/\r?\n/);
  const rest = lines.pop() ?? "";
  const messages = lines.flatMap((line) => {
    const trimmed = line.trim();
    if (!trimmed) {
      return [];
    }

    try {
      return [JSON.parse(trimmed)];
    } catch {
      return [];
    }
  });

  return { messages, rest };
}
