export type FieldType =
  | "text"
  | "boolean_checkbox"
  | "enum_checkbox_group"
  | "date"
  | "phone"
  | "address"
  | "number_with_unit"
  | "multiline_text"
  | "table_rows"
  | "multi_select_checkbox";

export type Citation = {
  id: string;
  documentName: string;
  section: string;
  excerpt: string;
  pageHint?: string;
};

export type Conflict = {
  id: string;
  summary: string;
  candidateValue: string;
  source: string;
};

export type FieldPart = {
  key: string;
  label: string;
  value: string;
  citations: Citation[];
};

export type OverlayOption = {
  value: string;
  label: string;
  x: number;
  y: number;
  width: number;
  height: number;
};

export type FieldOverlay = {
  page: number;
  x: number;
  y: number;
  width: number;
  height: number;
  options?: OverlayOption[];
};

export type TableColumnDefinition = {
  key: string;
  label: string;
};

export type FieldDefinition = {
  key: string;
  section: string;
  label: string;
  type: FieldType;
  page: number;
  renderMode: "inline" | "block" | "table" | "checkbox";
  options?: string[];
  parts?: string[];
  repeatable?: boolean;
  rowSchema?: TableColumnDefinition[];
};

export type FieldAnswer = {
  fieldKey: string;
  value: string | boolean | string[] | TableRow[];
  normalizedValue: string;
  confidence: number;
  status: "proposed" | "accepted" | "edited" | "conflict";
  citations: Citation[];
  conflicts: Conflict[];
  reasoningSummary: string;
  parts?: FieldPart[];
};

export type TableRow = Record<string, string>;

export type FacilityCluster = {
  id: string;
  label: string;
  score: number;
  documents: string[];
  summary: string;
  selected: boolean;
};

export type CaseRecord = {
  id: string;
  status: "uploaded" | "processing" | "review" | "ready_for_export";
  title: string;
  permitForm: string;
  selectedFacilityId: string;
  progress: number;
  reviewedFields: number;
  totalFields: number;
  updatedAt: string;
};

export type PreviewStatus = "rendering" | "ready" | "stale" | "error";

export type ExperimentManifest = {
  id: string;
  title: string;
  createdAt: string;
  formFile: string;
  supportingFiles: number;
  status: string;
};

export type IntakeDocument = {
  id: string;
  name: string;
  kind: "form" | "supporting";
  previewUrl: string;
  mimeType: string;
  selectable: boolean;
};

export type IntakeBundle = {
  intakeId: string;
  title: string;
  primaryDocumentId: string;
  documents: IntakeDocument[];
};

export type DocumentTextBlock = {
  id: string;
  kind: "heading" | "text" | "note";
  x: number;
  y: number;
  width?: number;
  text: string;
};

export type DocumentPreviewPage = {
  page: number;
  title: string;
  caption: string;
  blocks: DocumentTextBlock[];
};

export type ReviewBundle = {
  experiment: ExperimentManifest;
  case: CaseRecord;
  fields: {
    fields: FieldAnswer[];
  };
  facilityClusters: {
    clusters: FacilityCluster[];
  };
  documentPreview: {
    pages: DocumentPreviewPage[];
  };
  schema: {
    fields: FieldDefinition[];
  };
  previewPdfUrl: string;
  previewVersion: number;
  previewStatus: PreviewStatus;
  reductoFileIds: Record<string, unknown>;
  reductoFieldDetectionMetadata: unknown[];
};
