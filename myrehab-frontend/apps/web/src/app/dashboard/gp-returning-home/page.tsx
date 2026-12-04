import { WorkspaceShell } from "@/components/uz/app-shell";
import { GpPanel } from "@/components/uz/gp-panel";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Hospital-to-home handovers | UzCure" };

export default function GpReturningHomePage() {
  return (
    <WorkspaceShell role="gp" eyebrowI18nKey="ebHospitalToHome" eyebrow="Hospital to home" titleI18nKey="gpPageReturningHome" title="Hospital-to-home handovers">
      <GpPanel page="gp-returning-home" />
    </WorkspaceShell>
  );
}
