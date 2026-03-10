import React from "react";
import { readFileSync } from "node:fs";
import path from "node:path";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ReviewWorkspace } from "@/components/review/review-workspace";
import { mockCase, mockFields, mockFormSchema, mockPages } from "@/lib/mock-data";

const templateHtml = readFileSync(
  path.join(process.cwd(), "permit", "normalized", "form.html"),
  "utf8"
);

describe("ReviewWorkspace", () => {
  it("switches the inspector when a field is selected from the side panel", async () => {
    const user = userEvent.setup();

    render(
      <ReviewWorkspace
        templateHtml={templateHtml}
        caseRecord={mockCase}
        initialFields={mockFields}
        schema={mockFormSchema}
        pages={mockPages}
        previewPdfUrl="/cases/mock-case/preview-pdf"
        previewVersion={1}
        previewStatus="ready"
      />
    );

    await user.click(screen.getAllByRole("button", { name: /facility name/i })[0]);

    expect(screen.getByRole("heading", { name: "Facility name" })).toBeInTheDocument();
  });

  it("updates the visible document after editing a selected field", async () => {
    const user = userEvent.setup();

    render(
      <ReviewWorkspace
        templateHtml={templateHtml}
        caseRecord={mockCase}
        initialFields={mockFields}
        schema={mockFormSchema}
        pages={mockPages}
        previewPdfUrl="/cases/mock-case/preview-pdf"
        previewVersion={1}
        previewStatus="ready"
      />
    );

    await user.click(screen.getAllByRole("button", { name: /facility name/i })[0]);
    await user.clear(screen.getAllByLabelText("Field value")[0]);
    await user.type(screen.getAllByLabelText("Field value")[0], "MPS Refining Complex");

    expect(screen.getAllByLabelText("Field value")[0]).toHaveValue("MPS Refining Complex");
  });

  it("shows conflicting evidence for the selected application type field", async () => {
    const user = userEvent.setup();

    render(
      <ReviewWorkspace
        templateHtml={templateHtml}
        caseRecord={mockCase}
        initialFields={mockFields}
        schema={mockFormSchema}
        pages={mockPages}
        previewPdfUrl="/cases/mock-case/preview-pdf"
        previewVersion={1}
        previewStatus="ready"
      />
    );

    await user.click(screen.getAllByRole("button", { name: /application type/i })[0]);

    expect(
      screen.getAllByText(/different document in the packet mentions a renewal application/i).length
    ).toBeGreaterThan(0);
  });

  it("shows source documents for the selected field", async () => {
    const user = userEvent.setup();

    render(
      <ReviewWorkspace
        templateHtml={templateHtml}
        caseRecord={mockCase}
        initialFields={mockFields}
        schema={mockFormSchema}
        pages={mockPages}
        previewPdfUrl="/cases/mock-case/preview-pdf"
        previewVersion={1}
        previewStatus="ready"
      />
    );

    await user.click(screen.getAllByRole("button", { name: /facility name/i })[0]);

    expect(screen.getAllByText("Source documents").length).toBeGreaterThan(0);
    expect(screen.getAllByText(/01_facility_registration_packet\.docx/i).length).toBeGreaterThan(0);
  });

  it("provides a download link for the rendered pdf", () => {
    render(
      <ReviewWorkspace
        templateHtml={templateHtml}
        caseRecord={mockCase}
        initialFields={mockFields}
        schema={mockFormSchema}
        pages={mockPages}
        previewPdfUrl="/cases/mock-case/preview-pdf"
        previewVersion={1}
        previewStatus="ready"
      />
    );

    expect(screen.getAllByRole("link", { name: /download pdf/i }).length).toBeGreaterThan(0);
  });

  it("normalizes legacy schema entries that are missing frontend keys", () => {
    render(
      <ReviewWorkspace
        templateHtml={templateHtml}
        caseRecord={mockCase}
        initialFields={[
          {
            fieldKey: "is_the_source_subject_to_the_deepwater_port_act?____yes____no",
            value: "NO",
            normalizedValue: "NO",
            confidence: 1,
            status: "accepted",
            citations: [],
            conflicts: [],
            reasoningSummary: "Recovered from a legacy experiment bundle.",
            parts: []
          }
        ]}
        schema={[
          {
            // Legacy saved schema shape from earlier runs.
            label: "Is the source subject to the Deepwater Port Act? ___YES ___NO",
            type: "yes_no_checkbox_group",
            options: ["YES", "NO"]
          } as never
        ]}
        pages={mockPages}
        previewPdfUrl="/cases/mock-case/preview-pdf"
        previewVersion={1}
        previewStatus="ready"
      />
    );

    expect(screen.getByRole("heading", { name: /deepwater port act/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "YES" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "NO" })).toBeInTheDocument();
  });
});
