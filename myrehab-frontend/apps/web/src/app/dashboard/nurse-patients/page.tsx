import { WorkspaceShell } from "@/components/uz/app-shell";
import { NursePatientsGate } from "@/components/nurse-patients-gate";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Nursing patient queue | UzCure" };

export default function Page() {
  return (
    <WorkspaceShell
      role="nurse"
      eyebrow="Assigned patients"
      eyebrowByLanguage={{ en: "Assigned patients", uz: "Biriktirilgan bemorlar", ru: "Назначенные пациенты", "uz-Cyrl": "Бириктирилган беморлар" }}
      title="Assigned patients"
      titleByLanguage={{ en: "Assigned patients", uz: "Biriktirilgan bemorlar", ru: "Назначенные пациенты", "uz-Cyrl": "Бириктирилган беморлар" }}
    >
      <NursePatientsGate />
    </WorkspaceShell>
  );
}
