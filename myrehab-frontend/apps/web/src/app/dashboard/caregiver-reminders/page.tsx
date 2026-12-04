import { WorkspaceShell } from "@/components/uz/app-shell";
import { CaregiverRemindersGate } from "@/components/caregiver-reminders-gate";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Reminders | UzCure" };

export default function Page() {
  return (
    <WorkspaceShell role="caregiver" eyebrowI18nKey="ebCareReminders" eyebrow="Care reminders" titleI18nKey="menuReminders" title="Reminders">
      <CaregiverRemindersGate />
    </WorkspaceShell>
  );
}
