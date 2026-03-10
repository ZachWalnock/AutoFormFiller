const processingSteps = [
  {
    label: "Normalize template",
    status: "Complete",
    detail: "Converted legacy `.doc` into `.docx`, HTML, and page model artifacts."
  },
  {
    label: "Parse GIS fields",
    status: "Complete",
    detail: "Inline blanks, checkbox groups, and repeated rows extracted into the schema contract."
  },
  {
    label: "Build overlays",
    status: "Complete",
    detail: "Generated page-aware coordinates for every interactive field."
  },
  {
    label: "Retrieval and extraction",
    status: "Pending",
    detail: "Deferred until the parser milestone is approved."
  }
];

export function ProcessingOverview() {
  return (
    <div className="simpleGrid">
      <section className="panelCard panelCardHero">
        <div className="panelHeader">
          <div>
            <p className="topbarEyebrow">Pipeline status</p>
            <h3>Parser-first milestone</h3>
          </div>
          <span className="statusTag">3 / 4 complete</span>
        </div>
        <div className="timelineList">
          {processingSteps.map((step) => (
            <article key={step.label} className="timelineItem">
              <div className="timelineTop">
                <strong>{step.label}</strong>
                <span className={`miniPill ${step.status === "Complete" ? "miniPillSuccess" : ""}`}>
                  {step.status}
                </span>
              </div>
              <p>{step.detail}</p>
            </article>
          ))}
        </div>
      </section>

      <section className="panelCard">
        <div className="panelHeader">
          <div>
            <p className="topbarEyebrow">Backend contract</p>
            <h3>Planned FastAPI endpoints</h3>
          </div>
        </div>
        <ul className="flatList">
          <li>`GET /cases/:id`</li>
          <li>`GET /cases/:id/document-preview`</li>
          <li>`GET /cases/:id/fields`</li>
          <li>`PATCH /cases/:id/fields/:fieldKey`</li>
          <li>`GET /cases/:id/facility-clusters`</li>
          <li>`POST /cases/:id/facility-selection`</li>
        </ul>
      </section>
    </div>
  );
}
