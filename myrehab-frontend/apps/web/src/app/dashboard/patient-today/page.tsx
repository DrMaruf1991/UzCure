import { WorkspaceShell } from "@/components/uz/app-shell";
import { PatientToday } from "@/components/uz/patient-today";
import { patientTodayEyebrow, patientTodayTitle } from "@/lib/workspace-copy";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Today's recovery plan | UzCure" };

export default function PatientTodayPage() {
  return (
    <WorkspaceShell role="patient" eyebrow="My recovery" eyebrowByLanguage={patientTodayEyebrow} title="Today's recovery plan" titleByLanguage={patientTodayTitle}>
      <PatientToday />
    </WorkspaceShell>
  );
}
