"use client";

import { useEffect, useMemo, useState } from "react";

type GISDocumentProps = {
  previewUrl: string;
  previewVersion: number;
  currentPage: number;
};

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000";

function buildPreviewUrl(previewUrl: string, previewVersion: number, currentPage: number) {
  const base = API_BASE_URL.replace(/\/$/, "");
  const resolvedUrl = previewUrl.startsWith("http")
    ? previewUrl
    : `${base}${previewUrl.startsWith("/") ? previewUrl : `/${previewUrl}`}`;
  const separator = resolvedUrl.includes("?") ? "&" : "?";
  return `${resolvedUrl}${separator}v=${previewVersion}#page=${currentPage}`;
}

export function GISDocument({ previewUrl, previewVersion, currentPage }: GISDocumentProps) {
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const src = useMemo(
    () => buildPreviewUrl(previewUrl, previewVersion, currentPage),
    [currentPage, previewUrl, previewVersion]
  );

  useEffect(() => {
    setStatus("loading");
  }, [src]);

  if (!previewUrl) {
    return (
      <div className="actualDocShell">
        <div className="docLoader docLoaderError">
          <div>
            <p className="topbarEyebrow">Preview unavailable</p>
            <strong>No rendered PDF is available for this case yet.</strong>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="actualDocShell">
      {status !== "ready" ? (
        <div className="docLoader" role="status" aria-label="Rendering document">
          <div className="docLoaderSpinner" />
          <div>
            <p className="topbarEyebrow">Rendering preview</p>
            <strong>Loading the Reducto-rendered PDF preview</strong>
          </div>
        </div>
      ) : null}

      {status === "error" ? (
        <div className="docLoader docLoaderError">
          <div>
            <p className="topbarEyebrow">Preview unavailable</p>
            <strong>The rendered PDF preview could not be loaded.</strong>
          </div>
        </div>
      ) : null}

      <iframe
        key={src}
        title="Rendered permit preview"
        src={src}
        className={`pdfFrame ${status === "ready" ? "" : "pdfFrameHidden"}`}
        onLoad={() => setStatus("ready")}
      />
    </div>
  );
}
