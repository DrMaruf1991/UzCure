import { WorkspaceShell } from "@/components/uz/app-shell";
import { DoctorMonitoringGate } from "@/components/doctor-monitoring-gate";
import type { LanguageCode } from "@/lib/i18n";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Doctor monitoring center | UzCure" };

const monitoringTitle: Record<LanguageCode, string> = {
  en: "Doctor monitoring center",
  uz: "Shifokor kuzatuv markazi",
  ru: "Центр врачебного наблюдения",
  "uz-Cyrl": "Шифокор кузатув маркази",
};

export default function Page() {
  return (
    <WorkspaceShell
      role="doctor"
      eyebrow="Clinical monitoring and triage"
      eyebrowByLanguage={{ en: "Clinical monitoring and triage", uz: "Klinik kuzatuv va saralash", ru: "Клиническое наблюдение и сортировка", "uz-Cyrl": "Клиник кузатув ва саралаш" }}
      title="Doctor monitoring center"
      titleByLanguage={monitoringTitle}
    >
      <DoctorMonitoringGate />
    </WorkspaceShell>
  );
}
