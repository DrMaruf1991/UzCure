import { WorkspaceShell } from "@/components/uz/app-shell";
import { PatientTeleconsultGate } from "@/components/patient-teleconsult-gate";
import type { LanguageCode } from "@/lib/i18n";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Patient teleconsultations | UzCure" };

const patientTeleconsultTitle: Record<LanguageCode, string> = {
  en: "Patient teleconsultations",
  uz: "Onlayn konsultatsiyalar",
  ru: "Онлайн-консультации",
  "uz-Cyrl": "Онлайн консультациялар",
};

export default function Page() {
  return (
    <WorkspaceShell
      role="patient"
      eyebrowI18nKey="ebTeleconsultations"
      eyebrow="Teleconsultations"
      title="Patient teleconsultations"
      titleByLanguage={patientTeleconsultTitle}
    >
      <PatientTeleconsultGate />
    </WorkspaceShell>
  );
}
