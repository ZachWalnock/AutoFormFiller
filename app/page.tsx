import { AppShell } from "@/components/app-shell";
import { WorkspaceFlow } from "@/components/workspace-flow";
import { getDefaultIntake, getExperimentHistory, getFormTemplateHtml } from "@/lib/workspace-data";

export default async function HomePage() {
  const [formTemplateHtml, defaultIntake, experiments] = await Promise.all([
    getFormTemplateHtml(),
    getDefaultIntake(),
    getExperimentHistory()
  ]);

  return (
    <AppShell
      eyebrow=""
      title=""
    >
      <WorkspaceFlow defaultIntake={defaultIntake} experiments={experiments} formTemplateHtml={formTemplateHtml} />
    </AppShell>
  );
}
