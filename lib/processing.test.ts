import { describe, expect, it } from "vitest";

import type { ReviewBundle } from "@/lib/contracts";
import { mockCase, mockFacilityClusters, mockFields, mockFormSchema, mockPages } from "@/lib/mock-data";
import {
  advanceProcessingState,
  applyProcessingEvent,
  createStoredDocumentProcessingState,
  createUploadProcessingState,
  extractReviewBundle,
  parseProcessingMessages
} from "@/lib/processing";

const mockBundle: ReviewBundle = {
  experiment: {
    id: "case-123",
    title: mockCase.title,
    createdAt: mockCase.updatedAt,
    formFile: mockCase.permitForm,
    supportingFiles: 2,
    status: mockCase.status
  },
  case: mockCase,
  fields: {
    fields: mockFields
  },
  facilityClusters: {
    clusters: mockFacilityClusters
  },
  documentPreview: {
    pages: mockPages
  },
  schema: {
    fields: mockFormSchema
  },
  previewPdfUrl: "/cases/case-123/preview-pdf",
  previewVersion: 1,
  previewStatus: "ready",
  reductoFileIds: {},
  reductoFieldDetectionMetadata: []
};

describe("processing helpers", () => {
  it("starts the stored-document flow on the backend form load step", () => {
    const state = createStoredDocumentProcessingState("EPA GIS Form (5900-04)", 4);

    expect(state.headline).toBe("Load stored form");
    expect(state.steps[0]?.status).toBe("running");
    expect(state.steps[1]?.status).toBe("pending");
    expect(state.detail).toContain("4 stored supporting PDFs");
  });

  it("starts the upload flow on the real first backend step", () => {
    const state = createUploadProcessingState("gis-form.doc", 2);

    expect(state.headline).toBe("Upload form");
    expect(state.steps[0]?.status).toBe("running");
    expect(state.steps[1]?.status).toBe("pending");
    expect(state.detail).toContain("queue 2 supporting documents");
  });

  it("advances to the next stage while waiting for a non-streaming response", () => {
    const initialState = createUploadProcessingState("gis-form.doc", 2);
    const nextState = advanceProcessingState(initialState);

    expect(nextState.steps[0]?.status).toBe("complete");
    expect(nextState.steps[1]?.status).toBe("running");
    expect(nextState.headline).toBe("Detect form fields");
  });

  it("moves the timeline to the reported backend step", () => {
    const initialState = createUploadProcessingState("gis-form.doc", 2);
    const nextState = applyProcessingEvent(initialState, {
      type: "progress",
      currentStep: "Run hybrid retrieval",
      message: "Chunking the packet and building retrieval matches."
    });

    expect(nextState.headline).toBe("Run hybrid retrieval");
    expect(nextState.steps[0]?.status).toBe("complete");
    expect(nextState.steps[1]?.status).toBe("complete");
    expect(nextState.steps[2]?.status).toBe("complete");
    expect(nextState.steps[3]?.status).toBe("running");
    expect(nextState.detail).toBe("Chunking the packet and building retrieval matches.");
  });

  it("parses streamed progress messages and extracts nested final bundles", () => {
    const buffer = [
      'data: {"type":"progress","currentStep":"Generate field values"}',
      "",
      `data: ${JSON.stringify({ type: "result", bundle: mockBundle })}`,
      "",
      ""
    ].join("\n");

    const { messages, rest } = parseProcessingMessages(buffer, "text/event-stream");

    expect(rest).toBe("");
    expect(messages).toHaveLength(2);
    expect(extractReviewBundle(messages[1])).toEqual(mockBundle);
  });
});
