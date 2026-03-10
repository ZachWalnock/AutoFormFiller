export function ExportOverview() {
  return (
    <div className="simpleGrid">
      <section className="panelCard panelCardHero">
        <div className="panelHeader">
          <div>
            <p className="topbarEyebrow">Export status</p>
            <h3>Ready for document rendering</h3>
          </div>
          <span className="statusTag">Prototype</span>
        </div>
        <p className="panelText">
          The review UI edits structured field state first. Export will render from the normalized
          `.docx` template and produce both a filled Word file and a PDF artifact.
        </p>
        <div className="exportActions">
          <button type="button" className="ghostButton">
            Preview docx mapping
          </button>
          <button type="button" className="primaryButton">
            Generate export bundle
          </button>
        </div>
      </section>

      <section className="panelCard">
        <div className="panelHeader">
          <div>
            <p className="topbarEyebrow">Artifacts</p>
            <h3>Expected output package</h3>
          </div>
        </div>
        <ul className="flatList">
          <li>Filled `GIS.docx` from the normalized template</li>
          <li>PDF export for reviewer distribution</li>
          <li>Case JSON containing answers, citations, conflicts, and review decisions</li>
        </ul>
      </section>
    </div>
  );
}
