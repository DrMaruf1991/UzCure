import { WorkspaceShell } from "@/components/uz/app-shell";
import { PatientDocumentsGate } from "@/components/patient-documents-gate";
import type { LanguageCode } from "@/lib/i18n";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Patient care documents | UzCure" };

const patientDocumentsTitle: Record<LanguageCode, string> = {
  en: "Patient care documents",
  uz: "Parvarish hujjatlari",
  ru: "Документы лечения",
  "uz-Cyrl": "Парвариш ҳужжатлари",
};

export default function PatientDocumentsPage() {
  return (
    <WorkspaceShell
      role="patient"
      eyebrowI18nKey="ebCareRecords"
      eyebrow="Care records"
      title="Patient care documents"
      titleByLanguage={patientDocumentsTitle}
    >
      <PatientDocumentsGate />
    </WorkspaceShell>
  );
}
