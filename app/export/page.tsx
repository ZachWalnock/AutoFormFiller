import { AppShell } from "@/components/app-shell";
import { ExportOverview } from "@/components/export-overview";

export default function ExportPage() {
  return (
    <AppShell
      eyebrow="Export"
      title="Document bundle generation"
      actions={<button className="primaryButton" type="button">Generate bundle</button>}
    >
      <ExportOverview />
    </AppShell>
  );
}
