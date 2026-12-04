import { WorkspaceShell } from "@/components/uz/app-shell";
import { GpPanel } from "@/components/uz/gp-panel";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Approved continuity plans | UzCure" };

export default function GpCarePlansPage() {
  return (
    <WorkspaceShell role="gp" eyebrowI18nKey="ebFamilyPractice" eyebrow="Family practice" titleI18nKey="gpCarePlansTitle" title="Approved continuity plans">
      <GpPanel page="gp-care-plans" />
    </WorkspaceShell>
  );
}
