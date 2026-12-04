import { WorkspaceShell } from "@/components/uz/app-shell";
import { PatientFamilyGate } from "@/components/patient-family-gate";
import type { LanguageCode } from "@/lib/i18n";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Patient family access | UzCure" };

const patientFamilyTitle: Record<LanguageCode, string> = {
  en: "Patient family access",
  uz: "Oila kirishi",
  ru: "Доступ семьи",
  "uz-Cyrl": "Оила кириши",
};

export default function Page() {
  return (
    <WorkspaceShell
      role="patient"
      eyebrowI18nKey="ebCareCircle"
      eyebrow="Care circle"
      title="Patient family access"
      titleByLanguage={patientFamilyTitle}
    >
      <PatientFamilyGate />
    </WorkspaceShell>
  );
}
