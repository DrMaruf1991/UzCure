import { WorkspaceShell } from "@/components/uz/app-shell";
import { PatientMyDisease } from "@/components/uz/patient-my-disease";
import type { LanguageCode } from "@/lib/i18n";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "My disease | UzCure" };

const patientDiseaseTitle: Record<LanguageCode, string> = {
  en: "My disease",
  uz: "Kasalligim",
  ru: "Моё заболевание",
  "uz-Cyrl": "Касаллигим",
};

export default function PatientMyDiseasePage() {
  return (
    <WorkspaceShell
      role="patient"
      eyebrowI18nKey="ebHealthGuidance"
      eyebrow="Health guidance"
      title="My disease"
      titleByLanguage={patientDiseaseTitle}
    >
      <PatientMyDisease />
    </WorkspaceShell>
  );
}
