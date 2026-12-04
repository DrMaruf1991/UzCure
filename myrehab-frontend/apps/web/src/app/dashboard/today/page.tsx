import { WorkspaceShell } from "@/components/uz/app-shell";
import { DoctorToday, DoctorTodayGreeting } from "@/components/uz/doctor-today";
import { DoctorTodayActions } from "@/components/uz/doctor-today-actions";
import { doctorTodayEyebrow, doctorTodayTitle } from "@/lib/workspace-copy";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Clinical command center | UzCure" };

export default function DoctorTodayPage() {
  return (
    <WorkspaceShell
      role="doctor"
      eyebrow="Today's queue"
      eyebrowByLanguage={doctorTodayEyebrow}
      title="Clinical command center"
      titleByLanguage={doctorTodayTitle}
      description={<DoctorTodayGreeting />}
      actions={<DoctorTodayActions />}
      contentWidth="full"
    >
      <DoctorToday />
    </WorkspaceShell>
  );
}
