"use client";

import { useEffect, useMemo, useRef, useState } from "react";

const MIN_SCALE = 0.5;
const MAX_SCALE = 3.0;
const SCALE_STEP = 0.25;
const DEFAULT_SCALE = 1.0;

type PdfEmbedProps = {
  previewUrl: string;
  title: string;
};

function resolvePreviewUrl(previewUrl: string) {
  if (!previewUrl) {
    return "";
  }

  const params = new URLSearchParams({ target: previewUrl });
  return `/api/pdf?${params.toString()}`;
}

export function PdfEmbed({ previewUrl, title }: PdfEmbedProps) {
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [error, setError] = useState<string | null>(null);
  const [scale, setScale] = useState(DEFAULT_SCALE);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const src = useMemo(() => resolvePreviewUrl(previewUrl), [previewUrl]);

  useEffect(() => {
    if (!src || !containerRef.current) {
      setStatus("error");
      setError("No PDF preview is available for this document.");
      return;
    }

    let cancelled = false;
    const container = containerRef.current;
    container.innerHTML = "";
    setStatus("loading");
    setError(null);
    let loadingTask: any = null;

    async function render() {
      try {
        // TypeScript cannot resolve browser URL imports from /public.
        // eslint-disable-next-line @typescript-eslint/ban-ts-comment
        // @ts-expect-error runtime import served from /public
        const pdfjsLib = await import(/* webpackIgnore: true */ "/pdfjs/pdf.mjs");
        pdfjsLib.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";

        loadingTask = pdfjsLib.getDocument({
          url: src,
          withCredentials: false
        });

        const pdfDocument: any = await loadingTask.promise;
        for (let pageNumber = 1; pageNumber <= pdfDocument.numPages; pageNumber += 1) {
          if (cancelled) {
            return;
          }

          const page = await pdfDocument.getPage(pageNumber);
          const viewport = page.getViewport({ scale });
          const shell = document.createElement("section");
          shell.className = "pdfCanvasPage";

          const label = document.createElement("p");
          label.className = "pageNumber";
          label.textContent = `Page ${pageNumber} of ${pdfDocument.numPages}`;

          const canvas = document.createElement("canvas");
          canvas.className = "pdfCanvas";
          canvas.width = viewport.width;
          canvas.height = viewport.height;

          shell.appendChild(label);
          shell.appendChild(canvas);
          container.appendChild(shell);

          const context = canvas.getContext("2d");
          if (!context) {
            throw new Error("Unable to acquire a canvas context for the PDF renderer.");
          }

          await page.render({
            canvasContext: context,
            viewport
          }).promise;
        }

        if (!cancelled) {
          setStatus("ready");
        }
      } catch (cause) {
        if (!cancelled) {
          setStatus("error");
          setError(cause instanceof Error ? cause.message : "The PDF viewer could not render this file.");
        }
      }
    }

    void render();

    return () => {
      cancelled = true;
      loadingTask?.destroy();
      container.innerHTML = "";
    };
  }, [src, scale]);

  if (!src) {
    return (
      <div className="actualDocShell">
        <div className="docLoader docLoaderError">
          <div>
            <p className="topbarEyebrow">Preview unavailable</p>
            <strong>No PDF preview is available for this document.</strong>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="actualDocShell">
      {status === "loading" ? (
        <div className="docLoader" role="status" aria-label="Loading document preview">
          <div className="docLoaderSpinner" />
          <div>
            <p className="topbarEyebrow">Loading document</p>
            <strong>{title}</strong>
          </div>
        </div>
      ) : null}

      {status === "error" ? (
        <div className="docLoader docLoaderError">
          <div>
            <p className="topbarEyebrow">Preview unavailable</p>
            <strong>{error ?? "The PDF viewer could not render this file."}</strong>
            <p className="panelText">
              <a href={src} target="_blank" rel="noreferrer">
                Open the PDF directly
              </a>
            </p>
          </div>
        </div>
      ) : null}

      {status === "ready" ? (
        <div className="pdfZoomBar">
          <button
            className="pdfZoomBtn"
            onClick={() => setScale(s => Math.max(MIN_SCALE, s - SCALE_STEP))}
            disabled={scale <= MIN_SCALE}
            aria-label="Zoom out"
          >
            −
          </button>
          <span className="pdfZoomLabel">{Math.round(scale * 100)}%</span>
          <button
            className="pdfZoomBtn"
            onClick={() => setScale(s => Math.min(MAX_SCALE, s + SCALE_STEP))}
            disabled={scale >= MAX_SCALE}
            aria-label="Zoom in"
          >
            +
          </button>
        </div>
      ) : null}

      <div ref={containerRef} className="pdfCanvasStack" aria-label={title} />
    </div>
  );
}
