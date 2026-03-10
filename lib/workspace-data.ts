import { readdir, readFile } from "node:fs/promises";
import path from "node:path";

import type { IntakeBundle } from "@/lib/contracts";

export type ExperimentManifest = {
  id: string;
  title: string;
  createdAt: string;
  formFile: string;
  supportingFiles: number;
  status: string;
};

const ROOT = process.cwd();
const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000";

export async function getFormTemplateHtml() {
  const formPath = path.join(ROOT, "permit", "normalized", "form.html");
  return readFile(formPath, "utf8");
}

export async function getDefaultIntake(): Promise<IntakeBundle | null> {
  try {
    const res = await fetch(`${API_BASE_URL.replace(/\/$/, "")}/intake/default`, {
      cache: "no-store",
    });
    if (!res.ok) {
      return null;
    }
    return (await res.json()) as IntakeBundle;
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    console.warn("Failed to fetch default intake from API:", message);
    return null;
  }
}

/** Fetch experiment list from the backend API (single source of truth for saved runs). */
export async function getExperimentHistoryFromApi(): Promise<ExperimentManifest[]> {
  try {
    const res = await fetch(`${API_BASE_URL.replace(/\/$/, "")}/experiments`, {
      cache: "no-store",
    });
    if (!res.ok) return [];
    const data = (await res.json()) as { experiments: ExperimentManifest[] };
    const list = data.experiments ?? [];
    return list.sort((a, b) => (b.createdAt ?? "").localeCompare(a.createdAt ?? ""));
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    console.warn("Failed to fetch experiments from API, falling back to filesystem:", message);
    return getExperimentHistoryFromFilesystem();
  }
}

/** Read experiment list from local filesystem (fallback when API is unreachable). */
export async function getExperimentHistoryFromFilesystem(): Promise<ExperimentManifest[]> {
  const experimentsDir = path.join(ROOT, "experiments");
  try {
    const entries = await readdir(experimentsDir, { withFileTypes: true });
    const manifests = await Promise.all(
      entries
        .filter((entry) => entry.isDirectory())
        .map(async (entry) => {
          const manifestPath = path.join(experimentsDir, entry.name, "manifest.json");
          try {
            const raw = await readFile(manifestPath, "utf8");
            return JSON.parse(raw) as ExperimentManifest;
          } catch {
            return null;
          }
        })
    );
    return manifests
      .filter((manifest): manifest is ExperimentManifest => manifest !== null)
      .sort((left, right) => right.createdAt.localeCompare(left.createdAt));
  } catch {
    return [];
  }
}

/** @deprecated Use getExperimentHistoryFromApi() so the list matches what the backend saved. */
export async function getExperimentHistory(): Promise<ExperimentManifest[]> {
  return getExperimentHistoryFromApi();
}
