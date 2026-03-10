"use client";

import dynamic from "next/dynamic";
import { useEffect, useState } from "react";

import { ReviewWorkspace } from "@/components/review/review-workspace";
import type { ExperimentManifest, IntakeBundle, ReviewBundle } from "@/lib/contracts";
import {
  applyProcessingEvent,
  createLoadRunProcessingState,
  createStoredDocumentProcessingState,
  extractReviewBundle,
  parseProcessingMessages,
  type ProcessingState,
  type ProcessingStepStatus
} from "@/lib/processing";

type Phase = "intake" | "processing" | "review";
const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000";
const PdfEmbed = dynamic(
  () => import("@/components/pdf-embed").then((module) => module.PdfEmbed),
  {
    ssr: false,
    loading: () => (
      <div className="actualDocShell">
        <div className="docLoader" role="status" aria-label="Loading document preview">
          <div className="docLoaderSpinner" />
          <div>
            <p className="topbarEyebrow">Loading document</p>
            <strong>Preparing PDF viewer</strong>
          </div>
        </div>
      </div>
    )
  }
);

function processingStatusLabel(status: ProcessingStepStatus) {
  switch (status) {
    case "complete":
      return "Done";
    case "running":
      return "Running";
    case "error":
      return "Error";
    default:
      return "Queued";
  }
}

function processingStatusClassName(status: ProcessingStepStatus) {
  switch (status) {
    case "complete":
      return "miniPillSuccess";
    case "running":
      return "miniPillRunning";
    case "error":
      return "miniPillError";
    default:
      return "";
  }
}

export function WorkspaceFlow({
  defaultIntake,
  experiments,
  formTemplateHtml
}: {
  defaultIntake: IntakeBundle | null;
  experiments: ExperimentManifest[];
  formTemplateHtml: string;
}) {
  const [phase, setPhase] = useState<Phase>("intake");
  const [intake] = useState<IntakeBundle | null>(defaultIntake);
  const [history, setHistory] = useState(experiments);
  const [selectedDocumentId, setSelectedDocumentId] = useState(
    defaultIntake?.primaryDocumentId ?? defaultIntake?.documents[0]?.id ?? ""
  );
  const [bundle, setBundle] = useState<ReviewBundle | null>(null);
  const [processingState, setProcessingState] = useState<ProcessingState | null>(null);
  const [error, setError] = useState<string | null>(
    defaultIntake ? null : "Unable to load the stored document set."
  );
  const [isStarting, setIsStarting] = useState(false);

  useEffect(() => {
    if (selectedDocumentId || !intake) {
      return;
    }

    setSelectedDocumentId(intake.primaryDocumentId || intake.documents[0]?.id || "");
  }, [intake, selectedDocumentId]);


  function createProcessingFallback() {
    const supportingCount = intake ? Math.max(intake.documents.length - 1, 0) : 0;
    return createStoredDocumentProcessingState(selectedDocument?.name ?? intake?.title ?? "Stored form", supportingCount);
  }

  async function readProcessingResponse(response: Response) {
    const contentType = response.headers.get("content-type") ?? "";
    const isStreaming =
      contentType.includes("text/event-stream") ||
      contentType.includes("application/x-ndjson") ||
      contentType.includes("application/ndjson");

    if (!isStreaming || !response.body) {
      const payload = await response.json();
      setProcessingState((current) => (current ? applyProcessingEvent(current, payload) : current));
      const nextBundle = extractReviewBundle(payload);
      if (!nextBundle) {
        throw new Error("Processing response did not include a review bundle.");
      }
      return nextBundle;
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let nextBundle: ReviewBundle | null = null;

    while (!nextBundle) {
      const { done, value } = await reader.read();
      buffer += decoder.decode(value ?? new Uint8Array(), { stream: !done });

      const flushBuffer = done
        ? `${buffer}${contentType.includes("text/event-stream") ? "\n\n" : "\n"}`
        : buffer;
      const { messages, rest } = parseProcessingMessages(flushBuffer, contentType);
      buffer = done ? "" : rest;

      for (const message of messages) {
        setProcessingState((current) => (current ? applyProcessingEvent(current, message) : current));
        nextBundle = extractReviewBundle(message);
        if (nextBundle) {
          break;
        }
      }

      if (done) {
        break;
      }
    }

    if (!nextBundle) {
      throw new Error("Processing response did not include a review bundle.");
    }

    return nextBundle;
  }

  async function startStoredDocumentsFlow() {
    if (!intake) {
      setError("The stored document set is unavailable.");
      return;
    }

    setError(null);
    setIsStarting(true);
    setPhase("processing");
    setProcessingState(createProcessingFallback());

    try {
      const response = await fetch(`${API_BASE_URL}/cases/from-stored-docs`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json"
        },
        body: JSON.stringify({ intakeId: intake.intakeId, documentId: selectedDocumentId })
      });

      if (!response.ok) {
        throw new Error(`Processing failed with status ${response.status}.`);
      }

      const nextBundle = await readProcessingResponse(response);
      setBundle(nextBundle);
      setHistory((current) => [nextBundle.experiment, ...current.filter((item) => item.id !== nextBundle.experiment.id)]);
      setProcessingState(null);
      setPhase("review");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to start processing.");
      setProcessingState(null);
      setPhase("intake");
    } finally {
      setIsStarting(false);
    }
  }

  async function loadRun(caseId: string) {
    setError(null);
    setPhase("processing");
    setProcessingState(createLoadRunProcessingState(caseId));

    try {
      const response = await fetch(`${API_BASE_URL}/cases/${caseId}/review-bundle`);
      if (!response.ok) {
        throw new Error(`Failed to load run ${caseId}.`);
      }

      const nextBundle = (await response.json()) as ReviewBundle;
      setBundle(nextBundle);
      setProcessingState(null);
      setPhase("review");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to load the selected run.");
      setProcessingState(null);
      setPhase("intake");
    }
  }

  const selectedDocument =
    intake?.documents.find((document) => document.id === selectedDocumentId) ?? intake?.documents[0] ?? null;

  function formatRunDate(value: string) {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) {
      return value;
    }
    return date.toLocaleDateString(undefined, {
      month: "short",
      day: "numeric",
      year: "numeric"
    });
  }

  if (phase === "review" && bundle) {
    return (
      <ReviewWorkspace
        templateHtml={formTemplateHtml}
        caseRecord={bundle.case}
        initialFields={bundle.fields.fields}
        schema={bundle.schema.fields}
        pages={bundle.documentPreview.pages}
        previewPdfUrl={bundle.previewPdfUrl}
        previewVersion={bundle.previewVersion}
        previewStatus={bundle.previewStatus}
        onBack={() => setPhase("intake")}
      />
    );
  }

  if (phase === "processing") {
    const viewState = processingState ?? createProcessingFallback();
    const completedSteps = viewState.steps.filter((step) => step.status === "complete").length;

    return (
      <section className="processingState">
        <div className="processingPanel">
          <p className="topbarEyebrow">Processing</p>
          <div className="panelHeader">
            <div>
              <h3 aria-live="polite">{viewState.headline}</h3>
              <p className="panelText">{viewState.detail}</p>
            </div>
            <span className="statusTag">{completedSteps} / {viewState.steps.length} complete</span>
          </div>
          <div className="processingMeter">
            <div className="processingMeterFill" style={{ width: `${viewState.progress}%` }} />
          </div>
          <div className="timelineList">
            {viewState.steps.map((step) => (
              <article key={step.id} className="timelineItem">
                <div className="timelineTop">
                  <strong>{step.label}</strong>
                  <span className={`miniPill ${processingStatusClassName(step.status)}`.trim()}>
                    {processingStatusLabel(step.status)}
                  </span>
                </div>
                <p>{step.detail}</p>
              </article>
            ))}
          </div>
          <div className="processingActions">
            <button type="button" className="ghostButton" onClick={() => setPhase("intake")}>
              Back to documents
            </button>
          </div>
        </div>
      </section>
    );
  }

  return (
    <section className="intakeState">
      <div className="intakeWorkspace">
        <div className="intakeHeaderBar">
          <div className="intakeHeaderLeft">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src="/interface-inverse.webp" alt="interfAce" className="brandLogo headerBrandLeft" />
          </div>
          <div className="intakeHeaderCenter">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src="/interfAce.webp" alt="interfAce" className="brandLogo" />
          </div>
          <div className="intakeHeaderRight">
            <button
              type="button"
              className="primaryButton intakeCompleteButton"
              onClick={() => void startStoredDocumentsFlow()}
              disabled={isStarting || !intake}
            >
              {isStarting ? "Starting..." : "Complete"}
            </button>
          </div>
        </div>
        {error ? <p className="uploadError intakeError">{error}</p> : null}
        <div className="intakeBody">
          <aside className="intakeRail">
            <div className="intakeRailHeader">
              <p className="topbarEyebrow">Documents</p>
              <span className="statusTag">{intake?.documents.length ?? 0} files</span>
            </div>
            <div className="intakeDocumentList">
              {intake?.documents.map((document) => {
                const isActive = document.id === selectedDocument?.id;
                return (
                  <button
                    key={document.id}
                    type="button"
                    className={`intakeDocumentButton${isActive ? " intakeDocumentButtonActive" : ""}`}
                    onClick={() => setSelectedDocumentId(document.id)}
                  >
                    <span className="intakeDocumentIcon">PDF</span>
                    <span className="intakeDocumentCopy">
                      <strong>{document.name}</strong>
                    </span>
                  </button>
                );
              })}
            </div>
          </aside>
          <section className="intakeDocumentPane">
            <div className="intakeDocumentMeta">
              <p className="topbarEyebrow">Document preview</p>
              <span className="statusTag">{selectedDocument?.mimeType ?? "application/pdf"}</span>
            </div>
            {selectedDocument ? (
              <PdfEmbed previewUrl={selectedDocument.previewUrl} title={selectedDocument.name} />
            ) : (
              <div className="actualDocShell">
                <div className="docLoader docLoaderError">
                  <div>
                    <p className="topbarEyebrow">Preview unavailable</p>
                    <strong>Select a document to view it.</strong>
                  </div>
                </div>
              </div>
            )}
          </section>
        </div>
        <section className="historySection">
          <div className="historySectionHeader">
            <div>
              <p className="topbarEyebrow">History</p>
              <h4>Past auto-complete runs</h4>
            </div>
            <span className="statusTag">{history.length} runs</span>
          </div>
          <div className="historyRows">
            {history.map((experiment) => (
              <button
                key={experiment.id}
                type="button"
                className="historyRow"
                onClick={() => void loadRun(experiment.id)}
              >
                <div className="historyRowCopy">
                  <strong>{experiment.title}</strong>
                  <small>{experiment.formFile}</small>
                </div>
                <span>{formatRunDate(experiment.createdAt)}</span>
              </button>
            ))}
          </div>
        </section>
      </div>
    </section>
  );
}
