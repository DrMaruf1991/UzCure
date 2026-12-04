import { WorkspaceShell } from "@/components/uz/app-shell";
import { GpPanel } from "@/components/uz/gp-panel";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Clinical alerts | UzCure" };

export default function GpAlertsPage() {
  return (
    <WorkspaceShell role="gp" eyebrowI18nKey="ebClinicalSafety" eyebrow="Clinical safety" titleI18nKey="ptNotifClinicalTitle" title="Clinical alerts">
      <GpPanel page="gp-alerts" />
    </WorkspaceShell>
  );
}
