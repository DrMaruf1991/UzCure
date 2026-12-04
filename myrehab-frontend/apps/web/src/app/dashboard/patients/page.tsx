import { WorkspaceShell } from "@/components/uz/app-shell";
import { DoctorPatients } from "@/components/uz/doctor-patients";
import type { LanguageCode } from "@/lib/i18n";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Patients | UzCure" };

const doctorPatientsTitle: Record<LanguageCode, string> = {
  en: "Patients",
  uz: "Bemorlar",
  ru: "Пациенты",
  "uz-Cyrl": "Беморлар",
};

export default function DoctorPatientsPage() {
  return (
    <WorkspaceShell
      role="doctor"
      eyebrowI18nKey="ebClinicalWorkspace"
      eyebrow="Clinical workspace"
      title="Patients"
      titleByLanguage={doctorPatientsTitle}
    >
      <DoctorPatients />
    </WorkspaceShell>
  );
}
