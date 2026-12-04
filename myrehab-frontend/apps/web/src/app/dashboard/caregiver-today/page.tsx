import { WorkspaceShell } from "@/components/uz/app-shell";
import { CaregiverTodayGate } from "@/components/caregiver-today-gate";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Today's care | UzCure" };

export default function Page() {
  return (
    <WorkspaceShell role="caregiver" eyebrowI18nKey="ebCareCircle" eyebrow="Care circle" titleI18nKey="menuCaregiverToday" title="Today's care">
      <CaregiverTodayGate />
    </WorkspaceShell>
  );
}
