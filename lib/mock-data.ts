import caseData from "@/data/mock/case.json";
import documentPreviewData from "@/data/mock/document-preview.json";
import facilityClusterData from "@/data/mock/facility-clusters.json";
import fieldAnswerData from "@/data/mock/fields.json";
import formOverlayData from "@/data/mock/form.overlay.json";
import formSchemaData from "@/data/mock/form.schema.json";
import type {
  CaseRecord,
  DocumentPreviewPage,
  FacilityCluster,
  FieldAnswer,
  FieldDefinition,
  FieldOverlay
} from "@/lib/contracts";

export const mockCase = caseData as CaseRecord;
export const mockPages = documentPreviewData.pages as DocumentPreviewPage[];
export const mockFacilityClusters = facilityClusterData.clusters as FacilityCluster[];
export const mockFields = fieldAnswerData.fields as FieldAnswer[];
export const mockFormSchema = formSchemaData.fields as FieldDefinition[];
export const mockOverlays = formOverlayData.overlays as Record<string, FieldOverlay[]>;
