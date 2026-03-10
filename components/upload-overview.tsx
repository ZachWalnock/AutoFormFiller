import { mockFacilityClusters } from "@/lib/mock-data";

export function UploadOverview() {
  return (
    <div className="simpleGrid">
      <section className="panelCard panelCardHero">
        <div className="panelHeader">
          <div>
            <p className="topbarEyebrow">Case intake</p>
            <h3>Upload supporting permit documents</h3>
          </div>
          <span className="statusTag">Mock API contract</span>
        </div>
        <p className="panelText">
          This first draft assumes the backend exposes `POST /cases` and then hydrates the review
          workflow from parser and extraction artifacts. The upload surface is wired as a shell for
          that contract.
        </p>
        <div className="uploadGrid">
          <div className="uploadDropzone">
            <p>Drop `.doc`, `.docx`, and text-native `.pdf` files here.</p>
            <button type="button" className="primaryButton">
              Select files
            </button>
          </div>
          <div className="panelInset">
            <h4>Expected outputs</h4>
            <ul className="flatList">
              <li>`form.schema.json` and `form.overlay.json` from the parser</li>
              <li>Clustered facility candidates with inferred primary subject</li>
              <li>Proposed field answers with citations and conflict tracking</li>
            </ul>
          </div>
        </div>
      </section>

      <section className="panelCard">
        <div className="panelHeader">
          <div>
            <p className="topbarEyebrow">Candidate facilities</p>
            <h3>Packet-level entity summary</h3>
          </div>
        </div>
        <div className="stackList">
          {mockFacilityClusters.map((cluster) => (
            <article key={cluster.id} className="listCard">
              <div className="clusterCardHeader">
                <strong>{cluster.label}</strong>
                <span className="scorePill">{Math.round(cluster.score * 100)}%</span>
              </div>
              <p>{cluster.summary}</p>
            </article>
          ))}
        </div>
      </section>
    </div>
  );
}
